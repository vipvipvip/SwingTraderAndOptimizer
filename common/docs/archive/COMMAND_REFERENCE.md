# SwingTrader Command Reference

Complete documentation of all commands executed during the PostgreSQL migration and optimization setup.

---

## 1. Database Setup & Migrations

### Laravel Artisan Migrations
```bash
# Run all pending migrations
php artisan migrate --force

# Rollback and re-run all migrations
php artisan migrate:refresh --force
```

**Purpose:** Initialize database schema with Laravel migrations for tickers, tbl_etf_tickers_1hour, strategy_parameters, backtest_trades, optimization_history, and equity_snapshots tables.

---

## 2. Docker Operations

### Docker Compose Lifecycle
```bash
# Start PostgreSQL container
docker-compose up -d

# Stop and remove containers, prune volumes
docker-compose down
docker volume prune -f

# View running containers
docker ps
docker ps | grep postgres

# Copy data from Docker container to host
docker cp swingtrader-db:/var/lib/postgresql/data /path/to/backend/postgres_data
```

**Purpose:** Manage PostgreSQL Docker container, verify health, and persist data to host filesystem.

### Docker PostgreSQL Access
```bash
# Execute psql commands in running container
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "COMMAND"

# Execute multi-line SQL with heredoc
docker exec swingtrader-db psql -U swingtrader -d swingtrader << 'EOF'
  SQL_STATEMENTS
EOF
```

**Purpose:** Execute SQL queries against PostgreSQL database running in Docker container.

---

## 3. Laravel Trade Execution & Scheduler

### Trade Executor Command
```bash
# Run trade executor manually (normally runs via systemd every minute)
php artisan trades:execute-EW-ETF

# Run with output logging
php artisan trades:execute-EW-ETF -v

# View recent trade execution logs
tail -50 backend/storage/logs/laravel.log | grep ExecuteEWETF
journalctl -u swingtrader-backend -f | grep signal
```

**Purpose:** Fetch latest prices from Alpaca, generate 2-of-4 trading signals, execute trades, and snapshot account equity.

**Schedule:**
- **Systemd Service:** `swingtrader-backend` (persistent Laravel server)
- **Schedule:** Triggered every minute via `php artisan schedule:run` 
- **Market hours only:** 9:30 AM - 4:00 PM ET, weekdays only
- **Signal Logic:** 2-of-4 level-checking (MACD>0, PPO>0, EMA10>SMA40, or Price near BB)

### Laravel Scheduler Management
```bash
# Run the Laravel scheduler manually (normally triggered by crontab)
php artisan schedule:run

# List all scheduled commands
php artisan schedule:list

# Test a specific command
php artisan schedule:test trades:execute-EW-ETF
```

**Purpose:** Manage Laravel's internal task scheduler. The crontab entry calls `schedule:run` which executes commands defined in `app/Console/Kernel.php`.

### Cache & Configuration
```bash
# Clear configuration cache after code changes
php artisan config:clear

# Clear application cache
php artisan cache:clear

# Restart backend to pick up changes
# (systemd will auto-restart, or manually stop/start)
sudo systemctl restart swingtrader-backend
```

**Purpose:** Clear caches to ensure backend uses latest code/config without restart delays.

---

## 4. Data Fetching & Optimization

### Python Optimizer Execution
```bash
# Run nightly optimizer (blocks until complete)
python3 optimizer/nightly_optimizer.py 2>&1

# Run in background
python3 optimizer/nightly_optimizer.py 2>&1 &

# Run with Python interpreter
cd optimizer && python3 -c "from nightly_optimizer import run_nightly_optimization; run_nightly_optimization()"
```

**Purpose:** Execute parameter optimization and equity curve calculation for all tickers.

### Process Management
```bash
# Check running processes
pgrep -f "python3 optimizer/nightly_optimizer.py"
ps aux | grep -E "python|joblib" | grep -v grep

# Kill running optimizer
pkill -f "python3 optimizer/nightly_optimizer.py"
pkill -9 -f "python3 optimizer/nightly_optimizer.py"  # Force kill

# Monitor CPU usage of running processes
ps aux | grep "LokyProcess" | head -3 | awk '{print $3}' | paste -sd+ | bc
top -bn1 | grep -E "^%Cpu|python"
```

**Purpose:** Monitor and control background optimization processes.

---

## 5. Database Schema & Data Management

