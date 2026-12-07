# SwingTrader Documentation

Guide to `common/docs/`. The single source of truth for what's actually live is
**`AGENTS.md`** (repo root) — every doc here should agree with it; if one doesn't, trust
AGENTS.md and the code over the doc.

---

## Start here

- **[BUY_SELL_TRIGGERS.md](BUY_SELL_TRIGGERS.md)** — what causes each live strategy
  (CoreEW P20w, MTF Top-N stock+ETF legs, Daily Signal) to actually buy or sell, verified
  against the code. The fastest way to answer "why did/didn't this trade."
- **[SPEC_trigger_levels.md](SPEC_trigger_levels.md)** — the Trigger Levels Slack report (next
  buy/sell price per ticker for CoreEW P20w only), live 10:00 / 17:05 ET; answers "what
  price flips this ticker." MTF-ETF sections removed 2026-11-25; the spec below retains their
  original design as history.
- **`AGENTS.md`** (repo root) — architecture, live strategy table, operating rules,
  known invariants. Read this first for anything beyond buy/sell logic.

## Strategy history & research

- **[TRADING_STRATEGIES.md](TRADING_STRATEGIES.md)** — per-strategy deep dive (universe,
  parameters, execution flow, backtests). ⚠️ Its CoreEW section (§1) still describes the
  retired whole-book EMA(100) gate ("CoreEG100", replaced 2026-09-28) — use
  BUY_SELL_TRIGGERS.md, `coreew_family.md`, or AGENTS.md for the current CoreEW trigger.
- **[perf_explanations.md](perf_explanations.md)** — dated research log (exit-logic bugs,
  live-vs-backtest gaps, lookahead audits). Each entry is timestamped and later corrections
  are appended inline rather than rewriting history — read it as a log, not a current-state doc.
- **[HANDOFF_CoreEW_rename.md](archive/HANDOFF_CoreEW_rename.md)** — historical handoff from the
  CHAND→CoreEW rename + intraday drift-gate/gain-rake work. Superseded by CoreEG100 and then
  by P20w; kept for context on how the current driver's predecessors worked.
- **[mtf-infra-refactor-plan.md](archive/mtf-infra-refactor-plan.md)** — archived infra plan.

## Operations

- **[TECH_DEBT.md](TECH_DEBT.md)** — open TODO / tech-debt items (data-integrity gaps, stale backtests, live-path follow-ups).

- **[ALPACA_KEYS.md](ALPACA_KEYS.md)** — which `.env` file and account each key pair
  belongs to, and the exact failure mode when they're mixed up. Open this whenever keys rotate.
- **[services_doc/](services_doc/)** — service documentation + the full live inventory;
  start with **[services_doc/README.md](services_doc/README.md)** (every unit's live status,
  schedule, and purpose, cross-checked against `systemctl`/`crontab` directly) — plus
  service-specific docs: `mtf_daily_runner.md` (MTF Top-N architecture),
  `earnings_screener.md`, `sec_research_guide.md`. Since 2026-10-05 this directory holds
  **no unit files**: each `.service`/`.timer` lives in the `systemd/` dir of the component
  that owns it (see the table in that README).
- **[advanced_research.md](advanced_research.md)** /
  **[comprehensive_research.md](comprehensive_research.md)** — research-module write-ups
  (moved up from `services_doc/` on 2026-10-05; they document research code, not services).

## Setup & commands

- **[UBUNTU_SETUP.md](UBUNTU_SETUP.md)** — ✅ **rewritten 2026-10-05**, current. Install guide
  for native Ubuntu/WSL2: real paths, DB via Docker, the `--path=` migration caveat, every
  live unit and schedule, on-demand jobs, and troubleshooting. Its earlier version was
  pre-restructure *and actively misleading* (it told you to add a `schedule:run` crontab
  entry that does not exist, referenced the retired `run_nightly.sh`, and used root-level
  `backend/`/`optimizer/` paths).
- **[COMMAND_REFERENCE.md](archive/COMMAND_REFERENCE.md)** — ⚠️ **archived 2026-12-07 (pre-restructure).**
  Predates the move into `swingtrader/` and CoreEW/S1; paths and the optimizer/executor sections
  no longer match. For current commands use `UBUNTU_SETUP.md`, `services_doc/README.md`, and `AGENTS.md`.

## Development

- **[BEST_PRACTICES.md](BEST_PRACTICES.md)** — general engineering practices (cache/restart
  discipline, migrations, commit hygiene, error handling at service boundaries). Cleaned up
  2026-09-27 to drop the sections that were entirely about the retired nightly optimizer.
- **[FE-BE-Svelte-Laravel-Wiring for SPA and Blade.md](FE-BE-Svelte-Laravel-Wiring%20for%20SPA%20and%20Blade.md)**
  — how the Svelte SPA and Laravel Blade sides wire together (entry points, routes, data flow).
