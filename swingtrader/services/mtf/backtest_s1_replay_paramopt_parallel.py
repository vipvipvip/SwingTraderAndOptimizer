#!/usr/bin/env python3
"""S1 Parameter Optimization: Parallel across 1,400+ tickers.

Runs CMO, max hold, and RSI optimization on all enabled tickers.
Uses multiprocessing for 8-10x speedup.

Usage:
  python3 backtest_s1_replay_paramopt_parallel.py --workers 10 --batch-size 100
  python3 backtest_s1_replay_paramopt_parallel.py --workers 16 --output results.csv
"""
import argparse
import csv
import multiprocessing as mp
import os
import sys
import time
from datetime import date
from collections import defaultdict

import numpy as np

import cmo_core
import db

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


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
    
    avg_up[period] = up[:period].sum() / period
    avg_down[period] = down[:period].sum() / period
    
    alpha = 2.0 / (period + 1)
    for i in range(period + 1, len(closes)):
        avg_up[i] = alpha * up[i - 1] + (1 - alpha) * avg_up[i - 1]
        avg_down[i] = alpha * down[i - 1] + (1 - alpha) * avg_down[i - 1]
    
    rs = np.where(avg_down != 0, avg_up / avg_down, 0.0)
    rsi[period:] = 100.0 - (100.0 / (1.0 + rs[period:]))
    
    return rsi


def replay_s1_paramopt(ticker: str, dates, closes, start_date, end_date,
                        cmo_thresh: int = -10, max_hold: int = 40, rsi_thresh: int = 70,
                        use_atr_stop: bool = False, atr_mult: float = 2.0):
    """Replay S1 strategy with configurable exit rules."""
    ind = cmo_core.indicators({'close': closes})
    arr = cmo_core.build_signal_arrays(ind, mode='ema_cmo_macd_state')
    
    buy_sig = arr['buy']
    sell_sig = arr['sell']
    cmo = arr['cmo']
    
    rsi = compute_rsi(closes)
    
    CAPITAL = 100000.0
    COST = 0.0005
    
    cash = CAPITAL
    shares = 0.0
    entry_date = None
    entry_price = None
    trades = []
    equity_curve = []
    
    for i, (d, close_price) in enumerate(zip(dates, closes)):
        should_buy = False
        
        if buy_sig[i]:
            if shares == 0:
                if not np.isnan(rsi[i]):
                    if rsi[i] > rsi_thresh:
                        pass
                    else:
                        should_buy = True
                else:
                    should_buy = True
        
        if should_buy:
            entry_price = close_price
            entry_date = d
            shares = cash / (entry_price * (1 + COST))
            cash -= shares * entry_price * (1 + COST)
        
        if shares > 0:
            should_sell = False
            exit_reason = None
            
            if sell_sig[i]:
                should_sell = True
                exit_reason = "EMA10 cross-down"
            
            if not should_sell and not np.isnan(cmo[i]):
                if cmo[i] < cmo_thresh:
                    should_sell = True
                    exit_reason = f"CMO<{cmo_thresh}"
            
            if not should_sell and max_hold:
                hold_days = (d - entry_date).days
                if hold_days > max_hold:
                    should_sell = True
                    exit_reason = f"Max hold {max_hold}d"
            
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
        
        eq = cash + (shares * close_price)
        equity_curve.append(eq)
    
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
    
    eq_array = np.array(equity_curve)
    s1_final = eq_array[-1]
    s1_peak = np.maximum.accumulate(eq_array)
    s1_max_dd = (eq_array / s1_peak - 1).min() * 100
    
    years = (dates[-1] - dates[0]).days / 365.25
    s1_total_return = (s1_final / CAPITAL - 1) * 100
    s1_cagr = ((s1_final / CAPITAL) ** (1 / years) - 1) * 100 if years > 0 else 0
    
    closed_trades = [t for t in trades if not t.get('open')]
    wins = len([t for t in closed_trades if t['pct'] > 0])
    win_rate = (wins / len(closed_trades) * 100) if closed_trades else 0
    
    return {
        'final_equity': s1_final,
        'total_return': s1_total_return,
        'cagr': s1_cagr,
        'max_dd': s1_max_dd,
        'num_trades': len(closed_trades),
        'win_rate': win_rate
    }


