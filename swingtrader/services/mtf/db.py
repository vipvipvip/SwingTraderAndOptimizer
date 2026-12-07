import psycopg2
import numpy as np
import pandas as pd
import json
from datetime import date, datetime
from config import DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASS, EMA_PERIOD, SMA_PERIOD, WARMUP_BARS, TS_START, SECTOR_ETFS

# Broad-market gate ETFs whose weekly EMA10>SMA20 state indicates market regime.
MARKET_GATE_ETFS = ['VTI', 'SPY', 'QQQ', 'VTV']
MARKET_GATE_SMA_PERIOD = 20

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS mtf_positions (
    id SERIAL PRIMARY KEY,
    ticker_id INTEGER NOT NULL REFERENCES tbl_stock_tickers(id) UNIQUE,
    symbol VARCHAR(20) NOT NULL,
    quantity NUMERIC(12,4) NOT NULL DEFAULT 0,
    entry_price NUMERIC(12,4),
    entry_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS mtf_trades (
    id SERIAL PRIMARY KEY,
    ticker_id INTEGER NOT NULL REFERENCES tbl_stock_tickers(id),
    symbol VARCHAR(20) NOT NULL,
    side VARCHAR(10) NOT NULL,
    quantity NUMERIC(12,4) NOT NULL,
    price NUMERIC(12,4) NOT NULL,
    executed_at TIMESTAMP NOT NULL,
    pnl_dollar NUMERIC(14,4),
    pnl_pct NUMERIC(10,4),
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS mtf_pending (
    id SERIAL PRIMARY KEY,
    mode VARCHAR(10) NOT NULL,
    top_symbols JSONB NOT NULL,
    score_detail JSONB NOT NULL,
    sig_date DATE NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    consumed_at TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mtf_pending_unconsumed
    ON mtf_pending(mode) WHERE consumed_at IS NULL;

CREATE TABLE IF NOT EXISTS mtf_runs (
    id SERIAL PRIMARY KEY,
    mode VARCHAR(10) NOT NULL,
    sig_date DATE NOT NULL,
    action VARCHAR(10) NOT NULL,
    status VARCHAR(10) NOT NULL,
    detail TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_mtf_runs_mode_time
    ON mtf_runs(mode, created_at DESC);

CREATE TABLE IF NOT EXISTS mtf_ratchet_cooldown (
    mode VARCHAR(10) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    cooldown_date DATE NOT NULL,
    created_at TIMESTAMP DEFAULT NOW(),
    PRIMARY KEY (mode, symbol, cooldown_date)
);
CREATE INDEX IF NOT EXISTS idx_mtf_ratchet_cooldown_date
    ON mtf_ratchet_cooldown(mode, cooldown_date);

CREATE TABLE IF NOT EXISTS mtf_guard_state (
    mode VARCHAR(10) PRIMARY KEY,
    hwm NUMERIC(18,4) NOT NULL,
    reserve NUMERIC(18,4) NOT NULL DEFAULT 0,
    pause_sessions INTEGER NOT NULL DEFAULT 0,
    last_session VARCHAR(20),
    last_action VARCHAR(20) NOT NULL DEFAULT '',
    swept_total NUMERIC(18,4) NOT NULL DEFAULT 0,
    stop_count INTEGER NOT NULL DEFAULT 0,
    sweep_hwm NUMERIC(18,4) NOT NULL DEFAULT 0,
    last_sweep_week VARCHAR(10) NOT NULL DEFAULT '',
    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS universe_snapshots (
    id SERIAL PRIMARY KEY,
    mode VARCHAR(32) NOT NULL,
    as_of_date DATE NOT NULL,
    source VARCHAR(32) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    price NUMERIC(14,4),
    rank INTEGER,
    score NUMERIC(16,6),
    extra JSONB,
    generated_at TIMESTAMP NOT NULL DEFAULT NOW(),
    UNIQUE (mode, as_of_date, source, symbol)
);
CREATE INDEX IF NOT EXISTS idx_universe_snapshots_mode_date
    ON universe_snapshots(mode, as_of_date);
CREATE INDEX IF NOT EXISTS idx_universe_snapshots_mode_source_date
    ON universe_snapshots(mode, source, as_of_date);
"""


def ensure_guard_table(conn):
    """Create the guard-state table on first use (idempotent)."""
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS mtf_guard_state (
                mode VARCHAR(10) PRIMARY KEY,
                hwm NUMERIC(18,4) NOT NULL,
                reserve NUMERIC(18,4) NOT NULL DEFAULT 0,
                pause_sessions INTEGER NOT NULL DEFAULT 0,
                last_session VARCHAR(20),
                last_action VARCHAR(20) NOT NULL DEFAULT '',
                swept_total NUMERIC(18,4) NOT NULL DEFAULT 0,
                stop_count INTEGER NOT NULL DEFAULT 0,
                sweep_hwm NUMERIC(18,4) NOT NULL DEFAULT 0,
                last_sweep_week VARCHAR(10) NOT NULL DEFAULT '',
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
        """)
    conn.commit()


def ensure_universe_snapshots_table(conn):
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS universe_snapshots (
                id SERIAL PRIMARY KEY,
                mode VARCHAR(32) NOT NULL,
                as_of_date DATE NOT NULL,
                source VARCHAR(32) NOT NULL,
                symbol VARCHAR(20) NOT NULL,
                price NUMERIC(14,4),
                rank INTEGER,
                score NUMERIC(16,6),
                extra JSONB,
                generated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                UNIQUE (mode, as_of_date, source, symbol)
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_universe_snapshots_mode_date
            ON universe_snapshots(mode, as_of_date)
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_universe_snapshots_mode_source_date
            ON universe_snapshots(mode, source, as_of_date)
        """)
    conn.commit()


def get_guard_state(conn, mode, ensure=True):
    """Return (state_dict, last_sweep_week) for a mode, or (None, '').

    ``ensure=False`` is for dry-runs: read an existing table without creating
    one, and treat a missing table as an empty state.
    """
    if ensure:
        ensure_guard_table(conn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT hwm, reserve, pause_sessions, last_session, last_action, '
                'swept_total, stop_count, sweep_hwm, last_sweep_week '
                'FROM mtf_guard_state WHERE mode = %s', (mode,))
            row = cur.fetchone()
    except psycopg2.errors.UndefinedTable:
        conn.rollback()
        return None, ''
    if not row:
        return None, ''
    keys = ('hwm', 'reserve', 'pause_sessions', 'last_session', 'last_action',
            'swept_total', 'stop_count', 'sweep_hwm')
    state = {}
    for k, v in zip(keys, row[:8]):
        if k in ('pause_sessions', 'stop_count'):
            state[k] = int(v or 0)
        elif k in ('last_session', 'last_action'):
            state[k] = v
        else:
            state[k] = float(v or 0)
    return state, row[8] or ''


def save_guard_state(conn, mode, state, last_sweep_week=''):
    """Upsert the guard state for a mode."""
    ensure_guard_table(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO mtf_guard_state
                (mode, hwm, reserve, pause_sessions, last_session, last_action,
                 swept_total, stop_count, sweep_hwm, last_sweep_week, updated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
            ON CONFLICT (mode) DO UPDATE SET
                hwm = EXCLUDED.hwm,
                reserve = EXCLUDED.reserve,
                pause_sessions = EXCLUDED.pause_sessions,
                last_session = EXCLUDED.last_session,
                last_action = EXCLUDED.last_action,
                swept_total = EXCLUDED.swept_total,
                stop_count = EXCLUDED.stop_count,
                sweep_hwm = EXCLUDED.sweep_hwm,
                last_sweep_week = EXCLUDED.last_sweep_week,
                updated_at = NOW()
            """,
            (mode, state['hwm'], state['reserve'], state['pause_sessions'],
             state.get('last_session'), state.get('last_action', ''),
             state.get('swept_total', 0), state.get('stop_count', 0),
             state.get('sweep_hwm', 0), last_sweep_week))
    conn.commit()


def get_conn():
    return psycopg2.connect(host=DB_HOST, port=DB_PORT, database=DB_NAME, user=DB_USER, password=DB_PASS)


def init_db():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        conn.commit()
        print('[MTF DB] mtf_ tables ready')
    finally:
        conn.close()


def ratchet_cooldown_cutoff(conn, trading_days, today):
    """Oldest trading date still inside an N-trading-day ratchet cool-off.

    Returns the date of the Nth most recent settled session strictly before
    `today` (from tbl_prices_daily). A sell on that date or later is still
    blocked; anything older is expired. `trading_days <= 0` returns `today`,
    which reproduces the old same-day-only cool-off.
    """
    if trading_days <= 0:
        return today
    with conn.cursor() as cur:
        cur.execute(
            'SELECT DISTINCT date::date FROM tbl_prices_daily '
            'WHERE date::date < %s ORDER BY date::date DESC LIMIT %s',
            (today, trading_days))
        rows = cur.fetchall()
    if not rows:
        return today
    return rows[-1][0]


def purge_ratchet_cooldowns(conn, mode, cutoff):
    """Delete ratchet cool-off rows older than `cutoff` (inclusive-window start)."""
    with conn.cursor() as cur:
        cur.execute('DELETE FROM mtf_ratchet_cooldown WHERE mode = %s AND cooldown_date < %s', (mode, cutoff))
    conn.commit()


def get_ratchet_cooldowns(conn, mode, cutoff):
    """Return symbols under ratchet cool-off on/after `cutoff` (still blocked)."""
    with conn.cursor() as cur:
        cur.execute('SELECT symbol FROM mtf_ratchet_cooldown WHERE mode = %s AND cooldown_date >= %s',
                    (mode, cutoff))
        return {r[0] for r in cur.fetchall()}


def insert_ratchet_cooldown(conn, mode, symbol, d):
    """Persist a ratchet cool-off row for the sell date d (idempotent)."""
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO mtf_ratchet_cooldown (mode, symbol, cooldown_date) VALUES (%s, %s, %s) '
            'ON CONFLICT (mode, symbol, cooldown_date) DO NOTHING', (mode, symbol, d))
    conn.commit()


def get_ticker_id_from_symbol(conn, symbol):
    with conn.cursor() as cur:
        cur.execute('SELECT id FROM tbl_stock_tickers WHERE symbol = %s', (symbol,))
        row = cur.fetchone()
        return row[0] if row else None


def get_position(conn, ticker_id):
    with conn.cursor() as cur:
        cur.execute(
            'SELECT symbol, quantity, entry_price, entry_at FROM mtf_positions WHERE ticker_id = %s',
            (ticker_id,))
        return cur.fetchone()


def get_all_positions(conn):
    with conn.cursor() as cur:
        cur.execute('SELECT ticker_id, symbol, quantity, entry_price FROM mtf_positions')
        return {row[1]: {'ticker_id': row[0], 'symbol': row[1], 'quantity': float(row[2]), 'entry_price': float(row[3]) if row[3] else 0}
                for row in cur.fetchall()}


def upsert_position(conn, ticker_id, symbol, qty, entry_price, entry_at):
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO mtf_positions (ticker_id, symbol, quantity, entry_price, entry_at, updated_at) '
            'VALUES (%s, %s, %s, %s, %s, NOW()) '
            'ON CONFLICT (ticker_id) DO UPDATE SET '
            'quantity = EXCLUDED.quantity, entry_price = EXCLUDED.entry_price, '
            'entry_at = EXCLUDED.entry_at, updated_at = NOW()',
            (ticker_id, symbol, qty, round(entry_price, 4), entry_at))
    conn.commit()


def adjust_position_qty(conn, ticker_id, symbol, qty, current_price=None):
    """Partial-qty update for equal-weight trims/top-ups. Preserves the original
    entry_price and entry_at (the ratchet seeds its peak from entry_price, so a
    top-up must not re-anchor the stop); only quantity/updated_at change.
    Inserts a fresh row if none exists (e.g. Alpaca holds it but mtf_positions
    is empty)."""
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO mtf_positions (ticker_id, symbol, quantity, entry_price, entry_at, updated_at) '
            'VALUES (%s, %s, %s, %s, NOW(), NOW()) '
            'ON CONFLICT (ticker_id) DO UPDATE SET '
            'quantity = EXCLUDED.quantity, updated_at = NOW()',
            (ticker_id, symbol, qty, round(current_price, 4) if current_price else 0))
    conn.commit()


def delete_position(conn, ticker_id):
    with conn.cursor() as cur:
        cur.execute('DELETE FROM mtf_positions WHERE ticker_id = %s', (ticker_id,))
    conn.commit()


def sync_positions(conn, is_etf, holdings):
    """Reconcile mtf_positions rows for ONE leg (stock vs ETF) to broker holdings.

    `holdings` is {symbol: (quantity, entry_price_or_None)}. Only rows whose
    ticker belongs to this leg (tbl_stock_tickers.is_etf) are touched, so the
    stock and ETF accounts never stomp each other (the table has no mode column).
    Returns (upserted, cleared). Safe to call with {} to record a flat book.
    """
    with conn.cursor() as cur:
        cur.execute(
            'SELECT p.ticker_id, p.symbol FROM mtf_positions p '
            'JOIN tbl_stock_tickers t ON t.id = p.ticker_id WHERE t.is_etf = %s',
            (is_etf,))
        existing = {sym: tid for tid, sym in cur.fetchall()}
        cur.execute(
            'SELECT symbol, id FROM tbl_stock_tickers WHERE symbol = ANY(%s) AND is_etf = %s',
            (list(holdings.keys()), is_etf))
        tid_by_sym = {sym: tid for sym, tid in cur.fetchall()}
        upserted = 0
        for sym, (qty, price) in holdings.items():
            tid = tid_by_sym.get(sym)
            if tid is None:
                continue
            cur.execute(
                'INSERT INTO mtf_positions '
                '(ticker_id, symbol, quantity, entry_price, entry_at, updated_at) '
                'VALUES (%s, %s, %s, %s, NOW(), NOW()) '
                'ON CONFLICT (ticker_id) DO UPDATE SET '
                'quantity = EXCLUDED.quantity, '
                'entry_price = COALESCE(EXCLUDED.entry_price, mtf_positions.entry_price), '
                'updated_at = NOW()',
                (tid, sym, qty, price))
            upserted += 1
        stale = [tid for sym, tid in existing.items() if sym not in holdings]
        if stale:
            cur.execute('DELETE FROM mtf_positions WHERE ticker_id = ANY(%s)', (stale,))
    conn.commit()
    return upserted, len(stale)


def insert_trade(conn, ticker_id, symbol, side, quantity, price, executed_at,
                 pnl_dollar=None, pnl_pct=None):
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO mtf_trades (ticker_id, symbol, side, quantity, price, executed_at, '
            'pnl_dollar, pnl_pct) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
            (ticker_id, symbol, side, quantity, round(price, 4), executed_at,
             round(pnl_dollar, 4) if pnl_dollar is not None else None,
             round(pnl_pct, 4) if pnl_pct is not None else None))
    conn.commit()


def get_all_tickers(conn, is_etf=False):
    with conn.cursor() as cur:
        cur.execute(
            'SELECT id, symbol FROM tbl_stock_tickers WHERE enabled=true AND is_etf=%s ORDER BY symbol',
            (is_etf,))
        return cur.fetchall()


def save_pending(conn, mode, top_symbols, score_detail, sig_date):
    """Store the scorer's picks for the executor.

    UPSERT by mode: the partial unique index idx_mtf_pending_unconsumed allows
    exactly ONE unconsumed row per mode, so any existing unconsumed pending for
    this mode is replaced (regardless of sig_date) before inserting the new row.

    Safe in the current inline flow because score+execute run back-to-back in
    the same 10:25 service invocation: a stale unconsumed row can only be the
    leftover of a FAILED previous execution, and the newest picks must supersede
    it (re-executing an old sig_date's picks a day+ late is wrong at a 10:25
    market fill). Do NOT add sig_date back to the DELETE — it would reinstate
    the UniqueViolation crash against the per-mode index."""
    with conn.cursor() as cur:
        cur.execute('DELETE FROM mtf_pending WHERE mode = %s AND consumed_at IS NULL', (mode,))
        cur.execute(
            'INSERT INTO mtf_pending (mode, top_symbols, score_detail, sig_date) '
            'VALUES (%s, %s::jsonb, %s::jsonb, %s)',
            (mode, json.dumps(top_symbols), json.dumps(score_detail), sig_date))
    conn.commit()


def get_pending(conn, mode):
    """Return the unconsumed pending execution for a mode, or None."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT top_symbols::text, score_detail::text, sig_date, created_at '
            'FROM mtf_pending WHERE mode = %s AND consumed_at IS NULL '
            'ORDER BY id DESC LIMIT 1', (mode,))
        row = cur.fetchone()
    if not row:
        return None
    return {
        'top_symbols': json.loads(row[0]),
        'score_detail': json.loads(row[1]),
        'sig_date': row[2],
        'created_at': row[3],
    }


def clear_pending(conn, mode, sig_date=None):
    """Mark the pending as consumed. If sig_date is provided, only mark that specific pending;
    otherwise mark all unconsumed for the mode (backward-compat for older call sites)."""
    with conn.cursor() as cur:
        if sig_date:
            cur.execute(
                'UPDATE mtf_pending SET consumed_at = NOW() '
                'WHERE mode = %s AND sig_date = %s AND consumed_at IS NULL', 
                (mode, sig_date))
        else:
            cur.execute(
                'UPDATE mtf_pending SET consumed_at = NOW() '
                'WHERE mode = %s AND consumed_at IS NULL', (mode,))
    conn.commit()


def log_run(conn, mode, sig_date, action, status, detail=None):
    """Append a run entry to mtf_runs for staleness/ops tracking."""
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO mtf_runs (mode, sig_date, action, status, detail) '
            'VALUES (%s, %s, %s, %s, %s)',
            (mode, sig_date, action, status, detail))
    conn.commit()


def get_last_run(conn, mode, action):
    """Return the most recent mtf_runs row for (mode, action), or None."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT sig_date, status, detail, created_at FROM mtf_runs '
            'WHERE mode = %s AND action = %s ORDER BY created_at DESC LIMIT 1',
            (mode, action))
        row = cur.fetchone()
    if not row:
        return None
    return {'sig_date': row[0], 'status': row[1], 'detail': row[2], 'created_at': row[3]}


