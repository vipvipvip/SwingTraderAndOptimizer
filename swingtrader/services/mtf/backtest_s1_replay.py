#!/usr/bin/env python3
"""S1-Stock replay backtest: single ticker, flexible date range.

Apply the S1 state rule (EMA10>EMA20 ∧ CMO20>0 ∧ MACD Diff>0) on any ticker
over a specified date range. Accepts start/end dates; defaults to all data in DB.

Usage:
  python3 backtest_s1_replay.py VTV
  python3 backtest_s1_replay.py QQQ --start 2020-01-01 --end 2023-12-31
  python3 backtest_s1_replay.py NVDA --start 2016-01-01
  python3 backtest_s1_replay.py SPY
"""
import argparse
import sys
from datetime import date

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


def replay_s1(ticker: str, dates, closes, start_date, end_date):
    """Replay S1 strategy on ticker data."""
    # Compute indicators
    ind = cmo_core.indicators({'close': closes})
    arr = cmo_core.build_signal_arrays(ind, mode='ema_cmo_macd_state')
    
    buy_sig = arr['buy']
    sell_sig = arr['sell']
    
    # Replay: track round-trips
    CAPITAL = 100000.0
    COST = 0.0  # No cost (can be enabled if needed)
    
    cash = CAPITAL
    shares = 0.0
    entry_date = None
    entry_price = None
    trades = []
    equity_curve = []
    
    for i, (d, close_price) in enumerate(zip(dates, closes)):
        if buy_sig[i]:
            if shares == 0:  # Only buy if flat
                entry_price = close_price
                entry_date = d
                shares = cash / (entry_price * (1 + COST))
                cash -= shares * entry_price * (1 + COST)
        elif sell_sig[i]:
            if shares > 0:  # Only sell if holding
                proceeds = shares * close_price * (1 - COST)
                cash += proceeds
                gain_loss = proceeds - (shares * entry_price * (1 + COST))
                pct = (close_price / entry_price - 1) * 100
                trades.append({
                    'entry_date': entry_date,
                    'entry_price': entry_price,
                    'exit_date': d,
                    'exit_price': close_price,
                    'shares': shares,
                    'pnl': gain_loss,
                    'pct': pct,
                })
                shares = 0
                entry_date = None
                entry_price = None
        
        # Track equity at each step
        eq = cash + (shares * close_price)
        equity_curve.append(eq)
    
    # Close any open position at last close
    if shares > 0:
        mtm_value = shares * closes[-1]
        mtm_pnl = mtm_value - (shares * entry_price * (1 + COST))
        mtm_pct = (closes[-1] / entry_price - 1) * 100
        trades.append({
            'entry_date': entry_date,
            'entry_price': entry_price,
            'exit_date': dates[-1],
            'exit_price': closes[-1],
            'shares': shares,
            'pnl': mtm_pnl,
            'pct': mtm_pct,
            'open': True
        })
        cash += mtm_value
    
    # Calculate metrics
    eq_array = np.array(equity_curve)
    s1_final = eq_array[-1]
    s1_peak = np.maximum.accumulate(eq_array)
    s1_max_dd = (eq_array / s1_peak - 1).min() * 100  # Max DD in %
    
    years = (dates[-1] - dates[0]).days / 365.25
    s1_total_return = (s1_final / CAPITAL - 1) * 100
    s1_cagr = ((s1_final / CAPITAL) ** (1 / years) - 1) * 100 if years > 0 else 0
    
    # B&H comparison
    first_price = closes[0]
    last_price = closes[-1]
    shares_bh = CAPITAL / first_price
    equity_curve_bh = shares_bh * closes
    bh_final = equity_curve_bh[-1]
    bh_peak = np.maximum.accumulate(equity_curve_bh)
    bh_max_dd = (equity_curve_bh / bh_peak - 1).min() * 100
    bh_total_return = (bh_final / CAPITAL - 1) * 100
    bh_cagr = ((bh_final / CAPITAL) ** (1 / years) - 1) * 100 if years > 0 else 0
    
    return {
        'trades': trades,
        's1_final': s1_final,
        's1_total_return': s1_total_return,
        's1_cagr': s1_cagr,
        's1_max_dd': s1_max_dd,
        'bh_final': bh_final,
        'bh_total_return': bh_total_return,
        'bh_cagr': bh_cagr,
        'bh_max_dd': bh_max_dd,
        'years': years,
        'num_bars': len(dates),
        'date_range': (dates[0], dates[-1])
    }