### Table Truncation & Cleanup
```bash
# Truncate specific tables
TRUNCATE strategy_parameters;
TRUNCATE backtest_trades;
TRUNCATE optimization_history;
TRUNCATE equity_snapshots CASCADE;
TRUNCATE intra_day_prices CASCADE;

# Delete specific records
DELETE FROM equity_snapshots WHERE snapshot_type = 'backtest';
DELETE FROM equity_snapshots WHERE ticker_id IS NULL;
```

**Purpose:** Clear old data to start fresh optimization runs with clean state.

### Sequence Management
```bash
# Reset sequences to start at 1
ALTER SEQUENCE strategy_parameters_id_seq RESTART WITH 1;
ALTER SEQUENCE backtest_trades_id_seq RESTART WITH 1;
ALTER SEQUENCE optimization_history_id_seq RESTART WITH 1;
ALTER SEQUENCE equity_snapshots_id_seq RESTART WITH 1;

# Reset tickers sequence to continue from 4 (after 3 existing tickers)
ALTER SEQUENCE tickers_id_seq RESTART WITH 4;

# View all sequences
SELECT * FROM pg_sequences WHERE schemaname = 'public';
```

**Purpose:** Ensure auto-increment IDs start at correct values after data truncation.

---

## 6. Data Inspection & Verification

### Table Record Counts
```bash
# Count records in all tables
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT 'table_name' as table_name, COUNT(*) as count FROM tbl_etf_tickers_1hour
UNION ALL
SELECT 'strategy_parameters', COUNT(*) FROM strategy_parameters
UNION ALL
SELECT 'backtest_trades', COUNT(*) FROM backtest_trades
UNION ALL
SELECT 'optimization_history', COUNT(*) FROM optimization_history
UNION ALL
SELECT 'equity_snapshots', COUNT(*) FROM equity_snapshots
UNION ALL
SELECT 'tickers', COUNT(*) FROM tickers
ORDER BY table_name;"

# Count by category
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT 'equity_snapshots' as table_name, COUNT(*) FROM equity_snapshots
UNION ALL
SELECT 'intra_day_prices', COUNT(*) FROM intra_day_prices
UNION ALL
SELECT 'positions_cache', COUNT(*) FROM positions_cache;"
```

**Purpose:** Verify data has been properly inserted and persisted.

### Strategy Parameters Details
```bash
# View best parameters for each ticker
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT symbol, macd_fast, macd_slow, sma_short, sma_long, bb_period, win_rate, sharpe_ratio, total_return
FROM strategy_parameters sp
JOIN tickers t ON sp.ticker_id = t.id
ORDER BY t.symbol;"

# View optimization history by ticker
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT COUNT(*) as total, symbol FROM optimization_history oh
JOIN tickers t ON oh.ticker_id = t.id
GROUP BY symbol ORDER BY symbol;"
```

**Purpose:** Review optimization results and backtesting metrics.

### Equity Snapshots
```bash
# Count equity snapshots by type and ticker
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT COUNT(*) as total, symbol, snapshot_type 
FROM equity_snapshots es 
JOIN tickers t ON es.ticker_id = t.id 
GROUP BY symbol, snapshot_type 
ORDER BY symbol;"

# View first few equity snapshots
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT * FROM equity_snapshots LIMIT 5;"
```

**Purpose:** Verify equity curve data points are saved correctly.

### Backtest Trades
```bash
# Count trades by ticker
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
SELECT 'backtest_trades' as table_name, COUNT(*) as count, symbol
FROM backtest_trades
GROUP BY symbol;"
```

**Purpose:** Verify backtest trade records are saved from optimization.

---

## 7. Data Seeding

### Seed Tickers via Tinker
```bash
# Interactive PHP artisan shell
php artisan tinker

# Within tinker:
$symbols = ['SPY', 'QQQ', 'IWM'];
foreach ($symbols as $symbol) {
    Ticker::updateOrCreate(
        ['symbol' => $symbol],
        ['enabled' => true, 'allocation_weight' => 10]
    );
}
```

**Purpose:** Insert initial ticker records for trading symbols.

---

## 8. File System Operations