def get_sector_tickers(conn):
    """Enabled ticker IDs+symbols for the SECTOR_ETFS list (info-only scoring)."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT id, symbol FROM tbl_stock_tickers WHERE enabled=true AND symbol = ANY(%s) ORDER BY symbol',
            (SECTOR_ETFS,))
        return cur.fetchall()


def get_market_gate_tickers(conn):
    """Ticker IDs+symbols for the 4 broad-market gate ETFs (VTI/SPY/QQQ/VTV)."""
    return get_tickers_by_symbols(conn, MARKET_GATE_ETFS)


def get_tickers_by_symbols(conn, symbols):
    """Ticker IDs+symbols for the given enabled symbols, sorted by symbol."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT id, symbol FROM tbl_stock_tickers WHERE enabled=true AND symbol = ANY(%s) ORDER BY symbol',
            (list(symbols),))
        return cur.fetchall()


def get_etf_name(conn, ticker_id):
    with conn.cursor() as cur:
        cur.execute('''
            SELECT e.company_name FROM tbl_etf_tickers e
            JOIN tbl_stock_tickers s ON s.symbol = e.symbol
            WHERE s.id = %s
        ''', (ticker_id,))
        row = cur.fetchone()
        return row[0] if row else None


def load_weekly(conn, ticker_id, sma_period=SMA_PERIOD, monday_only=False):
    cur = conn.cursor()
    cur.execute(
        'SELECT date, close FROM tbl_prices_weekly WHERE ticker_id = %s ORDER BY date ASC',
        (ticker_id,))
    rows = cur.fetchall()
    cur.close()
    if monday_only:
        # One bar per ISO week — the Monday-stamped (full-week) one. The yfinance
        # fallback in populate_tickers.py can stamp the in-progress week with the
        # capture date instead of Monday, which would otherwise leak a duplicate
        # week into the EMA/SMA series.
        rows = [r for r in rows if r[0].weekday() == 0]
    if len(rows) < WARMUP_BARS:
        return None
    dates = [r[0] for r in rows]
    closes = np.array([float(r[1]) for r in rows], dtype=np.float64)
    s = pd.Series(closes)
    ema = s.ewm(span=EMA_PERIOD, adjust=False).mean().to_numpy()
    sma = s.rolling(window=sma_period).mean().to_numpy()
    return dict(dates=dates, close=closes, ema=ema, sma=sma)


