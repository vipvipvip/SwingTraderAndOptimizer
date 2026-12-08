#!/usr/bin/env python3
"""S1 dynamic tail-end entry gate — point-in-time A/B (stocks + ETFs).

Baseline vs gate on the live S1 state rule (`ema_cmo_macd_state`).  The gate
(`cmo_core.entry_late`) skips *opening* a new position when the current up-leg
has rolled over from its own peak (EMA10/EMA20 spread or CMO <= fade * in-leg
peak).  Held names, exits and rebalance-adds are untouched.

Universe
  stocks: `universe_snapshots` mode `s1_stock_pit`, source `combined`, per day
          (no survivorship bias); default 2016-10-10..2026-11-27.
  ETFs:   the 28 enabled ETFs, pool = tickers with a bar that day.

Sizing mirrors live `s1_live`: each = equity/len(targets), 20% band, sell-first,
next-open fills, 0.05% cost, $500 min notional.  Two gate sizings are shown:
  * idle  — `each` still divides by all targets, so skipped entries leave cash
            (this is what the live runner does).
  * renorm — `each` divides by the names that actually enter, keeping exposure
             constant (isolates entry-selection alpha from de-risking).

Usage
  python3 backtest_s1_tailend.py                      # baseline + fade 0.6 (both legs)
  python3 backtest_s1_tailend.py --fades 0.4,0.5,0.6 --renorm
  python3 backtest_s1_tailend.py --leg stock --no-cmo
"""
import argparse
import sys
from collections import defaultdict
from datetime import date

import numpy as np

import cmo_core
import cmo_universe
import db

CAPITAL = 100000.0
COST = 0.0005
BAND = 20.0
MIN_NOTIONAL = 500.0
START = date(2016, 10, 10)
END = date(2026, 11, 27)
HIST_START = date(2010, 1, 1)


class Sym:
    __slots__ = ('symbol', 'dates', 'idx', 'open', 'close', 'held', 'late',
                 'is_etf', '_ind', '_arr')


def load(start=START, end=END):
    conn = db.get_conn()
    cur = conn.cursor()
    cur.execute('SELECT id, symbol, is_etf FROM tbl_stock_tickers')
    meta = {tid: (sym, bool(is_etf)) for tid, sym, is_etf in cur.fetchall()}

    pit = defaultdict(set)
    cur.execute("SELECT as_of_date, symbol FROM universe_snapshots "
                "WHERE mode=%s AND source=%s",
                (cmo_universe.S1_STOCK_PIT_MODE, cmo_universe.S1_STOCK_PIT_SOURCE))
    for d, s in cur.fetchall():
        pit[d].add(s)
    stock_syms = set().union(*pit.values()) if pit else set()
    etf_syms = {m[0] for m in meta.values() if m[1]}
    sym2tid = {m[0]: tid for tid, m in meta.items()}
    need = {s: sym2tid[s] for s in (stock_syms | etf_syms) if s in sym2tid}
    tid2sym = {t: s for s, t in need.items()}

    print(f'loading bars for {len(need)} tickers...', flush=True)
    rows = defaultdict(lambda: ([], [], []))
    cur2 = conn.cursor(name='bars')
    cur2.itersize = 50000
    cur2.execute('SELECT ticker_id, date, open, close FROM tbl_prices_daily '
                 'WHERE ticker_id = ANY(%s) AND date >= %s AND date <= %s '
                 'ORDER BY ticker_id, date',
                 (list(need.values()), HIST_START, end))
    n = 0
    for tid, d, o, c in cur2:
        r = rows[tid]
        r[0].append(d); r[1].append(o); r[2].append(c)
        n += 1
    cur2.close()
    conn.close()
    print(f'  {n:,} bars', flush=True)

    out = {}
    gdates = set()
    for tid, sym in tid2sym.items():
        if tid not in rows:
            continue
        dts, op, cl = rows[tid]
        op = np.asarray(op, dtype=np.float64)
        cl = np.asarray(cl, dtype=np.float64)
        if (len(cl) < cmo_core.WARMUP_BARS + 5
                or not np.isfinite(cl).all() or (cl <= 0).any()):
            continue
        s = Sym()
        s.symbol, s.dates, s.open, s.close = sym, dts, op, cl
        s.idx = {d: i for i, d in enumerate(dts)}
        s.is_etf = meta[tid][1]
        s._ind = cmo_core.indicators({'close': cl}, ma_type='wma')
        out[sym] = s
        gdates.update(d for d in dts if start <= d <= end)
    gdates = sorted(gdates)
    print(f'  {len(out)} usable, {len(gdates)} sessions', flush=True)
    return out, gdates, pit


