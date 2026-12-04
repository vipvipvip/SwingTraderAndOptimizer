#!/usr/bin/env python3
"""S1-Stock replay backtest with parameter optimization.

Test multiple exit rule configurations:
  - CMO thresholds: -5, -10, -15, -20
  - Max hold periods: 20, 30, 40, 50 days
  - RSI thresholds: 65, 70, 75
  - Trailing stop: ATR-based alternative to max hold

Usage:
  python3 backtest_s1_replay_paramopt.py AAPL --mode cmo
  python3 backtest_s1_replay_paramopt.py NVDA --mode maxhold
  python3 backtest_s1_replay_paramopt.py VTV --mode full
  python3 backtest_s1_replay_paramopt.py SPY QQQ --mode summary
"""
import argparse
import sys
from datetime import date, timedelta
from collections import defaultdict

import numpy as np

import cmo_core
import db


def load_data(ticker: str, start_date: date, end_date: date):
    """Load daily close prices for ticker in date range."""
    conn = db.get_conn()
    with conn.cursor() as cur:
        cur.execute("""
            SELECT date, close FROM tbl_prices_daily
            WHERE ticker_id = (SELECT id FROM tbl_stock_tickers WHERE symbol=%s)
              AND date >= %s AND date <= %s
            ORDER BY date
        """, (ticker, start_date, end_date))
        rows = cur.fetchall()
    conn.close()
    
    if not rows:
        return None, None, None
    
    dates = np.array([r[0] for r in rows], dtype=object)
    closes = np.array([float(r[1]) for r in rows])
    return dates, closes, len(dates)


def get_date_range(ticker: str, start_date, end_date):
    """Determine actual date range: query min/max if not provided."""
    conn = db.get_conn()
    with conn.cursor() as cur:
        cur.execute("""
            SELECT MIN(date), MAX(date) FROM tbl_prices_daily
            WHERE ticker_id = (SELECT id FROM tbl_stock_tickers WHERE symbol=%s)
        """, (ticker,))
        result = cur.fetchone()
    conn.close()
    
    if not result or result[0] is None:
        return None, None
    
    min_date, max_date = result
    
    if start_date is None:
        start_date = min_date
    if end_date is None:
        end_date = max_date
    
    return start_date, end_date


def compute_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    """Compute RSI(14) from close prices."""
    rsi = np.full(len(closes), np.nan, dtype=np.float64)
    if len(closes) < period + 1:
        return rsi
    
    deltas = np.diff(closes)
    up = np.where(deltas > 0, deltas, 0.0)
    down = np.where(deltas < 0, -deltas, 0.0)
    
    avg_up = np.full(len(closes), np.nan, dtype=np.float64)
    avg_down = np.full(len(closes), np.nan, dtype=np.float64)
    
    # First avg (SMA)
    avg_up[period] = up[:period].sum() / period
    avg_down[period] = down[:period].sum() / period
    
    # EMA updates
    alpha = 2.0 / (period + 1)
    for i in range(period + 1, len(closes)):
        avg_up[i] = alpha * up[i - 1] + (1 - alpha) * avg_up[i - 1]
        avg_down[i] = alpha * down[i - 1] + (1 - alpha) * avg_down[i - 1]
    
    rs = np.where(avg_down != 0, avg_up / avg_down, 0.0)
    rsi[period:] = 100.0 - (100.0 / (1.0 + rs[period:]))
    
    return rsi


def compute_atr(closes: np.ndarray, highs: np.ndarray, lows: np.ndarray, period: int = 14) -> np.ndarray:
    """Compute ATR (using close-based approximation if only closes available)."""
    atr = np.full(len(closes), np.nan, dtype=np.float64)
    if len(closes) < period:
        return atr
    
    # True range (approximation: close-to-close)
    tr = np.abs(np.diff(closes, prepend=closes[0]))
    
    # First ATR (SMA)
    atr[period-1] = tr[:period].mean()
    
    # EMA smoothing
    alpha = 2.0 / (period + 1)
    for i in range(period, len(closes)):
        atr[i] = alpha * tr[i] + (1 - alpha) * atr[i - 1]
    
    return atr