def load_daily(conn, ticker_id, sma_period=SMA_PERIOD):
    cur = conn.cursor()
    cur.execute(
        'SELECT date, open, close FROM tbl_prices_daily WHERE ticker_id = %s ORDER BY date ASC',
        (ticker_id,))
    rows = cur.fetchall()
    cur.close()
    if len(rows) < 2:
        return None
    dates = [r[0] for r in rows]
    opens = np.array([float(r[1]) for r in rows], dtype=np.float64)
    closes = np.array([float(r[2]) for r in rows], dtype=np.float64)
    s = pd.Series(closes)
    ema = s.ewm(span=EMA_PERIOD, adjust=False).mean().to_numpy()
    sma = s.rolling(window=sma_period).mean().to_numpy()
    return dict(dates=dates, open=opens, close=closes, ema=ema, sma=sma)


_HOURLY_RETIRED = (
    "Hourly bars were purged 2026-10-02 (tbl_scanner_tickers_1hour dropped). "
    "The research --strategy mtf path needs them; live emasma never did "
    "(runner.py: uses_hourly = (not is_etf) and strategy == 'mtf'). "
    "Use tbl_prices_daily / tbl_prices_weekly instead."
)


def load_hourly(conn, ticker_id):
    raise RuntimeError(_HOURLY_RETIRED)


