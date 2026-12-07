# MTF Top-N Daily Runner — emasma Rotation Strategy

> **Status 2026-11-20:** the whole emasma MTF path is **retired** by owner-directed S1 full
> replace. **Units renamed 2026-12-07:** `mtf-executor` → `swingtrader-s1-etf`,
> `mtf-scorer` → `swingtrader-s1-recap`. `swingtrader-s1-etf.timer` calls
> `executor_retry.py --mode etf` (→ `s1_live.py --mode etf`); `swingtrader-s1-recap.timer` calls
> `runner.py --action score --mode etf` (→ `s1_live._recap('etf')`). Everything below is
> historical/rollback reference.

## Overview

MTF Top-N replaces MTCS (Hilbert sine/lead) as the primary rotation strategy.
Both legs now run the weekly EMA10>SMA40 gap rotation (**emasma**): `--strategy
emasma` on the stock leg (top-25) and the same emasma rotation on the ETF leg
(top-3). Stock emasma replaces the v2 freshest-crossover strategy (validated
2026-09-10 for signal quality; backtested emasma top-10 + daily-ATR ratchet
2021-09-20→2026-09-10 ≈ +17,052% nominal, but ⚠️ see "Backtest honesty" —
absolute returns are not trustworthy; the number is relative-signal reference
only, superseded 2026-09-11 by the deterministic score+gap tie-break).

