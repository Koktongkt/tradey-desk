# Mechanical exit engine (Phase 1) design

**Date:** 2026-12-16
**Status:** design and review answers approved in chat; awaiting written-spec review
**Base:** `main` at `2a35cb5`

## Goal

Close managed paper positions when their own plan says they should be closed,
instead of relying only on the stop-loss and take-profit legs. Phase 1 adds two
mechanical, risk-reducing exits:

1. **Time stop:** exit on the last planned holding session.
2. **Earnings protection:** exit before a confirmed earnings report the trade
   was not designed to hold through.

Success means: every managed position whose horizon ends, or whose confirmed
earnings report becomes imminent, is offered for sale at the defined cycle,
through a limit order, while remaining continuously protected by its stop, with
an exact audit trail and an immediate user notification. No other order
behaviour changes.

## Why (evidence summary)

- Observed on 2026-12-16: 24 recorded exits, all stop (18) or target (6); none
  time-based. Two of three open positions (GEO, TXT) are past their planned
  horizon and nothing closes them. Entry expiry is observation-only.
- Short-horizon catalyst drift is now concentrated in the first days after news
  (e.g. Martineau: large-cap post-earnings drift over days 2–60 near zero since
  2006). Holding beyond the planned horizon has no strategy basis.
- Kaminski & Lo: fast price stops lower expected return when returns are not
  persistent, so Phase 1 adds no new price-based trigger.

These are reasons for the design, not a promised performance gain. Results are
judged later against the S&P 500 on a consistent total-return basis.

## Decisions taken with the user

| Topic | Decision |
|---|---|
| Authority | Mechanical, close-only exits may skip dual-model review. Deterministic validation and broker readback stay mandatory. `AGENTS.md` is amended accordingly. |
| Time-stop timing | Last planned session at the close−22 min cycle (15:38 ET normally), retry at close−2 min (15:58), then the next session's 09:58 cycle, repeating 15:38/15:58/09:58 every session until closed. Unfilled or deferred after 3 sessions → `exit_stuck` alert, then at most one reminder per NY day. Price never moves beyond the 150-bps bound. |
| Already-expired positions | Treated like any expired position: exit at the first eligible close−22 cycle after release (today: GEO, TXT). |
| Earnings exit | Exit at the close−22 cycle of the session before a **confirmed** report (StockAnalysis or Nasdaq; earlier date wins on disagreement); estimated dates alert only. |
| Kill switch | Blocks exits as well as entries (emergency brake for all automated orders). Broker-held stop/target legs keep working. `exit_policy.enabled=false` disables exits alone. |
| Shadow period | None. Live after offline gates, independent review and deployment. Mitigations: per-exit notification and a 3-new-exit-per-day cap. |
| Mechanism | Option A: reprice the existing take-profit leg to a marketable limit; the stop leg remains live. Fallback B (cancel pair, confirm, new limit sell) only when the broker rejects A. |
| Scope | Phase 1 only. Thesis-baseline repair and thesis-break exits are a later, separate spec. Stop ratcheting is out of scope. |

## Non-goals

- No change to entry research, review, sizing, limits or the daily entry quota.
- No market orders, no `close_position`, no shorting, no partial-scale-out logic.
- No change to the watchdog's authority: it remains read-only. It only learns to
  follow replaced protective orders (see Watchdog compatibility).
- No change to `autonomy_config.json` risk limits; only a new `exit_policy` block.
- No live trading.

## Definitions

- **Managed position:** a position with verified ownership via existing lineage
  (exact intent → entry fill → saved protective orders), remaining quantity > 0.
  Unverified, legacy or manual holdings are never touched; they alert only.
- **Entry session:** the NY trading session (broker calendar) containing the
  entry fill. Holding sessions are entry-inclusive, so the last planned session
  is the `holding_sessions`-th broker trading session starting at the entry
  session.
- **Last planned session (authoritative):** computed from `holding_sessions` and
  the broker calendar. `planned_exit_at` is a cross-check: if its NY date
  differs, use the **earlier** of the two and record `horizon_disagreement`.
  Missing/invalid both → no time stop, urgent alert `horizon_unknown`.
- **Exit cycle:** the autotrader cycles at broker-calendar close−22 min and
  close−2 min (15:38/15:58 normally; 12:38/12:58 on 13:00 early closes), plus
  the 09:58 cycle on the following session. The autotrader grid
  (`18,38,58 13-20 * * 1-5`) already contains these slots; no cron change.
