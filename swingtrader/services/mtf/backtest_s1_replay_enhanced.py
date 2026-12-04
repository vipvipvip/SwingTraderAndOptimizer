#!/usr/bin/env python3
"""S1-Stock replay backtest with enhanced exit rules.

Apply the S1 state rule (EMA10>EMA20 ∧ CMO20>0 ∧ MACD Diff>0) on any ticker
over a specified date range, with optional enhanced exit rules:
  - Standard: EMA10 crosses below EMA20 (live S1)
  - Enhanced: add CMO<-10 (capitulation), max hold time, RSI>70 filter

Usage:
  python3 backtest_s1_replay_enhanced.py AAPL
  python3 backtest_s1_replay_enhanced.py AAPL --start 2020-01-01 --end 2026-12-03
  python3 backtest_s1_replay_enhanced.py AAPL --enhanced
  python3 backtest_s1_replay_enhanced.py AAPL --enhanced --max-hold 40 --rsi-filter
"""
import argparse
import sys
from datetime import date, timedelta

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


def replay_s1_enhanced(ticker: str, dates, closes, start_date, end_date, 
                       use_enhanced=False, max_hold=None, use_rsi_filter=False):
    """Replay S1 strategy with optional enhanced exit rules."""
    # Compute indicators
    ind = cmo_core.indicators({'close': closes})
    arr = cmo_core.build_signal_arrays(ind, mode='ema_cmo_macd_state')
    
    buy_sig = arr['buy']
    sell_sig = arr['sell']
    cmo = arr['cmo']
    ema10 = arr['ema10']
    bb_mid = arr['bb_mid']
    
    # Compute RSI if needed
    rsi = compute_rsi(closes) if use_rsi_filter else None
    
    # Replay: track round-trips
    CAPITAL = 100000.0
    COST = 0.0  # No cost (can be enabled if needed)
    
    cash = CAPITAL
    shares = 0.0
    entry_date = None
    entry_price = None
    entry_idx = None
    trades = []
    equity_curve = []
    
    for i, (d, close_price) in enumerate(zip(dates, closes)):
        should_buy = False
        should_sell = False
        
        # BUY logic
        if buy_sig[i]:
            if shares == 0:  # Only buy if flat
                # Apply RSI filter if enabled
                if use_rsi_filter and not np.isnan(rsi[i]):
                    if rsi[i] > 70:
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
            shares = cash / (entry_price * (1 + COST))
            cash -= shares * entry_price * (1 + COST)
        
        # SELL logic
        if shares > 0:
            should_sell = False
            exit_reason = None
            
            # Standard: EMA10 cross-down
            if sell_sig[i]:
                should_sell = True
                exit_reason = "EMA10 cross-down"
            
            # Enhanced rules
            if use_enhanced and not should_sell:
                # Rule 1: CMO < -10 (capitulation)
                if not np.isnan(cmo[i]) and cmo[i] < -10:
                    should_sell = True
                    exit_reason = "CMO<-10 (capitulation)"
                
                # Rule 2: Max hold time exceeded
                if max_hold and not should_sell:
                    hold_days = (d - entry_date).days
                    if hold_days > max_hold:
                        should_sell = True
                        exit_reason = f"Max hold ({max_hold}d) exceeded"
            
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
                    'shares': shares,
                    'pnl': gain_loss,
                    'pct': pct,
                    'hold_days': hold_days,
                    'exit_reason': exit_reason
                })
                shares = 0
                entry_date = None
                entry_price = None
                entry_idx = None
        
        # Track equity at each step
        eq = cash + (shares * close_price)
        equity_curve.append(eq)
    
    # Close any open position at last close
    if shares > 0:
        mtm_value = shares * closes[-1]
        mtm_pnl = mtm_value - (shares * entry_price * (1 + COST))
        mtm_pct = (closes[-1] / entry_price - 1) * 100
        hold_days = (dates[-1] - entry_date).days
        
        trades.append({
            'entry_date': entry_date,
            'entry_price': entry_price,
            'exit_date': dates[-1],
            'exit_price': closes[-1],
            'shares': shares,
            'pnl': mtm_pnl,
            'pct': mtm_pct,
            'hold_days': hold_days,
            'exit_reason': 'open',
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
        description='S1-Stock Replay with Enhanced Exit Rules.'
    )
    parser.add_argument('ticker', help='Ticker symbol (e.g., AAPL, NVDA)')
    parser.add_argument('--start', type=str, default=None,
                        help='Start date (YYYY-MM-DD); default: earliest in DB')
    parser.add_argument('--end', type=str, default=None,
                        help='End date (YYYY-MM-DD); default: latest in DB')
    parser.add_argument('--enhanced', action='store_true',
                        help='Enable enhanced exit rules (CMO<-10, max hold)')
    parser.add_argument('--max-hold', type=int, default=40,
                        help='Max hold days for enhanced mode (default: 40)')
    parser.add_argument('--rsi-filter', action='store_true',
                        help='Add RSI>70 filter to skip overbought entries')
    parser.add_argument('--no-trades', action='store_true',
                        help='Suppress detailed trade list')
    parser.add_argument('--compare', action='store_true',
                        help='Show side-by-side comparison (standard vs enhanced)')
    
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
    
    # Replay both versions
    standard = replay_s1_enhanced(ticker, dates, closes, start_date, end_date, 
                                  use_enhanced=False, use_rsi_filter=False)
    
    enhanced = replay_s1_enhanced(ticker, dates, closes, start_date, end_date,
                                  use_enhanced=args.enhanced,
                                  max_hold=args.max_hold,
                                  use_rsi_filter=args.rsi_filter) if args.enhanced else None
    
    # Print header
    print(f"\n{'='*120}")
    print(f"{ticker} S1-Stock Backtest: Standard vs Enhanced Exit Rules")
    print(f"{'='*120}")
    print(f"Period: {standard['date_range'][0]} to {standard['date_range'][1]} ({standard['years']:.2f} years, {standard['num_bars']} bars)")
    print(f"Starting capital: $100,000.00 (no trading costs)")
    if args.enhanced:
        print(f"Enhanced rules: CMO<-10 exit + max hold {args.max_hold}d + " + 
              ("RSI>70 filter" if args.rsi_filter else "no RSI filter"))
    
    # Print trade lists (if not suppressed)
    if not args.no_trades:
        print(f"\n{'='*120}")
        print(f"Trade History (STANDARD):")
        print(f"{'='*120}")
        print(f"{'Entry Date':<12} {'Entry $':>9} {'Exit Date':<12} {'Exit $':>9} {'Return %':>10} {'P&L':>12} {'Hold(d)':>8} {'Exit Reason':<25}")
        print("-" * 120)
        
        for t in standard['trades']:
            open_note = " (open)" if t.get('open') else ""
            print(f"{str(t['entry_date']):<12} ${t['entry_price']:>8.2f}  "
                  f"{str(t['exit_date']):<12} ${t['exit_price']:>8.2f}  "
                  f"{t['pct']:>9.2f}%  ${t['pnl']:>11,.2f}  {t['hold_days']:>7}d  "
                  f"{t.get('exit_reason', 'N/A'):<25}{open_note}")
        
        if args.enhanced and enhanced:
            print(f"\n{'='*120}")
            print(f"Trade History (ENHANCED):")
            print(f"{'='*120}")
            print(f"{'Entry Date':<12} {'Entry $':>9} {'Exit Date':<12} {'Exit $':>9} {'Return %':>10} {'P&L':>12} {'Hold(d)':>8} {'Exit Reason':<25}")
            print("-" * 120)
            
            for t in enhanced['trades']:
                open_note = " (open)" if t.get('open') else ""
                print(f"{str(t['entry_date']):<12} ${t['entry_price']:>8.2f}  "
                      f"{str(t['exit_date']):<12} ${t['exit_price']:>8.2f}  "
                      f"{t['pct']:>9.2f}%  ${t['pnl']:>11,.2f}  {t['hold_days']:>7}d  "
                      f"{t.get('exit_reason', 'N/A'):<25}{open_note}")
    
    # Print comparison
    print(f"\n{'='*120}")
    print(f"Results Comparison:")
    print(f"{'='*120}")
    
    if args.enhanced and enhanced:
        print(f"{'Metric':<30} {'Standard S1':>22} {'Enhanced S1':>22} {'Difference':>22}")
        print("-" * 120)
        print(f"{'Final Equity':<30} {'${:,.2f}'.format(standard['s1_final']):>22} {'${:,.2f}'.format(enhanced['s1_final']):>22} {'${:,.2f}'.format(enhanced['s1_final']-standard['s1_final']):>22}")
        print(f"{'Total Return':<30} {'{:.2f}%'.format(standard['s1_total_return']):>22} {'{:.2f}%'.format(enhanced['s1_total_return']):>22} {'{:+.2f}pp'.format(enhanced['s1_total_return']-standard['s1_total_return']):>22}")
        print(f"{'CAGR':<30} {'{:.2f}%'.format(standard['s1_cagr']):>22} {'{:.2f}%'.format(enhanced['s1_cagr']):>22} {'{:+.2f}pp'.format(enhanced['s1_cagr']-standard['s1_cagr']):>22}")
        print(f"{'Max Drawdown':<30} {'{:.2f}%'.format(standard['s1_max_dd']):>22} {'{:.2f}%'.format(enhanced['s1_max_dd']):>22} {'{:+.2f}pp'.format(enhanced['s1_max_dd']-standard['s1_max_dd']):>22}")
        print(f"{'Num Trades':<30} {str(len(standard['trades'])):>22} {str(len(enhanced['trades'])):>22} {str(len(enhanced['trades'])-len(standard['trades'])):>22}")
        
        # Win rate
        std_wins = len([t for t in standard['trades'] if t['pct'] > 0 and not t.get('open')])
        std_closed = len([t for t in standard['trades'] if not t.get('open')])
        enh_wins = len([t for t in enhanced['trades'] if t['pct'] > 0 and not t.get('open')])
        enh_closed = len([t for t in enhanced['trades'] if not t.get('open')])
        
        std_wr = (std_wins / std_closed * 100) if std_closed > 0 else 0
        enh_wr = (enh_wins / enh_closed * 100) if enh_closed > 0 else 0
        
        print(f"{'Win Rate':<30} {'{:.1f}%'.format(std_wr):>22} {'{:.1f}%'.format(enh_wr):>22} {'{:+.1f}pp'.format(enh_wr-std_wr):>22}")
    else:
        # Just standard
        print(f"{'Metric':<30} {'Standard S1':>22} {'B&H':>22} {'Difference':>22}")
        print("-" * 120)
        print(f"{'Final Equity':<30} {'${:,.2f}'.format(standard['s1_final']):>22} {'${:,.2f}'.format(standard['bh_final']):>22} {'${:,.2f}'.format(standard['bh_final']-standard['s1_final']):>22}")
        print(f"{'Total Return':<30} {'{:.2f}%'.format(standard['s1_total_return']):>22} {'{:.2f}%'.format(standard['bh_total_return']):>22} {'{:+.2f}pp'.format(standard['bh_total_return']-standard['s1_total_return']):>22}")
        print(f"{'CAGR':<30} {'{:.2f}%'.format(standard['s1_cagr']):>22} {'{:.2f}%'.format(standard['bh_cagr']):>22} {'{:+.2f}pp'.format(standard['bh_cagr']-standard['s1_cagr']):>22}")
        print(f"{'Max Drawdown':<30} {'{:.2f}%'.format(standard['s1_max_dd']):>22} {'{:.2f}%'.format(standard['bh_max_dd']):>22} {'{:+.2f}pp'.format(standard['bh_max_dd']-standard['s1_max_dd']):>22}")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