def prepare_base(sym, mode='ema_cmo_macd_state'):
    arr = cmo_core.build_signal_arrays(sym._ind, mode=mode)
    sym._arr = arr
    held = np.zeros(len(sym.close), dtype=bool)
    h = False
    for i in range(len(sym.close)):
        if not h and arr['buy'][i]:
            h = True
        elif h and arr['sell'][i]:
            h = False
        held[i] = h
    sym.held = held


def set_late(sym, gate):
    arr = sym._arr
    sym.late = cmo_core.entry_late(
        sym._ind['ema10'], sym._ind['bb_mid'], sym._ind['cmo'],
        arr['buy'], arr['sell'], **gate)


def run(S, gdates, pool_syms, gate_on, pit=None, renorm=False, entry_mode='ema_cmo_macd_state', **gate):
    for sym in pool_syms:
        if not hasattr(S[sym], 'held'):
            prepare_base(S[sym], entry_mode)
    if gate_on:
        for sym in pool_syms:
            set_late(S[sym], gate)

    cash = CAPITAL
    shares = defaultdict(float)
    eq_curve, expo_curve = [], []
    last_px = {}
    ntr = blocked = 0
    basis = defaultdict(float)
    wins = closed = 0
    G = len(gdates)
    for gi, dt in enumerate(gdates):
        inv = 0.0
        for sym, q in shares.items():
            s = S[sym]
            j = s.idx.get(dt)
            if j is not None:
                last_px[sym] = s.close[j]
            inv += q * last_px.get(sym, 0.0)
        eq = cash + inv
        eq_curve.append(eq)
        expo_curve.append(inv / eq if eq > 0 else 0.0)
        if gi == G - 1:
            break
        nd = gdates[gi + 1]

        allowed = pit.get(dt) if pit is not None else None
        targets = set()
        for sym in pool_syms:
            if allowed is not None and sym not in allowed:
                continue
            s = S[sym]
            j = s.idx.get(dt)
            if j is not None and s.held[j]:
                targets.add(sym)

        stock_rule = pit is not None  # stock PIT leg: cross-down exits only, fund losers

        # exits
        for sym in list(shares):
            if stock_rule:
                s = S[sym]
                jt = s.idx.get(dt)
                crossdown = bool(s._arr['sell'][jt]) if jt is not None else False
                if not crossdown:
                    continue
            else:
                if sym in targets:
                    continue
            s = S[sym]
            j = s.idx.get(nd)
            if j is None:
                continue
            px = s.open[j]
            if not np.isfinite(px) or px <= 0:
                continue
            q = shares[sym]
            proceeds = q * px * (1 - COST)
            pnl = proceeds - basis.get(sym, 0.0)
            if q > 0:
                closed += 1
                if pnl > 0:
                    wins += 1
            cash += proceeds
            basis[sym] = 0.0
            ntr += 1
            del shares[sym]

        # desired set
        if stock_rule:
            desired = {sym for sym in shares}
            skip = set()
            for sym in sorted(targets):
                if sym in desired:
                    continue
                s = S[sym]
                jt = s.idx.get(dt)
                if gate_on and shares.get(sym, 0.0) <= 0 and jt is not None and s.late[jt]:
                    skip.add(sym); blocked += 1; continue
                desired.add(sym)
        else:
            desired = set(targets)
            skip = set()
            if gate_on:
                for sym in targets:
                    if shares.get(sym, 0.0) > 0:
                        continue
                    s = S[sym]
                    jt = s.idx.get(dt)
                    if jt is not None and s.late[jt]:
                        skip.add(sym)
            blocked += len(skip)

        if not desired:
            continue

        n_eff = len(desired - skip)
        each = (eq / n_eff if n_eff else 0.0) if (renorm and gate_on) \
            else eq / (len(desired - skip) if stock_rule else len(targets))

        buys = []
        for sym in sorted(desired):
            if sym in skip:
                continue
            s = S[sym]
            jn = s.idx.get(nd)
            if jn is None:
                continue
            pxn = s.open[jn]
            if not np.isfinite(pxn) or pxn <= 0:
                continue
            q = shares.get(sym, 0.0)
            value = q * pxn
            if q > 0:
                drift = (value - each) / each * 100 if each else 0.0
                if (not stock_rule) and drift > BAND:
                    trim = int((value - each) / pxn)
                    if trim > 0 and trim * pxn >= MIN_NOTIONAL:
                        sh_before = shares[sym]
                        cash += trim * pxn * (1 - COST)
                        shares[sym] -= trim
                        basis[sym] -= basis[sym] * (trim / sh_before) if sh_before else 0.0
                        ntr += 1
                        value = shares[sym] * pxn
                elif abs(drift) < BAND:
                    continue
            delta = each - value
            if delta <= 0:
                continue
            qty = int(delta / (pxn * (1 + COST)))
            if qty * pxn < MIN_NOTIONAL:
                continue
            buys.append((sym, qty, pxn))

        need = sum(qty * pxn * (1 + COST) for _, qty, pxn in buys)
        if stock_rule and need > cash and need > 0:
            buy_syms = {sym for sym, _, _ in buys}
            losers = []
            for sym, q in shares.items():
                if q <= 0 or sym in buy_syms:
                    continue
                s = S[sym]; jn = s.idx.get(nd)
                if jn is None: continue
                pxn = s.open[jn]
                avg = (basis.get(sym, 0.0) / q) if q else 0.0
                if not np.isfinite(pxn) or pxn <= 0 or avg <= 0: continue
                losers.append(((pxn - avg) / avg, (pxn - avg) * q, sym, q, pxn, avg))
            for pnl_pct, pnl_usd, sym, q, pxn, avg in sorted(losers):
                total_need = sum(qty * pxn2 * (1 + COST) for _, qty, pxn2 in buys)
                if total_need <= cash: break
                want_cash = total_need - cash
                qty = int(min(q, max(1, (want_cash / (pxn * (1 - COST))) + 0.9999)))
                if qty < 1 or qty * pxn < MIN_NOTIONAL:
                    if q * pxn >= MIN_NOTIONAL: qty = int(q)
                    else: continue
                proceeds = qty * pxn * (1 - COST)
                pnl = proceeds - avg * qty
                if qty >= q - 1e-9:
                    qty = q; proceeds = q * pxn * (1 - COST); pnl = proceeds - basis.get(sym,0.0)
                    cash += proceeds; basis[sym]=0.0; del shares[sym]
                else:
                    cash += proceeds; shares[sym]-=qty; basis[sym]-=avg*qty
                ntr += 1; closed += 1; wins += 1 if pnl > 0 else 0
        scale = min(1.0, cash * 0.995 / need) if need > 0 else 1.0
        for sym, qty, pxn in buys:
            qty = int(qty * scale)
            if qty <= 0 or qty * pxn < MIN_NOTIONAL:
                continue
            cost = qty * pxn * (1 + COST)
            if cost > cash:
                continue
            cash -= cost
            shares[sym] += qty
            basis[sym] += cost
            ntr += 1

    return eq_curve, expo_curve, ntr, blocked, dict(wins=wins, closed=closed)