- **[How-to-debug-scripts.md](How-to-debug-scripts.md)** — `debugpy` attach workflow for the
  Python venvs (stock-analyzer, scanner, optimizer).
- **[stats-helper.md](stats-helper.md)** — plain-English guide to the significance tests used
  to judge whether a strategy's backtest edge is real (paired t-test, bootstrap CI, binomial,
  Cohen's d).

## Stock research (R&D Adoption Framework)

- **[Stock-Research/SEC_FILING_METHODOLOGY_WITH_ACTUAL_DATA.md](Stock-Research/SEC_FILING_METHODOLOGY_WITH_ACTUAL_DATA.md)**
  — the SEC-filing-first methodology behind the `stock-analysis` skill.
- **[Stock-Research/VSCODE_AUTOMATION_PROMPT_COMPLETE.md](Stock-Research/VSCODE_AUTOMATION_PROMPT_COMPLETE.md)**
  — the automation prompt built on that methodology.
- **[Stock-Research/RnD/](archive/RnD/)** — working notes from an Aug 2026 BDX/ZBRA/SMTC
  research pass; catalyst dates in it have since passed. Superseded by the formalized
  `stock-analysis` skill — treat as historical, not a live watchlist.

---

## Removed 2026-09-27

**Described the dead pre-CoreEW/MTF architecture** (superseded by AGENTS.md + `services_doc/`):
`How_System_Works.md`, `MONITORING.md`, `TESTING.md`, `MARKET_HOURS_FILTERING.md` — all
described the pre-CoreEW/MTF architecture (Chandelier+LinReg strategy, nightly grid-search
optimizer, trade executor firing every minute via `php artisan schedule:run`), none of which
is still live. `MARKET_HOURS_FILTERING.md` was additionally a postmortem for a pipeline
(`optimizer/data_fetcher.py`, `tbl_etf_tickers_1hour`) since replaced by the scanner service's
partitioned tables.

**Junk/misplaced/superseded:**
- `Key docs common docs TRADING.txt` — unstructured chat-dump; listed CHAND as live
  (pre-dates even the retired variant-S era) and duplicated TRADING_STRATEGIES.md/ALPACA_KEYS.md.
- `secure_backup_options.md` — about securing an unrelated Azure MySQL backup script
  (`backup-mysql.sh`/`db-list.csv`), not this project's Postgres `swingtrader-db`.
- `Github-SSH-COMMANDS.md` — one-time WSL git-auth fix; superseded now that git auth goes
  through the GitHub CLI token.
- `stock-analyzer/` — empty directory, never populated, no git history.

Previously removed: `NEW_SERVER_SETUP.md` (incomplete, SQLite-based), `FE-BE-Flow.md`
(outdated API endpoints) — both removed 2026-04-30.

---

## System Summary

**SwingTrader** finds and trades entries across three independent live strategies, all on
$1M/$100K Alpaca paper accounts:

1. **CoreEW P20w ("LegEMA")** — QQQ/VTI/VTV, each leg long only while its own settled weekly
   close is above its own EMA(20); ON legs are equal-weighted, OFF legs sit in cash. Acts once
   per new settled week (systemd timer, Mon–Fri 10:05 ET).
2. **S1 (daily EMA/CMO/MACD state)** — a stock leg (`#PA368CPXNS13`) and an ETF leg
   (`#PA3U8GZ96PEN`) each act once/day at 10:25 ET: enter while daily EMA10>EMA20,
   CMO20>0 and MACD Diff>0 all align, exit on EMA10 crossing down EMA20. A 16:45 recap
   posts to Slack (no orders).
3. **Daily Signal** — Slack-only alert (no orders) when a ticker completes **both** of the
   weekly/daily EMA(10)>SMA(40) crosses, once/day at 17:00 ET.

See [BUY_SELL_TRIGGERS.md](BUY_SELL_TRIGGERS.md) for exactly how each one decides, and
`AGENTS.md` for everything else (operating rules, key routing, known invariants, server
uptime reality).

**Infrastructure:** PostgreSQL (`swingtrader-db`, Docker) · Laravel backend (port 9000) ·
Svelte/Vite frontend (port 5173) · systemd services/timers for everything scheduled (see
`services_doc/`) — there is no framework-level (`php artisan schedule:run`) trade execution
anymore; every live driver is a systemd timer (CoreEW P20w, S1 stock+ETF, Daily Signal,
scanner ingestion). CoreEG100's old 5-min crontab line is the only remaining cron entry, and it is
commented out (retired 2026-09-28, kept for rollback).

---

## External Resources

- **Alpaca Trading API:** https://alpaca.markets/docs/
- **Laravel Documentation:** https://laravel.com/docs/
- **PostgreSQL Documentation:** https://www.postgresql.org/docs/
- **Systemd Documentation:** `man systemd`