def replay_s1_paramopt(ticker: str, dates, closes, start_date, end_date,
                        cmo_thresh: int = -10, max_hold: int = 40, rsi_thresh: int = 70,
                        use_atr_stop: bool = False, atr_mult: float = 2.0):
    """Replay S1 strategy with configurable exit rules."""
    # Compute indicators
    ind = cmo_core.indicators({'close': closes})
    arr = cmo_core.build_signal_arrays(ind, mode='ema_cmo_macd_state')
    
    buy_sig = arr['buy']
    sell_sig = arr['sell']
    cmo = arr['cmo']
    ema10 = arr['ema10']
    
    # Compute RSI if needed
    rsi = compute_rsi(closes)
    
    # Compute ATR if needed
    atr = compute_atr(closes) if use_atr_stop else None
    
    # Replay: track round-trips
    CAPITAL = 100000.0
    COST = 0.0
    
    cash = CAPITAL
    shares = 0.0
    entry_date = None
    entry_price = None
    entry_idx = None
    entry_high = None
    atr_stop = None
    trades = []
    equity_curve = []
    
    for i, (d, close_price) in enumerate(zip(dates, closes)):
        should_buy = False
        should_sell = False
        
        # BUY logic
        if buy_sig[i]:
            if shares == 0:  # Only buy if flat
                # Apply RSI filter
                if not np.isnan(rsi[i]):
                    if rsi[i] > rsi_thresh:
                        # Overbought, skip entry
                        pass
                    else:
                        should_buy = True
                else:
                    should_buy = True
        
        if should_buy:
            entry_price = close_price
            entry_date = d
            entry_idx = i
            entry_high = close_price
            shares = cash / (entry_price * (1 + COST))
            cash -= shares * entry_price * (1 + COST)
            
            # Set ATR stop if enabled
            if use_atr_stop and not np.isnan(atr[i]):
                atr_stop = entry_price - (atr_mult * atr[i])
        
        # SELL logic
        if shares > 0:
            should_sell = False
            exit_reason = None
            
            # Standard: EMA10 cross-down
            if sell_sig[i]:
                should_sell = True
                exit_reason = "EMA10 cross-down"
            
            # Exit rule 1: CMO < threshold
            if not should_sell and not np.isnan(cmo[i]):
                if cmo[i] < cmo_thresh:
                    should_sell = True
                    exit_reason = f"CMO<{cmo_thresh}"
            
            # Exit rule 2: Max hold time exceeded
            if not should_sell and max_hold:
                hold_days = (d - entry_date).days
                if hold_days > max_hold:
                    should_sell = True
                    exit_reason = f"Max hold {max_hold}d"
            
            # Exit rule 3: ATR trailing stop
            if not should_sell and use_atr_stop and atr_stop and close_price < atr_stop:
                should_sell = True
                exit_reason = f"ATR stop ({atr_mult}x)"
            
            # Track high for ATR stop
            if use_atr_stop and close_price > entry_high:
                entry_high = close_price
                atr_stop = entry_high - (atr_mult * atr[i]) if not np.isnan(atr[i]) else atr_stop
            
            if should_sell:
                proceeds = shares * close_price * (1 - COST)
                cash += proceeds
                gain_loss = proceeds - (shares * entry_price * (1 + COST))
                pct = (close_price / entry_price - 1) * 100
                hold_days = (d - entry_date).days
                
                trades.append({
                    'entry_date': entry_date,
                    'entry_price': entry_price,
                    'exit_date': d,
                    'exit_price': close_price,
                    'pnl': gain_loss,
                    'pct': pct,
                    'hold_days': hold_days,
                    'exit_reason': exit_reason
                })
                shares = 0
                entry_date = None
                entry_price = None
                entry_idx = None
                atr_stop = None
        
        # Track equity at each step
        eq = cash + (shares * close_price)
        equity_curve.append(eq)
    
    # Close any open position at last close
    if shares > 0:
        mtm_pnl = (shares * closes[-1]) - (shares * entry_price * (1 + COST))
        mtm_pct = (closes[-1] / entry_price - 1) * 100
        hold_days = (dates[-1] - entry_date).days
        
        trades.append({
            'entry_date': entry_date,
            'entry_price': entry_price,
            'exit_date': dates[-1],
            'exit_price': closes[-1],
            'pnl': mtm_pnl,
            'pct': mtm_pct,
            'hold_days': hold_days,
            'exit_reason': 'open',
            'open': True
        })
        cash += shares * closes[-1]
    
    # Calculate metrics
    eq_array = np.array(equity_curve)
    s1_final = eq_array[-1]
    s1_peak = np.maximum.accumulate(eq_array)
    s1_max_dd = (eq_array / s1_peak - 1).min() * 100
    
    years = (dates[-1] - dates[0]).days / 365.25
    s1_total_return = (s1_final / CAPITAL - 1) * 100
    s1_cagr = ((s1_final / CAPITAL) ** (1 / years) - 1) * 100 if years > 0 else 0
    
    # Win rate
    closed_trades = [t for t in trades if not t.get('open')]
    wins = len([t for t in closed_trades if t['pct'] > 0])
    win_rate = (wins / len(closed_trades) * 100) if closed_trades else 0
    
    return {
        'final_equity': s1_final,
        'total_return': s1_total_return,
        'cagr': s1_cagr,
        'max_dd': s1_max_dd,
        'num_trades': len(closed_trades),
        'win_rate': win_rate,
        'trades': trades
    }


