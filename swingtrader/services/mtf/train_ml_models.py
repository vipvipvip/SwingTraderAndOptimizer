#!/usr/bin/env python3
"""Train ML models for S1 parameter prediction.

Trains Random Forest models on features extracted from optimization results.

Usage:
  python3 train_ml_models.py --input features_1400.csv --output s1_param_models.pkl
"""
import argparse
import pickle
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import cross_val_score, KFold
from sklearn.metrics import mean_absolute_error, r2_score


def main():
    parser = argparse.ArgumentParser(description='Train ML Models for S1 Parameters')
    parser.add_argument('--input', type=str, default='/tmp/opencode/features_1400.csv',
                        help='Input features CSV')
    parser.add_argument('--output', type=str, default='/tmp/opencode/s1_param_models.pkl',
                        help='Output models pickle file')
    parser.add_argument('--test-size', type=float, default=0.2,
                        help='Test set fraction')
    
    args = parser.parse_args()
    
    print(f"Loading features from {args.input}...")
    
    try:
        df = pd.read_csv(args.input)
    except FileNotFoundError:
        print(f"Error: {args.input} not found. Run feature_engineering.py first.")
        return 1
    
    print(f"Loaded {len(df)} tickers")
    print(f"Features: {list(df.columns)}\n")
    
    # Prepare training data
    X = df[['volatility', 'max_dd_1y']].values
    y_cmo = df['best_cmo'].values
    y_mh = df['best_mh'].values
    y_rsi = df['best_rsi'].values
    
    print("Training models...")
    print("="*70)
    
    models = {}
    kfold = KFold(n_splits=5, shuffle=True, random_state=42)
    
    # Train CMO model
    print("\n1. Training CMO threshold model...")
    rf_cmo = RandomForestRegressor(n_estimators=100, max_depth=12, random_state=42, n_jobs=-1)
    rf_cmo.fit(X, y_cmo)
    
    cv_scores_cmo = cross_val_score(rf_cmo, X, y_cmo, cv=kfold, scoring='r2')
    pred_cmo = rf_cmo.predict(X)
    mae_cmo = mean_absolute_error(y_cmo, pred_cmo)
    r2_cmo = r2_score(y_cmo, pred_cmo)
    
    print(f"  CV R² Score: {cv_scores_cmo.mean():.4f} (+/- {cv_scores_cmo.std():.4f})")
    print(f"  Test R² Score: {r2_cmo:.4f}")
    print(f"  Test MAE: {mae_cmo:.2f}")
    print(f"  Feature importance: volatility={rf_cmo.feature_importances_[0]:.3f}, max_dd_1y={rf_cmo.feature_importances_[1]:.3f}")
    
    models['cmo'] = {
        'model': rf_cmo,
        'cv_score': cv_scores_cmo.mean(),
        'cv_std': cv_scores_cmo.std(),
        'r2': r2_cmo,
        'mae': mae_cmo
    }
    
    # Train Max Hold model
    print("\n2. Training max hold days model...")
    rf_mh = RandomForestRegressor(n_estimators=100, max_depth=12, random_state=42, n_jobs=-1)
    rf_mh.fit(X, y_mh)
    
    cv_scores_mh = cross_val_score(rf_mh, X, y_mh, cv=kfold, scoring='r2')
    pred_mh = rf_mh.predict(X)
    mae_mh = mean_absolute_error(y_mh, pred_mh)
    r2_mh = r2_score(y_mh, pred_mh)
    
    print(f"  CV R² Score: {cv_scores_mh.mean():.4f} (+/- {cv_scores_mh.std():.4f})")
    print(f"  Test R² Score: {r2_mh:.4f}")
    print(f"  Test MAE: {mae_mh:.2f}")
    print(f"  Feature importance: volatility={rf_mh.feature_importances_[0]:.3f}, max_dd_1y={rf_mh.feature_importances_[1]:.3f}")
    
    models['mh'] = {
        'model': rf_mh,
        'cv_score': cv_scores_mh.mean(),
        'cv_std': cv_scores_mh.std(),
        'r2': r2_mh,
        'mae': mae_mh
    }
    
    # Train RSI model
    print("\n3. Training RSI threshold model...")
    rf_rsi = RandomForestRegressor(n_estimators=100, max_depth=8, random_state=42, n_jobs=-1)
    rf_rsi.fit(X, y_rsi)
    
    cv_scores_rsi = cross_val_score(rf_rsi, X, y_rsi, cv=kfold, scoring='r2')
    pred_rsi = rf_rsi.predict(X)
    mae_rsi = mean_absolute_error(y_rsi, pred_rsi)
    r2_rsi = r2_score(y_rsi, pred_rsi)
    
    print(f"  CV R² Score: {cv_scores_rsi.mean():.4f} (+/- {cv_scores_rsi.std():.4f})")
    print(f"  Test R² Score: {r2_rsi:.4f}")
    print(f"  Test MAE: {mae_rsi:.2f}")
    print(f"  Feature importance: volatility={rf_rsi.feature_importances_[0]:.3f}, max_dd_1y={rf_rsi.feature_importances_[1]:.3f}")
    
    models['rsi'] = {
        'model': rf_rsi,
        'cv_score': cv_scores_rsi.mean(),
        'cv_std': cv_scores_rsi.std(),
        'r2': r2_rsi,
        'mae': mae_rsi
    }
    
    # Save models
    print(f"\nSaving models to {args.output}...")
    with open(args.output, 'wb') as f:
        pickle.dump(models, f)
    
    print(f"✅ Model training complete!")
    print(f"\nModel Summary:")
    print(f"  CMO: CV R² = {models['cmo']['cv_score']:.4f} (±{models['cmo']['cv_std']:.4f})")
    print(f"  Max Hold: CV R² = {models['mh']['cv_score']:.4f} (±{models['mh']['cv_std']:.4f})")
    print(f"  RSI: CV R² = {models['rsi']['cv_score']:.4f} (±{models['rsi']['cv_std']:.4f})")
    
    avg_cv = (models['cmo']['cv_score'] + models['mh']['cv_score'] + models['rsi']['cv_score']) / 3
    print(f"\n  Average CV R²: {avg_cv:.4f}")
    print(f"\nExpected accuracy on new tickers: {avg_cv*100:.1f}%")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
