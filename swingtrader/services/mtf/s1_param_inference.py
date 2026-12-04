#!/usr/bin/env python3
"""S1 Parameter Inference: Production deployment.

Load trained ML models and predict optimal S1 parameters for any ticker.

Usage:
  python3 s1_param_inference.py --ticker AAPL
  python3 s1_param_inference.py --ticker NVDA --volatility 0.35 --max-dd -0.40
"""
import argparse
import pickle
import sys
from datetime import date, timedelta

import numpy as np

import db


def compute_ticker_metrics(ticker):
    """Compute volatility and 1-year max drawdown for a ticker."""
    conn = db.get_conn()
    with conn.cursor() as cur:
        cur.execute("""
            SELECT close FROM tbl_prices_daily
            WHERE ticker_id = (SELECT id FROM tbl_stock_tickers WHERE symbol=%s)
            ORDER BY date DESC LIMIT 252
        """, (ticker.upper(),))
        rows = cur.fetchall()
    conn.close()
    
    if not rows or len(rows) < 10:
        return None, None
    
    closes = [float(row[0]) for row in reversed(rows)]
    
    # Volatility
    returns = [(closes[i] / closes[i+1] - 1) for i in range(len(closes)-1)]
    volatility = np.std(returns) * np.sqrt(252)
    
    # Max drawdown
    cum_returns = np.cumprod([1 + r for r in returns])
    running_max = np.maximum.accumulate(cum_returns)
    drawdowns = (cum_returns / running_max - 1)
    max_dd = np.min(drawdowns) if len(drawdowns) > 0 else 0
    
    return volatility, max_dd


def load_models(model_path):
    """Load trained ML models."""
    try:
        with open(model_path, 'rb') as f:
            models = pickle.load(f)
        return models
    except FileNotFoundError:
        print(f"Error: Models not found at {model_path}")
        print("Run train_ml_models.py first.")
        return None


def predict_parameters(ticker_metrics, models):
    """Predict S1 parameters from ticker metrics."""
    volatility = ticker_metrics.get('volatility')
    max_dd = ticker_metrics.get('max_dd_1y')
    
    if volatility is None or max_dd is None:
        return None
    
    X = np.array([[volatility, max_dd]])
    
    # Predict raw values
    cmo_pred = models['cmo']['model'].predict(X)[0]
    mh_pred = models['mh']['model'].predict(X)[0]
    rsi_pred = models['rsi']['model'].predict(X)[0]
    
    # Snap to valid discrete values
    cmo_valid = [-20, -15, -10, -5]
    cmo = cmo_valid[np.argmin(np.abs(np.array(cmo_valid) - cmo_pred))]
    
    mh_valid = [20, 30, 40, 50]
    mh = mh_valid[np.argmin(np.abs(np.array(mh_valid) - mh_pred))]
    
    rsi_valid = [65, 70, 75]
    rsi = rsi_valid[np.argmin(np.abs(np.array(rsi_valid) - rsi_pred))]
    
    return {
        'cmo': cmo,
        'max_hold': mh,
        'rsi': rsi,
        'cmo_confidence': models['cmo']['cv_score'],
        'mh_confidence': models['mh']['cv_score'],
        'rsi_confidence': models['rsi']['cv_score']
    }


def main():
    parser = argparse.ArgumentParser(description='S1 Parameter Inference')
    parser.add_argument('--ticker', type=str, default=None, help='Ticker symbol')
    parser.add_argument('--volatility', type=float, default=None, help='Annualized volatility (override)')
    parser.add_argument('--max-dd', type=float, default=None, help='1-year max drawdown (override)')
    parser.add_argument('--models', type=str, default='/tmp/opencode/s1_param_models.pkl',
                        help='Path to trained models pickle')
    parser.add_argument('--batch', type=str, default=None, help='Batch mode: input CSV with tickers')
    
    args = parser.parse_args()
    
    # Load models
    print("Loading trained models...")
    models = load_models(args.models)
    if models is None:
        return 1
    
    print(f"Models loaded:")
    print(f"  CMO CV R²: {models['cmo']['cv_score']:.4f}")
    print(f"  Max Hold CV R²: {models['mh']['cv_score']:.4f}")
    print(f"  RSI CV R²: {models['rsi']['cv_score']:.4f}\n")
    
    # Single ticker mode
    if args.ticker:
        ticker = args.ticker.upper()
        
        if args.volatility is not None and args.max_dd is not None:
            ticker_metrics = {'volatility': args.volatility, 'max_dd_1y': args.max_dd}
        else:
            print(f"Computing metrics for {ticker}...")
            volatility, max_dd = compute_ticker_metrics(ticker)
            if volatility is None:
                print(f"Error: Could not compute metrics for {ticker}")
                return 1
            ticker_metrics = {'volatility': volatility, 'max_dd_1y': max_dd}
        
        print(f"Ticker: {ticker}")
        print(f"  Volatility: {ticker_metrics['volatility']:.4f} ({ticker_metrics['volatility']*100:.1f}% annualized)")
        print(f"  1-Year Max DD: {ticker_metrics['max_dd_1y']:.4f} ({ticker_metrics['max_dd_1y']*100:.1f}%)")
        
        params = predict_parameters(ticker_metrics, models)
        
        if params:
            print(f"\nPredicted S1 Parameters:")
            print(f"  CMO Threshold: {params['cmo']}")
            print(f"  Max Hold Days: {params['max_hold']}")
            print(f"  RSI Threshold: {params['rsi']}")
            print(f"\nModel Confidence:")
            print(f"  CMO: {params['cmo_confidence']:.1%}")
            print(f"  Max Hold: {params['mh_confidence']:.1%}")
            print(f"  RSI: {params['rsi_confidence']:.1%}")
        else:
            print("Error: Could not predict parameters")
            return 1
    
    # Batch mode
    elif args.batch:
        print(f"Batch inference on {args.batch}...")
        import csv
        
        results = []
        with open(args.batch, 'r') as f:
            reader = csv.DictReader(f)
            tickers = [row['ticker'] for row in reader]
        
        with open(args.batch.replace('.csv', '_predictions.csv'), 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=['ticker', 'cmo', 'mh', 'rsi', 'cmo_conf', 'mh_conf', 'rsi_conf'])
            writer.writeheader()
            
            for idx, ticker in enumerate(tickers):
                volatility, max_dd = compute_ticker_metrics(ticker)
                if volatility is not None:
                    ticker_metrics = {'volatility': volatility, 'max_dd_1y': max_dd}
                    params = predict_parameters(ticker_metrics, models)
                    
                    if params:
                        writer.writerow({
                            'ticker': ticker,
                            'cmo': params['cmo'],
                            'mh': params['max_hold'],
                            'rsi': params['rsi'],
                            'cmo_conf': params['cmo_confidence'],
                            'mh_conf': params['mh_confidence'],
                            'rsi_conf': params['rsi_confidence']
                        })
                
                if (idx + 1) % 100 == 0:
                    print(f"  Processed {idx + 1}/{len(tickers)}...")
        
        print(f"✅ Batch predictions saved")
    
    else:
        parser.print_help()
        return 1
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
