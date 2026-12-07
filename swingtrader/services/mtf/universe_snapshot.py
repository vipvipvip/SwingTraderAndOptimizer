"""Persist point-in-time universe/list snapshots for fast, reproducible backtests.

Snapshots are keyed by (mode, as_of_date, source, symbol) and include the
selection-date price so backtests can consume them directly. `generated_at` is
stamped on every row written by a generation run; if list generation logic
changes, bump/record a new generated_at by regenerating snapshots.
"""
from __future__ import annotations

from datetime import datetime
import os
import sys

import numpy as np
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import cmo_universe  # noqa: E402
import db as db_module  # noqa: E402


def _price_on_or_before(close_df, sig_date, symbol):
    if symbol not in close_df.columns:
        return None
    s = close_df[symbol].dropna()
    if s.empty:
        return None
    s = s.copy()
    s.index = pd.to_datetime(s.index)
    s = s[s.index <= pd.Timestamp(sig_date)]
    if s.empty:
        return None
    v = float(s.iloc[-1])
    return v if np.isfinite(v) and v > 0 else None


def snapshot_s1_stock(sig_date, conn=None, generated_at=None):
    own = conn is None
    conn = conn or db_module.get_conn()
    ts = generated_at or datetime.utcnow()
    try:
        result = cmo_universe.active_universe(sig_date, conn=conn)
        wp, dp = cmo_universe.load_panels(sig_date, conn=conn)
        dclose = dp['close']
        rows_by_source = {
            'rs': result.get('rs_symbols', set()),
            'mtf': result.get('mtf_symbols', set()),
            'takeoff': result.get('takeoff_symbols', set()),
            'expl': result.get('expl_symbols', set()),
            'dsignal': result.get('dsignal_symbols', set()),
        }
        # cmo_universe.active_universe currently returns counts/symbols only;
        # recompute source sets for explicit per-source snapshots.
        weekly_e10, weekly_sma40, weekly_e40 = cmo_universe.weekly_indicators(wp)
        rs = cmo_universe.build_rs(wp, dp, weekly_e10, weekly_sma40, weekly_e40)
        mtf = cmo_universe.build_mtf(wp['close'], weekly_e10, weekly_sma40, weekly_e40)
        takeoff = cmo_universe.build_takeoff(wp)
        expl = cmo_universe.build_expl(wp['close'])
        dsignal = cmo_universe.build_daily_signal(wp, dp, weekly_e10, weekly_sma40)
        weeks = sorted(set(rs) | set(mtf) | set(takeoff) | set(expl))
        valid = [w for w in weeks if w + pd.Timedelta(days=7) <= sig_date < w + pd.Timedelta(days=14)]
        week = max(valid) if valid else None
        src_sets = {
            'rs': set(rs.get(week, set())) if week else set(),
            'mtf': set(mtf.get(week, set())) if week else set(),
            'takeoff': set(takeoff.get(week, set())) if week else set(),
            'expl': set(expl.get(week, set())) if week else set(),
            'dsignal': set(dsignal.get(sig_date, set())),
        }
        combined = set().union(*src_sets.values()) if src_sets else set()
        for source, symbols in src_sets.items():
            rows = []
            for sym in sorted(symbols):
                rows.append({'symbol': sym, 'price': _price_on_or_before(dclose, sig_date, sym),
                             'extra': {'week': str(week) if week else None}})
            db_module.save_universe_snapshot(conn, cmo_universe.S1_STOCK_PIT_MODE, sig_date, source, rows, generated_at=ts)
        combined_rows = []
        for i, sym in enumerate(sorted(combined), 1):
            sources = [s for s, ss in src_sets.items() if sym in ss]
            combined_rows.append({'symbol': sym, 'price': _price_on_or_before(dclose, sig_date, sym),
                                  'rank': i, 'extra': {'sources': sources, 'week': str(week) if week else None}})
        db_module.save_universe_snapshot(conn, cmo_universe.S1_STOCK_PIT_MODE, sig_date, 'combined', combined_rows, generated_at=ts)
        return {'mode': cmo_universe.S1_STOCK_PIT_MODE, 'as_of_date': sig_date, 'week': week,
                'counts': {k: len(v) for k, v in src_sets.items()}, 'combined': len(combined), 'generated_at': ts}
    finally:
        if own:
            conn.close()