def worker_process(task_queue, result_queue, worker_id):
    """Worker: pull ticker from queue, test all parameters, store results."""
    cmo_values = [-5, -10, -15, -20]
    mh_values = [15, 20, 30, 40, 50]
    rsi_values = [65, 70, 75]
    
    while True:
        try:
            ticker = task_queue.get(timeout=5)
            if ticker is None:  # Sentinel
                break
        except:
            break
        
        try:
            start_date, end_date = get_date_range(ticker, None, None)
            if start_date is None:
                result_queue.put({'ticker': ticker, 'status': 'no_data', 'worker': worker_id})
                continue
            
            dates, closes, num_bars = load_data(ticker, start_date, end_date)
            if dates is None or len(dates) < 100:
                result_queue.put({'ticker': ticker, 'status': 'insufficient_data', 'worker': worker_id})
                continue
            
            # Test all parameter combinations
            ticker_results = {'ticker': ticker, 'configs': {}, 'status': 'ok', 'worker': worker_id}
            
            for cmo in cmo_values:
                for mh in mh_values:
                    for rsi in rsi_values:
                        try:
                            res = replay_s1_paramopt(ticker, dates, closes, start_date, end_date,
                                                    cmo_thresh=cmo, max_hold=mh, rsi_thresh=rsi)
                            config_key = f"CMO{cmo}_MH{mh}_RSI{rsi}"
                            ticker_results['configs'][config_key] = res
                        except Exception as e:
                            pass
            
            result_queue.put(ticker_results)
            
        except Exception as e:
            result_queue.put({'ticker': ticker, 'status': 'error', 'error': str(e), 'worker': worker_id})


def main():
    parser = argparse.ArgumentParser(description='S1 Parameter Optimization: Parallel Processing')
    parser.add_argument('--workers', type=int, default=10, help='Number of worker processes')
    parser.add_argument('--batch-size', type=int, default=100, help='Tickers per batch')
    parser.add_argument('--output', type=str, default=os.path.join(DATA_DIR, 'optimization_results_1400.csv'),
                        help='Output CSV file')
    parser.add_argument('--limit', type=int, default=0, help='Limit tickers (0=all)')
    
    args = parser.parse_args()
    
    # Get all tickers from DB
    print("Loading tickers from database...")
    conn = db.get_conn()
    with conn.cursor() as cur:
        cur.execute("SELECT symbol FROM tbl_stock_tickers ORDER BY symbol")
        all_tickers = [row[0] for row in cur.fetchall()]
    conn.close()
    
    if args.limit > 0:
        all_tickers = all_tickers[:args.limit]
    
    print(f"Found {len(all_tickers)} tickers")
    print(f"Starting parallel optimization with {args.workers} workers...")
    print(f"Output: {args.output}\n")
    
    # Create queues
    task_queue = mp.Queue()
    result_queue = mp.Queue()
    
    # Populate task queue
    for ticker in all_tickers:
        task_queue.put(ticker)
    
    # Add sentinels for workers
    for _ in range(args.workers):
        task_queue.put(None)
    
    # Launch workers
    workers = []
    start_time = time.time()
    
    for i in range(args.workers):
        p = mp.Process(target=worker_process, args=(task_queue, result_queue, i))
        p.daemon = False
        p.start()
        workers.append(p)
    
    print(f"Workers launched: {args.workers}\n")
    
    # Collect results and write to CSV
    results_collected = 0
    total_tickers = len(all_tickers)
    
    with open(args.output, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['ticker', 'cmo', 'mh', 'rsi', 'return', 'cagr', 'max_dd', 'win_rate', 'num_trades'])
        writer.writeheader()
        
        stats = defaultdict(int)
        
        while results_collected < total_tickers:
            try:
                result = result_queue.get(timeout=30)
                
                ticker = result['ticker']
                status = result.get('status', 'unknown')
                stats[status] += 1
                
                if status == 'ok' and 'configs' in result:
                    for config_key, metrics in result['configs'].items():
                        parts = config_key.split('_')
                        cmo = parts[0].replace('CMO', '')
                        mh = parts[1].replace('MH', '')
                        rsi = parts[2].replace('RSI', '')
                        
                        writer.writerow({
                            'ticker': ticker,
                            'cmo': cmo,
                            'mh': mh,
                            'rsi': rsi,
                            'return': metrics['total_return'],
                            'cagr': metrics['cagr'],
                            'max_dd': metrics['max_dd'],
                            'win_rate': metrics['win_rate'],
                            'num_trades': metrics['num_trades']
                        })
                
                results_collected += 1
                
                if results_collected % 50 == 0:
                    elapsed = time.time() - start_time
                    pct = 100 * results_collected / total_tickers
                    rate = results_collected / (elapsed / 60.0)
                    eta_min = (total_tickers - results_collected) / rate
                    print(f"[{results_collected:4d}/{total_tickers}] {pct:5.1f}%  "
                          f"Speed: {rate:.1f} tickers/min  ETA: {eta_min:.1f} min")
                
            except Exception as e:
                print(f"Error collecting result: {e}")
    
    # Wait for all workers
    for p in workers:
        p.join(timeout=5)
        if p.is_alive():
            p.terminate()
    
    # Print summary
    elapsed_hours = (time.time() - start_time) / 3600.0
    print(f"\n{'='*70}")
    print(f"Optimization Complete")
    print(f"{'='*70}")
    print(f"Time elapsed:      {elapsed_hours:.2f} hours")
    print(f"Tickers processed: {results_collected}/{total_tickers}")
    print(f"Status breakdown:")
    for status, count in sorted(stats.items()):
        print(f"  {status:20s}: {count:4d}")
    print(f"\nResults saved to: {args.output}")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