### Directory Management
```bash
# List directories
ls -la /path/to/directory | grep -E "^d.*data"

# Find files
find /path -name "*.py" -type f | head -20
find backend -name "EquityService*" -type f

# Search file contents
grep -r "equity" optimizer/ backend/ --include="*.py" --include="*.php"
grep -n "equity_curve" optimizer/parameter_optimizer.py

# Delete directories
rm -rf /home/dikesh/data/dev/SwingTraderAndOptimizer/swingtrader/backend/data
```

**Purpose:** Navigate filesystem, locate code, and clean up old data folders.

---

## 9. Code Debugging & Inspection

### Python Error Checking
```bash
# Run Python script and capture output
python3 optimizer/nightly_optimizer.py 2>&1 | head -200

# Check Python imports
python3 -c "from nightly_optimizer import run_nightly_optimization"

# Remove stale SQLite imports
grep -n "import sqlite3" optimizer/fetch_prices.py
```

**Purpose:** Debug script execution and identify errors.

### View Optimizer Output
```bash
# Read background task output
tail -50 /tmp/claude-1000/.../tasks/bejtyqq71.output
tail -20 /tmp/claude-1000/.../tasks/bejtyqq71.output

# Check line count
wc -l /tmp/claude-1000/.../tasks/bejtyqq71.output
```

**Purpose:** Monitor optimizer progress and debug issues.

---

## 10. Git Operations

### Stage & Commit Changes
```bash
# Check git status
git status

# Stage migration files
git add backend/database/migrations/2026_04_17_000000_create_tickers_table.php
git add backend/database/migrations/2026_04_18_000000_create_bars_table.php
git add backend/database/migrations/2026_04_20_000000_create_strategy_parameters_table.php

# Create commit with message
git commit -m "fix: add missing database migrations for PostgreSQL setup"

# Push to remote
git push origin main
```

**Purpose:** Version control migrations and code changes.

---

## 11. Environment & Configuration

### View Configuration
```bash
# Check docker-compose.yml volume mounts
cat docker-compose.yml | grep -A5 "volumes:"

# Check Laravel database configuration
cat backend/config/database.php | grep -A10 "pgsql"

# Load environment variables
source backend/.env
cat backend/.env | grep ALPACA
```

**Purpose:** Verify configuration is correct for PostgreSQL and API keys.

---

## 12. Systemd Service Management

### Service Creation & Setup
```bash
# Create systemd service file (requires sudo)
sudo nano /etc/systemd/system/swingtrader-backend.service
sudo nano /etc/systemd/system/swingtrader-optimizer.service
sudo nano /etc/systemd/system/swingtrader-optimizer.timer

# Reload systemd daemon after creating/modifying services
sudo systemctl daemon-reload

# List all systemd services
sudo systemctl list-unit-files | grep swingtrader
systemctl list-timers
```

### Service Control
```bash
# Enable service (start on boot)
sudo systemctl enable swingtrader-backend
sudo systemctl enable swingtrader-optimizer.timer

# Disable service (don't start on boot)
sudo systemctl disable swingtrader-backend
sudo systemctl disable --now swingtrader-optimizer.timer

# Start service
sudo systemctl start swingtrader-backend
sudo systemctl start swingtrader-optimizer.service

# Stop service
sudo systemctl stop swingtrader-backend
sudo systemctl stop swingtrader-optimizer.timer

# Restart service
sudo systemctl restart swingtrader-backend

# Enable and start in one command
sudo systemctl enable --now swingtrader-backend
```

### Service Monitoring
```bash
# Check service status
sudo systemctl status swingtrader-backend
sudo systemctl status swingtrader-optimizer.timer
sudo systemctl status swingtrader-optimizer.service

# View service logs (last 50 lines)
journalctl -u swingtrader-backend -n 50

# Follow service logs in real-time
journalctl -u swingtrader-backend -f

# View logs with timestamps
journalctl -u swingtrader-backend --since "2 hours ago"

# List active timers
sudo systemctl list-timers --all

# Check if timer is active
sudo systemctl is-active swingtrader-optimizer.timer
```

### Service Troubleshooting
```bash
# Check if service is enabled
sudo systemctl is-enabled swingtrader-backend

# View service file
sudo cat /etc/systemd/system/swingtrader-backend.service
sudo cat /etc/systemd/system/swingtrader-optimizer.timer

# Show service dependencies
sudo systemctl list-dependencies swingtrader-backend

# Check for syntax errors in service file
sudo systemd-analyze verify /etc/systemd/system/swingtrader-backend.service
```

