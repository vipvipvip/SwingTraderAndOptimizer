# HANDOFF — S1 sell rule mismatch (ACU case)

**Date:** 2026-12-02
**Scope:** S1 stock leg (`#PA368CPXNS13`), symbol ACU. Read-only investigation.
**Status:** ✅ **REVERTED to EMA-only sell 2026-12-02** after TOS validation on TSN. Live `cmo_core.ema_cmo_macd_state` (both legs) sells only on a daily EMA10 cross-down EMA20; MACD/CMO negatives are a no-op. A combined (OR MACD/CMO) change was briefly tried and reverted — it is **not** TOS. See §10.
**Take to:** the session where the 2026-11-29 S1 daily `ema_cmo_macd` work was done.

---

## TL;DR

The live S1 sell rule does **not** match the rule used in the prior testing/backtest.
The prior rule exited on **MACD Diff < 0 / CMO20 < 0** as well as the EMA cross; the
live `ema_cmo_macd_state` exits **only on EMA10 cross-down EMA20** and explicitly
treats MACD/CMO negatives as a no-op. On ACU this held the position ~2 extra weeks,
turned a chart-consistent 10/22→~11/20 trade into a 10/22→12/01 trade, and caused
live buys after the correct exit date. Result on ACU: **8 round trips, 0 winners,
−$502.34**, while ACU itself rose +47.7% (6/22→12/2).

---

## 1. What the owner expects (TOS / prior testing)

- Rule: entry when **EMA10 > EMA20 + MACD Diff > 0 + CMO20 > 0**.
- TOS fingerprint for ACU: **buy ~10/23, sell ~11/20**.
- Net ACU chart 6/22→12/2: **45.20 → 66.77, +47.7%**.

## 2. What live actually traded (Alpaca `#PA368CPXNS13`)

8 round trips since 9/25, all losers, total **−$502.34**. Trades 1–5 were the old
MTF-stock/CMO Bounce40 (pre-11/20 cutover); 6–8 are S1-era.

| # | Entry | Exit | Qty | Buy | Sell | PnL | Era |
|---|-------|------|----:|----:|-----:|----:|-----|
| 1 | 9/25 | 9/29 | 62 | 63.77 | 63.15 | −38.44 | old MTF/CMO |
| 2 | 10/15 | 10/16 | 62 | 62.50 | 61.00 | −93.00 | old MTF/CMO |
| 3 | 11/09 | 11/10 | 51 | 69.13 | 68.62 | −26.01 | old MTF/CMO |
| 4 | 11/11 | 11/12 | 49 | 69.60 | 68.60 | −49.00 | old MTF/CMO |
| 5 | 11/13 | 11/16 | 47 | 71.09 | 66.46 | −217.61 | old MTF/CMO |
| 6 | 11/23 | 11/24 | 13 | 66.69 | 66.32 | −4.81 | S1 (from 11/20 sig) |
| 7 | 11/24 | 11/30 | 13 | 68.16 | 65.13 | −39.39 | S1 |
| 8 | 11/30 | 12/02 | 16 | 67.89 | 65.76 | −34.08 | S1 |

**Last buy:** 2026-11-30 @ **$67.89** (16 sh).
**Last sell:** 2026-12-02 @ **$65.76** (16 sh).
Currently **flat**. Single hold of the first 62-share lot (63.77→66.77) would have been **+$186**.

S1-era `s1_runs` detail (stock mode):
- `2026-11-20 execute` = **error: PARTIAL/FAILED orders**; tried `BUY 13 ACU @66.69` (this fill landed 11/23).
- `2026-11-24` = bought ACU 13 @68.16 [daily-entry] after handover churn.
- `2026-11-27` (filled 11/30) = full reset `held=0`, re-bought `BUY 16 ACU @67.89 [daily-entry]`.
- `2026-12-01` (filled 12/2) = `SELL 16 ACU @65.76 [outside-target]`.

## 3. Root cause — live sell drops MACD Diff and CMO20

`swingtrader/services/mtf/cmo_core.py:336-341` (`ema_cmo_macd_state`, live via `--signal auto`):