def snapshot_s1_etf(sig_date, conn=None, generated_at=None):
    own = conn is None
    conn = conn or db_module.get_conn()
    ts = generated_at or datetime.utcnow()
    try:
        tickers = db_module.get_all_tickers(conn, is_etf=True)
        symbols = sorted(sym for _, sym in tickers)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT s.symbol, d.close::float8
                FROM tbl_prices_daily d JOIN tbl_stock_tickers s ON s.id=d.ticker_id
                WHERE s.symbol = ANY(%s) AND d.date::date <= %s::date
                  AND d.date::date = (
                    SELECT MAX(d2.date::date) FROM tbl_prices_daily d2
                    WHERE d2.ticker_id=d.ticker_id AND d2.date::date <= %s::date
                  )
            """, (symbols, sig_date, sig_date))
            px = {r[0]: float(r[1]) for r in cur.fetchall() if r[1] is not None}
        rows = [{'symbol': sym, 'price': px.get(sym), 'rank': i}
                for i, sym in enumerate(symbols, 1)]
        db_module.save_universe_snapshot(conn, 's1_etf', sig_date, 'combined', rows, generated_at=ts)
        return {'mode': 's1_etf', 'as_of_date': sig_date, 'combined': len(rows), 'generated_at': ts}
    finally:
        if own:
            conn.close()


def snapshot_weekly_takeoff(sig_date, conn=None, generated_at=None, top_n=25):
    own = conn is None
    conn = conn or db_module.get_conn()
    ts = generated_at or datetime.utcnow()
    try:
        sys.path.insert(0, os.path.join(BASE_DIR, '..', 'weekly_takeoff'))
        import weekly_takeoff as wt  # type: ignore
        data = wt.db_module.load_weekly_all(conn)
        last_date = max(d['df']['date'].max() for d in data.values()).date()
        hits = []
        for d in data.values():
            r = wt.scoring(d['symbol'], d['df'], last_date)
            if r is None:
                continue
            hits.append(r)
        hits.sort(key=lambda x: x['score'], reverse=True)
        top = hits[:top_n]
        top.sort(key=lambda x: (x['since_days'], x['sym']))
        rows = []
        for i, r in enumerate(top, 1):
            rows.append({'symbol': r['sym'], 'price': r['close'], 'rank': i, 'score': r['score'],
                         'extra': {'since_days': r['since_days'], 'since_weeks': r['since_weeks'],
                                   'features': r['features'], 'last_settled_week': str(last_date)}})
        db_module.save_universe_snapshot(conn, 'weekly_takeoff', sig_date, 'combined', rows, generated_at=ts)
        return {'mode': 'weekly_takeoff', 'as_of_date': sig_date, 'combined': len(rows),
                'last_settled_week': last_date, 'generated_at': ts}
    finally:
        if own:
            conn.close()


def main():
    import argparse
    from datetime import date
    p = argparse.ArgumentParser(description='Generate/store universe snapshots')
    p.add_argument('--mode', choices=['s1_stock', 's1_etf', 'weekly_takeoff', 'all'], required=True)
    p.add_argument('--as-of', default=None, help='YYYY-MM-DD; default latest settled daily date for mode')
    p.add_argument('--top-n', type=int, default=25)
    args = p.parse_args()
    conn = db_module.get_conn()
    try:
        if args.as_of:
            as_of = date.fromisoformat(args.as_of)
        else:
            as_of = date.today()
        modes = ['s1_stock', 's1_etf', 'weekly_takeoff'] if args.mode == 'all' else [args.mode]
        ts = datetime.utcnow()
        for mode in modes:
            if mode == 's1_stock':
                r = snapshot_s1_stock(as_of, conn=conn, generated_at=ts)
            elif mode == 's1_etf':
                r = snapshot_s1_etf(as_of, conn=conn, generated_at=ts)
            else:
                r = snapshot_weekly_takeoff(as_of, conn=conn, generated_at=ts, top_n=args.top_n)
            print(r)
    finally:
        conn.close()


if __name__ == '__main__':
    main()
