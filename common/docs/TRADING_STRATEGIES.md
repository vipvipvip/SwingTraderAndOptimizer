# Trading Strategies

## Overview

This project contains three distinct trading systems that operate independently:

| # | Name | Universe | Signals | Status |
|---|------|----------|---------|--------|
| 1 | **CoreEW P20w** ("LegEMA"; formerly CHAND → variant S → CoreEG100) | QQQ/VTI/VTV | Since 2026-09-28: **per-leg weekly EMA(20) crossover** — each ETF is long only while its OWN settled weekly close is above its own EMA(20); ON legs are equal-weighted, OFF legs sit in cash (`trades:execute-leg-ema --span=20`, `swingtrader-legema.timer` Mon–Fri 10:05 ET, atomic weekly claim on `coreew_runs`). Pure crossover, no band. Retired predecessors kept off-cron as rollbacks, in order: CoreEG100 (`trades:execute-EW-gate100`, whole-book index EMA(100) daily gate, retired 09-28), variant S (`trades:execute-EW-gate`, weekly per-leg ATR ratchet, retired 09-27), and the original pure-EW drift-gated driver (`trades:execute-EW-ETF`). See [BUY_SELL_TRIGGERS.md](BUY_SELL_TRIGGERS.md) for the live mechanics, [coreew_family.md](coreew_family.md) for the full narrative + backtests, and the status banner at the top of §1 for what in this section is historical. | ✅ Live (Laravel, paper) |
| 2 | ~~**EMAC**~~ (stopped) | — | — | ❌ Replaced by MTF |
| 3 | ~~**MTCS**~~ (stopped) | — | — | ❌ Replaced by MTF |
| 4 | **MTF Top-N ETFs** (emasma rotation) | ETFs (top-3) | `min(gap_w/5, 5)` weekly score, long-eligible only while weekly EMA(10)>SMA(40); rotation exits only; 25% profit sweep + 20% weekly-close HWM | ✅ Live (#PA3U8GZ96PEN, once/day 10:25 ET) |
| 5 | **Daily CMO Bounce40** (stock paper) | Combined five-source stock universe (≤25) | CMO(20) cross up through -40, P20w `majority` book gate, EMA10 ≥ 0.99×BB-mid; exits on CMO +30/-60, 15% last-settled-bar-of-week HWM + 5-session cooldown | ✅ Installed/enabled 2026-11-18 (#PA368CPXNS13, 10:25 ET); handover canceled, manual liquidation orders expected filled 11-19 09:30 ET |
| 6 | **Daily Signal** (Multi-TF alerts) | All enabled (VTI stocks + ETFs) | 1-hour fresh cross + score | ✅ Slack @ 5:00 PM |

All systems share the same database (`swingtrader`) and Alpaca data source, but their logic, parameters, and objectives are entirely separate.

---

# 1. CoreEW — Equal-Weight Trio Book

> **⚠ Status 2026-09-28 — everything below this banner describes a RETIRED driver.**
> Live CoreEW is **variant P20w ("LegEMA")**: per-leg weekly EMA(20) crossover, ON legs
> equal-weighted, OFF legs in cash, acting once per new settled week
> (`trades:execute-leg-ema --span=20` via `swingtrader-legema.timer`, Mon–Fri 10:05 ET).
> Canonical docs: [BUY_SELL_TRIGGERS.md](BUY_SELL_TRIGGERS.md) (live buy/sell mechanics),
> [coreew_family.md](coreew_family.md) (narrative, backtests, decision history),
> `OPERATING_RULES.md` (operational rules). The subsections below — rebalance rule, execution
> flow, risk notes, console-command table — document the **pure-EW intraday drift-gated**
> driver (`trades:execute-EW-ETF`, 5-min cron), which is now the *deepest* rollback, plus the
> 2026-09-25 audit of the then-live weekly-ratchet gate. Neither of those is the live path.
> `trades:execute-EW-ETF` remains the only one of the three you can still place orders with,
> and only by pointing the cron at it manually.
>
> P20w backtest reference (signal quality, **not** a return — A/B only, and the sim fills a
> session later than live): 2016→2026 +346.80% / −19.5% DD vs benchmark A +392.35% / −33.2%
> and EG100 +268.83% / −16.1% *(EG100 pre-refresh, not recomputed)*; recent window
> (2023-06-30→2026-10-20) +76.09% / −9.4%.

> **⚠ 2026-09-25 audit — read before trusting any CoreEW gate backtest number.**
> At the time of this audit live CoreEW was the monotone weekly-ratchet **gate**
> (2026-09-21, commit `0d51a21`, `trades:execute-EW-gate`; itself since replaced). The
> pure-EW status notes below describe the off-cron rollback driver. Every gate backtest
> published before 2026-09-25 (variant B in `backtest_trio_ew.py`, the old
> `dump_coreew_equity.py` dashboard curves (script removed 2026-12-07), the "+98.3% / 7.1% DD" and "+304.76% / 11% DD"
> references) read the **current week's** weekly row, which in the DB already holds that
> week's **Friday** close — Monday–Friday decisions peeked ahead. The live gate reads only
> completed weeks (variant S, `backtest_trio_ew.py --settled-friday`), verified by an
> independent recompute (2019 window: $148,998.34, 161 legs, identical).
>
> | Window (monotone, mult 2.0, 0.05% cost) | B — lookahead | **S — live-parity** | EW buy-and-hold |
> |---|---|---|---|
> | 2019-01-02 → 2026-09-25 (cash until 2020-08; weekly history starts 2020-07-27) | +180.6% / −10.2% | **+49.0% / −29.3%** | +269.5% / −32.8% |
> | 2021-04-26 → 2026-09-25 | +120.2% / −10.2% | **+28.4% / −29.3%** | +99.0% / −24.7% |
> | 2023-06-30 → 2026-09-25 | +98.8% / −8.9% | **+55.6% / −10.5%** | +83.3% / −18.8% |
>
> (return / max drawdown). Honest reading: the settled gate is at best a risk-for-return
> trade (2023 window: roughly half the drawdown for ~28pp less return) and lost on both in the
> longer windows, where 2022's whipsaws (VTV 16 round trips, 7 wins) and the 2023 recovery it
> sat out dominate. Equal-weight rebalance frequency (daily/weekly/monthly/0.5% drift) changes
> return by <0.5pp. One 5–8 year, mostly bullish sample; a real bear is untested.

**Service:** `TradeExecutorService` (execution), `AlpacaService` (broker API)  
**Command:** `trades:execute-EW-ETF` (5-min crontab driver, market-open + drift-gated)

> **Status: intraday drift-gated since 2026-09-14; profit-triggered 2026-09-17; gain-cap profit rake 2026-09-17.** CoreEW (renamed from CHAND
> 2026-09-12) previously rebalanced ONCE per eligible weekday
> (`COREEW_REBALANCE_DAYS`). That weekly gate + once-per-day marker were
> **replaced by intraday rebalancing**: cron fires the command every 5 min and a
> leg is trimmed/topped-up only when its deviation from `equity/3` exceeds
> `COREEW_DRIFT_PCT` (0.5% of equity) — so quiet ticks trade nothing and real
> drift crosses get traded quickly. Pure equal-weight book: long QQQ/VTI/VTV,
> each at `equity/3`. No entry/exit signals, no stop-loss, no optimizer. The
> chandelier logic + `nightly_optimizer.py` remain in the repo as legacy (not
> called on the live path); the nightly optimizer timer/systemd unit is DISABLED.
> Since 2026-09-17, **`COREEW_PROFIT_TRIGGER`** ($100 default) overrides the
> drift gate to an **exact** rebalance whenever ANY single held ETF leg has
> unrealized profit >= that amount (per-ETF, not portfolio-wide). The exact pass
> trades in **fractional shares** (4 decimals, $1 Alpaca min notional) and only
> acts on legs off-target by >= the same $100 (the "floor") — harvests a winner
> without re-trading every 5-min tick.
> **Gain-cap profit rake (2026-09-17; rake/rebalance strictly separated
> 2026-09-17 PM):** when **`COREEW_GAIN_CAP` > 0** the rake **replaces** the
> equalize path: any held leg with UNBANKED unrealized profit above the cap
> ($150 default) sells the excess above `COREEW_GAIN_BUFFER` ($25) to CASH
> (fractional), converting paper gains into dry powder that cannot evaporate.
> **The rake banks the profit and STOPS — a rake cycle never redeploys or
> rebalances in the same run (strictly separate paths, per cycle).** On any
> cycle where no rake fires, the equal-weight rebalance runs and is the
> mechanism that redeploys the banked cash into underweight legs via the
> standard drift/profit gates.
> Stateless: the rake trims by per-share profit (`qty = bank / (price − avg_entry)`), so a
> raked leg keeps only ~`gainBuffer` of unrealized and a rebalance top-up at the current
> price adds shares with no embedded P&L — the rake cannot re-fire on a flat price; it only
> re-fires on freshly accrued gain (no marker/ledger file, no persisted state — the
> separation is per-cycle).
> Industry framing: constant-mix + a CPPI-style ratcheting gain bank (Perold &
> Sharpe 1988). Cost: capped upside in sustained rallies (return drag is the
> evaporation-insurance premium). **Disabled 2026-09-21: `.env`
> `COREEW_GAIN_CAP=0` + `COREEW_PROFIT_TRIGGER=0` — drift-only guardrail.
> The rake (09-17→21) sold winners then re-bought them higher each 5-min cycle
> (~$577K notional churn for ~zero edge over buy-and-hold). Re-enable only via
> `--gain-cap=`/env after sign-off. When enabled it replaces the equalize
> path; setting both to `0` returns to the pure drift equalize mode.**

### Strategy Type

**Always-In Equal-Weight Beta** — the trio is the whole-market regime book (the "what's CHAND for?" answer from the trio comparison).

Backtest comparison (`swingtrader/services/mtf/backtest_trio_ew.py`, 2023-06-30 → 2026-09-11, 803d, cost 0.05%):
A. EW weekly-rebalance **+81.67% / 18.7% DD / 58.4% weekly-up** — identical to B&H (+81.45%)
B. EW + weekly-ratchet gate +85.73% / 8.7% DD / 57.2% — the only variant that cuts drawdown
⚠ B is lookahead-inflated (see audit note above); A ≈ B&H is unaffected. Original decision: run **A** (pure EW). Rationale: it is sound, zero-parameter, no brute force, and the user's "winner" definition (highest win% + fewest trades) lands on "just hold the trio".

### Rebalance Rule

```
EQUALIZE path (default; runs when COREEW_GAIN_CAP = 0):
INTRAday (every 5-min cron tick, market open only):
    equity_N = account_equity / 3
    drift_threshold = equity * COREEW_DRIFT_PCT%   (0.5% default)
    if any held leg has unrealized_pnl >= COREEW_PROFIT_TRIGGER ($100):   # profit override
        drift_threshold = 0   # exact rebalance this cycle (harvest the winner)
    for each of QQQ / VTI / VTV:
        deviation = |market_value - equity_N|
        if override active: only rebalance legs with deviation >= $100 (floor)
        if market_value > equity_N + drift_threshold:  trim excess (FRACTIONAL shares)
        if market_value < equity_N - drift_threshold:  top up (FRACTIONAL shares)
    fractional qty = round(deviation / price, 4); skip if notional < $1 (Alpaca min)

GAIN-RAKE path (runs instead when COREEW_GAIN_CAP > 0; STRICTLY SEPARATE from rebalance):
    for each held leg with unrealized_pnl > gain_cap:
        bank_to_cash = unrealized_pnl - gain_buffer   # dollar-rake bank
        sell bank_to_cash / (price - avg_entry) shares to CASH (FRACTIONAL)
    rake cycle BANKS and STOPS: no redeploy, no rebalance in this run
    on any later cycle with no rake: equal-weight rebalance redeploys the
    banked cash via the drift/profit gates — no state needed: after a rake the
    leg holds only ~gain_buffer of unrealized and a top-up at current price adds
    shares with zero embedded P&L, so the rake only re-fires on fresh gain
```

- Trims never fully close a leg; top-ups re-establish a missing leg from scratch.
- Drift gate: `COREEW_DRIFT_PCT` in `swingtrader/backend/.env` (default 0.5% of equity). `--drift=` overrides per-run; `--override` forces exact fractional rebalance (threshold 0).
- Profit trigger: `COREEW_PROFIT_TRIGGER` in `swingtrader/backend/.env` (default $100, 0 = disabled), `--profit=` per-run. Per-ETF leg unrealized P&L (not portfolio). Sets threshold 0 for that cycle; the same value is the min-deviation floor.
- Gain rake: `COREEW_GAIN_CAP` (default 0 = disabled), `COREEW_GAIN_BUFFER` (default $25) in `.env`; CLI `--gain-cap=`, `--gain-buffer=` (`COREEW_REDEPLOY_FLOOR` / `--redeploy-floor=` removed 2026-09-17 PM — redeploy is delegated to the equalize path). While the rake is ON it replaces the equalize path (drift/profit bypassed); a rake cycle banks profit to CASH and STOPS, and the equal-weight rebalance runs on any later cycle where no rake fires.
- Fractional shares: supported by Alpaca (min $1 notional, 4 decimals); `live_trades.quantity` / `positions_cache.qty` are `numeric(12,5)` (migrated 2026-09-17; reconcilers/sync cast `floatval`).
- Executor: `TradeExecutorService::rebalanceEqualWeightWeekly($dryRun, $minDriftPct, $minProfitTrigger)` (equalize) or `TradeExecutorService::rakeEqualWeight($dryRun, $gainCap, $gainBuffer)` (rake); results include `profit_triggered` / `rake_banked` + `rake_legs` (Slack `💰 profit-triggered rebalance` / `🌾 gain rake banked $X to cash`).
- No weekly day-gate, no once-per-day marker — cron's 5-min tick + market-open check is the sole driver.
- Manual trigger: `swingtrader/services/scripts/coreew_rebalance.sh` (plain `--dry-run/--override/--drift=/--gain-cap=` passthrough).
- `trades:execute-EW-ETF --dry-run` previews the next rebalance without orders.

### Parameters

None — the strategy has no signal inputs. Only operational knobs: `COREEW_DRIFT_PCT` (0.5% of equity, `.env` / `--drift=`), `COREEW_PROFIT_TRIGGER` ($100 profit override + trade floor, `.env` / `--profit=`), and the gain-rake pair `COREEW_GAIN_CAP` (0 = off), `COREEW_GAIN_BUFFER` ($25) (`.env` / `--gain-cap=` `--gain-buffer=`). `strategy_parameters` rows for QQQ/VTI/VTV/BLENDED are legacy and unused on the live path.

### Capital Allocation

Fixed equal weight: every leg = `equity / 3`. Trimmed proceeds fund the top-ups.

### Backtest Cost Model

| Parameter | Value |
|-----------|-------|
| Round-trip cost | 0.05% |
| Initial capital | 100,000 |
| Window | Jul 2023 → now (settled bars) |

### Live Execution Flow (`TradeExecutorService`)

1. Cron fires `trades:execute-EW-ETF` every 5 min; the command checks market-open, applies the drift threshold + profit trigger, then calls `rebalanceEqualWeightWeekly($dryRun, $minDriftPct, $minProfitTrigger)`.
2. `syncLiveTradesFromAlpaca()` reconciles DB → Alpaca order history first (self-healing).
3. Fetch account equity + positions; compute `equity/3` per leg + drift threshold; if any leg's unrealized P&L >= profit trigger → set threshold 0 (`profit_triggered` flag).
4. Trim overweights (partial sell, preserves/open-trade P&L), top-up underweights (weighted-avg entry merge via `rebalanceTopUp`) — skipped for legs within the threshold. When the trigger forced exact (threshold 0), quantities are FRACTIONAL (4 decimals, $1 min notional) and legs must be off-target by >= the trigger amount to trade.
5. Snapshot equity, sync positions cache, Slack `[CoreEW]` summary only when trades occurred (includes `💰 profit-triggered rebalance` line when the override caused the cycle).

### Risk Characteristics

- Full market beta: a 2022-style bear takes the book down with it (max DD ≈ trio B&H ≈ 18.7%).
- No stops, no timing, no whipsaws — highest win% / fewest-trades design.
- The weekly-ratchet gate went live 2026-09-21 (paper) on lookahead-inflated backtests (variant B, DD 8.7%); see the 2026-09-25 audit note at the top of this section for the settled (live-parity) numbers. Rollback: point the cron back at `trades:execute-EW-ETF`.

### Console Commands

| Command | Description |
|---------|-------------|
| `trades:execute-EW-ETF` | Intraday EW rebalance (every 5-min cron tick, market-open + drift-gated) |
| `trades:execute-EW-ETF --dry-run` | Preview the next rebalance without orders |
| `trades:execute-EW-ETF --override` | Force an exact rebalance now (drift threshold 0) |
| `trades:execute-EW-ETF --drift=1.0` | One-off run with a custom drift threshold % |
| `trades:execute-EW-ETF --profit=0` | Run with the profit trigger disabled |
| `trades:execute-EW-ETF --gain-cap=150 --gain-buffer=25` | One-off run in gain-rake mode (banks excess profit to cash and stops; rebalance runs on a later cycle where no rake fires) |
| `trades:execute-EW-ETF --force-test` | Place 1-share round-trips for testing |
| `coreew_rebalance.sh` | Manual wrapper (arguments passed to artisan) |
| `equity:snapshot` | Snapshot current account equity to DB |
| `positions:sync` | Sync Alpaca positions to `positions_cache` |
| `optimize:nightly` | **LEGACY** chandelier optimizer — do not run (CHAND is EW-only) |

---

# 2. Technical Scanner

**Service:** `compute_indicators.py` (indicator computation), `capture_hourly.py` (intraday price capture), `populate_tickers.py` (data ingestion — **deleted 2026-10-07**, superseded by `load_prices.py`)  
**Controller:** `ScannerController` (serves Blade UI at `/scanner`)  
**Schedule:** Hourly price capture during market hours via `capture_hourly.py`; indicator computation runs on demand.

### Purpose

> **Retired 2026-09-26.** The MACD/PPO/SMA crossover scanner was removed. Those
> stored columns were lookahead-biased legacy artifacts (`sma_crossover` was
> really EMA24 vs SMA52; `ppo_crossover` was a 24/52 zero-cross, i.e. the same
> event as `sma_crossover` under a second name). They have been dropped from the
> weekly and daily tables, `compute_indicators.py` now computes only `atr_stop`,
> and the MACD/PPO *signal screens* were removed from the UI. The scanner now serves the
> multi-timeframe uptrend view (weekly EMA10>SMA40 + daily + hourly confirmation),
> computed inline by `ScannerController::closeSma40Ema10()`.
>
> The **PPO chart pane** is back (2026-09-30) on the scanner and explorer charts,
> but as a pure client-side compute (12/26/9, SMA-seeded EMA) over the closes
> `/scanner/data/{ticker}` already returns — deliberately **not** re-added as
> columns, so the lookahead bias cannot return. Same convention as
> `closeSma40Ema10()` and the `earnings_screener.py` conversion below.
>
> PPO only, no MACD pane: MACD is the same signal in dollars
> (`ppo = macd / ema26 * 100`), so on real data the two correlate 0.95, agree on
> histogram sign for 98% of bars, and produce the *same 19* zero-crosses. One pane
> covers both readings; PPO is the scale-free one, so it transfers across price
> levels and across the ~1,420-stock universe where a dollar MACD threshold does not.
>
> Arrows mark **zero-crosses on the PPO line and on the signal line** (TOS
> convention, discretionary eyeballing only — no strategy consumes them), *not*
> line-vs-signal crosses. The distinction is the whole ballgame: on CHTR daily,
> 84 line×signal crosses fired of which **56 (67%) while PPO was below zero** — a
> "bullish" cross under zero means EMA12 rose above its own 9-EMA while still
> below EMA26, i.e. a bounce inside a downtrend by construction. Zero-crosses on
> the same window: 21. Weekly is cleaner still (7 in 5.7y vs 21 in 2y daily),
> so expect daily whipsaws (CHTR flipped bull 04-13 → bear 04-14) and treat the
> weekly zero-cross as the high-conviction read.
>
> **Zero-cross exit study (2026-09-30) — RESEARCH ONLY, not a live strategy and not
> a proposal to change emasma.** The script that produced it (`ppo_zero_cross_study.py`)
> was deleted 2026-10-07; recover it from git history to reproduce. Three results worth keeping:
> - **"Either line" is a no-op, universe-wide.** 51,397/51,397 signal-line zero
>   crosses arrive *after* the PPO line already crossed the same way — the signal is
>   a 9-EMA of the line, so it can never cross first. The chart's second arrow set is
>   visual confirmation only; it adds no entries and no exits.
> - **As a long/flat flip it loses to buy & hold over a full cycle** (QQQ daily
>   11.8% vs 20.3% CAGR; AAPL daily 4.5% vs 23.3%), but on the 2022 bear it *wins* on
>   QQQ (87.4k vs 69.4k, maxDD −15.0% vs −35.0% on a −30.6% tape) and loses on AAPL,
>   whose "bear" was only −12.1%. **Bull-vs-bear is the wrong axis.**
> - **The right axis is post-exit decline depth.** Over 24,625 universe-wide bearish
>   crosses: dead money below ~−27% (+41.6% given up in the 0..−10% bucket, −42.7%
>   avoided below −60%). 64% of all crosses are dead money, and of a ≥35% decline a
>   median **23% is already gone when the cross fires** — so this is "stay out of the
>   rest of it", never crash protection. Dead money is bounded and short: median 41
>   bars, p90 122, over a year in 7 crosses.
>
> So the real argument for a rule-based re-entry is not return, it is that re-entering
> on the cross converts unbounded dead money (a discretionary "I'll decide when to get
> back") into that measured distribution. Cost of the protection: 22–74 bars flat,
> ~64% of exits wrong. Best single case is ROKU 2021-08-13 (peak +145%, exited 18
> days later, dodged −82%, then 1.31y flat). The screen is conditioned on the
> outcome, so it sizes the wins — it is not a hit rate.
>
> Hourly `close`/`atr_stop` are still maintained because the live MTF stock leg
> scores and exits off them. `earnings_screener.py` was converted to **daily**
> MACD (computed inline from settled closes) rather than dropped.

The original purpose was to scan S&P 500 tickers across 3 timeframes (weekly,
daily, 1-hour) for aligned bullish crossover events where MACD, PPO, and SMA all
fired within close proximity.

### Timeframes and Tables

| Timeframe | DB Table | Date Column Type | Data Range |
|-----------|----------|-----------------|------------|
| Weekly | `tbl_scanner_tickers` | `date` | Since 2015 |
| Daily | `tbl_scanner_tickers_daily` | `date` | Since 2015 |
| 1-Hour | `tbl_scanner_tickers_1hour` | `timestamp` | 3-month rolling |

### Indicator Parameters (`scanner/config.py`)

| Parameter | Value | Used In |
|-----------|-------|---------|
| `MACD_FAST` | 24 | SMA fast period |
| `MACD_SLOW` | 52 | SMA slow period |
| `MACD_LENGTH` | 18 | MACD signal line SMA period |
| `PPO_FAST` | 12 | PPO fast EMA period |
| `PPO_SLOW` | 26 | PPO slow EMA period |
| `PPO_SIGNAL` | 9 | PPO signal line EMA span |
| `ATR_PERIOD` | 14 | ATR lookback window |
| `ATR_MULT` | 2.0 | ATR stop multiplier |

### Computation Pipeline (`compute_indicators.py`)

**Phase 1 — Base Moving Averages:**
```
sma_fast = SMA(close, 24)
sma_slow = SMA(close, 52)
```

**Phase 2 — MACD (SMA-based, not EMA):**
```
macd_line       = sma_fast - sma_slow
macd_signal     = SMA(macd_line, 18)
macd_histogram  = macd_line - macd_signal
```

**Phase 3 — PPO:**
```
ppo_line       = ((sma_fast - sma_slow) / sma_slow) × 100
ppo_signal     = EMA(ppo_line, 9)
ppo_histogram  = ppo_line - ppo_signal
```

### Crossover Detection (6 signals)

| Signal | Condition | Direction | Status |
|--------|-----------|-----------|--------|
| `macd_crossover` | MACD line crosses above signal line | Bullish | **dropped 2026-09-26** |
| `macd_cross_bearish` | MACD line crosses below signal line | Bearish | **dropped 2026-09-26** |
| `ppo_crossover` | PPO line crosses above zero | Bullish | **dropped 2026-09-26** |
| `ppo_cross_bearish` | PPO line crosses below zero | Bearish | **dropped 2026-09-26** |
| `sma_crossover` | SMA(24) crosses above SMA(52) | Bullish | **dropped 2026-09-26** |
| `sma_cross_bearish` | SMA(24) crosses below SMA(52) | Bearish | **dropped 2026-09-26** |
| `atr_stop` | close − 2 × ATR(14) | — | **the only stored indicator left** |

**Note (historical):** PPO crossing zero is mathematically equivalent to SMA(24)
crossing SMA(52), so `ppo_crossover` and `sma_crossover` always fired on the same
bar. Both were dropped in migration
`2026_09_26_000000_drop_legacy_indicator_columns.php`.

### ATR Stop (Scanner)

Separate from the Swing Trading Chandelier ATR:
```
tr    = max(high - low, |high - prev_close|, |low - prev_close|)
atr   = SMA(tr, 14)
atr_stop = close - atr × 2.0
```

Displayed as a reference column in the scanner UI and as a dashed line on the chart.

### Scanner UI (`ScannerController` → `scanner/index.blade.php`)

The scanner page at `/scanner` shows:
1. **Timeframe selector** (W / D / 1H).
2. **Results table** sorted by most recent crossover descending:
   - **Ticker** — colored green (bullish) or red (bearish) based on the most recent crossover direction of any of the 6 signals.
   - **Crossovers** — 3 colored dots with dates: blue (MACD), green (PPO), orange (SMA).
   - **ATR Stop** — trailing stop reference price (numeric).
   - **Close** — latest closing price.
3. **Interactive chart** (lightweight-charts) — click any ticker to see:
   - Price panel: candlesticks, EMA(10), SMA(40), SMA(200), ATR stop line (orange dashed), crossover markers.
   - MACD panel: MACD line, signal line, histogram with crossover markers.
   - PPO panel: PPO line, signal line, zero line with crossover markers.
   - SMA crossover markers (orange diamonds) on the price panel.

### Data Pipeline

**`populate_tickers.py`** *(deleted 2026-10-07; historical description)*:
- Fetches S&P 500 tickers from Alpaca.
- Gets OHLCV bars since 2015 for weekly/daily, 3 months for 1-hour.
- Stores in the 3 timeframe tables.
- Uses 10 parallel workers.

**`capture_hourly.py`:**
- Runs during market hours (9:30 AM — 4:00 PM ET, weekdays only).
- Fetches latest trade prices in batches of 200 via `StockLatestTradeRequest`.
- Upserts into `tbl_scanner_tickers_1hour`.
- On conflict: updates `high = GREATEST(current, new)`, `low = LEAST(current, new)`, `close = new value`.

### Convergence Logic (Controller)

The scanner filters for tickers that have experienced all three crossover types (MACD, PPO, SMA) at any point. Results are sorted by the most recent crossover date across all 3 signals, so the freshest signals appear first. The `cross_bullish` flag determines ticker color based on whether the most recent crossover event was bullish or bearish.

---

---

# 3. MTCS — Hilbert Sine/Lead Crossover (STOPPED)

> ⚠️ **MTCS was stopped and replaced by MTF Top-N.** The `mtcs-runner.service` was removed from systemd, and the entire `swingtrader/services/mtcs/` directory was deleted (2026-08-10) along with the `mtcs_positions`/`mtcs_trades` DB tables. This section is historical only.

**Service:** ~~`mtcs-runner.service`~~ (removed)  
**Location:** ~~`swingtrader/services/mtcs/`~~ (deleted)  
**Tickers:** QQQ, VTI, VTV  
**Account:** Alpaca paper (dedicated account #PA3NCXU4O2CN)

### Strategy
Uses Hilbert Transform spectral analysis to detect dominant market cycles
and generate BUY/SELL signals at cycle turning points.

- **Bars:** Daily OHLC from `tbl_etf_tickers_1hour`
- **Signal:** Hilbert Transform → sine/lead-sine crossover
  - BUY when sine crosses **above** lead (cycle trough)
  - SELL when sine crosses **below** lead (cycle peak)
- **Execution:** Real Alpaca orders — BUY pools cash equally across signals, SELL liquidates full position
- **Uncorrelated** from CHAND (daily return correlation: -0.017)

### Parameters
| Parameter | Value |
|-----------|-------|
| Detrend period | 30 |
| Smoothing | 5 |
| Warmup bars | 60 |
| Poll interval | 1800s (30 min) |

### Backtest Results (Blended QQQ/VTI/VTV)
| Metric | Value |
|--------|-------|
| Return | 68.5% |
| Sharpe | 1.14 |
| Win rate | 59% |
| Max DD | 15.6% |
| Trades | 147 |

# 4. MTF Top-N (emasma Rotation) — Replaces MTCS

> **Live since 2026-09-10 (stock leg v3) / 2026-09-08 (ETF top-3).** The description below is
> the current **emasma** score. The original "Multi-TF" score
> (`min(gap_w/20,3) + min(atr_dist/1.5,3) + freshness`) and the later "v2" freshest-crossover
> score are both retired — `--strategy mtf|v2` still exist in `runner.py` for research only,
> neither is live. Full detail: [services_doc/mtf_daily_runner.md](services_doc/mtf_daily_runner.md);
> buy/sell mechanics: [BUY_SELL_TRIGGERS.md](BUY_SELL_TRIGGERS.md).

**Service:** `swingtrader-s1-etf.service` (renamed from `mtf-executor` 2026-12-07). This retired
emasma path was replaced by S1 on 2026-11-20 — current mechanics: `BUY_SELL_TRIGGERS.md`.  
**Location:** `swingtrader/services/mtf/runner.py` + `executor.py`  
**Universe:** VTI stocks (top-25) + ETFs (top-3) — two independent legs, same run  
**Account:** Alpaca paper (stocks #PA368CPXNS13 / ETFs #PA3U8GZ96PEN — keys in `mtf/.env`)

### Strategy
Daily rotation into the top-N names by weekly EMA/SMA gap score, on settled bars only:
- **Filter:** long-eligible only while weekly EMA(10) > SMA(40); flat otherwise
- **Stock-leg entry gate:** the weekly MACD diff (`EMA10 − EMA40`) must zero-cross **up** within
  ±5 weekly bars of the EMA(10)>SMA(40) up-cross (live 2026-10-20; **stocks only**, ETF leg
  exempt; gate-failed held names are preserved, never force-sold)
- **Score:** `min(gap_w / 5, 5)` — how far the weekly close sits above weekly SMA(40),
  capped at 5; ties broken deterministically by `(-score, -gap_w)`
- **Rebalance:** once/day at 10:25 ET — sell dropped names, buy new entrants
- **Exit (stock leg):** dropped from top-25, **or** daily-ATR ratchet (last settled daily
  close < highest daily close since entry − 2×daily ATR) — fires independently of ranking
- **Exit (ETF leg):** dropped from top-3 only — no ratchet on this leg

### Backtest Results — ⚠️ signal-quality only, not returns (survivorship-biased stock
universe, idealized next-open fills, untrimmed winner weights — see "Backtest honesty" in
AGENTS.md)

| Metric | Value |
|--------|-------|
| Period | Jul 2023 – Jul 2026 |
| Return | +5,469% ($100k → $5.57M) |
| Max DD | 22.2% |
| Win rate | 68% |
| Avg win | +16.24% |
| Avg loss | -5.31% |

### Rollout status
| Phase | Action | Status |
|-------|--------|--------|
| 1 | Paper trading — log picks, track portfolio, Slack alerts (alongside MTCS) | ✅ Done |
| 2 | Stop MTCS/EMAC, wire MTF into Alpaca executor | ✅ Live |
| 3 | Exit rules (daily-ATR ratchet on stock leg), ETF top-3 concentration | ✅ Done |
| — | Stock leg v2 → v3 (emasma) | ✅ Done 2026-09-10 |

# 5. Daily Signal Service (Signal-Only)

**Service:** `swingtrader-daily-signal.timer` (systemd, Mon–Fri 5:00 PM ET)  
**Location:** `swingtrader/services/ema_sma_crossover/daily_signal_service.py`  
**Universe:** All enabled tickers in `tbl_stock_tickers` — 1,422 enabled stocks + 28 ETFs (same universe as MTF Top-N). *NOT S&P 500; older docs that say "S&P 500" are outdated.*

### Purpose
Multi-timeframe EMA(10)/SMA(40) scanner that detects fresh 1-hour entry signals within weekly+daily uptrend. **Does not trade** — sends Slack alerts only.

### Strategy
- **Bars:** Weekly + daily + 1-hour from `tbl_scanner_tickers*` tables
- **Entry filter:** Weekly EMA(10) > SMA(40) AND daily EMA(10) > SMA(40) AND fresh 1-hour EMA cross above SMA(40)
- **Scoring:** Freshness-based momentum score with infancy buckets
- **Output:** Slack alert with top signals sorted by score, infancy-highlighted entries, market breadth regime

### Output
- **Slack:** Tagged `[DAILY]` prefix (distinct from `[MTF-TopN]` live runner messages)
- **CSV:** Columns: `date,ticker,action,close_price,ema,sma,reason`

### Relationship to MTF Top-N — same inputs, different trigger (IMPORTANT)

The Daily Signal and MTF Top-N share the **same universe**, the **same hard filters** (weekly+daily EMA10>SMA40, close above ATR stop), and the **same score formula** (`gap_w/20 + atr_dist/1.5 + freshness`). They are **not connected** — the Daily Signal does not feed into MTF, and neither consumes the other's output. The only difference is the **selection trigger**:

| | MTF Top-N | Daily Signal |
|---|---|---|
| **Trigger** | State-driven: highest current score → top 25 | Event-driven: fresh 1-hour EMA>SMA cross on the **last completed bar** |
| **Question** | "Which names are strongest right now?" | "Who just broke out today?" |
| **Typical score at listing** | ≥ ~5.0 (extended: big `gap_w`/`atr_dist`) | 1.0–3.5 (fresh cross = price near averages) |
| **Output** | Real Alpaca orders (stocks + ETFs) | Slack alert + CSV only |

**Why they almost never overlap:** a fresh 1-hour cross happens when a name is *near its averages* — `gap_w` and `atr_dist` are small by definition at that moment, so the score is low and it ranks far below the MTF top-25 cutoff. MTF's top-25 is filled with *extended* names (e.g. ZBRA at `gap_w` 52.9%) that crossed weeks/months ago and therefore don't produce "fresh cross today" events.

**The exception proves the rule:** PBF on 2026-08-10 — fresh hourly cross *and* already-extended (`gap_w` 67%) → score 5.1 → listed by the Daily Signal **and** in the MTF top-10, traded live (+2.9%). This only happens when the gap explodes before the hourly cross.

**Implication:** the Daily Signal is the *early/event* view (fresh triggers), MTF is the *extended/state* view (already-run). Making MTF prefer fresh-cross names is the `--score near`/`early` variant, which backtested decisively worse (−61.5% at scale) — the momentum terms (`gap_w`/`atr_dist`) are what capture the explosive moves.

# 6. Key Differences

| Aspect | CoreEW P20w | Scanner | MTF Top-N | Daily Signal |
|--------|-------|---------|-----------|--------------|
| **Goal** | Whole-market beta book, trend-gated per leg | Market screening | Rotation trading | Signal alerts |
| **Strategy** | Per-leg weekly EMA(20) crossover, EW-rebalance among ON legs | 3-way crossover convergence | emasma score top-N (2 legs) | Multi-TF fresh crosses |
| **Universe** | QQQ/VTI/VTV | S&P 500 | VTI stocks (top-25) + ETFs (top-3) | All enabled (VTI stocks + ETFs) |
| **Data Frequency** | Settled **weekly** bars, checked Mon–Fri 10:05 ET | Weekly, Daily, 1-Hour | Weekly, Daily | Weekly, Daily, 1-Hour |
| **Execution** | Live Alpaca orders | Read-only | Live Alpaca orders (both legs) | Slack + CSV only |
| **Entry** | A leg's weekly close crosses **above** its EMA(20) → ON, topped up to `equity / #ON legs` | 3 aligned crossovers | Enters top-N by score | Fresh 1-hour cross |
| **Exit** | A leg's weekly close crosses **below** its EMA(20) → sold to cash (plus the weekly EW rebalance of the ON legs) | N/A (scanner only) | Drops from top-N, or stock-leg ATR ratchet | N/A |
| **Parameters** | EMA span in **weeks** (20 live) | Fixed | Fixed | Fixed |
| **Return (backtest)** | +346.80% 2016+ / +76.09% recent (signal quality only, not a return) | N/A | +5,469% (signal-quality only, not a return) | N/A |
| **Max DD** | −19.5% 2016+ / −9.4% recent (backtest, not live-verified) | N/A | 22.2% (signal-quality only) | N/A |

---

# 7. Parameters Quick Reference

| Parameter | CoreEW P20w | Scanner | MTF Top-N | Daily Signal |
|-----------|-------|---------|-----------|--------------|
| Fast MA | **none — gated by each leg's own weekly EMA, not a fast/slow MA pair** | 24 | 10 (EMA) | 10 (EMA) |
| Slow MA | N/A | 52 | 40 (SMA) | 40 (SMA) |
| Signal Line | N/A | 18 (MACD), 9 (PPO) | N/A | N/A |
| ATR Period | N/A | 14 | 14 (stock-leg ratchet only) | N/A |
| ATR Multiplier | N/A | 2.0 | 2.0 (stock-leg ratchet only) | N/A |
| Primary Metric | Weekly close vs its own EMA(span in weeks, 20 live) | Crossover recency | Score (gap_w, capped 5) | Momentum score |