**emasma daily flow**: the executor (`swingtrader-mtf-executor`) runs **once/day**
at 10:25 ET (`--action score` then `--action execute`, `--strategy emasma`, no
`--fresh`) scoring on the last COMPLETE daily bar (settled bars only — never
intraday/partial bars) and fills the rotation same-run. Exit protection is the
**daily-ATR ratchet** (`executor._compute_ratchet_stops`): sells when the last
settled daily close < (highest daily close since entry − 2×daily ATR from the
daily table's atr_stop column). Live == backtest: both the ATR and the
comparison close come from settled daily bars only, so the ratchet fires only
after a daily bar genuinely closes below the stop (signal on day D's close →
fill at day D+1's open). A ratchet sell **blocks re-entry for 5 trading days**
(`RATCHET_COOLDOWN_TRADING_DAYS`, 2026-11-02): the weekly rank is static Mon–Fri,
so the old same-day-only cool-off was a no-op at once/day cadence and the name was
re-bought the next morning (95 sell→re-buy events in 2026-09/10). A fixed
`entry × (1 − FIXED_STOP_PCT/100)` stop was added alongside the ratchet
(2026-11-02) but is **off by default**: the A/B lost return in both the full
window (+900% vs +951%) and the Oct-2026 crash window (−7.1% vs −6.0%) with no
max-DD improvement, so `FIXED_STOP_PCT = 0.0`. The standalone evening scorer is
disabled (score is now inline in the executor).

**CoreEW P20w market gate (stock leg, live 2026-11-03).** Before the rotation,
the stock leg reads the live PHP-canonical `trades:coreew-leg-ema-series` state
for QQQ/VTI/VTV (settled weekly bars only). With `MARKET_GATE_MODE = 'any'`, at
least one leg must be above its own weekly **EMA20**; when **all three** are
below, the executor switches to `flat`: it **sells the whole stock book and
places no buys**, then re-enters the normal top-25 once the gate turns back ON.
The ETF leg is unaffected. Lookahead-free A/B (top-25 emasma EW, daily-ATR
ratchet, MACD gate, cost 0): 2021-09→2026-09 no-gate +729.4% / DD 32.6% / win
46% vs gate +618.6% / DD 26.0% / win 47%; 2017-02→2026-10 +4,892.5% / DD 35.4%
vs +4,068.1% / DD 26.0% / win 47%. Daily-EMA variants did not beat weekly
(daily20: 44% win, 1,050 whipsaws). Revert with `MARKET_GATE_ENABLED = False`.
If the PHP state is unavailable the gate **fails open** (normal rotation + Slack
alert) rather than liquidating the book on bad data.

**Portfolio guard (ETF live 2026-11-05; stock live paper forward test
2026-11-04).** `portfolio_guard.py` adds portfolio-level rules on top of the
weekly rotation. Each mode reads its own overrides, falling back to the shared
`GUARD_*` defaults:

- **Profit sweep:** on the first execution of each ISO week, move **25%**
  (`GUARD_PROFIT_SWEEP_PCT`) of any new total-equity high into a **permanent cash
  reserve**. The reserve is never re-invested: position sizing uses
  `equity − reserve`, and the normal equal-weight trim creates the cash.
- **HWM stop:** if total equity at the last settled daily close is **≤ 80% of
  the high-water mark** (`GUARD_HWM_STOP_PCT = 20`), sell the whole ETF book,
  place no buys, and pause new buys for 5 sessions (`GUARD_COOLDOWN_SESSIONS`).
  The stop is checked on the **first execution of each ISO week** (weekly close);
  the HWM tracks every execution. If a stop sell does not fully fill, the next
  run retries the liquidation while the cooldown is active.

State lives in `mtf_guard_state` (one row per mode): HWM, reserve, cooldown,
last sweep week, sweep totals. The first live run seeds the HWM at that day's
settled-close mark — no historical account peak is imported. Dry-runs never
create the table or persist state. A/B (ETF-28 top-3 emasma, equal-weight,
2021-09-21→2026-09-25, daily marks, 0.05% cost): baseline **+187.7% / 20.2% DD**
vs 25% sweep **+162.0% / 18.2% DD / $40.8k reserve**; the 20% weekly stop did
not trigger in that window, so it is a disaster stop only. Revert with
`GUARD_ENABLED = False` (or remove `'etf'` from `GUARD_MODES`).

**Stock-leg guard (live paper forward test 2026-11-04).** `GUARD_MODES` is now
`('etf', 'stock')`. The stock leg uses `GUARD_STOCK_HWM_STOP_PCT = 15` and
`GUARD_STOCK_PROFIT_SWEEP_PCT = 0` — a 15% weekly-close HWM stop only, no sweep,
5-session cooldown. It does not reserve cash or change stock sizing. On a stop
it liquidates the stock book and blocks buys; the P20w gate and ratchet are
skipped for that run. A/B (2021-09-21→2026-09-25, 0.05% cost, daily marks):
baseline **+335.5% / 29.2% DD** vs 15% weekly stop **+346.9% / 19.1% DD** (3
stops). Post-A/B forward window (2026-09-26→2026-11-04): **−5.72% both**, no
stop triggered, so the stop did not hurt but is not yet proven. Review after
the first live stop or **2026-12-31**. To reproduce, run the stock emasma
backtest with `--equal-weight --stock-live-parity` (TOP_N cap, ±20% band, $500
min trade, 5-day ratchet cooldown), the P20w gate, and `--hwm-stop 15
--guard-weekly-stop --guard-cooldown 5`. Revert the stock overlay by removing
`'stock'` from `GUARD_MODES` (ETF unaffected).

**State is DB-backed**: pending picks live in `mtf_pending` (JSONB), run history
in `mtf_runs`, and real holdings in `mtf_positions`; the portfolio guard state
is in `mtf_guard_state` (one row per mode). No state files, no R&D paper-portfolio accounting — the live
Alpaca positions are the source of truth.

## Scoring Formula

Both legs use **EMA/SMA** scoring (emasma) — a pure weekly rotation with **no
daily/hourly/ATR filters** (removed in v3 to match the backtest exactly: the
live strategy never touches hourly data, and scoring reads only settled
weekly/daily bars):

```
Score = min(gap_w / 5, 5)   (weekly close vs SMA(40) gap, points)
```

- Long only while weekly EMA(10) > SMA(40); flat otherwise.
- **Stock-leg entry gate (live 2026-10-20): weekly MACD cross-proximity.** The
  EMA(10)>SMA(40) up-cross must have the weekly MACD diff (`EMA10 − EMA40`)
  cross zero **up** within **±5 weekly bars** (`config.EMASMA_MACD_GATE`,
  `EMASMA_MACD_PROX`, `emasma_core.macd_gate_ok`). A name that fails is **not
  scored** → cannot enter; if already held it is a data-gap-style preserve
  (whipsaw guard), never a forced sell. **Stocks only** — the ETF leg passes
  the gate off. Revert = `EMASMA_MACD_GATE = False`. ⚠️ Event-level A/B was
  favourable (in-sync +2.5%/59% win vs −0.4%/48%, K=5) but **portfolio-level
  A/B showed no DD/win improvement** (DD 43.8→43.1, win 48→49): forward test,
  not a proven edge.
- Stocks rank top-25 (`TOP_N = 25`, raised from 10 on 2026-09-13 with equal-weight sizing), ETFs top-3 (`ETF_TOP_N = 3`).
- **Deterministic tie-break**: candidate selection sorts by `(-score, -gap_w)`
  (both `runner.py` and `backtest_topn_multitf.py`). Scores cap at `5.0`, so on
  strong days 150+ stocks tie at the max and the tie-break reproduces a
  backtest-identical, replicable top-N — live == backtest, manual re-runs give
  identical picks (the weekly bar is the last completed week in both since 2026-09-25;
  earlier backtests read the decision-day Monday row = a 4-day lookahead). Without it, ties resolved to an arbitrary stable-sort
  (hash-order in the backtest, SQL row order live).
- **Position sizing**: `EQUAL_WEIGHT = True` — every **in-play** name (held
  names still in the top-N ∪ new buys ∪ backfill fillers) is resized, overweights
  trimmed and underweights topped up (trim-before-top-up).
  **Stock leg (2026-11-02):** target = `min((equity − preserved holdings) ÷
  in-play names, equity ÷ TOP_N)`. This caps each name at one TOP_N slot (a thin
  book can no longer concentrate — 2026-09-10 put ~$31K into each of 3 names),
  subtracts preserved holdings (held but out of the top-N) from investable equity,
  and keeps gross exposure at **≤ 100% of equity (no margin)**. If the leg is
  already on margin, the drift band is suspended for that run and the book is
  trimmed to exact equal weight. **Churn controls:** trim/top-up only when the
  drift exceeds `REBALANCE_BAND_PCT = 20` of target and `MIN_TRADE_NOTIONAL =
  $500`; trims round up to the next share so rounding cannot leave the book in
  margin. **ETF leg** keeps the legacy `equity / len(book)` sizing (frozen
  experiment). Preserved data-gap names sit outside the book — never trimmed,
  never topped up. (Stale note corrected 2026-10-22: the old text said held
  positions were not trimmed, which stopped being true on 2026-09-17.)
  ⚠️ **Live-only risk overlay (2026-11-02):** `backtest_topn_multitf.py
  --equal-weight` still sizes at `equity / len(book)` with a same-cycle ratchet
  cool-off, so A/B output does **not** yet include the TOP_N cap, 100% gross
  cap, ±20% band, $500 minimum trade, or 5-day cool-off. Treat these as live
  operational risks (margin/churn), not validated alpha, until the backtest is
  brought to parity.
- ⚠️ **Backtest returns are NOT trustworthy as returns — relative signal
  quality only** (see "Backtest honesty" in AGENTS.md): the stock-leg universe
  is survivorship-biased (only today's 1,433 enabled tickers, no delisted/
  bankrupt names), fills are idealized at next-open, and untrimmed winner
  weights compound into impossible numbers (+17,052% → +20,029,525% from a
  tie-break change alone). The **ETF leg is more defensible** — curated 28-ETF
  universe, no survivorship issue (emasma top-3 backtested +1,180.5% / −15.7%
  DD, but still idealized fills + untrimmed weights).
- The old **Multi-TF** score (`min(gap_w/20,3) + min(atr_dist/1.5,3) + freshness`)
  and the v2 **freshest-crossover** score remain implemented (`--strategy mtf|v2`)
  for research only — neither is live.

## Architecture

**Intraday sampler (`swingtrader-scanner-hourly`)** — ⛔ **REMOVED 2026-10-05.** It captured latest-trade prices into the hourly table (open=high=low=close, volume = that one trade's size — degenerate bars, median volume ~100 shares), and no live consumer ever remained: MTF emasma scores on settled weekly+daily only. The 2026-10-02 HOURLY purge dropped the table and deleted `capture_hourly.py`, so the units were uninstalled on 10-05. Its one real casualty is `runner.py --fresh`, which read that table and is now unrunnable.
**Executor (`swingtrader-mtf-executor`)** — once/day at 10:25: `--action score` then `--action execute` on the last COMPLETE daily bar (no `--fresh`): emasma stock leg (top-25) + EMA/SMA ETF leg (top-3), with the daily-ATR ratchet exit on the stock leg. Execute has a **freshness guard** (`FRESH_PENDING_MAX_AGE_HOURS = 6`): if the pending row is older than 6 hours it is refused — a failed score step can never leave stale picks to be traded at a 10:25 fill.
```
┌──────────┐    ┌──────────────────┐    ┌──────────────────────┐
│ DB (PSQL)│───▶│  runner.py       │───▶│  Slack alert (picks) │
│ scanner  │    │  data guard      │    │  (stocks + ETFs +    │
│ tables   │    │  + score + MTM   │    │   sectors)           │
└──────────┘    │  + CSV (idemp.)  │    └──────────────────────┘
                └────────┬─────────┘
                         │ saves pending → mtf_pending (JSONB)
                         │ logs run      → mtf_runs
                         ▼
                 ┌───────────────┐
                 │ PostgreSQL    │
                 │ mtf_pending   │
                 │ mtf_runs      │
                 └───────────────┘
```

**Executor (once/day, 10:25 ET)** — `--action execute`:
```
                 ┌───────────────┐
                 │ mtf_pending   │ ─── reads unconsumed pending
                 └───────────────┘
                         │
                         ▼
                ┌────────────────┐    ┌──────────────────────┐
                │  runner.py     │───▶│  Slack alert (fills) │
                │  executor.py   │    │  (bought/sold/fills) │
                └───────┬────────┘    └──────────────────────┘
                        │
                        ▼
                ┌────────────────┐
                │  Alpaca API    │
                │  (market open) │
                └────────────────┘
                        │
                        ▼
                ┌────────────────┐
                │  mtf_positions │ (real fills → holdings)
                │  mtf_trades    │ (trade log)
                └────────────────┘
```

Key principle: the executor scores on the last **settled** daily bar (never the
live/partial bar) and fills at market at ~10:25 — the fill is the only place a
live price enters, and it approximates the backtest's fill-at-next-open.
Everything upstream (selection, ratchet exit) is decided on settled bars only.

`_ensure_daily_data` (pre-evening 10:25 run) picks the latest `date::date < today`
whose enabled-ticker coverage is `>= 90%` of the enabled universe
(`COVERAGE_DATE_PICK`), then refuses to trade that date unless coverage is
`>= 99%` (`COVERAGE_TRADE_FLOOR`) — otherwise it retries a backfill. So a day
with a couple of missing bars (e.g. 1432/1433 stocks) is still scored instead of
falling back to a stale date, and today's in-progress bar is never scored. This
guards against both failure modes seen on 2026-09-11: stocks scored a stale
09-02 signal (09-10 was 1432/1433) and ETFs scored today's partial bar. Both bars
are fractions, never a fixed count: the old `MISSING_TOLERANCE = 5` was
knife-edge — six thin names with no provider bar (2026-09-28, 1419/1425) rolled
the whole stock leg back a full session to 09-25 and then burned ~15 min of
futile backfill retries before aborting the leg.

Per-ticker staleness is handled separately and more precisely: the staleness
guard compares each ticker's bar against `min(get_last_complete_daily_date(...),
sig_date)` and excludes anything lagging by more than one day (never entering it
NEW, while held positions are preserved). The baseline is capped at `sig_date`
on purpose — an uncapped baseline can be NEWER than the date being scored once
today's intraday rows clear 90% coverage, which on 2026-09-28 flagged all 1,435
tickers and produced zero picks on both legs.

## Files

All files live under `swingtrader/services/mtf/`:

| File | Purpose |
|------|---------|
| `runner.py` | One step per invocation: `--action score` (settled-bar scoring on `sig_date=guard_date`, saves pending) or `--action execute` (morning fills). Both legs scored with emasma (`--strategy emasma`). Exits non-zero if any leg failed or produced no candidates — `executor_retry.py` depends on that |
| `executor_retry.py` | What the 10:25 unit actually runs: retry the score step every 30m until it succeeds for BOTH legs or 16:00 ET, then execute once and exit. Give-up posts a red Slack alert with the last `mtf_runs` status per leg |
| `config.py` | DB creds, scoring params (TOP_N=25, ETF_TOP_N=3, EMA/SMA periods, cost, capital) |
| `db.py` | Scanner DB access + `mtf_pending`/`mtf_runs`/`mtf_positions`/`mtf_trades` state |
| `executor.py` | Alpaca order executor (mode-dependent keys: stock #PA368CPXNS13, etf #PA3U8GZ96PEN — from `mtf/.env`); `reconcile_trades()` rebuilds `mtf_trades` from Alpaca fills; `market_gate_off=True` liquidates the stock book and skips buys |
| `coreew_gate.py` | Reads the live PHP-canonical `trades:coreew-leg-ema-series` P20w state for QQQ/VTI/VTV, maps `any`/`majority`/`all`/`qqq` to a flat/entry gate, and fails open on transport/parse errors |
| `reconcile_trades.py` | CLI wrapper: `--mode all\|stock\|etf` — idempotent fill-log rebuild from Alpaca's authoritative order history |
| `format_etf.py` | Shared ETF P&L table formatting (Slack + show_picks) |
| `health_check.py` | DB-backed health checks (mtf_runs staleness, pending status, data freshness) |
| `.env` | Environment variables (DB creds, Slack webhook URL) |
| `data/mtf_picks_stock.csv` | Daily stock top-N picks with scores and components (pick history) |
| `data/mtf_picks_etf.csv` | Daily ETF top-N picks with scores and components (pick history) |
| ~~`systemd/swingtrader-scanner-hourly.{service,timer}`~~ | ⛔ **removed 2026-10-05** — hourly capture; table and script purged 2026-10-02, units uninstalled 10-05 |
| `systemd/swingtrader-mtf-scorer.{service,timer}` | DISABLED 2026-08-27 (score is inline in the executor); kept for manual/analytics use |
| `systemd/swingtrader-mtf-executor.{service,timer}` | emasma executor (once/day at 10:25): `ExecStart=executor_retry.py` — score (retried to market close) then `--action execute`, both `--strategy emasma` on settled daily bars; no `--fresh`. `TimeoutStartSec=6h` backstop (`RuntimeMaxSec` is ignored on `Type=oneshot`) |

## Backtest Results (Multi-TF Daily Rebalance) — ⚠️ signal-quality only, not returns

> See "Backtest honesty" in AGENTS.md: stock-leg universe is survivorship-biased,
> fills are idealized at next-open, and held winners are never trimmed to equal
> weight. These figures compare **strategy A vs B under identical engine
> assumptions** — they do not predict what live trading will return.

| Metric | Value |
|--------|-------|
| Period | Jul 2023 – Jul 2026 |
| Return | +5,469% ($100k → $5.57M) |
| Max DD | 22.2% |
| Win rate | 68% |
| Avg win | +16.24% |
| Avg loss | -5.31% |
| Buys | 526 (0.44/day) |

## Strategy Comparison

| Aspect | Multi-TF Daily | MTF Min-Score 5 | Multi-TF Weekly | Long Scanner Daily | Long Scanner Weekly |
|--------|---------------|-----------------|-----------------|-------------------|-------------------|
| Return | +5,469% | **+9,061%** | +698% | -6.26% | +70.73% |
| Max DD | 22.2% | 33.2% | 28.1% | — | 37.8% |
| Buys | 526 | **280** | — | 12,399 | — |
| Avg return/buy | +10.4% | **+32.4%** | — | ~0% | — |

### Min-Score 5 Variant (research only — dropped)

The `score ≥ 5` filter was backtested as an alternative strategy:
- **+66% higher return** (+9,061% vs +5,469%) — fewer, higher-conviction entries
- **47% fewer buys** (280 vs 526) — less churn, no weak marginal picks
- **Higher drawdown** (33.2% vs 22.2%) — less diversification across picks

Backtest confirmed infancy as a hard filter *drags* performance (min-score 5 + infancy: +688% only) — freshness is better as a component of the score (0-2 pts) than a hard cutoff.

**Status: research paper portfolio only — not run in production.** The min-score 5 pipeline, its state files, and CSV variants were removed from `runner.py` (2026-07-31) to keep production lean. The backtest result is retained for reference; revisit only if the default top-N underperforms live.

Multi-TF score (weekly+daily bullish filter) eliminates weak stocks completely.
Long scanner's MACD/PPO zero-line crosses are noisy (50% win rate = coin flip).
Multi-TF daily doesn't churn because scores are stable day-to-day.

### ETF-leg top-3 concentration pilot (2026-09-08)

The ETF leg was holding top-10 of 28 (too diversified — little selection power).
Re-validated backtest (window 2020-03-02 → 2026-09-11, `--score emasma`, daily
rebalance, `--exit rebalance` (default), deterministic score+gap tie-break):

| Config | Final | Return | MaxDD | Sharpe | Sortino |
|--------|-------|--------|-------|--------|---------|
| ETF-28 **top-3** (pilot) | $1,280,457 | **+1,180.5%** | **15.7%** | **1.94** | **1.87** |
| ETF-28 top-10 (prior live) | $522,568 | +422.6% | 20.3% | 1.56 | 1.44 |
| Sector-11 top-3 (info-only) | $657,254 | +557.3% | 21.8% | 1.68 | 1.56 |

> **⚠ 2026-09-25: the table above used the pre-fix engine (same-week weekly lookahead).** On the
> current default window (2021-09-21 → 2026-09-25, 0.05% cost) the same config gives +106% / −31.7% DD
> settled vs +636% / −16.0% with the old lookahead read (`--legacy-weekly`); lookahead-free top-10 is
> +98% / −19.6% (Sharpe 0.85) vs top-3 Sharpe 0.78, and top-3 without SMH is only +54%. Concentration
> was not the edge. Re-run the backtest before relying on any figure here (the audit template was deleted 2026-10-07).

Concentration, not the sector universe, is the edge: applying top-3 to the full
28-ETF universe strictly dominates the sector-11 top-3 (return AND drawdown).
`config.ETF_TOP_N = 3` (stocks stay `TOP_N = 10`); revert by setting
`ETF_TOP_N = TOP_N`. Full artifacts: `audit/etf_audit/` (top-3/top-10) and
`audit/sector_etf_audit/`. The audit also exposed & fixed an engine off-by-one:
the no-candidates MTM path valued equity at the *prior* date's close while
stamping the next day's label (understated the final equity point). ⚠️ Return
figures above are still idealized (next-open fills, untrimmed winner weights);
use as relative ranking, not expected return (see "Backtest honesty" in
AGENTS.md). Canonical
risk metrics moved slightly (sector MaxDD −20.2% → −21.8%, Sharpe 1.75 → 1.68);
final equity unchanged (+557.25%).

## Slack Messages

> **2026-10-15 — one morning message, not two.** The 10:25 run is a retry score step followed by an
> execute step. The score step now runs with `--no-slack`, and the execute step emits the single
> morning post: the top-N **book table** (rendered from the pending picks) **+ the actual trades**.
> Before this, the score digest's "No changes since last run" (a top-N-vs-holdings diff with no
> knowledge of the ratchet overlay) posted seconds before the executor ratcheted 9 names out and
> bought 10 fillers — reading as a flat contradiction. The table is now rendered in **rank order**
> (the `#` column is the true rank; it used to be an index over an alphabetized list). The 16:45
> scorer is unchanged and still posts the full stocks+ETFs+sectors+regime recap.

**Morning (10:25 ET)** — the execute step emits the single message (book + trades), tagged
`[MTF+EMA-SMA stocks+ETFs]`. (The sample below predates the 2026-10-15 merge: the top-N block is now
emitted by the execution step, not a separate score post.)
```
MTF Top 10 + EMA/SMA Top 10 — 2026-07-13 (stocks + ETFs + sectors)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Multi-TF Top 10 — 2026-07-13 (stocks)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Breadth: 52% uptrend ➖ Neutral

#   Ticker   Score     Gap   Fresh
--- -------- ----- ------- -------
1   CRNX       4.6  +82.1%     24d
2   FBRX       4.6 +179.3%     24d
3   MNPR       4.3  +56.3%     31d
...
10  OKTA       3.3  +48.1%     66d

No changes since last run

MTM: $96,656  |  Positions: 10  |  Picks: 10
CRNX,FBRX,MNPR,MAN,CBRL,CORT,SEZL,KFRC,DAVE,OKTA

EMA/SMA Top 10 — 2026-07-13 (ETFs)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Breadth: 64% uptrend ✅ Risk-on

#   Ticker   Score  Entry $    Now $   P&L %   Fresh
--- -------- ----- -------- -------- ------- -------
1   XLF        2.2   $56.36   $56.87  +0.90%     39d
2   XLV        2.0  $162.60  $162.14  -0.28%     60d
...

⚠️ preserved (not scored today — filter or data gap): IJH

MTM: $105,282  |  Positions: 11  |  Picks: 10
XLF,XLV,SCHD,XLE,IJR,VTV,XLI,XLRE,DIA,RSP

Sector ETFs — top-3 (ema-sma) — 2026-09-08
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#   Ticker  Score     Gap   Fresh     Close   ATR%    WkEMA    WkSMA
--- ------- ----- ------- ------- --------- ------ -------- --------
1   XLE       3.4  +17.2%    379d $   64.94  +0.8% $   61.1 $   55.3
2   XLK       3.3  +16.4%    148d $  188.16  +0.6% $  183.4 $  161.8
3   XLV       1.6   +8.3%     99d $  167.72  +0.8% $  165.7 $  154.9

Next: XLF 1.6 | XLB 0.7 | XLRE 0.5 | XLI 0.4 | XLP 0.2
Flat (weekly EMA10<=SMA40): XLC, XLU, XLY
```

- **NEW/OUT** lines show picks added/removed vs real `mtf_positions` holdings
- **MTM** is sum of held quantity × today's close (real positions, not a simulated portfolio)
- ETF entry prices come from real Alpaca fills recorded in `mtf_positions`
- Positions held but not scored today (failed the bullish filter or missing data) are preserved, listed after ⚠️

### Sector ETFs (Informational)

Sector ETF scores appear in the daily Slack for situational awareness — which sectors have
strong momentum. No portfolio, no state, no CSVs. Ranked by the audited sector strategy
(weekly EMA10>SMA40 gap, `--score emasma`, top-3 rotation): the top 3 rows are the picks,
`Score` = min(gap/5, 5), `Gap` = weekly close vs SMA40 gap, `Fresh` = days since the
weekly cross, `ATR%` = distance above the hourly ATR stop, `WkEMA`/`WkSMA` = the weekly
trend reference levels. The trailing comma list (all 11, alpha-sorted) is preserved for
tooling/quick copy.

**Morning (10:25 ET)** — two combined messages: first the picks (score), then the
fill confirmation (execute), both tagged `[MTF+EMA-SMA stocks+ETFs]`:
```
MTF + EMA/SMA Execution — 2026-07-14 (stocks + ETFs)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

*Executing stocks trades (scored 2026-07-13 16:45:00)*
  SELL 10 AAPL @ $215.30  (PnL: +12.5%)
  BUY 25 MSFT @ $185.20 ($4,630.00)
  Rotation: 2 sells, 3 buys — $1,000,000 equity

*Executing ETFs trades (scored 2026-07-13 16:45:00)*
  BUY 15 SMH @ $220.10 ($3,301.50)
  Rotation: 0 sells, 1 buy — $1,000,000 equity
```

## Monitoring

### Slack
Multiple Slack messages per day:
- ~~**Sampler (09:10–15:10 ET)**~~ — intraday hourly capture + recompute. ⛔ **REMOVED 2026-10-05** — unit and service deleted; the hourly table was dropped from the DB. No longer posts. See [Timers](#timers).
- **Executor 1×/day (10:25 ET)** — scores emasma on the last complete daily bar, fills the rotation, then posts one combined picks message and one combined fills message.

Morning messages include:
- Market breadth regime per universe
- Top-10 stock picks with full scoring breakdown
- Top-10 ETF picks with P&L vs real fill prices
- Sector ETF rankings (informational only, no portfolio)
- Changes from previous day (NEW/OUT) vs real holdings
- MTM (held positions × latest close) and positions/picks counts per universe
- Comma-separated ticker line for copying into a broker

### CSV Logs (pick history only)
- `data/mtf_picks_stock.csv` — Daily stock top-N picks (idempotent per date)
- `data/mtf_picks_etf.csv` — Daily ETF top-N picks (idempotent per date)

Trade fills and holdings are logged in PostgreSQL (`mtf_trades`, `mtf_positions`),
not CSV.

### Systemd

```bash
# Evening scorer (manual)
sudo systemctl start swingtrader-mtf-scorer.service

# Morning executor (manual)
sudo systemctl start swingtrader-mtf-executor.service

# Journal — scorer
sudo journalctl -u swingtrader-mtf-scorer.service -n 50 --no-pager

# Journal — executor
sudo journalctl -u swingtrader-mtf-executor.service -n 50 --no-pager

# Status — both timers
sudo systemctl status swingtrader-mtf-scorer.timer
sudo systemctl status swingtrader-mtf-executor.timer

# Tail live — scorer
sudo journalctl -u swingtrader-mtf-scorer.service -f

# Tail live — executor
sudo journalctl -u swingtrader-mtf-executor.service -f
```

**Dependency**: `swingtrader-mtf-executor.service` declares `After=network-online.target swingtrader-db.service` (network + DB up before scoring). emasma scoring reads only weekly/daily bars, so it does not depend on the hourly sampler or the `atr_stop` indicators being fresh — the risk is stale **daily** data, handled by the guard below.

**Data completeness guard**: Runner checks all enabled tickers have today's daily bar before scoring. If incomplete, it retries `load_prices.py --resume` + `compute_indicators.py --timeframe prices-daily` (the canonical-table self-heal, `_backfill_daily`) up to 3 times. On failure, sends a red `🚨🔴 DATA INCOMPLETE` Slack alert and aborts. No trades are placed.

### Timers

| Timer | Time | Action | Service |
|-------|------|--------|---------|
| ~~`swingtrader-scanner-hourly.timer`~~ | ⛔ removed 2026-10-05 | Hourly capture — purged 2026-10-02 | (deleted) |
| `swingtrader-mtf-executor.timer` | Mon–Fri 10:25 ET (once/day) | emasma score+execute on settled daily bars | `swingtrader-mtf-executor.service` |
| `swingtrader-mtf-scorer.timer` | Mon–Fri 16:45 ET | evening score recap, Slack only — no orders | `swingtrader-mtf-scorer.service` |

⚠️ **`Persistent=false` on both, deliberately (changed 2026-10-05).** Data comes from the
canonical load (`swingtrader-prices-load.timer`, 09:05 ET, `Persistent=true`). A missed
*data* load must still be caught up; a missed *order* run must be **skipped**, not replayed
at the wrong hour. Both MTF timers were `Persistent=true` until 2026-10-05, which meant a
reboot or power-off after the scheduled minute replayed the day's timer immediately —
executing pre-market before `prices-load` had loaded a bar. A boot after 10:25 now skips the
run instead; the readiness gate is the backstop, not the schedule. Full table in
[`README.md`](README.md#persistenttrue-vs-false--do-not-normalise-these).

### Manual
```bash
cd /home/dikesh/data/dev/SwingTraderAndOptimizer/swingtrader/services/mtf

# emasma daily run (what the 10:25 executor does): score on the last complete daily bar, then execute
python3 runner.py --action score --mode all --strategy emasma   # score on settled daily bars
python3 runner.py --action execute --mode all --strategy emasma # fill pending same day

# Scoring without --fresh (last complete date, e.g. evening re-scoring)
python3 runner.py --action score --mode all --strategy emasma
python3 runner.py --action score --mode stock
python3 runner.py --action score --mode etf

# Executor: place pending trades (--dry-run reports per-account buys/sells, no orders)
python3 runner.py --action execute --mode all --dry-run   # Preview buys/sells, no orders
python3 runner.py --action execute --mode all             # Execute pending for both modes
python3 runner.py --action execute --mode stock
python3 runner.py --action execute --mode etf
```

Note: `--mode all` runs both stock and ETF modes plus sector ETF info in a single
execution. State lives in PostgreSQL (`mtf_pending` unconsumed row per mode);

re-running the scorer replaces that mode's pending, and executing marks it consumed. Execute refuses pending older than 6 hours (failed score = stale picks are never traded).
## Phases

| Phase | Action | Status |
|-------|--------|--------|
| 1 | Paper trading — log picks, track portfolio, Slack alerts alongside MTCS | ✅ Done |
| 2 | Stop MTCS/EMAC, wire MTF picks into Alpaca executor (--live flag, top-n 10) | ✅ Live |
| 3 | Optimize top-N size, add exit rules (stop-loss, trailing) | ✅ Done — daily-ATR ratchet live on stock leg; ETF top-3 pilot live |
| — | **Stock leg v2 → v3 (emasma)** | ✅ Done 2026-09-10 — replace freshest-crossover (40.5% win) with emasma top-10 + daily-ATR ratchet (settled-daily-only, once/day at 10:25; win rates relative signal-quality, see "Backtest honesty") |

## DB Schema

### Read-only (price tables)
- `tbl_stock_tickers` — Master ticker list (1,422 enabled stocks + 28 ETFs, `is_etf` flag)
- `tbl_etf_tickers` — ETF display names (company_name)
- `tbl_prices_weekly` — **Canonical** weekly OHLCV + `atr_stop` (Monday-stamped; loaded once a week, Friday after close)
- `tbl_prices_daily` — **Canonical** daily OHLCV + `atr_stop`
- ⛔ `tbl_scanner_tickers` / `tbl_scanner_tickers_daily` — deprecated; renamed `zz_deprecated_scanner_tickers{,_daily}` 2026-10-06, **dropped 2026-10-07**. `tbl_scanner_tickers_1hour` was dropped 2026-10-02.

### Read-write (mtf_ tables, created by init_db())
- `mtf_positions` — Real open positions (ticker_id, symbol, quantity, entry_price, entry_at) — source of truth for holdings/MTM
- `mtf_trades` — Historical trade log (ticker_id, symbol, side, quantity, price, pnl, executed_at). **Source of truth for fills is Alpaca** — if the log ever disagrees with real fills, rebuild it with `python3 reconcile_trades.py --mode all`
- `mtf_pending` — Scorer's picks for the executor (mode, top_symbols JSONB, score_detail JSONB, sig_date, consumed_at). Written and consumed within the same 10:25 run; a stale unconsumed row from a failed prior execution is refused by the execute freshness guard and superseded by the next run's pick.
- `mtf_runs` — Run history for ops/staleness (mode, sig_date, action, status, detail, created_at)