```python
elif mode == 'ema_cmo_macd_state':
    # Sell: daily EMA10 crosses below EMA20 only; CMO/MACD negative are no-op.
    buy_raw = (valid & np.isfinite(ema10) & np.isfinite(bb_mid)
               & (ema10 > bb_mid) & np.isfinite(cmo) & (cmo > 0) & macd_bull)
    sell_all = valid & _cross_down_event(ema10, bb_mid)
```

`bb_mid` is **EMA(20)** (`bollinger(..., mid_type='ema')`). So the only exit is EMA10
cross-down EMA20 — no MACD/CMO exit.

The rule the owner validated, from `swingtrader/services/mtf/backtest_ema10_20_buy_signal.py:5-6`:

> **Sell trigger: EMA10 < EMA20 OR MACD diff < 0 OR CMO20 < 0 OR CMO20 crosses below 50.**

The pre-S1 `armed` rule (`CMO_STRATEGY.md`) also used MACD/CMO in the mirror sell
(`Diff < 0` and `EMA10 < SMA20`, plus CMO/BB down-crosses). **Neither was carried into live.**

### Commit trail

| Commit | What it did |
|---|---|
| `490d721` | Added S1 backtests + `backtest_ema10_20_buy_signal.py` (A/B with MACD/CMO sell). |
| `0a1bc9e` (11/29 21:26) | Added `ema_cmo_macd` strict mode — **sell = EMA cross-down only**. |
| `75d7ef1` (11/29 22:15) | Added `ema_cmo_macd_state` (current live) — **same EMA-only sell**, state entry. |

`CMO_STRATEGY.md:595-596` documents the no-op explicitly: "CMO/MACD going negative
while EMA10 remains above EMA20 is a no-op." That contradicts the prior A/B sell rule.

## 4. ACU exit-trigger dates (after the 10/22 entry, DB daily closes)

| Exit trigger | Signal date | Notes |
|---|---|---|
| CMO20 crosses below 50 | 11/05 | in the prior A/B docstring |
| **MACD Diff < 0** | **11/16** | prior rule → **≈ owner's ~11/20** |
| EMA10 < SMA20 | 11/19 | only if 20-line were simple (owner says EMA20) |
| CMO20 < 0 | 11/25 | prior rule |
| **EMA10 < EMA20 (LIVE)** | **12/01** | sold 12/2 @ 65.76 |

Every prior-rule trigger exits by ~11/16–11/25. Only the **live EMA20-only** exit waits to 12/1.
Note: EMA10−EMA20 stays tiny (+$0.12 to +$0.51) from 11/19→11/30, so IEX-vs-consolidated
data drift can shift the pure EMA cross a few sessions; the MACD/CMO triggers do not depend
on that thin margin.

## 5. Second, independent issue — dynamic universe gating

Even a correct 10/23 entry was **not replicable live**. Live stock targets are gated by
`cmo_universe.active_universe(sig_date)`:

- `2026-10-22`: week=2026-10-12, pool=**77**, **ACU not in pool** → no entry.
- `2026-11-19`: week=2026-11-09, pool=95, **ACU in pool** (first time it could trade).
- `2026-11-23`: pool=97, ACU in pool.

So live first became able to buy ACU on 11/19 — the owner's exit date — and then (with the
EMA20-only sell still bullish) bought it into the top. This is a "replicable-picks" hazard:
backtests on the full universe show a trade the live dynamic screen never takes.

## 6. Open decisions for the other session

1. **Exact sell set** — restore `MACD Diff < 0 OR CMO20 < 0`, or only `MACD Diff < 0`?
   Does the `CMO20 cross below 50` condition belong in the live sell? (All exit near
   11/16–11/25 on ACU; only the EMA20-only rule waits to 12/1.)
2. **MA type confirmation** — owner states EMA10>EMA20; confirm the TOS 20-line is EMA
   (not SMA/Bollinger-SMA). The prior `armed`/docstring used SMA20 for condition 3, which
   also would exit ~11/19 on ACU. Decide definitively so code + doc agree.
3. **Universe vs backtest parity** — should the S1 A/B use the live dynamic pool for
   replicable picks, or is full-universe backtest acceptable (with picks flagged non-replicable)?

## 7. Recommended fix + verification (do not touch live before sign-off)

