#!/usr/bin/env python3
"""A/B evaluation: daily EMA10/EMA20 buy-trigger variants.

Signal definition (from Slack "solid buy" table): daily EMA10/EMA20 bullish gap.
Table rows were post-cross snapshots (EMA10>EMA20, gap 0.5%-2.6%), not cross day.

Sell trigger: EMA10 < EMA20 OR MACD diff < 0 OR CMO20 < 0 OR CMO20 crosses below 50.
MACD = WMA(10/20/40), Diff = Val-Avg; CMO period 20 (cmo_core).

Variants
- S1: cross-up day (EMA10>EMA20 and prev EMA10<=EMA20) - baseline
- S1+gap: cross-up day AND 0 < gap% <= max_gap
- S1+fresh: enter if within fresh_days of cross-up and EMA10>EMA20 and gap ok
- GapState: any day EMA10>EMA20 and 0 < gap% <= max_gap (state, not cross) - matches table
- DailyOnly: long while EMA10>EMA20
- B&H

All fills next open, cost 0.0005/side.
Backtest returns are NOT trustworthy; A/B relative only.
"""
import argparse, os, sys
import numpy as np, pandas as pd, psycopg2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cmo_core

COST = 0.0005
CAPITAL = 100_000.0
DB = dict(host=os.getenv('DB_HOST', '127.0.0.1'), port=int(os.getenv('DB_PORT', '5432')),
          dbname=os.getenv('DB_DATABASE', 'swingtrader'),
          user=os.getenv('DB_USERNAME', 'swingtrader'),
          password=os.getenv('DB_PASSWORD', 'swingtrader_dev_password'))