### Disabling Services
```bash
# Disable service without removing
sudo systemctl disable swingtrader-backend

# Stop triggered units (timer dependencies)
sudo systemctl stop swingtrader-optimizer.timer

# Check which services are triggering others
sudo systemctl list-units --all | grep swingtrader
```

**Purpose:** Manage system services for automatic startup and background operation of backend and optimizer.

---

## 13. Monitoring & Health Checks

### PostgreSQL Health
```bash
# Check container health
docker ps | grep postgres

# Verify connection
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "SELECT version();"

# List tables
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "\dt"
```

**Purpose:** Ensure database is running and accessible.

### Process Monitoring

#### Check if Process is Running
```bash
# Check if optimizer is running
pgrep -f "python3 optimizer/nightly_optimizer.py"

# Count processes
pgrep -f "nightly_optimizer" | wc -l

# List all Python processes
ps aux | grep "python3" | grep -v grep

# Find specific process by name
ps aux | grep "nightly_optimizer" | grep -v grep | awk '{print $2}' | head -1
```

#### Monitor CPU & Memory Usage
```bash
# Real-time top (non-interactive, show once)
top -bn1 | head -20

# Watch specific process
top -bn1 | grep "python3"

# Show CPU usage for LokyProcess workers
ps aux | grep "LokyProcess" | head -5 | awk '{print $3}' | paste -sd+ | bc

# Monitor joblib workers
ps aux | grep -E "joblib|LokyProcess" | grep -v grep
```

#### Monitor File Output
```bash
# Watch output file grow
wc -l /path/to/output.txt

# Tail output in real-time
tail -f /tmp/optimizer_full_output.txt

# Show last N lines
tail -100 /tmp/optimizer_full_output.txt

# Check file size
du -h /tmp/optimizer_full_output.txt
```

#### Monitor Database Changes During Execution
```bash
# Watch table row counts update
watch -n 5 'docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "
  SELECT COUNT(*) as strategy_params FROM strategy_parameters
  UNION ALL
  SELECT COUNT(*) FROM backtest_trades;"'

# Check single table count
docker exec swingtrader-db psql -U swingtrader -d swingtrader -t -c "
  SELECT COUNT(*) FROM strategy_parameters;"

# Monitor in loop with sleep
for i in {1..20}; do 
  count=$(docker exec swingtrader-db psql -U swingtrader -d swingtrader -t -c "SELECT COUNT(*) FROM strategy_parameters;" 2>/dev/null | tr -d ' ')
  echo "$(date): params=$count"
  sleep 30
done
```

#### Monitor Network/API Calls
```bash
# Track open connections
lsof -p $(pgrep -f "nightly_optimizer" | head -1)

# Monitor network activity
netstat -an | grep ESTABLISHED | wc -l

# Check for stalled processes
ps aux | grep "python3" | grep -v grep | awk '{if ($8 ~ /S/) print $0}'
```

#### Comprehensive Process Status
```bash
# Full process info
ps -ef | grep "nightly_optimizer"

# With time running
ps -o pid,user,etime,cmd | grep "nightly_optimizer"

# Check parent/child relationships
pstree -p $(pgrep -f "nightly_optimizer" | head -1)

# Process state and memory
ps -aux | grep "nightly_optimizer" | grep -v grep | awk '{
  printf "PID=%s USER=%s CPU=%s MEM=%s TIME=%s CMD=%s\n", $2, $1, $3, $4, $9, $11
}'
```

**Purpose:** Track long-running optimization jobs and debug performance issues.

### Background Task Monitoring
```bash
# Monitor running processes
pgrep -f "nightly_optimizer" | wc -l

# Check CPU usage
top -bn1 | head -20
ps aux | grep "python3" | grep -v grep
```

**Purpose:** Track long-running optimization jobs.

---

## 14. Data Integrity & Market Hours Filtering

### Verify Hourly Market Hours Data (v7.0+)