def metrics(eq, gdates, exposure, trades, stats=None):
    eq = np.asarray(eq)
    r = np.diff(eq) / eq[:-1]
    years = max((gdates[-1] - gdates[0]).days / 365.25, 1e-9)
    peak = np.maximum.accumulate(eq)
    sd = r.std(ddof=0) if len(r) else 0.0
    out = dict(total=eq[-1] / eq[0] - 1,
               cagr=(eq[-1] / eq[0]) ** (1 / years) - 1,
               mdd=float((eq / peak - 1).min()),
               sharpe=float(r.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0,
               expo=float(np.mean(exposure)), trades=trades,
               end=float(eq[-1]))
    if stats is not None:
        out['wins'] = stats['wins']
        out['closed'] = stats['closed']
        out['win'] = stats['wins'] / stats['closed'] if stats['closed'] else 0.0
    return out


def fmt(label, m):
    return (f'{label:<24} ret {m["total"]*100:>9.1f}%  cagr {m["cagr"]*100:>5.1f}%  '
            f'mdd {m["mdd"]*100:>7.2f}%  sharpe {m["sharpe"]:>5.2f}  '
            f'win {m.get("win",0)*100:>5.1f}% ({m.get("wins",0)}/{m.get("closed",0)})  '
            f'expo {m["expo"]*100:>5.1f}%  trades {m["trades"]:>7,}  '
            f'end ${m["end"]:>12,.0f}')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--leg', choices=('both', 'stock', 'etf'), default='both')
    ap.add_argument('--fades', default='0.6', help='comma-separated fade thresholds')
    ap.add_argument('--no-cmo', action='store_true', help='drop the CMO term')
    ap.add_argument('--renorm', action='store_true',
                    help='keep exposure constant (resize over entered names)')
    ap.add_argument('--entry', choices=('above', 'below'), default='above',
                    help='above = live (CMO>0); below = early (CMO just below 0)')
    ap.add_argument('--start', default=START.isoformat())
    ap.add_argument('--end', default=END.isoformat())
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    S, gdates, pit = load(start, end)
    pit_names = set().union(*pit.values()) if pit else set()
    stocks = sorted(s for s in S if not S[s].is_etf and s in pit_names)
    etfs = sorted(s for s in S if S[s].is_etf)
    print(f'stock pool {len(stocks)}, etf pool {len(etfs)}, '
          f'renorm={args.renorm}, cmo={not args.no_cmo}', flush=True)

    legs = [('STOCK', stocks, pit), ('ETF', etfs, None)]
    if args.leg != 'both':
        legs = [lg for lg in legs if lg[0].lower() == args.leg]

    gate_base = dict(cmo_core.ENTRY_LATE_DEFAULTS)
    gate_base['use_cmo'] = not args.no_cmo
    entry_mode = ('ema_cmo_macd_state' if args.entry == 'above'
                  else 'ema_cmo_macd_state_below')
    print(f'entry={args.entry} mode={entry_mode}', flush=True)
    for name, pool, pit_arg in legs:
        print(f'\n===== {name} =====', flush=True)
        eq, ex, tr, _, st = run(S, gdates, pool, False, pit=pit_arg, entry_mode=entry_mode)
        print(fmt('baseline', metrics(eq, gdates, ex, tr, st)), flush=True)
        for fade in (float(x) for x in args.fades.split(',')):
            gate = dict(gate_base, fade=fade)
            eq, ex, tr, bl, st = run(S, gdates, pool, True, pit=pit_arg,
                                     renorm=args.renorm, entry_mode=entry_mode, **gate)
            m = metrics(eq, gdates, ex, tr, st)
            print(fmt(f'gate fade={fade:g} blk={bl}', m), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