- **Confirmed earnings date:** a next-report date from Tradey's existing
  trusted sources, the same ones that confirm dates for the entry blackout:
  the StockAnalysis `earningsDate` field and the Nasdaq earnings calendar.
  Unlike `default_trusted_date_loader` (first source wins), the exit check
  queries **both** for the window today through the next trading session.
  One source alone is sufficient; if both return dates and they differ, the
  **earlier** date is used and `earnings_source_disagreement` is recorded.
  Source failures are typed and never treated as "no report". The
  history-based `estimate_next_window` is **estimated** (alert only). These
  are machine-published third-party fields, not issuer filings; an issuer
  IR/8-K date source is a candidate Phase 2 improvement.
- **Imminent report:** a confirmed report dated the next trading session, or
  dated today after the close. A same-day pre-open report has already happened
  and is out of scope.

## Architecture

```
autotrader cycle (existing order, under the canonical entry lock)
  1. entry expiry observation              (existing)
  2. pending-entry reconciliation          (existing)
  3. managed exit reconciliation           (existing; learns exit reasons)
  4. managed protection reconciliation     (existing; follows replacements)
  5. NEW mechanical exit stage             (exit_engine.py)
  6. entry path                            (existing; unchanged)
```

Watchdog stays a separate, read-only process. It is not an input to the exit
engine. The exit engine reads the same authoritative sources the autotrader
already uses (journals, intents, broker snapshot), so watchdog outages cannot
block exits and exit activity cannot weaken watchdog independence.

### Units

1. **`exit_policy.py` (pure).** Inputs: managed position facts, broker calendar,
   NY `now`, optional confirmed/estimated earnings facts, config. Output: a list
   of `ExitDecision(position_id, symbol, trigger, due_cycle, reasons)` where
   `trigger ∈ {time_stop, earnings_protection}`, or alert-only findings
   (`horizon_unknown`, `horizon_disagreement`, `earnings_estimated_imminent`).
   No I/O. Earnings trigger wins when both apply (it records both reasons).
2. **`exit_engine.py` (orchestration).** Runs step 5. Selects decisions whose
   due cycle is now, applies the daily cap, builds and validates the exit
   instruction, calls the broker bridge, persists records, prints notification
   lines. Holds no state outside the ledgers below.
3. **Broker bridge additions (`broker_mcp_bridge.py`).** Two new operations,
   each a single tool call followed by readback:
   - `reprice_exit`: `replace_order_by_id(order_id=<live take-profit leg id>,
     limit_price=<price>)`, then `get_order_by_client_id`/`get_order_by_id`
     readback of the replacement.
   - `exit_fallback` (B): `cancel_order_by_id(<leg id>)`, readback until both
     legs are terminal-cancelled and the broker position quantity is unchanged,
     then `place_stock_order` simple `sell` limit, `position_intent=
     sell_to_close`, `time_in_force=day`, exact remaining quantity, new
     deterministic `client_order_id`, then readback.
   Neither op is reachable from any other code path. `close_position`,
   `cancel_all_orders`, `close_all_positions` stay unused.
4. **Exit ledger (`private/exit_decisions.jsonl`, durable append, registered
   stream).** One row per action: decision, instruction, broker readback
   identity (`replaces`, `replaced_by`, new order id/client id), outcome.
   This row is how later reconciliation labels the fill.
5. **Reconciliation extensions.** `reconcile_managed_exits` and
   `managed_reconciliation` follow `replaced_by` chains from saved protective
   references, treat `replaced` as a transition (not terminal failure), and
   label a fill of a leg named in an exit ledger row with that row's trigger
   (`time_stop`/`earnings_protection`) instead of `take_profit`. Fallback B
   orders are recognised only through their exit ledger row.

### Exit instruction (deterministic validation)

Built fresh per action from a broker snapshot taken inside the entry lock:

- Position: symbol held, broker quantity == managed remaining quantity
  (whole shares). Any mismatch → no action, alert `exit_quantity_mismatch`.
- Protection: exactly one live stop leg and one live take-profit leg, both
  linked to the managed position, quantities == remaining quantity, statuses
  replaceable (not `accepted`/`pending_new`/`pending_cancel`/`pending_replace`).
  Otherwise → no action, alert, retry next exit cycle.