**Check bars contain only market hours (9:30 AM - 4:00 PM ET = 10:00-16:00 NY time)**
```bash
docker exec swingtrader-db psql -U swingtrader -d swingtrader << 'EOF'
-- Show distribution of bars by hour (should be 10-16 only)
SELECT 
  EXTRACT(HOUR FROM timestamp)::INT as hour_ny,
  COUNT(*) as count
FROM tbl_etf_tickers_1hour
GROUP BY hour_ny
ORDER BY hour_ny;

-- Expected output (NY timezone):
-- hour_ny | count
-- --------+-------
--   10    | ~500  (opening bar: 9:30-10:00 AM)
--   11    | ~500
--   12    | ~500
--   13    | ~500
--   14    | ~500
--   15    | ~500
--   16    | ~400  (closing bar: 3:00-4:00 PM)
-- 
-- Total: ~3300-3400 bars per ticker per 2 years

-- Count total bars per ticker
SELECT 
  t.symbol,
  COUNT(*) as bar_count,
  MIN(timestamp) as earliest,
  MAX(timestamp) as latest
FROM tbl_etf_tickers_1hour b
JOIN tickers t ON b.ticker_id = t.id
GROUP BY t.symbol
ORDER BY t.symbol;

-- Verify no bars outside market hours exist
SELECT COUNT(*) as out_of_bounds
FROM tbl_etf_tickers_1hour
WHERE EXTRACT(HOUR FROM timestamp)::INT NOT BETWEEN 10 AND 16;
-- Expected: 0
EOF
```

**Purpose:** Verify tbl_etf_tickers_1hour contains ONLY hourly market hours data (10:00 AM - 4:00 PM ET).

### Delete Out-of-Band Data

**Remove any bars outside market hours (10:00-16:00 NY time)**
```bash
docker exec swingtrader-db psql -U swingtrader -d swingtrader << 'EOF'
-- Count out-of-bounds bars
SELECT 
  COUNT(*) as out_of_bounds,
  EXTRACT(HOUR FROM timestamp)::INT as bad_hour
FROM tbl_etf_tickers_1hour
WHERE EXTRACT(HOUR FROM timestamp)::INT NOT BETWEEN 10 AND 16
GROUP BY bad_hour
ORDER BY bad_hour;

-- Delete out-of-hours bars
DELETE FROM tbl_etf_tickers_1hour 
WHERE EXTRACT(HOUR FROM timestamp)::INT NOT BETWEEN 10 AND 16;

-- Verify deletion
SELECT COUNT(*) as remaining_bars FROM tbl_etf_tickers_1hour;
-- Should match expected count (~3300-3400 per ticker × number of tickers)

-- Verify only valid hours remain
SELECT DISTINCT EXTRACT(HOUR FROM timestamp)::INT as hour 
FROM tbl_etf_tickers_1hour 
ORDER BY hour;
-- Expected: 10, 11, 12, 13, 14, 15, 16 only
EOF
```

**Purpose:** Remove any pre-market or post-market bars that may have been loaded incorrectly.

### Reset Bars Table for Fresh Data Load

```bash
docker exec swingtrader-db psql -U swingtrader -d swingtrader << 'EOF'
-- Completely clear bars for fresh fetch
TRUNCATE bars CASCADE;

-- Verify empty
SELECT COUNT(*) as bars_remaining FROM tbl_etf_tickers_1hour;
EOF
```

Then fetch fresh data:
```bash
cd optimizer && source venv/bin/activate
python3 fetch_prices.py --timeframe 1Hour
# Fetches 2 years, filters to 3371 bars per ticker
```

### Docker Initialization Verification
```bash
# Fresh database with initialization scripts
docker-compose down -v  # Remove old volumes
docker-compose up -d    # Start fresh
sleep 5

# Verify initialization ran
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c \
  "SELECT COUNT(*) as bars_in_db FROM tbl_etf_tickers_1hour;"

# Check for out-of-hours data (should be 0)
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c \
  "SELECT COUNT(*) as out_of_hours FROM tbl_etf_tickers_1hour WHERE EXTRACT(HOUR FROM timestamp)::INT NOT BETWEEN 14 AND 20;"
```

**Purpose:** Ensure fresh databases never contain out-of-hours data through automated initialization scripts.

---

## 15. Application Startup & Shutdown

### Kill Running Processes
```bash
# Kill backend (Laravel PHP server)
pkill -f "php artisan serve"

# Kill frontend (Vite dev server)
pkill -f "npm run dev"

# Kill optimizer
pkill -f "python3 optimizer/nightly_optimizer.py"

# Force kill if needed (use with caution)
pkill -9 -f "php artisan serve"
pkill -9 -f "npm run dev"
pkill -9 -f "python3"
```