def main():
    parser = argparse.ArgumentParser(
        description='S1-Stock Replay: apply S1 state rule to any ticker over a date range.'
    )
    parser.add_argument('ticker', help='Ticker symbol (e.g., VTV, QQQ, NVDA)')
    parser.add_argument('--start', type=str, default=None,
                        help='Start date (YYYY-MM-DD); default: earliest in DB')
    parser.add_argument('--end', type=str, default=None,
                        help='End date (YYYY-MM-DD); default: latest in DB')
    parser.add_argument('--no-trades', action='store_true',
                        help='Suppress detailed trade list')
    parser.add_argument('--no-bh', action='store_true',
                        help='Suppress B&H comparison')
    
    args = parser.parse_args()
    
    ticker = args.ticker.upper()
    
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
    
    # Get actual date range from DB
    start_date, end_date = get_date_range(ticker, start_date, end_date)
    if start_date is None:
        print(f"Error: no data found for ticker '{ticker}'")
        sys.exit(1)
    
    # Load data
    dates, closes, num_bars = load_data(ticker, start_date, end_date)
    if dates is None:
        print(f"Error: no data for {ticker} in range {start_date} to {end_date}")
        sys.exit(1)
    
    # Replay
    results = replay_s1(ticker, dates, closes, start_date, end_date)
    
    # Print header
    print(f"\n{'='*100}")
    print(f"{ticker} S1-Stock Replay Backtest")
    print(f"{'='*100}")
    print(f"Period: {results['date_range'][0]} to {results['date_range'][1]} ({results['years']:.2f} years, {results['num_bars']} bars)")
    print(f"Starting capital: $100,000.00 (no trading costs)")
    
    # Print trades
    if not args.no_trades:
        print(f"\n{'='*100}")
        print(f"Trade History:")
        print(f"{'='*100}")
        print(f"{'Entry Date':<12} {'Entry $':>9} {'Exit Date':<12} {'Exit $':>9} {'Return %':>10} {'P&L':>12}")
        print("-" * 100)
        
        for t in results['trades']:
            open_note = " (open)" if t.get('open') else ""
            print(f"{str(t['entry_date']):<12} ${t['entry_price']:>8.2f}  "
                  f"{str(t['exit_date']):<12} ${t['exit_price']:>8.2f}  "
                  f"{t['pct']:>9.2f}%  ${t['pnl']:>11,.2f}{open_note}")
        
        closed_trades = len([t for t in results['trades'] if not t.get('open')])
        total_pnl = sum(t['pnl'] for t in results['trades'])
        print("-" * 100)
        print(f"Closed trades: {closed_trades}")
        print(f"Total P&L: ${total_pnl:,.2f}")
    
    # Print results
    print(f"\n{'='*100}")
    print(f"Results:")
    print(f"{'='*100}")
    print(f"{'Metric':<30} {'S1 Strategy':>20} {'B&H':>20} {'Difference':>20}")
    print("-" * 100)
    print(f"{'Final Equity':<30} {'${:,.2f}'.format(results['s1_final']):>20} {'${:,.2f}'.format(results['bh_final']):>20} {'${:,.2f}'.format(results['bh_final']-results['s1_final']):>20}")
    print(f"{'Total Return':<30} {'{:.2f}%'.format(results['s1_total_return']):>20} {'{:.2f}%'.format(results['bh_total_return']):>20} {'{:+.2f}pp'.format(results['bh_total_return']-results['s1_total_return']):>20}")
    print(f"{'CAGR':<30} {'{:.2f}%'.format(results['s1_cagr']):>20} {'{:.2f}%'.format(results['bh_cagr']):>20} {'{:+.2f}pp'.format(results['bh_cagr']-results['s1_cagr']):>20}")
    print(f"{'Max Drawdown':<30} {'{:.2f}%'.format(results['s1_max_dd']):>20} {'{:.2f}%'.format(results['bh_max_dd']):>20} {'{:+.2f}pp'.format(results['bh_max_dd']-results['s1_max_dd']):>20}")
    
    # Quick verdict
    print(f"\n{'='*100}")
    ret_pct = (results['s1_total_return'] / results['bh_total_return']) * 100 if results['bh_total_return'] != 0 else 0
    dd_reduction = (1 - (abs(results['s1_max_dd']) / abs(results['bh_max_dd']))) * 100 if results['bh_max_dd'] != 0 else 0
    print(f"S1 captures {ret_pct:.0f}% of B&H return and reduces max DD by {dd_reduction:.0f}%")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
