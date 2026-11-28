# Weekly Takeoff Freshness — Findings (2026-11-28)

## Scope
Research-only A/B. Not expected returns (survivorship/idealized fills/untrimmed winners/capacity caveats apply). No live S1 path changed.

## Weekly takeoff message
- `swingtrader/services/weekly_takeoff/weekly_takeoff.py`: top-N output sorted by freshness ascending (`since_days`, then `sym`) for stdout/Slack; Slack format kept as header + CSV + freshness block + CSV.

## Proposed rule backtested
- Universe: full enabled non-ETF weekly-takeoff pool (1401 tickers) unless noted.
- Signal: weekly EMA10/SMA40 cross, freshness = calendar days since crossover week, settled weekly bars.
- Buy: any name with freshness `< 5d`; keep `>=5` tickers by filling from eligible `fresh<=30 && EMA10>=EMA20`, ranked by takeoff score.
- Sell: `freshness > 30` OR `EMA10 < EMA20`, whichever first.
- Execution: decision at settled week close, fill next week open; 5bps/side; equal-weight target across slots; no trim of existing.

## Criteria
User criteria: **MaxDD better**, **Weekly Win% better**, **return >= 80% of SPY CAGR**.

## Result A — unconstrained takeoff vs SPY B&H (2016-01-04..2026-11-23)
| Metric | Takeoff freshness | SPY B&H | Pass |
|---|---:|---:|:--:|
| CAGR | 11.76% | 14.75% | FAIL (11.80% threshold) |
| MaxDD | -19.54% | -31.65% | PASS |
| Weekly Win% | 55.28% (314/568) | 58.27% (331/568) | FAIL |
| Trade Win% FIFO | 51.49% (5377/10442) | n/a | — |
| Trades | 20,989 | 1 | — |
| Holdings mean/med/min/max | 82.82 / 72 / 0 / 318 | 1 | — |

Sell reasons: `fresh>30=8487, not_eligible=1346, e10<e20=609`. EMA20 exit was minor.

## Result B — live-S1 apples-to-apples (same PIT stock universe)
S1 stock PIT dynamic 5-source universe (`backtest_s1_portfolio.build_pit_universe`, 1289-name union), same period/cost model where applicable.

| Strategy | CAGR | MaxDD | Weekly Win% | Ret>=80% SPY | MaxDD | Win>=SPY | Overall |
|---|---:|---:|---:|:--:|:--:|:--:|:--:|
| S1 stock PIT all-active | 27.99% | -40.14% | 58.27% (331/568) | PASS | FAIL | PASS | FAIL |
| Takeoff freshness on same PIT universe | 23.53% | -51.16% | 52.11% (296/568) | PASS | FAIL | FAIL | FAIL |
| SPY B&H | 14.17% | -33.79% | 58.27% (331/568) | PASS | PASS | PASS | PASS |

Takeoff on PIT universe became concentrated (mean 4.5, med 5, max 6 holdings, 1,789 trades). S1 PIT beats Takeoff on CAGR, MaxDD, and win%.

## Result C — current S1 reference (static snapshot scripts, 2016-01-04..2026-11-23, W-FRI weekly win)
| Strategy | CAGR | MaxDD | Weekly Win% | Overall vs SPY criteria |
|---|---:|---:|---:|:--:|
| S1 ETF (28 ETFs, static pool script) | 12.31% | -20.82% | 59.33% | PASS |
| S1 Stock (95-name static snapshot script) | 21.49% | -47.69% | 56.16% | FAIL |
| SPY B&H | 14.17% | -33.79% | 58.27% | PASS |

S1 stock row is static-snapshot script, not live-dynamic S1; live S1 stock uses dynamic `cmo_universe.active_universe()`.

## Verdict
**No-go.** Takeoff freshness fails user criteria vs SPY in unconstrained form (return just under 80% SPY, weekly win below SPY). On live-S1 apples-to-apples PIT universe it also fails and is worse than S1 PIT on all three criteria. EMA10<EMA20 exit adds little; rule behaves mostly as a 30-day freshness timer. Any further work should be capped A/B with OOS/cost stress.

## Snapshot infrastructure added
For future curated/dynamic-list backtests:
- Migration: `swingtrader/backend/database/migrations/2026_11_28_000000_create_universe_snapshots_table.php` (`universe_snapshots`, unique mode/as_of_date/source/symbol; price, rank, score, extra jsonb, generated_at). Apply with `php artisan migrate --path=...`.
- DB helpers: `swingtrader/services/mtf/db.py` (`ensure_universe_snapshots_table`, `save_universe_snapshot`, `load_universe_snapshot`, `snapshot_generated_at`).
- Generator: `swingtrader/services/mtf/universe_snapshot.py` — `--mode s1_stock|s1_etf|weekly_takeoff|all --as-of YYYY-MM-DD`; stores per-source S1 stock rows plus combined, with selection-date price and `generated_at` for refresh after list-generation changes.

## Repro scripts (local /tmp)
/tmp/backtest_weekly_takeoff.py, /tmp/wto_bt_criteria.txt, /tmp/s1_criteria.py, /tmp/s1_criteria.txt, /tmp/compare_takeoff_s1.py, /tmp/compare_takeoff_s1.txt.