- Change `ema_cmo_macd_state` sell to include the MACD/CMO exit chosen in (1)
  (likely `sell_all = valid & (_cross_down_event(ema10, bb_mid) | macd_bear | cmo_bear)`).
- Re-run the stock + ETF S1 A/B head-to-head (old vs new sell) over the same window
  before any live change; backtest returns are **relative A/B only**, not expected returns.
- Re-check ACU and the previously "TOS-matched" names (TSN/VIK/TSCO/TNL/LUV/RYTM, XLE 10/08)
  to confirm the new sell reproduces the chart exits.
- Live change requires owner sign-off (safety rail: never change live S1 without it).

## 8. Reproduced with

- Alpaca orders: `GET /v2/orders?symbols=ACU&status=filled` on `#PA368CPXNS13`.
- DB signal: `cmo_core.indicators(..., ma_type='wma')` + `build_signal_arrays(mode='ema_cmo_macd_state')`
  on `tbl_prices_daily` for ACU; compared EMA20 vs SMA20 and each sell trigger.
- Universe: `cmo_universe.active_universe(date(2026,10,22))` etc. (pool membership).
- State: `s1_runs` / `s1_trades` for mode='stock', 2026-11-18→12-03.

## 9. Key files

- `swingtrader/services/mtf/cmo_core.py` — `ema_cmo_macd_state` (336-341), `armed` (330 uses SMA20), `bollinger(mid_type='ema')`.
- `swingtrader/services/mtf/s1_live.py` — `_signals_by_mode`, `_resolve_signal` (auto→state).
- `swingtrader/services/mtf/backtest_ema10_20_buy_signal.py` — prior A/B sell docstring (5-6).
- `swingtrader/services/mtf/cmo_universe.py` — `active_universe` (live pool).
- `common/docs/CMO_STRATEGY.md` — indicators (~30-35) and state rule (~592-596).

---

## 10. Resolution (2026-12-02): reverted to EMA-only after TOS validation

The combined sell (`EMA cross-down OR MACD Diff<0 OR CMO20<0`) was briefly deployed, then
**validated against TOS on TSN** and **reverted**. It is not the TOS rule.

- **TOS ground truth (owner, TSN 2026):** sells on **3/06, 5/28, 8/10**; **no** sell on
  2/10, 4/17, 5/18, 7/31 or 11/30; **buy 10/13**; still held at 12/01.
- **EMA-only reproduces TOS exactly** (same `buy` state, `sell = EMA10 cross-down`):
  sell 1/07, buy 1/15, sell 3/06, buy 3/31, sell 5/28, buy 7/27, sell 8/10, buy 10/13, held.
- The combined rule was wrong on TSN because the MACD/CMO negatives it fires on are
  **near-zero noise while EMA stays up**: 7/31 CMO −8.15 (EMA +0.39, MACD +0.66) caused two
  spurious CMO round-trips (8/3 buy, 8/4 sell), and 11/30 MACD −0.194 sold a position TOS held.
- **Code state:** `cmo_core.py` `ema_cmo_macd_state` **and** `ema_cmo_macd` reverted to
  `sell_all = valid & _cross_down_event(ema10, bb_mid)`; `cmo_bear` removed. 105/105 tests pass.
- **ACU reconciliation:** ACU's ~11/20 TOS sell vs the DB's 12/01 EMA cross is most likely
  **IEX-vs-consolidated data drift** on the thin margin (EMA10−EMA20 only +$0.12…+$0.51 from
  11/19→11/30), **not** a missing MACD/CMO exit. Correct follow-up for ACU: check against
  consolidated/SIP closes or a small cross tolerance — do not add MACD/CMO back.
- **PIT A/B agrees:** on DB PIT (`s1_stock_pit`, 2016-10-10→2026-11-27) with live-faithful
  sizing, the combined sell underperformed EMA-only on **both** legs — stock +1080%→+691%
  (−28.9%→−34.4% MDD), ETF +165.6%→+36.8% — consistent with it being the wrong (noisier) rule.
  Harness validated to reproduce the documented legacy S1 PIT run (+1495% vs doc +1471%).
- **Still open (separate):** §6 #3 universe-vs-backtest parity (dynamic `cmo_universe` gating
  vs full-universe backtest) remains a replicability decision; and the ACU data-source check
  above.
