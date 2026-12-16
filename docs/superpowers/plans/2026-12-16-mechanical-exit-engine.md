# Mechanical Exit Engine (Phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **User-selected method: Native (superpowers:executing-plans).**

**Goal:** Sell managed paper positions at their planned horizon, or before a confirmed earnings report, by repricing the existing take-profit leg to a marketable limit. The stop leg stays live throughout.

**Architecture:** A pure policy module decides *what* is due, and a separate earnings-facts module supplies confirmed/estimated dates. An orchestration stage, inserted into the autotrader lifecycle after protection reconciliation, validates and executes a reprice through two new bridge operations, recording each action in a new private exit ledger. Reconciliation (autotrader, managed, watchdog) learns to follow replacement chains recorded in that ledger and to label exit fills by trigger.

**Tech Stack:** Python 3.14 stdlib, `unittest`, existing `broker_mcp_bridge.py` (FastMCP + Alpaca MCP), `sqlite_ledger.append_jsonl`, `earnings_calendar` sources.

**Spec:** `docs/superpowers/specs/2026-12-16-mechanical-exit-engine-design.md`

## Global Constraints

- Paper only. No market orders; no `close_position`, `cancel_all_orders`, `close_all_positions`; whole shares; `side=sell`, `position_intent=sell_to_close` only.
- Exit price: `limit = round_down_to_cent(bid × (1 − 10 bps))`, and `limit ≥ bid × (1 − 150 bps)`, and `limit > stop`; if `bid ≤ stop` → `stop_zone`, no action.
- Quote age ≤ 120 s (`max_quote_age_seconds`); spread ≤ 600 bps (`max_spread_bps`); IEX feed.
- Exit cycles (NY, broker calendar): `close−22min`, `close−2min` on/after the due session; `09:58` on the following sessions. Autotrader slots are `:18/:38/:58`; slot instant = run time floored to minute, accepted only within 5 min of a slot.
- Holding sessions are entry-inclusive, counted on the broker calendar from the entry fill's NY session. The last planned session is the earlier of that count and `planned_exit_at`'s NY date. Disagreement → `horizon_disagreement` alert.
- Earnings confirmed = StockAnalysis `earningsDate` or Nasdaq calendar, both queried for today..next session. On disagreement the earlier date wins and `earnings_source_disagreement` is recorded. Estimated windows alert only. A source failure is never "no report".
- `max_daily_new_exits = 3` per NY date (reprices of started exits are not counted); `exit_stuck` after 3 sessions, then at most one reminder per NY day; `stop_zone` is never stuck.
- The kill switch blocks exits. `exit_policy.enabled=false` disables exits only. Missing or malformed `exit_policy` → stage disabled with `ALERT exit_policy_unavailable`, entry path unaffected.
- Ambiguous broker outcome (timeout/no readback) → never a second mutation that cycle; Option B (cancel + simple limit sell, `time_in_force=day`) runs only after a *typed* replace rejection, at most once per position per cycle.
- Watchdog stays read-only; new stream is added via `watchdog/operational.py` `ADDITIONAL_STREAMS`, never `sqlite_ledger.DEFAULT_STREAMS`.
- New stream: `private/exit_decisions.jsonl` (append via `sqlite_ledger.append_jsonl`).
- All tests offline (`offline_test_guard`); every new test module registered in `tests/test_manifest.json` (`fast` unless it spawns processes).

## Review Focus

1. **Parent `legs` after a child replace may show either the old leg (`replaced`) or the new leg.** Expectation: both representations reconcile identically, no `managed_order_ownership_ambiguous`. → Task 5 tests both.
2. **A fill on the repriced leg arriving in the same cycle as a new reprice decision.** Expectation: no reprice of a filled/partially filled order; the fill is journaled once with the trigger label. → Task 6.
3. **Cron dispatch lateness (≤ ~30 s) and a 13:00 early close.** Expectation: 12:38/12:58 are exit cycles that day, 15:38 is not. → Task 1.
4. **The registered replacement-OCO protection shape (`protection_orders.jsonl`, limit parent + stop child)** as the take-profit to reprice, not just bracket child legs. → Tasks 5 and 6.
5. **Broker quantity ≠ managed remaining, e.g. after a partial stop fill or a manual sale.** Expectation: no mutation, `ALERT exit_quantity_mismatch`. → Task 6.

---

## Setup (once)