### Start Backend
```bash
# Start Laravel development server
cd backend
php artisan serve --host=0.0.0.0 --port=9000

# Start in background
cd backend && php artisan serve --host=0.0.0.0 --port=9000 > /tmp/backend.log 2>&1 &
```

### Start Frontend
```bash
# Start Vite dev server
cd frontend
npm run dev

# Start in background
cd frontend && npm run dev > /tmp/frontend.log 2>&1 &
```

### Restart All Applications
```bash
# Kill all apps
pkill -f "php artisan serve"
pkill -f "npm run dev"

# Start backend
cd backend && php artisan serve --host=0.0.0.0 --port=9000 > /tmp/backend.log 2>&1 &

# Start frontend  
cd frontend && npm run dev > /tmp/frontend.log 2>&1 &

# Wait for startup
sleep 3

# Verify backend is running
curl -s http://localhost:9000/api/health

# Frontend should be available at http://localhost:5173
```

**Purpose:** Manage application lifecycle — restart for code changes, test new features, or clear stale state.

### View Application Logs
```bash
# Backend logs (last 50 lines)
tail -50 /tmp/backend.log

# Frontend logs (last 50 lines)
tail -50 /tmp/frontend.log

# Watch logs in real-time
tail -f /tmp/backend.log
tail -f /tmp/frontend.log
```

**Purpose:** Debug startup issues or monitor application output.

---

## 16. Monthly Price Files Skill (etf-monthly-prices)

**Purpose:** Generate per-ticker monthly price CSVs (one file each) from yfinance — the adjusted (dividend + split) close of the first trading day of each calendar month, one price per line, rounded 2 dp, no dates, no header — starting 2007-01-01 by default. Used e.g. for QQQ/VTI/VTV benchmark series.

**Skill:** `.claude/skills/etf-monthly-prices/` (`SKILL.md` + `scripts/build_monthly_prices.py`). Invoke naturally in chat (e.g. "get monthly prices for QQQ, VTI, VTV from 1/1/2007"); opencode/claude loads the skill and runs the script.

```bash
# Manual run from repo root (outputs to ./monthly_prices/)
python3 .claude/skills/etf-monthly-prices/scripts/build_monthly_prices.py QQQ,VTI,VTV --start 2007-01-01 --out monthly_prices
```

**Args:**
- `tickers` — positional, comma/space-separated, case-insensitive
- `--start` — earliest date (default `2007-01-01`); first month's row = first trading day on/after this date
- `--out` — output dir (default `monthly_prices`, auto-created)

**Key points:**
- Output is `Adj Close` from `history(auto_adjust=False)` — dividends AND splits handled (e.g. VUG/VGT 2007 adjusted prices reflect splits).
- "First trading day of month" = first row per month after sorting by date, not calendar day 1 / not last day.
- Tickers without data before the start date (e.g. SCHD, launched 2011-10) start at their first month — fewer rows, never fabricated.
- Sanity anchors: QQQ Jan 2007 `37.04`, VTI `49.28`, VTV `40.87`, AGG `54.53`, XLU `9.40`, SCHD (2011-10) `5.22`.

---

## 17. Monthly Return Table Skill (etf-monthly-table)

**Purpose:** Generate per-ticker month-end return tables (`id, mth_start, mth_end, prev_mth_end, prev_mth_close_price, mth_end_price, mthly_return%`) from yfinance adjusted closes. `mthly_return%` is a 3-decimal fraction (e.g. `0.015` for `1.50%`) so the column pastes straight into an xls cell formatted as `%`. The user's own prices differ but the returns match exactly, so it's validated for return analysis.

**Skill:** `.claude/skills/etf-monthly-table/` (`SKILL.md` + `scripts/build_monthly_table.py`). Invoke naturally in chat (e.g. "build the SPY month-end return table from 1/1/2007"); the skill loads and runs the script.

```bash
# Manual run from repo root (outputs to ./monthly_prices/)
python3 .claude/skills/etf-monthly-table/scripts/build_monthly_table.py SPY,IWM --start 2007-01-01 --out monthly_prices
```

**Args:**
- `tickers` — positional, comma/space-separated, case-insensitive
- `--start` — earliest month (default `2007-01-01`); row 1 is that month
- `--out` — output dir (default `monthly_prices`, auto-created)