def get_latest_daily_bar_date(conn):
    with conn.cursor() as cur:
        cur.execute(
            'SELECT MAX(date) FROM tbl_prices_daily')
        return cur.fetchone()[0]


def count_enabled_tickers(conn, is_etf=False):
    """Return the number of enabled tickers in the live universe (stock or ETF).
    Used to make the data-completeness guard dynamic so it never drifts from the
    actual universe (previously a hardcoded constant in config.py)."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT COUNT(*) FROM tbl_stock_tickers WHERE enabled=true AND is_etf=%s',
            (is_etf,))
        return cur.fetchone()[0]


def get_last_complete_daily_date(conn, is_etf=False):
    """Return the last SETTLED trading day's date for the mode — the most recent
    daily date with high coverage of the enabled universe. Used as the staleness
    baseline for the per-ticker freshness guard.

    Threshold is a coverage FRACTION (default 90%) of enabled tickers. 90% is
    robust to the intraday partial backfill: e.g. a Tue-morning run where the
    current day is only ~2/3 populated (well below 90%) correctly bumps the
    baseline to the prior settled trading day (which has near-full coverage).
    The prior strict fixed-tolerance (expected-5) was too brittle and fell back
    to progressively older dates during outages. Returns a date or None if no
    date reaches the coverage bar."""
    expected = count_enabled_tickers(conn, is_etf=is_etf)
    required = max(int(expected * 0.90), 1)
    with conn.cursor() as cur:
        cur.execute(
            'SELECT d.date::date '
            'FROM tbl_prices_daily d '
            'JOIN tbl_stock_tickers s ON d.ticker_id = s.id '
            'WHERE s.enabled = true AND s.is_etf = %s '
            'GROUP BY d.date::date '
            'HAVING COUNT(DISTINCT d.ticker_id) >= %s '
            'ORDER BY d.date::date DESC LIMIT 1',
            (is_etf, required))
        row = cur.fetchone()
        return row[0] if row else None


def bulk_load_weekly(conn, ticker_ids=None):
    """Load weekly data in one query. If ticker_ids provided, only load those."""
    import pandas as pd
    cur = conn.cursor()
    if ticker_ids:
        cur.execute('SELECT ticker_id, date, open, close FROM tbl_prices_weekly WHERE ticker_id = ANY(%s) ORDER BY ticker_id, date',
                    (list(ticker_ids),))
    else:
        cur.execute('SELECT ticker_id, date, open, close FROM tbl_prices_weekly ORDER BY ticker_id, date')
    rows = cur.fetchall()
    cur.close()
    data = {}
    for tid, dt, opn, close in rows:
        if tid not in data:
            data[tid] = {'dates': [], 'open': [], 'close': []}
        data[tid]['dates'].append(dt)
        data[tid]['open'].append(float(opn) if opn else 0)
        data[tid]['close'].append(float(close))
    for tid in data:
        s = pd.Series(data[tid]['close'])
        data[tid]['ema'] = s.ewm(span=EMA_PERIOD, adjust=False).mean().to_numpy()
        data[tid]['sma'] = s.rolling(window=SMA_PERIOD).mean().to_numpy()
    return data


def bulk_load_daily(conn, ticker_ids=None):
    """Load daily data in one query. If ticker_ids provided, only load those."""
    import pandas as pd
    cur = conn.cursor()
    if ticker_ids:
        cur.execute('SELECT ticker_id, date, open, close FROM tbl_prices_daily WHERE ticker_id = ANY(%s) ORDER BY ticker_id, date',
                    (list(ticker_ids),))
    else:
        cur.execute('SELECT ticker_id, date, open, close FROM tbl_prices_daily ORDER BY ticker_id, date')
    rows = cur.fetchall()
    cur.close()
    data = {}
    for tid, dt, opn, close in rows:
        if tid not in data:
            data[tid] = {'dates': [], 'open': [], 'close': []}
        data[tid]['dates'].append(dt)
        data[tid]['open'].append(float(opn) if opn else 0)
        data[tid]['close'].append(float(close) if close else 0)
    for tid in data:
        s = pd.Series(data[tid]['close'])
        data[tid]['ema'] = s.ewm(span=EMA_PERIOD, adjust=False).mean().to_numpy()
        data[tid]['sma'] = s.rolling(window=SMA_PERIOD).mean().to_numpy()
    return data


def bulk_load_hourly(conn, ticker_ids=None):
    raise RuntimeError(_HOURLY_RETIRED)


def ema(values, period):
    """Recursive EMA seeded at values[0], k = 2/(period+1).

    Canonical definition used everywhere in MTF (matches the pandas
    ewm(span=period, adjust=False) in daily_signal_service.py). The stored
    ema10_sma40_* columns were dropped 2026-09-26 — they were never populated
    by the pipeline — so every consumer computes this inline.
    """
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(float(v) * k + out[-1] * (1 - k))
    return out


def sma(values, period):
    """Simple moving average, None until `period` bars are available."""
    out = [None] * len(values)
    for i in range(period - 1, len(values)):
        out[i] = sum(values[i - period + 1:i + 1]) / float(period)
    return out


def get_market_breadth(conn, is_etf=False):
    with conn.cursor() as cur:
        cur.execute('''
            WITH wk AS (
                SELECT ticker_id, close::float8 AS close,
                       AVG(close::float8) OVER (PARTITION BY ticker_id ORDER BY date ROWS BETWEEN 39 PRECEDING AND CURRENT ROW) AS sma40,
                       ROW_NUMBER() OVER (PARTITION BY ticker_id ORDER BY date DESC) AS rn
                FROM tbl_prices_weekly
            ),
            dy AS (
                SELECT ticker_id, close::float8 AS close,
                       AVG(close::float8) OVER (PARTITION BY ticker_id ORDER BY date ROWS BETWEEN 39 PRECEDING AND CURRENT ROW) AS sma40,
                       ROW_NUMBER() OVER (PARTITION BY ticker_id ORDER BY date DESC) AS rn
                FROM tbl_prices_daily
            )
            SELECT COUNT(*) FILTER (WHERE wk.close > wk.sma40 AND dy.close > dy.sma40) AS uptrend,
                   COUNT(*) AS total
            FROM wk
            JOIN dy ON dy.ticker_id = wk.ticker_id
            JOIN tbl_stock_tickers s ON s.id = wk.ticker_id
            WHERE wk.rn = 1 AND dy.rn = 1 AND s.is_etf = %s
        ''', (is_etf,))
        row = cur.fetchone()
    if row and row[1] > 0:
        return row[0] / row[1] * 100
    return None


def compute_market_breadth_from_data(weekly_data, daily_data, is_etf=False):
    """Compute market breadth from already-loaded data (instant, no SQL)."""
    uptrend = 0
    total = 0
    for tid in weekly_data:
        w = weekly_data[tid]
        d = daily_data.get(tid)
        if not d or len(w['close']) < 40 or len(d['close']) < 40:
            continue
        # Check if this ticker matches the is_etf filter — we can't here,
        # so caller should pre-filter the data
        wc = w['close'][-1]
        ws = w['sma'][-1]
        dc = d['close'][-1]
        ds = d['sma'][-1]
        if np.isnan(wc) or np.isnan(ws) or np.isnan(dc) or np.isnan(ds):
            continue
        total += 1
        if wc > ws and dc > ds:
            uptrend += 1
    if total > 0:
        return uptrend / total * 100
    return None



def save_universe_snapshot(conn, mode, as_of_date, source, rows, generated_at=None):
    """Replace rows for (mode,as_of_date,source).

    rows: iterable of dicts with symbol, optional price/rank/score/extra.
    generated_at stamps all rows in this write so list-generation changes can be detected.
    """
    ensure_universe_snapshots_table(conn)
    ts = generated_at or datetime.utcnow()
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM universe_snapshots WHERE mode=%s AND as_of_date=%s AND source=%s",
            (mode, as_of_date, source))
        for r in rows:
            extra = r.get('extra')
            cur.execute(
                """
                INSERT INTO universe_snapshots
                    (mode, as_of_date, source, symbol, price, rank, score, extra, generated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (mode, as_of_date, source, symbol) DO UPDATE SET
                    price=EXCLUDED.price, rank=EXCLUDED.rank, score=EXCLUDED.score,
                    extra=EXCLUDED.extra, generated_at=EXCLUDED.generated_at
                """,
                (mode, as_of_date, source, r['symbol'],
                 r.get('price'), r.get('rank'), r.get('score'),
                 json.dumps(extra) if extra is not None else None, ts))
    conn.commit()


def load_universe_snapshot(conn, mode, as_of_date, source='combined'):
    ensure_universe_snapshots_table(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT symbol, price, rank, score, extra, generated_at
            FROM universe_snapshots
            WHERE mode=%s AND as_of_date=%s AND source=%s
            ORDER BY rank NULLS LAST, symbol
            """,
            (mode, as_of_date, source))
        rows = cur.fetchall()
    return [{'symbol': r[0], 'price': float(r[1]) if r[1] is not None else None,
             'rank': r[2], 'score': float(r[3]) if r[3] is not None else None,
             'extra': r[4], 'generated_at': r[5]} for r in rows]


def snapshot_generated_at(conn, mode, as_of_date, source='combined'):
    ensure_universe_snapshots_table(conn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT MAX(generated_at) FROM universe_snapshots WHERE mode=%s AND as_of_date=%s AND source=%s",
            (mode, as_of_date, source))
        row = cur.fetchone()
    return row[0] if row else None