- Worktree: `git worktree add .worktrees/exit-engine -b feat/exit-engine main` (from `/home/hermes/apps/hermes/projects/tradey-desk`); copy ignored source-only fixtures with `rsync -a --ignore-existing test_artifacts/ .worktrees/exit-engine/test_artifacts/`, excluding any operational output.
- Test command (`$T` below), run from the worktree:
  `PYTHONPATH=/home/hermes/.local/share/tradey/venv-linux/lib/python3.14/site-packages:/home/hermes/.hermes/hermes-agent:$(ls -d /home/hermes/.hermes/installs/*/environments/*/venv/lib/python3.14/site-packages | head -1) HERMES_DISABLE_LAZY_INSTALLS=1 /home/hermes/.local/share/tradey/venv-linux/bin/python -B`
- Focused: `$T -m unittest discover -s tests -p 'test_<module>.py' -v`. Full: `$T tests/run_tests.py full`. Raw: `$T -m unittest discover -s tests`.
- Record a baseline full + raw result before Task 1 (expect 2,126 tests, 0 failures/skips).

---

### Task 1: Pure exit policy

**Files:**
- Create: `exit_policy.py`, `tests/test_exit_policy.py`
- Modify: `tests/test_manifest.json` (add `test_exit_policy` to `fast`)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Position: position_id: str; symbol: str; entry_session: date; holding_sessions: int | None; planned_exit_at: datetime | None; quantity: Decimal; stop: Decimal; target: Decimal`
  - `@dataclass(frozen=True) class EarningsFacts: confirmed_date: date | None; estimated_date: date | None; reasons: tuple[str, ...]`
  - `@dataclass(frozen=True) class Decision: position_id: str; symbol: str; trigger: Literal['time_stop','earnings_protection'] | None; due_session: date | None; alerts: tuple[str, ...]`
  - `last_planned_session(position: Position, sessions: list[Session]) -> tuple[date | None, tuple[str, ...]]`
  - `exit_cycle(now: datetime, sessions: list[Session]) -> Literal['close_22','close_2','morning'] | None` where `Session = (date, open: datetime, close: datetime)` aware UTC.
  - `decide(position: Position, earnings: EarningsFacts | None, now: datetime, sessions: list[Session]) -> Decision`
  - `is_stuck(first_submitted: date, today: date, sessions: list[Session]) -> bool` (≥ 3 sessions after the first submission session)

- [ ] **Step 1: Write failing tests** in `tests/test_exit_policy.py`:
  - `test_entry_inclusive_count_skips_weekend_and_holiday`: entry Wed 2026-11-25, 3 sessions, calendar without 11-26 → last = 2026-11-28 (Fri).
  - `test_planned_exit_earlier_wins_and_alerts`: count gives 12-05, `planned_exit_at` 12-03T21:00Z → 12-03, alerts include `horizon_disagreement`.
  - `test_missing_both_horizon_inputs_alerts_unknown`: → `(None, ('horizon_unknown',))`, `decide().trigger is None`.
  - `test_exit_cycles_normal_day`: 15:38:20 ET → `close_22`; 15:58:05 → `close_2`; 15:18 → None; 09:58:30 → `morning`; 15:44 → None.
  - `test_exit_cycles_early_close`: close 13:00 → 12:38 `close_22`, 12:58 `close_2`, 15:38 → None (outside session).
  - `test_time_stop_due_on_last_session_close_cycles_only`: last session today at 15:38 → trigger `time_stop`; same day 10:18 → None.
  - `test_overdue_position_due_at_morning_and_close_cycles`: last session 12-03, now 12-16 09:58 → `time_stop`.
  - `test_earnings_confirmed_next_session_triggers_and_wins`: confirmed = next session → `earnings_protection` (also records `horizon_due` alert when the time stop would apply).
  - `test_earnings_today_counts_only_when_after_close_listed`: confirmed = today → `earnings_protection` (Tradey's sources give dates only; treat same-day as imminent; documented choice).
  - `test_estimated_only_alerts`: estimated next session → trigger None, alerts `earnings_estimated_imminent`.
  - `test_is_stuck_three_sessions`: first submitted Mon, Thu → True; Wed → False.
- [ ] **Step 2:** Run focused; expect ImportError/FAIL.
- [ ] **Step 3:** Implement `exit_policy.py` (no I/O; timezone `America/New_York`; reject naive datetimes with `ValueError`).
- [ ] **Step 4:** Run focused; PASS.
- [ ] **Step 5:** Commit `feat(exit): pure exit policy`.

> Spec note recorded in code docstring: a same-day pre-open report has already occurred. The sources return dates without session time, so a confirmed *today* date is treated as imminent only before the close, which is conservative.

---

### Task 2: Earnings facts for held positions

**Files:**
- Create: `exit_earnings.py`, `tests/test_exit_earnings.py`
- Modify: `tests/test_manifest.json`

**Interfaces:**
- Consumes: `exit_policy.EarningsFacts`; `earnings_calendar.stockanalysis_earnings_date(symbol, *, get_text)`, `earnings_calendar.nasdaq_earnings_date(symbol, start, end, *, get_json, sleep)`, `earnings_calendar.estimate_next_window(dates)`, `earnings_calendar.cached_sec_release_history`.
- Produces: `earnings_facts(symbol: str, today: date, next_session: date, *, sa=..., nasdaq=..., history=..., deadline: float) -> EarningsFacts`

- [ ] **Step 1: Failing tests:** both sources agree → confirmed; disagree → earlier + reason `earnings_source_disagreement`; one source fails/raises → other's date used + reason `earnings_source_partial`; both fail → `confirmed_date=None`, reasons `earnings_sources_unavailable` (never "no report"); SA date beyond window and Nasdaq none → confirmed is SA date (exit_policy decides imminence); estimated derived only from history window start; deadline expired before call → `earnings_deadline_exhausted`.
- [ ] **Step 2:** Run; FAIL.
- [ ] **Step 3:** Implement with injected callables; Nasdaq scanned only `today..next_session`; total bounded by `deadline` (monotonic).
- [ ] **Step 4:** Run; PASS.
- [ ] **Step 5:** Commit `feat(exit): dual-source earnings facts`.

---

### Task 3: Bridge exit operations

**Files:**
- Modify: `broker_mcp_bridge.py` (`operation`)
- Test: `tests/test_broker_mcp_bridge.py`

**Interfaces:**
- Produces bridge ops (JSON in/out):
  - `exit_snapshot {symbols:[str≤20]}` → `{captured_at, positions, open_orders (nested), quotes:{SYM:{bid,ask,timestamp}}, calendar:[{date,open,close}] (today−5..today+10)}`
  - `reprice_exit {order_id: uuid, client_order_id: str, limit_price: str}` → `{replacement: <readback by client_order_id>}`; calls only `replace_order_by_id(order_id, limit_price, client_order_id)` then `get_order_by_client_id`.
  - `exit_fallback {order_id, symbol, quantity:int, limit_price:str, client_order_id}` → cancels `order_id` via `cancel_order_by_id`, polls `get_order_by_client_id`/`get_all_positions` ≤ 10 s until the cancelled leg pair is terminal and the position qty is unchanged, then `place_stock_order` simple limit `sell`, `time_in_force=day`, `position_intent=sell_to_close`; returns `{cancelled, placed}`; raises `RuntimeError('exit_fallback_unsafe')` if the position changed.
- [ ] **Step 1: Failing tests** with a fake `Alpaca` recording calls: exact argument dicts for each op; `reprice_exit` makes no other write call; `exit_fallback` aborts without `place_stock_order` when the position qty changes or the cancel is not terminal; `exit_snapshot` caps symbols at 20; unknown op still raises.
- [ ] **Step 2:** Run; FAIL.
- [ ] **Step 3:** Implement; reuse `readback_order`, `complete_open_orders`, `latest_quote_request`.
- [ ] **Step 4:** Run; PASS.
- [ ] **Step 5:** Commit `feat(exit): bridge reprice and fallback operations`.

---

### Task 4: Exit ledger and replacement lineage

**Files:**
- Create: `exit_ledger.py`, `tests/test_exit_ledger.py`
- Modify: `tests/test_manifest.json`

**Interfaces:**
- Row schema (`private/exit_decisions.jsonl`): `{timestamp, position_id (parent ref), symbol, trigger, cycle, status ∈ {prepared, submitted, failed, deferred, fallback_submitted, superseded_by_stop, alert}, reason?, quantity?, limit_price?, replaced_client_order_id?, replacement_client_order_id?, replacement_order_id?, ny_date}`
- Produces:
  - `append(root: Path, row: dict) -> None` (validates schema, refuses unknown status/trigger)
  - `rows(root: Path, *, readonly: bool = False) -> list[dict]`
  - `replacement_chain(rows) -> dict[str, str]` old client id → latest replacement client id (validated acyclic, one successor each; conflict → `ValueError('exit_lineage_conflict')`)
  - `trigger_for(rows, client_order_id: str) -> str | None`
  - `started_positions(rows, ny_date: date) -> set[str]`, `first_submitted(rows, position_id) -> date | None`, `last_stuck_alert(rows, position_id) -> date | None`
  - `next_client_id(old: str, attempt: int) -> str` = `f"{old[:110]}-x{attempt}"` (≤128 chars)
- [ ] **Step 1: Failing tests:** schema validation; multi-step chain A→B→C resolves A→C; fork (A→B, A→C) raises; trigger lookup on any chain member; daily started count; client id length bound.
- [ ] **Step 2–4:** RED, implement, GREEN.
- [ ] **Step 5:** Commit `feat(exit): exit ledger and replacement lineage`.

---

### Task 5: Managed reconciliation follows replacements

**Files:**
- Modify: `managed_reconciliation.py` (`_reconcile_detailed_locked` refs, `exit_legs`, `exact_order_lineage`, `check_protection`, exit labelling at the `updates.append` site)
- Modify: `autotrader.py` `_reconcile_managed_exits_locked` (exit label via `exit_ledger.trigger_for`; accept parent legs showing either representation)
- Test: `tests/test_managed_reconciliation.py`, `tests/test_autotrader_reconciliation.py`

**Interfaces:**
- Consumes: `exit_ledger.rows`, `replacement_chain`, `trigger_for`.
- Behaviour: refs include each active position's latest replacement client id. A leg whose status is `replaced` is resolved through the chain to its replacement, which must have `replaces` == the old order id, the same symbol/side/intent/qty, and status ACTIVE or `filled`. Identical duplicate objects for an exit-ledger replacement id (seen both in parent `legs` and in a direct readback) are accepted; differing duplicates are still `managed_order_ownership_ambiguous`. A replacement without a ledger row is still `managed_open_order_unlinked`. Fallback-B simple sells are linked only through `fallback_submitted` rows. Exit rows use `exit_reason = trigger_for(...) or <existing stop/take_profit rule>`.
- [ ] **Step 1: Failing tests** (fixtures built from the existing bracket fixtures):
  - `test_replaced_take_profit_old_leg_representation_is_protected`
  - `test_replaced_take_profit_new_leg_representation_is_protected`
  - `test_replacement_fill_journaled_once_with_time_stop_reason` (both reconcilers, same closure key, single journal row)
  - `test_unledgered_replacement_still_blocks`
  - `test_registered_oco_limit_parent_replacement_followed`
  - `test_fallback_simple_sell_linked_only_by_ledger_row`
- [ ] **Step 2–4:** RED, implement, GREEN; then run `test_managed_reconciliation`, `test_autotrader_reconciliation`, `test_pending_bracket*` modules unchanged and green.
- [ ] **Step 5:** Commit `feat(exit): reconcile repriced protective legs`.

---

### Task 6: Exit engine stage and autotrader wiring

**Files:**
- Create: `exit_engine.py`, `tests/test_exit_engine.py`
- Modify: `autotrader.py` (call after `reconcile_managed_protection`, before activation/candidate checks), `run_cycle.py` (audit classification), `autonomy_config.json` (`exit_policy` block), `AGENTS.md` (approved amendment), `tests/test_manifest.json`, `tests/test_run_cycle*.py` as applicable

**Interfaces:**
- Consumes: Tasks 1–4; `managed_reconciliation` active intents + legs; `_broker_bridge`.
- Produces: `run_exit_stage(root: Path, cfg: dict, bridge, now: datetime, *, earnings=exit_earnings.earnings_facts) -> list[str]` (stdout lines). Lines: `EXIT_SUBMITTED <trigger> <SYM> <qty> @ <limit>`, `EXIT_DEFERRED <reason> <SYM>`, `ALERT <finding> <SYM>`; raises `ExitStageFailure(code)` for unexpected errors (autotrader prints `SYSTEM_FAILURE exit_stage` and returns 4).
- Autotrader: if `run_exit_stage` returns any `EXIT_SUBMITTED`, print all lines and return 0 before the entry path; otherwise print `ALERT`/`EXIT_DEFERRED` lines and continue to the entry path. Global guards (paper, enabled, kill switch, `exit_policy.enabled`) are checked inside the stage; the kill switch yields no lines (the existing kill-switch blocker already reports).
- run_cycle: first-line prefix `EXIT_SUBMITTED` → audit `decision='exit_submitted'`, `symbol`, `reason=trigger`; `EXIT_DEFERRED`/`ALERT` → `decision='exit_deferred'|'exit_alert'`.
- Per-position sequence (inside `entry_state.lock(root)`): snapshot → policy → validation (Global Constraints) → `exit_ledger.append(prepared)` → `reprice_exit` → readback check → `append(submitted|failed)`. A typed replace rejection → one `exit_fallback` → `fallback_submitted|failed`. A started exit whose live repriced leg is `filled`/`partially_filled` is never repriced again.
- [ ] **Step 1: Failing tests** (fake bridge with recorded envelopes, fixed `now`):
  - `test_overdue_positions_reprice_at_1538_with_bounded_limit` (GEO/TXT-shaped; limit = floor(bid×0.999), > stop, ≥ bid×0.985)
  - `test_no_action_outside_exit_cycles`
  - `test_daily_cap_three_new_exits_reprices_uncapped`
  - `test_quantity_mismatch_alerts_without_mutation`
  - `test_stale_quote_or_wide_spread_defers`
  - `test_stop_zone_defers_and_is_not_stuck`
  - `test_ambiguous_replace_outcome_no_second_mutation`
  - `test_typed_replace_rejection_runs_fallback_once`
  - `test_partially_filled_replacement_not_repriced`
  - `test_stuck_alert_after_three_sessions_then_daily`
  - `test_kill_switch_and_disabled_policy_no_mutation`
  - `test_missing_exit_policy_alerts_and_entry_path_continues`
  - `test_ledger_write_failure_prevents_mutation`
  - `test_autotrader_runs_exit_stage_after_protection_and_returns_on_submit` (real `autotrader.main` path with bridge faked)
  - `test_run_cycle_audits_exit_lines`
- [ ] **Step 2–4:** RED, implement, GREEN.
- [ ] **Step 5:** Commit `feat(exit): mechanical exit stage in autotrader cycle`.

---

### Task 7: Watchdog follows exit replacements

**Files:**
- Modify: `watchdog/operational.py` (`ADDITIONAL_STREAMS += ('private/exit_decisions.jsonl',)`), `watchdog/lineage.py` (add ledger replacement orders to `exits_by_parent`; collect their refs), `watchdog/mechanical.py` (resolve `replaced` refs via `replaced_by` to the live replacement before status mapping), watchdog broker collection refs (wherever registry refs are gathered for the collector)
- Test: `tests/test_watchdog_lineage.py`, `tests/test_watchdog_mechanical.py`, `tests/test_watchdog_operational.py`

- [ ] **Step 1: Failing tests:** a valid reprice gives `protection_status='covered'` and no `protection_order_status_unknown`; a genuinely cancelled leg is still `protection_order_cancelled`; a replacement without a ledger row is `referenced_protection_missing`; the exit stream is absent → snapshot still complete; a frozen prospective baseline descriptor is unchanged (`opportunity_cutover.BASELINE_STREAMS` excludes the new stream).
- [ ] **Step 2–4:** RED, implement, GREEN.
- [ ] **Step 5:** Commit `feat(watchdog): follow mechanical exit replacements`.

---

### Task 8: Docs, gates, review, release

**Files:**
- Modify: `README.md` (exit engine section), `docs/watchdog-operations.md` (replacement following), `docs/process-flow/README.md` (one-line note; diagram refresh is a separate request)

- [ ] **Step 1:** Full + raw suites in the worktree via `$T`; expect baseline count + new tests, 0 failures/errors/skips, isolation OK. Save logs under `/home/hermes/apps/hermes/tradey-release-evidence/exit-engine/` (0700/0600).
- [ ] **Step 2:** Commit docs `docs(exit): document mechanical exit engine`.
- [ ] **Step 3:** One fresh independent reviewer on the whole branch diff (spec + plan provided), returning CLEAR or findings; fix findings test-first and re-review the changed bytes.
- [ ] **Step 4:** Release per `automated-trading-systems/references/live-refactor-deployment.md`: pause premarket/radar/autotrader/postclose/dashboard/reconcile/watchdog jobs, check no work is in flight, snapshot, `git merge --ff-only`, production full/raw, restore jobs and compare their settings, push with verified remote.
- [ ] **Step 5:** Observe the first live exit cycle (expected: GEO and TXT at the next 15:38 ET). Verify the replacement identity, stop still live, fill, journal reason and watchdog state; report to the user.