**Key points:**
- `mth_start`/`mth_end` = first/last trading day per month; prices are `Adj Close` (`auto_adjust=False`).
- Row 1's `prev_*` columns come from the month BEFORE the window (e.g. Dec 2006 for Jan 2007), so returns run from row 1.
- `mthly_return% = round(round((mth_end/prev − 1)*100, 2)/100, 3)`.
- 237 rows for SPY/IWM Jan 2007 → Sep 2026; last row's `mth_end` is the current incomplete month.
- Verification: spot-check `mthly_return% × prev_price + prev_price == mth_end_price`.

---

## 18. CoreEW Growth CSV Report

**Purpose:** Build a per-trading-day growth CSV for the CoreEW paper account `#PA3GKZYLVO68` straight from Alpaca (read-only, never places orders). One row per trading day since inception with grouped headers:

```
,Allocation,,,Prices,,,,,,Return,,,,,,
Date,QQQ_alloc_pct,VTI_alloc_pct,VTV_alloc_pct,QQQ_trade_price,...,VTV_close_price,QQQ_return_pct,...,spy_bh_cum_return_pct,cash,portfolio_value,spy_bh_portfolio_value
```

- **Allocation** — ticker market value / portfolio value at close
- **Prices** — qty-weighted average fill price of that day's fills (blank if none) + raw SIP close
- **Return** — per-ticker unrealized return vs average cost, portfolio cumulative % vs $100k, SPY B&H cumulative %
- `cash` = deposits − net fills − fees; `portfolio_value` = cash + Σ(qty × close); `spy_bh_portfolio_value` = $100k grown in SPY from the inception-date close

```bash
cd swingtrader/services/scripts
python3 coreew_growth_csv.py

# Custom output path / tolerance
python3 coreew_growth_csv.py --out /tmp/coreew_growth.csv
python3 coreew_growth_csv.py --tolerance-pct 0.25
```

**Validation:** every run compares the calculated ending portfolio value to Alpaca's official EOD equity and prints the diff; exits non-zero if the gap exceeds `--tolerance-pct` (default `0.1%`). Normal residual is ±$0.02 (fractional-fill rounding). The newest day falls back to the IEX feed when SIP rejects the recent window (403), so an after-close run still works.

**Output:** `swingtrader/services/scripts/coreew_PA3GKZYLVO68_growth.csv`

---

## 19. Application Commands

On-demand app commands that post to Slack or run app-side scripts. Run from the repo root unless noted.

### Slack report triggers

```bash
# Weekly + daily regime for arbitrary tickers (EMA10>SMA20, settled prices); no orders
python3 swingtrader/services/mtf/runner.py --action custom-regime --tickers QQQ,VTI,VTV

# Live CoreEW P20w leg gate (QQQ/VTI/VTV, PHP-canonical weekly EMA20); no orders
python3 swingtrader/services/mtf/runner.py --action coreew-gate
```

`--no-slack` prints instead of posting. `--tickers` is optional; without it the regime block uses `CUSTOM_REGIME_TICKERS` in `swingtrader/services/mtf/config.py`. Both commands are read-only (no trades, no DB writes).

### Other app commands collected from this reference

| Command | Purpose | Details |
|---|---|---|
| `php artisan trades:execute-EW-ETF` | Legacy EW ETF executor (rollback only; not on cron) | §3 |
| `php artisan schedule:run` / `schedule:list` / `schedule:test` | Laravel scheduler (legacy) | §3 |
| `python3 optimizer/nightly_optimizer.py` | Nightly optimizer (removed 2026-10-06; historical) | §4 |
| `php artisan serve --host=0.0.0.0 --port=9000`, `npm run dev` | Backend/frontend dev startup | §15 |
| `python3 .claude/skills/etf-monthly-prices/scripts/build_monthly_prices.py ...` | Monthly adjusted-close price CSVs | §16 |
| `python3 .claude/skills/etf-monthly-table/scripts/build_monthly_table.py ...` | Monthly return tables | §17 |
| `cd swingtrader/services/scripts && python3 coreew_growth_csv.py` | CoreEW growth CSV (read-only) | §18 |
| `python3 swingtrader/services/mtf/backtest_s1_replay.py TICKER [--start DATE] [--end DATE] [--no-trades] [--no-bh]` | S1 strategy backtest (single ticker, flexible dates) | §19 |

---

## 19. S1 Strategy Backtest & Analysis