- Quote: IEX bid/ask, age ≤ `max_quote_age_seconds` (120), spread ≤
  `max_spread_bps` (600). Otherwise → no action, alert, retry next cycle.
- Price: `limit = round_down_to_tick(bid × (1 − exit_marketable_offset_bps))`,
  offset default 10 bps, bounded so `limit ≥ bid × (1 − max_limit_deviation_bps)`
  (150 bps). Limit must stay above the stop price; if bid ≤ stop, take no
  action (the stop owns that exit) and record `stop_zone`.
- Session: broker calendar says regular session open, now is an exit cycle.
- Global: paper mode, `enabled`, kill switch absent (the kill switch halts
  exits too; broker-held legs keep protecting), `exit_policy.enabled`.
- Cap: at most `max_daily_new_exits` (3) positions **newly** entering exit per
  NY date. Repricing an already-started exit does not count. Over-cap
  decisions alert and carry to the next eligible cycle.

### Sequence (Option A, normal path)

1. Snapshot (positions, open orders with legs, quote, calendar) in the lock.
2. Validate → instruction. Append exit ledger row `prepared`.
3. `reprice_exit`. Readback must show the replacement order: same symbol,
   side `sell`, qty == remaining, new limit == instruction limit, `replaces` ==
   old leg id, still OCO-linked to the live stop leg. Append `submitted` (or
   `failed` with typed reason).
4. Print `EXIT_SUBMITTED <trigger> <symbol> <qty> @ <limit>`.
5. Later cycles: fill → existing reconciliation journals the exit with the
   trigger reason and prints `TRADE SELL ...`. Unfilled at the next exit cycle
   → reprice again from a fresh snapshot. Partial fill → remainder handled by
   existing protection reconciliation; next exit cycle reprices the remainder.
6. Stuck exit: if a started exit is still open after 3 sessions (counting
   deferrals), print `ALERT exit_stuck <symbol>` once, then at most once per NY
   day. A `stop_zone` deferral (bid at or below the stop) is not stuck.

If step 3 returns a typed broker rejection of the replace (not a transport
ambiguity), the engine may run Option B once for that position in that cycle,
recorded as `fallback_b`. Ambiguous outcomes (timeout, no readback) never
trigger B or a second mutation; they are reconciled read-only on the next cycle.

## Notifications

Autotrader stdout is the existing delivery path (Telegram via cron):

- `EXIT_SUBMITTED time_stop GEO 15 @ 31.42`
- `EXIT_DEFERRED <reason> <symbol>` for quote/spread/cap/protection deferrals.
- `ALERT exit_stuck <symbol>` (see Sequence step 6).
- `ALERT <finding> <symbol>` for alert-only findings (estimated earnings,
  horizon unknown/disagreement, unmanaged holdings, quantity mismatch).
- Fills continue to print `TRADE SELL ...`; the journal records the trigger.

`run_cycle` audit classification gains these tokens so they are not reported
as system failures.

## AGENTS.md amendment (approved)

Replace the order-path line with:

> Every order path must stay dual-model consensus plus deterministic validation
> plus broker MCP readback, except mechanical exits that only close an existing
> managed position (planned horizon reached, confirmed earnings imminent): these
> skip model review but keep deterministic validation, a limit price and broker
> readback.

## Configuration (`autonomy_config.json`)

```json
"exit_policy": {
  "enabled": true,
  "triggers": ["time_stop", "earnings_protection"],
  "max_daily_new_exits": 3,
  "exit_marketable_offset_bps": 10
}
```

Missing or malformed block → exit stage disabled with alert
`exit_policy_unavailable`; the entry path is unaffected. Existing limits are
reused, not copied.

## Watchdog compatibility (read-only)

`watchdog/mechanical.py` currently maps a `replaced` protective order to
`protection_order_status_unknown`, which would raise an urgent alert after
every reprice. Lineage follows `replaced_by` to the live replacement and
recognises exit-ledger replacements. The watchdog gains no write path, and
its operational stream registry gains the new exit stream through its existing
watchdog-local allowlist mechanism, without changing the shared
`sqlite_ledger.DEFAULT_STREAMS` used by activation baselines.

## Error handling