def load(tf, symbols):
    table = 'tbl_prices_daily' if tf == 'day' else 'tbl_prices_weekly'
    conn = psycopg2.connect(**DB)
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT s.symbol, p.date, p.open, p.close FROM {table} p
                JOIN tbl_stock_tickers s ON s.id=p.ticker_id
                WHERE s.symbol = ANY(%s) ORDER BY p.date
            """, (symbols,))
            rows = cur.fetchall()
    finally:
        conn.close()
    df = pd.DataFrame(rows, columns=['symbol', 'date', 'open', 'close'])
    df['date'] = pd.to_datetime(df['date'])
    for c in ('open', 'close'):
        df[c] = pd.to_numeric(df[c], errors='coerce')
    out = {}
    for c in ('open', 'close'):
        out[c] = df.pivot(index='date', columns='symbol', values=c).reindex(columns=symbols)
    return out


def ema_df(close, span):
    return close.ewm(span=span, adjust=False, min_periods=span).mean()


def daily_sell_signal(dclose):
    """Sell when CMO20 crosses below 50 from above, or CMO20 crosses below 0."""
    sell = pd.DataFrame(False, index=dclose.index, columns=dclose.columns)
    for sym in dclose.columns:
        close = pd.to_numeric(dclose[sym], errors='coerce').to_numpy(float)
        cmo20 = cmo_core.cmo(close, 20)
        x50 = np.zeros(len(close), dtype=bool)
        x0 = np.zeros(len(close), dtype=bool)
        ok = np.isfinite(cmo20[1:]) & np.isfinite(cmo20[:-1])
        x50[1:] = ok & (cmo20[1:] < 50) & (cmo20[:-1] >= 50)
        x0[1:] = ok & (cmo20[1:] < 0) & (cmo20[:-1] >= 0)
        sell[sym] = x50 | x0
    return sell


def build_signals(dclose, wclose, max_gap=3.0, fresh_days=5):
    d10, d20 = ema_df(dclose, 10), ema_df(dclose, 20)
    valid = np.isfinite(d10) & np.isfinite(d20)
    buy = pd.DataFrame(False, index=dclose.index, columns=dclose.columns)
    for sym in dclose.columns:
        close = pd.to_numeric(dclose[sym], errors='coerce').to_numpy(float)
        cmo20 = cmo_core.cmo(close, 20)
        a = d10[sym].to_numpy(float); b = d20[sym].to_numpy(float)
        buy[sym] = np.isfinite(a) & np.isfinite(b) & np.isfinite(cmo20) & (a > b) & (cmo20 > 0)
    sell_sig = daily_sell_signal(dclose)

    variants = {
        'EMA10gt20_CMOgt0': buy.fillna(False),
        'DailyOnly_EMA10gt20': (valid & (d10 > d20)).fillna(False),
        'BH': pd.DataFrame(True, index=dclose.index, columns=dclose.columns),
    }
    return variants, sell_sig


def sim_portfolio(dopen, dclose, entry_signal, exit_signal=None, hold_while=None):
    op, cl = dopen.to_numpy(float), dclose.to_numpy(float)
    ent = entry_signal.reindex(index=dclose.index, columns=dclose.columns).fillna(False).to_numpy(bool)
    if hold_while is not None:
        hold = hold_while.reindex(index=dclose.index, columns=dclose.columns).fillna(False).to_numpy(bool)
    else:
        ex = exit_signal.reindex(index=dclose.index, columns=dclose.columns).fillna(False).to_numpy(bool)
    cash = CAPITAL
    shares = np.zeros(cl.shape[1])
    eq = np.empty(len(cl)); expo = np.empty(len(cl)); trades = 0
    held = np.zeros(cl.shape[1], dtype=bool)
    for i in range(len(cl)):
        investable = np.isfinite(cl[i])
        invested = float(np.sum(shares[investable] * cl[i][investable]))
        equity = cash + invested
        eq[i] = equity
        expo[i] = invested / equity if equity > 0 else 0
        if i >= len(cl) - 1:
            break
        nxt = op[i + 1]
        ok = np.isfinite(nxt)
        if hold_while is not None:
            target = hold[i] & ok
        else:
            new_held = held.copy()
            new_held[ent[i] & ~held] = True
            new_held[ex[i] & held] = False
            held = new_held
            target = held & ok
        exit_idx = np.flatnonzero((shares > 0) & ~target & ok)
        for j in exit_idx:
            cash += shares[j] * nxt[j] * (1 - COST); shares[j] = 0; trades += 1
        entry_idx = np.flatnonzero(target & (shares == 0))
        if len(entry_idx):
            per = cash / len(entry_idx)
            for j in entry_idx:
                q = per / (nxt[j] * (1 + COST))
                if q > 0:
                    shares[j] = q; cash -= q * nxt[j] * (1 + COST); trades += 1
    return eq, expo, trades


def metrics(eq, dates):
    years = max((dates[-1] - dates[0]).days / 365.25, 1e-9)
    peak = np.maximum.accumulate(eq)
    r = np.diff(eq) / eq[:-1]
    sd = r.std(ddof=0)
    return dict(total=eq[-1]/eq[0]-1, cagr=(eq[-1]/eq[0])**(1/years)-1,
                mdd=float((eq/peak-1).min()),
                sharpe=float(r.mean()/sd*np.sqrt(252)) if sd > 0 else 0.0,
                final=float(eq[-1]))


def sim_independent(dopen, dclose, entry_signal, exit_signal=None, hold_while=None):
    per_sym = []
    for sym in dclose.columns:
        o = dopen[[sym]]; c = dclose[[sym]]
        e = entry_signal[[sym]]
        x = exit_signal[[sym]] if exit_signal is not None else None
        h = hold_while[[sym]] if hold_while is not None else None
        eq, _, tr = sim_portfolio(o, c, e, exit_signal=x, hold_while=h)
        per_sym.append((sym, eq, tr))
    eq = np.mean([p[1] for p in per_sym], axis=0)
    trades = int(np.sum([p[2] for p in per_sym]))
    # exposure: average fraction of symbols invested
    # recompute simple: use eq not needed; approximate by rerunning not cheap - skip, report NaN
    return eq, None, trades, per_sym


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--symbols', default='')
    ap.add_argument('--all-enabled', action='store_true')
    ap.add_argument('--max-gap', type=float, default=3.0)
    ap.add_argument('--fresh-days', type=int, default=5)
    ap.add_argument('--start', default='2016-01-01')
    ap.add_argument('--independent', action='store_true')
    args = ap.parse_args()

    conn = psycopg2.connect(**DB)
    try:
        with conn.cursor() as cur:
            if args.all_enabled:
                cur.execute("SELECT symbol FROM tbl_stock_tickers WHERE enabled=true AND is_etf=false ORDER BY symbol")
                symbols = [r[0] for r in cur.fetchall()]
            elif args.symbols:
                symbols = [s.strip().upper() for s in args.symbols.split(',') if s.strip()]
            else:
                symbols = ['EXR','CVCO','FCN','GXO','HMN','IDXX','INSM','KIM','MAS','MIDD','PG','PVH']
    finally:
        conn.close()

    d = load('day', symbols)
    w = load('week', symbols)
    dopen, dclose = d['open'], d['close']
    wclose = w['close']
    start = pd.to_datetime(args.start)
    dopen, dclose = dopen[dopen.index >= start], dclose[dclose.index >= start]
    wclose = wclose[wclose.index >= start - pd.Timedelta(days=400)]
    # align columns
    cols = [s for s in symbols if s in dclose.columns]
    dopen, dclose, wclose = dopen[cols], dclose[cols], wclose.reindex(columns=cols)

    variants, sell_sig = build_signals(dclose, wclose, args.max_gap, args.fresh_days)
    dates = list(dclose.index)
    print(f'Universe: {len(cols)} symbols, {dates[0].date()}..{dates[-1].date()}')
    print(f'Params: max_gap={args.max_gap}%, fresh_days={args.fresh_days}, cost={COST}')
    print(f'NOTE: A/B relative only; backtest returns not trustworthy.')
    print()
    hdr = f'{"VARIANT":<26} {"RET":>8} {"CAGR":>7} {"MDD":>8} {"SHARPE":>7} {"EXPO":>6} {"TRADES":>7} {"FINAL":>12}'
    print(hdr)
    for name, sig in variants.items():
        hold = sig if name in ('DailyOnly_EMA10gt20', 'BH') else None
        ex = None if hold is not None else sell_sig
        if args.independent:
            eq, expo, tr, per_sym = sim_independent(dopen, dclose, sig, exit_signal=ex, hold_while=hold)
        else:
            eq, expo, tr = sim_portfolio(dopen, dclose, sig, exit_signal=ex, hold_while=hold)
            per_sym = None
        m = metrics(eq, dates)
        expo_str = f'{expo.mean()*100:>5.0f}%' if expo is not None else '  n/a '
        print(f'{name:<26} {m["total"]*100:>7.1f}% {m["cagr"]*100:>6.2f}% {m["mdd"]*100:>7.2f}% {m["sharpe"]:>7.2f} {expo_str} {tr:>7} ${m["final"]:>11,.0f}')
        if per_sym:
            for sym, seq, strd in per_sym:
                sm = metrics(seq, dates)
                print(f'  {sym:<24} {sm["total"]*100:>7.1f}% {sm["cagr"]*100:>6.2f}% {sm["mdd"]*100:>7.2f}% {sm["sharpe"]:>7.2f}         {strd:>7}')

    # Signal counts
    print('\nSignal counts (entry days, sum over symbols):')
    for name, sig in variants.items():
        if name in ('DailyOnly_EMA10gt20', 'BH'):
            continue
        c = int(sig.fillna(False).sum().sum())
        print(f'  {name:<26} {c}')


if __name__ == '__main__':
    main()