### S1 Replay Backtest
```bash
# Full path
/home/dikesh/data/dev/SwingTraderAndOptimizer/swingtrader/services/mtf/backtest_s1_replay.py

# Default: all data in DB
python3 swingtrader/services/mtf/backtest_s1_replay.py VTV

# Custom date range
python3 swingtrader/services/mtf/backtest_s1_replay.py QQQ --start 2020-01-01 --end 2023-12-31

# Start date only (through today)
python3 swingtrader/services/mtf/backtest_s1_replay.py NVDA --start 2020-01-01

# Suppress detailed trade list
python3 swingtrader/services/mtf/backtest_s1_replay.py SPY --no-trades

# Suppress B&H comparison
python3 swingtrader/services/mtf/backtest_s1_replay.py AAPL --no-bh

# Combine flags
python3 swingtrader/services/mtf/backtest_s1_replay.py TLT --start 2015-01-01 --end 2026-12-03 --no-trades
```

**Purpose:** Apply the S1 state rule (EMA10 > EMA(20) ∧ CMO(20) > 0 ∧ MACD Diff > 0) to any ticker over a configurable date range. Computes round-trip trades, equity curve, max drawdown, CAGR, and B&H comparison. Useful for:
- Analyzing single-ticker S1 performance
- Comparing S1 vs buy-and-hold
- Testing different date windows
- Evaluating risk/return trade-offs

**Output:**
- Trade-by-trade history (entry/exit dates & prices, P&L, return %)
- Final equity, total return, CAGR, max drawdown
- B&H benchmark for comparison
- Summary: "S1 captures X% of B&H return and reduces max DD by Y%"

**Parameters:**
- `TICKER`: stock/ETF symbol (case-insensitive)
- `--start YYYY-MM-DD`: start date; defaults to earliest in DB
- `--end YYYY-MM-DD`: end date; defaults to latest in DB
- `--no-trades`: omit detailed trade list (shows only summary metrics)
- `--no-bh`: omit B&H comparison

**Capital & Costs:** $100,000 starting capital, 0% trading costs (clean backtest).

**Example Output:**
```
VTV S1-Stock Replay Backtest
Period: 2016-01-04 to 2026-12-03 (10.91 years, 2746 bars)

Final Equity                       $168,185              $366,109           $197,924
Total Return                          68.18%              266.11%           +197.92pp
CAGR                                  4.88%               12.63%             +7.75pp
Max Drawdown                        -16.53%              -36.88%            -20.35pp

S1 captures 26% of B&H return and reduces max DD by 55%
```

**Works from:** `swingtrader/services/mtf/` (use relative path `backtest_s1_replay.py` or full path)

---

## Summary

| Category | Command Count | Purpose |
|----------|---------------|---------|
| Database Setup | 3 | Migration and schema initialization |
| Docker Operations | 8 | Container lifecycle and SQL execution |
| Data Fetching | 4 | Optimizer execution and monitoring |
| Schema & Data | 10 | Table management and sequence resets |
| Inspection & Verification | 12 | Data validation and review |
| Seeding | 2 | Initial data population |
| File System | 6 | Directory and file management |
| Debugging | 4 | Error detection and troubleshooting |
| Git | 5 | Version control operations |
| Configuration | 3 | Environment and settings verification |
| Health Checks | 4 | Monitoring and validation |
| Data Integrity | 6 | Market hours filtering and cleanup |
| Systemd Services | 10 | Persistent daemon management |
| Application Lifecycle | 12 | Kill/start/restart apps and view logs |
| Reporting | 3 | CoreEW growth CSV with Alpaca validation |
| Application Commands | 2 | Slack report triggers (custom regime, CoreEW gate) |

**Total Commands: ~91+**

---

## Key Command Patterns

### Database Inspection Pattern
```bash
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "QUERY"
```

### File Search Pattern
```bash
grep -r "PATTERN" /path --include="*.EXT"
find /path -name "PATTERN" -type f
```

### Process Monitoring Pattern
```bash
pgrep -f "PROCESS_NAME"
ps aux | grep "PROCESS_NAME" | grep -v grep
```

### Data Truncation Pattern
```bash
docker exec swingtrader-db psql -U swingtrader -d swingtrader -c "TRUNCATE table_name;"
```

---

Last Updated: 2026-12-04 (added §19 S1 Strategy Backtest with backtest_s1_replay.py script documentation)