| Condition | Behaviour |
|---|---|
| Any validation failure | No broker mutation; typed deferral/alert; retry next exit cycle |
| Replace rejected (typed) | One Option B attempt, recorded |
| Ambiguous mutation outcome | No second mutation; read-only reconciliation next cycle; alert |
| Stop fills during exit | Normal stop reconciliation; exit row closed as `superseded_by_stop` |
| Exit stage exception | Typed `SYSTEM_FAILURE exit_stage`; entry path does not run that cycle |
| Ledger write failure before mutation | No mutation |

## Testing

Strict test-first. Offline only; no live broker or model calls in suites.

- `exit_policy` truth table: entry-inclusive session counting across weekends,
  exchange holidays, Thanksgiving/early closes, DST transitions; horizon
  disagreement; missing horizon; already-expired positions; earnings
  confirmed/estimated/same-day/after-close/next-session; both triggers.
- Exit-cycle selection at real slot instants (15:38, 15:58, 09:58, 12:38/12:58
  early close), and non-exit slots producing nothing.
- Instruction validation: quantity mismatch, missing/extra/non-replaceable legs,
  stale quote, wide spread, bid ≤ stop, tick rounding, deviation bound, cap.
- Bridge: exact tool arguments for `replace_order_by_id`, fallback ordering and
  readback assertions using recorded native envelopes; no other write tool
  reachable.
- Reconciliation: replacement chains, labelled exit fills, partial fills,
  stop-during-exit race, ambiguous outcome (no double mutation).
- Watchdog: replaced leg followed; no urgent alert for a valid reprice; still
  urgent for genuine cancellations.
- Integration: real `run_cycle.main()` at exit slots with broker bridge faked,
  proving lifecycle ordering and that the entry path is unchanged.
- Full and raw suites green with existing isolation audit.

## Release and verification

1. Implement in a worktree; independent review of the exact commit.
2. Read-only replace-capability check (done 2026-12-16): the live
   `replace_order_by_id` schema accepts `order_id`, `limit_price`, `qty`,
   `stop_price`, `time_in_force` and `client_order_id`. Alpaca staff guidance
   recommends repricing the take-profit leg to a marketable price to close a
   bracketed position. Whether the paper account accepts a child-leg replace
   is first proven by the first live exit; a typed rejection uses Fallback B.
3. Live deployment per the trading-system release workflow (pause affected
   jobs, fast-forward, production full/raw gates, restore jobs).
4. First live exits are the first real proof of Option A behaviour. Expected
   immediately: GEO and TXT at the next close−22 cycle. Each is checked against
   the broker (replacement identity, fill, journal reason, watchdog state) and
   reported to the user.

## Review answers (approved 2026-12-16)

1. **Confirmed earnings:** StockAnalysis or Nasdaq, both queried; the earlier
   date wins when they disagree. Estimated windows alert only.
2. **Retries:** repeat 15:38/15:58/09:58 each session until closed, with an
   `exit_stuck` alert after 3 sessions and no price chasing beyond 150 bps.
3. **Kill switch:** blocks exits too. Broker-held legs keep protecting;
   `exit_policy.enabled=false` disables exits alone. An entries-only switch is
   not part of Phase 1.

## Implementation rulings (2026-12-16, pending user sign-off where marked)

1. **Fallback B not automated (needs sign-off).** Cancel-then-sell removes the
   stop and leaves a DAY order; existing protection reconciliation would block
   the desk and an expired DAY order leaves the position unprotected. Phase 1
   alerts `exit_replace_rejected` and keeps the bracket. A protected fallback
   (replacement OCO: exit limit + plan stop) is a follow-up design.
2. **Partial fills fail closed.** Reconciliation still rejects partial exits
   (`managed_partial_exit_unsupported`) until the repriced leg fills fully; the
   "remainder handled" statement above does not hold.
3. **Registered-OCO positions unsupported** (`exit_protection_unsupported`).
4. **Exit output ends the cycle.** Any `EXIT_*`/`ALERT` line returns before the
   entry path so run_cycle keeps exact-line parsing of entry notices.
5. **Absent `exit_policy` = not configured (silent);** malformed alerts.
6. **Interrupted reprices** are resolved read-only (`exit_readback`) before
   reconciliation.
7. **Deferred attempts are recorded** so `exit_stuck` counts from the first
   due attempt.