def main():
    parser = argparse.ArgumentParser(
        description='S1-Stock Backtest Parameter Optimization.'
    )
    parser.add_argument('tickers', nargs='+', help='Ticker symbols (e.g., AAPL NVDA VTV)')
    parser.add_argument('--mode', choices=['cmo', 'maxhold', 'rsi', 'atr', 'full', 'summary'], 
                        default='full',
                        help='Optimization mode: cmo, maxhold, rsi, atr, full (all), or summary')
    parser.add_argument('--start', type=str, default=None,
                        help='Start date (YYYY-MM-DD); default: earliest in DB')
    parser.add_argument('--end', type=str, default=None,
                        help='End date (YYYY-MM-DD); default: latest in DB')
    
    args = parser.parse_args()
    
    tickers = [t.upper() for t in args.tickers]
    
    # Parse dates
    start_date = None
    end_date = None
    if args.start:
        try:
            start_date = date.fromisoformat(args.start)
        except ValueError:
            print(f"Error: invalid start date '{args.start}' (use YYYY-MM-DD)")
            sys.exit(1)
    if args.end:
        try:
            end_date = date.fromisoformat(args.end)
        except ValueError:
            print(f"Error: invalid end date '{args.end}' (use YYYY-MM-DD)")
            sys.exit(1)
    
    # Define parameter sets based on mode
    cmo_thresholds = [-5, -10, -15, -20] if args.mode in ['cmo', 'full'] else [-10]
    max_hold_days = [20, 30, 40, 50] if args.mode in ['maxhold', 'full'] else [40]
    rsi_thresholds = [65, 70, 75] if args.mode in ['rsi', 'full'] else [70]
    
    # Store results
    results = defaultdict(list)
    
    for ticker in tickers:
        print(f"\n{'='*120}")
        print(f"{ticker} - Parameter Optimization")
        print(f"{'='*120}")
        
        # Get actual date range
        s_date, e_date = get_date_range(ticker, start_date, end_date)
        if s_date is None:
            print(f"Error: no data found for ticker '{ticker}'")
            continue
        
        # Load data
        dates, closes, num_bars = load_data(ticker, s_date, e_date)
        if dates is None:
            print(f"Error: no data for {ticker} in range {s_date} to {e_date}")
            continue
        
        print(f"Period: {s_date} to {e_date} ({(e_date-s_date).days/365.25:.2f} years, {num_bars} bars)")
        
        if args.mode == 'cmo':
            # Test CMO thresholds
            print(f"\n{'CMO Threshold':<15} {'Return %':>12} {'CAGR %':>10} {'Max DD %':>12} {'Win %':>8} {'Trades':>8}")
            print("-" * 70)
            
            for cmo_t in cmo_thresholds:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=cmo_t, max_hold=40, rsi_thresh=70)
                results[ticker].append(('CMO', cmo_t, res))
                print(f"{cmo_t:<15} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}% "
                      f"{res['max_dd']:>11.2f}% {res['win_rate']:>7.1f}% {res['num_trades']:>8}")
        
        elif args.mode == 'maxhold':
            # Test max hold days
            print(f"\n{'Max Hold (d)':<15} {'Return %':>12} {'CAGR %':>10} {'Max DD %':>12} {'Win %':>8} {'Trades':>8}")
            print("-" * 70)
            
            for hold_d in max_hold_days:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=hold_d, rsi_thresh=70)
                results[ticker].append(('MaxHold', hold_d, res))
                print(f"{hold_d:<15} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}% "
                      f"{res['max_dd']:>11.2f}% {res['win_rate']:>7.1f}% {res['num_trades']:>8}")
        
        elif args.mode == 'rsi':
            # Test RSI thresholds
            print(f"\n{'RSI Threshold':<15} {'Return %':>12} {'CAGR %':>10} {'Max DD %':>12} {'Win %':>8} {'Trades':>8}")
            print("-" * 70)
            
            for rsi_t in rsi_thresholds:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=40, rsi_thresh=rsi_t)
                results[ticker].append(('RSI', rsi_t, res))
                print(f"{rsi_t:<15} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}% "
                      f"{res['max_dd']:>11.2f}% {res['win_rate']:>7.1f}% {res['num_trades']:>8}")
        
        elif args.mode == 'atr':
            # Test ATR stop (alternative to max hold)
            atr_mults = [1.5, 2.0, 2.5]
            print(f"\n{'ATR Mult':<15} {'Return %':>12} {'CAGR %':>10} {'Max DD %':>12} {'Win %':>8} {'Trades':>8}")
            print("-" * 70)
            
            for atr_m in atr_mults:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=None, rsi_thresh=70,
                                        use_atr_stop=True, atr_mult=atr_m)
                results[ticker].append(('ATR', atr_m, res))
                print(f"{atr_m:<15} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}% "
                      f"{res['max_dd']:>11.2f}% {res['win_rate']:>7.1f}% {res['num_trades']:>8}")
        
        elif args.mode == 'full':
            # Test all combinations (top selections only to avoid explosion)
            print(f"\n{'Config':<30} {'Return %':>12} {'CAGR %':>10} {'Max DD %':>12} {'Win %':>8} {'Trades':>8}")
            print("-" * 80)
            
            # Standard (baseline)
            res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                    cmo_thresh=None, max_hold=None, rsi_thresh=200)  # No enhanced
            results[ticker].append(('Standard', 'baseline', res))
            print(f"{'Standard S1':<30} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}% "
                  f"{res['max_dd']:>11.2f}% {res['win_rate']:>7.1f}% {res['num_trades']:>8}")
            
            # Test key parameter combos
            configs = [
                ('CMO-10, MH40, RSI70', -10, 40, 70),
                ('CMO-15, MH30, RSI70', -15, 30, 70),
                ('CMO-5, MH50, RSI70', -5, 50, 70),
                ('CMO-20, MH40, RSI75', -20, 40, 75),
                ('CMO-10, MH50, RSI70', -10, 50, 70),
            ]
            
            for config_name, cmo, hold, rsi in configs:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=cmo, max_hold=hold, rsi_thresh=rsi)
                results[ticker].append((config_name, (cmo, hold, rsi), res))
                print(f"{config_name:<30} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}% "
                      f"{res['max_dd']:>11.2f}% {res['win_rate']:>7.1f}% {res['num_trades']:>8}")
        
        elif args.mode == 'summary':
            # Quick summary of best from each category
            print(f"\n{'Category':<20} {'Best Config':<25} {'Return %':>12} {'CAGR %':>10}")
            print("-" * 70)
            
            # Best CMO
            best_cmo = None
            best_cmo_ret = -999999
            for cmo_t in cmo_thresholds:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=cmo_t, max_hold=40, rsi_thresh=70)
                if res['total_return'] > best_cmo_ret:
                    best_cmo_ret = res['total_return']
                    best_cmo = cmo_t
            
            if best_cmo:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=best_cmo, max_hold=40, rsi_thresh=70)
                print(f"{'CMO Threshold':<20} {'CMO < ' + str(best_cmo):<25} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}%")
            
            # Best max hold
            best_hold = None
            best_hold_ret = -999999
            for hold_d in max_hold_days:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=hold_d, rsi_thresh=70)
                if res['total_return'] > best_hold_ret:
                    best_hold_ret = res['total_return']
                    best_hold = hold_d
            
            if best_hold:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=best_hold, rsi_thresh=70)
                print(f"{'Max Hold Days':<20} {str(best_hold) + 'd':<25} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}%")
            
            # Best RSI
            best_rsi = None
            best_rsi_ret = -999999
            for rsi_t in rsi_thresholds:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=40, rsi_thresh=rsi_t)
                if res['total_return'] > best_rsi_ret:
                    best_rsi_ret = res['total_return']
                    best_rsi = rsi_t
            
            if best_rsi:
                res = replay_s1_paramopt(ticker, dates, closes, s_date, e_date,
                                        cmo_thresh=-10, max_hold=40, rsi_thresh=best_rsi)
                print(f"{'RSI Threshold':<20} {'RSI > ' + str(best_rsi):<25} {res['total_return']:>11.2f}% {res['cagr']:>9.2f}%")


if __name__ == '__main__':
    sys.exit(main())
