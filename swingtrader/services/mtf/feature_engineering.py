#!/usr/bin/env python3
"""Feature engineering for ML training.

After parallel optimization completes, extract features from results.

Usage:
  python3 feature_engineering.py --input optimization_results_1400.csv --output features_1400.csv
"""
import argparse
import csv
import os
import sys
from datetime import date, timedelta

import numpy as np

import db

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


def compute_volatility_and_dd(closes):
    """Compute annualized volatility and 1-year max drawdown."""
    if len(closes) < 2:
        return None, None
    
    returns = [(closes[i+1] / closes[i] - 1) for i in range(len(closes)-1)]
    volatility = np.std(returns) * np.sqrt(252)
    
    cum_returns = np.cumprod([1 + r for r in returns])
    running_max = np.maximum.accumulate(cum_returns)
    drawdowns = (cum_returns / running_max - 1)
    max_dd = np.min(drawdowns) if len(drawdowns) > 0 else 0
    
    return volatility, max_dd


def main():
    parser = argparse.ArgumentParser(description='Feature Engineering for ML Training')
    parser.add_argument('--input', type=str, default=os.path.join(DATA_DIR, 'optimization_results_1400.csv'),
                        help='Input optimization results CSV')
    parser.add_argument('--output', type=str, default=os.path.join(DATA_DIR, 'features_1400.csv'),
                        help='Output features CSV')
    
    args = parser.parse_args()
    
    print(f"Loading optimization results from {args.input}...")
    
    # Load results and find best config per ticker
    best_configs = {}
    
    try:
        with open(args.input, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                ticker = row['ticker']
                ret = float(row['return'])
                
                if ticker not in best_configs or ret > best_configs[ticker]['return']:
                    best_configs[ticker] = {
                        'ticker': ticker,
                        'cmo': int(row['cmo']),
                        'mh': int(row['mh']),
                        'rsi': int(row['rsi']),
                        'return': ret,
                        'cagr': float(row['cagr']),
                        'max_dd': float(row['max_dd']),
                        'win_rate': float(row['win_rate']),
                        'num_trades': int(row['num_trades'])
                    }
    except FileNotFoundError:
        print(f"Error: {args.input} not found. Optimization may still be running.")
        return 1
    
    print(f"Found best configs for {len(best_configs)} tickers")
    print(f"Computing volatility and drawdown features...")
    
    # Compute volatility and 1-year max drawdown for each ticker
    features = []
    conn = db.get_conn()
    
    for idx, ticker in enumerate(sorted(best_configs.keys())):
        try:
            with conn.cursor() as cur:
                # Get last 252 trading days (1 year)
                cur.execute("""
                    SELECT close FROM tbl_prices_daily
                    WHERE ticker_id = (SELECT id FROM tbl_stock_tickers WHERE symbol=%s)
                    ORDER BY date DESC LIMIT 252
                """, (ticker,))
                rows = cur.fetchall()
            
            if rows and len(rows) > 10:
                closes = [float(row[0]) for row in reversed(rows)]
                volatility, max_dd = compute_volatility_and_dd(closes)
                
                if volatility is not None:
                    best_config = best_configs[ticker]
                    features.append({
                        'ticker': ticker,
                        'volatility': volatility,
                        'max_dd_1y': max_dd,
                        'best_cmo': best_config['cmo'],
                        'best_mh': best_config['mh'],
                        'best_rsi': best_config['rsi'],
                        'best_return': best_config['return'],
                        'best_cagr': best_config['cagr'],
                        'best_max_dd': best_config['max_dd'],
                        'best_win_rate': best_config['win_rate'],
                        'num_trades': best_config['num_trades']
                    })
            
            if (idx + 1) % 100 == 0:
                print(f"  Processed {idx + 1}/{len(best_configs)} tickers...")
        
        except Exception as e:
            pass
    
    conn.close()
    
    # Save features to CSV
    print(f"\nSaving {len(features)} features to {args.output}...")
    
    with open(args.output, 'w', newline='') as f:
        fieldnames = ['ticker', 'volatility', 'max_dd_1y', 'best_cmo', 'best_mh', 'best_rsi',
                      'best_return', 'best_cagr', 'best_max_dd', 'best_win_rate', 'num_trades']
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(features)
    
    print(f"✅ Feature engineering complete!")
    print(f"Output: {args.output}")
    print(f"Rows: {len(features)}")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
