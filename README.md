# Tradey Desk

A fail-closed, paper-first Alpaca trading desk. Submission requires `autonomy_config.json.enabled=true`, paper mode, no `KILL_SWITCH`, and every deterministic/review gate. The candidate snapshot has **enabled=true**; this is a checked-in setting, not evidence of deployment or scheduler activation. Commit `0d3a5a554bf2c36b758f085ab46e56d2a317f7a8` is a frozen candidate-only local pin, **NOT deployed**. The final independent offline review returned **PASS**, and its 16 reviewed source-file hashes match this candidate pin. Publication is user-authorized; this is approval to publish the reviewed code and artifacts, not evidence of deployment, scheduler activation or broker execution. Frozen offline remediation logs report fast=494, scenario=284, full=896 and raw discovery=896 passing; tests were not rerun by the artifact worker. Raw discovery retains 20 pre-existing SQLite ResourceWarning lines. Release approval is issued separately by the parent owner.

## Safety boundary

- US listed common stocks only; funds/ETFs/ETNs, options, crypto, OTC, short sales, margin usage, penny stocks, and illiquid names are rejected.
- Aggregate managed-exposure cap: **$10,000**; per-position cap: **$750**, except a stock priced $750.01–$1,250 may be bought as exactly **one whole share** (`max_single_share_usd`); at most **3 submissions/day**, including unknown submissions by original New York submission date. The enabled `exact_owned_zero_fill_v1` policy separately allows up to **3 exactly qualified zero-fill pending parents** across sessions; capacity is not approval.
- Each new position is also capped at **$40 of planned stop loss** in the observed checked-in configuration (a documentation correction, not a new risk-policy authorization). Whole-share quantity is the minimum allowed by stop risk, the $750 position cap/headroom (or, for a share priced $750.01–$1,250, that one share's price), available cash, buying power, and remaining managed-exposure headroom. If one protected whole share does not fit, the trade is blocked.
- Fractional-quantity validation is implemented but execution remains disabled because Alpaca currently rejects fractional bracket/OCO orders; it must not be enabled unless broker-attached stop/target protection is verified.
- Orders are GTC limit brackets with an attached stop and target.
- GPT-5.6-SOL gets only the read-only `mcp-alpaca` toolset. Its broker claims are overwritten field-by-field from a deterministic MCP snapshot, including explicit nulls and empty lists.
- DeepSeek V4.1 Flash (`deepseek/deepseek-v4.1-flash`) and Z.ai GLM 5.3 Flash (`z-ai/glm-5.3-flash`) run through Nous Portal OAuth. They receive the same immutable evidence and canonical proposal in separate, concurrent, tool-free Hermes processes. Any unavailable, malformed, low-confidence, vetoing, hash-mismatched, or disagreeing review strips the order.
- The execution bridge is deterministic Python and exposes only stock limit bracket placement with a stable Alpaca `client_order_id`.
- Liquidity and technical levels use adjusted Massive consolidated daily aggregates and exclude the current partial session. The research model no longer supplies volume, stop, or target values.
- Every market-data value carries explicit provenance. By explicit paper-trading policy, the permitted entry reference is the latest Alpaca IEX trade plus or minus half the 15-minute-delayed consolidated spread, and that spread is checked against the configured spread limit; it is never labeled or described as consolidated NBBO.
- Earnings timing uses an exact sourced event timestamp. The deterministic broker-calendar path classifies it as upcoming, reported, or unknown and applies the blackout only to upcoming events within the configured session window. Holding horizons include the entry session, whereas earnings distance excludes today: execution therefore blocks when `earnings_sessions_away <= max(holding_sessions - 1, 0) + earnings_blackout_sessions`. The two-session buffer is unchanged; events on either of the first two sessions after the planned exit remain blocked. Radar's cheap weekday-only preflight remains provisional; the broker calendar is authoritative for weekends and exchange holidays.
- Reward/risk is recomputed from the exact final limit, stop, and target. Model-stated ratios are overwritten, and final limit prices must remain close to the fresh permitted quote.
- Only confirmed fills enter `trade_journal.jsonl`; every proposal/rejection/placement/fill/failure enters `order_ledger.jsonl`. Pending acceptance/lifecycle observations never create a phantom confirmed fill.

## Process flow diagram

![Tradey Desk protected paper execution and portfolio watchdog workflow](docs/process-flow/tradey-desk-preview.png)

[View full-size workflow preview](docs/process-flow/tradey-desk-preview.png) · [Interactive HTML and editable specification](docs/process-flow/README.md)

The preview is rendered from the source-pinned workflow HTML. It includes the independent, monitoring-only portfolio watchdog: in-session mechanical checks and post-close accounting/thesis monitoring, with visible coverage gaps and receipt-honest alert delivery. GitHub READMEs cannot run interactive HTML or JavaScript; download [the standalone HTML](docs/process-flow/tradey-desk.workflow.html) and open it in a browser for interactive exploration. The diagram pins the frozen candidate source, corrects the old DAY/$25 narrative to observed GTC/$40, and does not change trading controls. Its automated artifact/browser validation is not release approval.

## Hermes-update URL-safety check

The credential-query detector in `extraction_compat.py` is **Tradey-owned**.
It preserves the previous narrow secret-key policy and encoded-key checks; it
never imports Hermes's removed `sensitive_query_param_name` helper. SSRF,
website policy, evidence quality and execution protections remain enforced.

After a Hermes update, run from the checkout intended for scheduling:

```bash
${TRADEY_PYTHON:-$HOME/.local/share/tradey/venv-linux/bin/python} scripts/check_url_safety_compatibility.py
```

This application-owned check launches the same isolated worker bootstrap as
research, using **validation only**. It checks two public source hosts and three
synthetic unsafe URLs; it may read configuration and resolve DNS but never
fetches articles, calls a model/broker, or writes application ledgers. Exit zero
and `passed: true` establish only URL-admission compatibility, not extraction,
model, market-data or end-to-end research health. A website-policy block or DNS
failure can also make it fail: investigate rather than bypassing protection.
The command is manual; it does not hook or modify the Hermes updater, cron or
gateway. A future change to another runtime API can still require a reviewed
adapter update. Keep scheduled recovery separate from this boundary proof.

## Codebase knowledge graph

[Explore the Graphify graph, report and integrity notes](graphify-out/README.md). Consult its own revision/scope manifest for the independently refreshed source-only corpus, including the portfolio watchdog; do not infer freshness from this README. It is a structural navigation aid—not a verified runtime call graph or trading safety audit.

## Simplified decision workflow

1. **Research:** the radar proposes a sourced thesis, catalyst, setup type, exact `planned_exit_at`, and horizon rationale. It does not choose an executable limit, stop, target, quantity, confidence, or reward/risk.
2. **Pending first, then broker and market truth:** operational reconciliation observes pending orders before missing/stale/already-reviewed candidate skips. Pending acceptance does not suppress a later eligible candidate; confirmed-exit return paths are separate. Exact saved zero-fill parent/child ownership is required; unknown/manual/unlinked orders, partial fills and same-symbol pending entries block. A sealed current-snapshot/local-state proof is required for the conditional three-parent path. Deterministic code reads gross-cash and available-net buying-power contracts and authoritative regular-session open/close calendar rows. Gross cash reserves pending notional once; net buying power is capped separately, never subtracted twice; exposure headroom also reserves pending notional. No margin spending is authorized. **Snapshot:** deterministic code retrieves the current Alpaca paper account, positions, open orders, common-stock eligibility, fresh entry quote (latest IEX trade plus the delayed consolidated spread), completed Massive consolidated daily bars/volume, earnings state, and Alpaca exchange sessions through the planned exit.
3. **Horizon and new-intent deadline:** immutable forward-only entry metadata is hashed with the proposal: short 1–5 sessions at placement-session regular close; swing 6–30 at the next actual session regular close, using New York calendar/DST/holidays/early closes. It is not the investment holding deadline. Expiry is **OBSERVATION ONLY**, safe parent cancellation capability remains false, and legacy intents without metadata (including legacy UBER) are never retrofitted. Passing a deadline never frees a slot, cash/exposure reservation or daily quota; exact broker-confirmed lifecycle reconciliation is required. **Horizon classification:** Python counts exchange sessions and assigns the rubric: **1–5 sessions = `short_1_5`**; **6–30 sessions = `swing_6_30`**. Missing calendars, invalid ranges, and any supplied session-count mismatch fail closed.
4. **Canonical proposal:** for a BUY, Python fixes the limit to the estimated live ask (see [Entry pricing](#entry-pricing)) and derives stop/target from completed daily bars. Momentum/breakout setups use 1.25× ATR risk and a 2.25× ATR target; 6–30-session fundamental/industry setups use 1.5× ATR risk and a 3× ATR target; pullback/mean-reversion setups use the buffered 10-session low and 20-session high. The independent 1.6:1 reward/risk gate can still reject any geometry. Python computes a positive whole-share quantity under every risk/cash/exposure cap, then SHA-256 hashes the immutable proposal.
5. **Independent review:** both reviewers evaluate exactly that proposal hash. They return only `proposal_hash`, `decision`, 0–5 component scores, fatal flags, and normalized reason codes; they cannot alter the order.
6. **Deterministic aggregation:** Python applies fixed horizon-specific rubric weights, requires both approvals, rejects fatal flags or malformed/hash-mismatched responses, and uses the lower reviewer score. The current go/no-go threshold is **0.52**; it is an uncalibrated conviction score, not a win probability and not a sizing multiplier. Reviewers are told this bar and to approve when their own score reaches it with no fatal flag; the prompt reads the number from `min_approval_confidence`.
7. **Final safety and execution:** all quote, spread, reward/risk (**minimum 1.6:1**), planned-risk, cash, exposure, earnings, eligibility, order-count, and account-state checks run again against fresh broker data. Initial pre-review proof and post-review revalidation are followed by fresh broker-review requalification; all three stages run under the canonical cross-process `.entry_state.lock`, with contention fail-closed. Only the exact reviewed GTC limit bracket with attached stop and target may be submitted, followed by broker readback and reconciliation.

If a successful reviewer process returns no parseable JSON, the same isolated model receives exactly one **formatting-only** repair request. It may only reformat its prior answer; missing or ambiguous fields must become a fail-closed HOLD. Process failures, timeouts, valid-but-malformed schemas, and substantive vetoes are never retried.

### Reviewer rubric weights

- `short_1_5`: catalyst 30%, price/volume confirmation 25%, technical structure 20%, market regime 10%, fundamental trajectory 10%, valuation expectations 5%.
- `swing_6_30`: catalyst 20%, price/volume confirmation 20%, technical structure 20%, market regime 10%, fundamental trajectory 20%, valuation expectations 10%.

## Scheduled execution cadence

`cron/autotrader.schedule` records the approved UTC scheduler expression:
`18,38,58 13-20 * * 1-5`. The live scheduler must be explicitly updated and
read back against this contract; the file alone does not deploy a schedule.
The broad DST-safe grid intersects the unchanged weekday 09:30–16:00 New York
market window to run at **09:38 and 09:58 ET**, then **:18/:38/:58 from
10:00 through 15:59 ET**, in both EDT and EST. The 09:18 fire and all other
off-window fires do not execute; the last accepted start is **15:58 ET**.
Obsolete :15/:35/:40/:55 autotrader slots silently no-op before research,
broker calls or audit writes. These cheap weekday launch fences do not infer
exchange holidays or early closes: entry validation uses the broker's regular
calendar and rechecks the current clock at every validation stage. A swing
order's next-session expiry never authorizes submission after today's close.
The opening consumers follow 09:00 ET premarket research; later consumers
follow radar's :00/:20/:40 starts by eighteen minutes. The unchanged 960-second
active research bound (990-second wrapper) leaves nominal 90-second spacing
between the wrapper cutoff and its paired consumer. Dispatch delay and cleanup
can consume this spacing; it is not a guarantee of non-overlap.
Each cycle still requires
fresh evidence and every unchanged review, reconciliation and risk gate.
The regression intersects the versioned grid with the real slot/window code
for EDT, EST and both DST-transition Mondays; deployment verification separately
checks the installed job's expression, script, workdir, delivery and enabled state.

`cron/reconcile.schedule` records `2,12,22,32,42,52 * * * 1-5` for reconciliation
maintenance, shifted three minutes earlier with the same frequency and unchanged
New York 09:35–16:15 maintenance fence. The shifted grid's first/last accepted
weekday passes are 09:42/16:12; 09:32 remains an off-window no-op. This avoids simultaneous scheduled starts with
both the 09:38/09:58 opening consumers and regular :18/:38/:58 consumers. It does not
guarantee non-overlap of long-running jobs; the existing shared nonblocking lock
continues to fail closed on contention. Other job schedules remain unchanged.

## Discovery coverage

Premarket and Radar discovery are instructed to make **six parallel web searches**,
requesting ten results each in one tool-using turn: broad company catalysts, SEC
filings, issuer IR disclosures, independent financial reporting, smaller liquid
companies/undercovered industries, and one rotating sector-specific search.
SEC and issuer IR are separate lanes. Search results may overlap or return fewer
entries; this is not an exhaustive exchange-wide scan or proof of model obedience.
The sector focus is chosen statelessly from eleven equity sectors using UTC
twenty-minute buckets: retries within a bucket agree, and the next bucket rotates.
It is a coverage instruction, never a candidate quota or an eligibility exception.

Discovery still merges/deduplicates results and, after the liquidity screen, retains
**at most five candidates and five URLs total**, with no per-lane quota. The focused parent allocates up to
**five initial bindings per candidate / 25 unique extraction URLs**, in coverage
rounds that preserve each first eligible scout seed. Extraction uses at most five
batches of five URLs, with at most three batches concurrently in flight. These are
admission caps, not claims of successful HTTP, article freshness or qualification.
See [focused coverage and reuse](docs/focused-extraction-reuse.md) for ownership,
mandatory search attestation, trusted page reuse and private observed diagnostics.
Discovery's search-only toolset, two model turns, advisory `--run-budget 130`,
165-second stage timeout, overall research cutoff, evidence gates and schedules
are unchanged. More result capacity is not a demonstrated qualification gain;
compare actual tool-call counts, sourceable candidates and stage latency after release.

## Entry and exit pricing
<a id="entry-pricing"></a>

IEX is one venue, and its own bid/ask is often far from the market, but its trades print
at market prices. New buys are therefore priced as **latest IEX trade ± half the
consolidated (SIP) spread**, where the spread comes from Alpaca's 15-minute-delayed feed
(included in the current plan). `broker_normalization.entry_quote` builds it; the feed
name is `alpaca_iex_trade_delayed_sip_spread`.

- The trade must be at most 120 seconds old (`stale_quote`) and the spread at most 600 bps
  (`spread_too_wide`). These limits are unchanged.
- The trade must be within `max_delayed_quote_move_bps` (**150**) of the delayed midpoint,
  otherwise `price_moved_since_delayed_quote`.
- No entries before about 09:45 ET, while the delayed quote is still from before the open
  (`delayed_quote_before_open`). Missing or invalid inputs block with `unknown_spread`.
- Odd-lot trades count, so the bridge uses `get_stock_trades`; Alpaca's "latest trade"
  tools leave them out and return older prices.
- **Mechanical exits use the same price source** (`exit_snapshot`), with two differences: the
  spread and trade age are checked, but the 150 bps move check is not, because declining to
  sell after a sharp move would keep a position the plan has already closed. Age counts from
  when the quote was read, not from the start of the cycle.

Replay of 275 research moments (Sep 8 – Dec 21, 2026): usable 90% versus 81% for the IEX
quote; estimated ask never more than 68 bps from the real one, versus 12% of IEX asks more
than 150 bps too high.

## Reviewer context

`review_context.py` computes trend, volume, SPY, sector, VIX, SEC growth and margin,
and valuation figures from data public before the review. `review_context_source.py`
fetches and caches them, and the autotrader adds them to both reviewers' packet as
`review_context`. They never change the proposal, its hash or any safety gate.

- All or nothing: if any feed fails, is stale or takes over 45 seconds, reviewers get
  the packet without the block and the review goes ahead.
- SPY, sector and VIX history is collected after the close, with a premarket catch-up,
  because Massive allows about five requests a minute and the volume gate shares them.
  A review spends at most two Massive requests, cached per stock and session.
- `private/review_context.jsonl` records what reviewers were given, or why nothing was.
- Turn it off with `"review_context_enabled": false`. Rebuild the market history with
  `python review_context_source.py refresh` (about three minutes).

## Liquidity screen before research

`liquidity_screen.py` drops leads the autotrader would refuse anyway, before any
research is spent on them. One Massive grouped-daily request per session (refreshed
after the close, with a catch-up at the premarket run) maintains
`private/liquidity_screen/table.json`: average volume and last close for every US
ticker. The autotrader's lookup returns a slightly varying number of days (about 39-44),
so the table keeps the highest average across those windows: a lead is dropped only
when it would fail on all of them.

- While the table is current, discovery asks for eight leads instead of five and keeps
  the best five that pass. It uses the autotrader's own limits: `min_average_volume`
  (**400,000 shares/day**), `min_price_usd` and the whole-share price cap.
- If the table is missing, damaged or not from the last completed session, discovery
  behaves exactly as before. Volume before a sharp one-day fall is scaled up as if it
  were a forward split, so a genuine split is not mistaken for low volume.
- Dropped leads and reasons are saved in each private discovery run file.
- The autotrader's own fresh volume check is unchanged and remains the authority.
- Turn it off with `"liquidity_screen_enabled": false`. Rebuild the table from scratch
  with `python liquidity_screen.py refresh --backfill` (about 12 minutes, paced to the
  data plan's request limit).

## Research provider/model pin

`autonomy_config.json` owns a separate `radar_model` identity:

```json
"radar_model": {"provider": "openai-codex", "model": "gpt-6.2-sol"}
```

`openai-codex` is the ChatGPT/Codex OAuth provider, not the OpenAI API
provider. Premarket/radar passes this exact pair explicitly to every research
reasoning subprocess: legacy search discovery, the discovery-v2 tool-free
selector, focused search (including its child-local wrapper), candidate
synthesis, web bundle rescue, and tool-free publication interpretation/recovery.
All use `alpha_radar.research_subprocess_command`; turns, toolsets and budgets
are unchanged. The identity is cached on first use for that radar process; a
new process reloads it. The historical `configured_default_model` and
`load_configured_default_model` helper names remain for existing callers and
fixtures, but now refer **only to this application-owned pin**. They do not
query `hermes config` or fall back to Hermes defaults. Missing/unreadable JSON,
a missing identity, extra identity keys or invalid provider/model tokens fail
closed with `research_model_configuration_unavailable` before model launch.

This key does not change `research_model` (the independent DeepSeek reviewer),
`review_model` (the independent GLM reviewer), broker
transport, trading policy, or Hermes configuration. Non-reasoning collection,
extraction, URL/date acquisition and market-data workers still use their
existing provider/runtime configuration; this pin does not select their search
or extraction service. Reviewer processes are outside its scope; the watchdog
thesis gateway reads this same `radar_model` pin (openai-codex only, fail closed).
Offline command tests do not prove live authentication, model availability or
focused-search receipt/handoff success.

## Adaptive research budgets

Premarket/radar uses a **960-second absolute active research deadline** and a
**990-second application wrapper timeout**, preserving 30 seconds for final
intake/persistence/scheduling overhead. Discovery remains capped at 165 seconds,
focused retrieval at 150 seconds (seven turns, advisory `--run-budget 110`), and
the evidence fetch/rescue pipeline at 180 seconds. Publication recovery retains
its separate cumulative 90-second allowance. No source, earnings, broker,
retry-classification, or execution-risk gate changes.

Synthesis has **270 cumulative seconds across at most three distinct candidate
attempts**, separate from **90 cumulative enrichment seconds across candidates**.
There is no per-candidate synthesis or enrichment cap: a slow candidate may use
all remaining stage time. Synthesis prompt/command preparation, model I/O and
output processing consume synthesis time; enrichment is subtracted from that
elapsed interval and charged only to its own allowance, including on rejection
or exception. Intake and deferred evidence rescue do not refill either pool;
they still consume the absolute deadline. A combined 360-second wall-clock phase
would not implement this contract.

Every synthesis launch is bounded by the remaining synthesis allowance and the
absolute active time left **minus all remaining enrichment**. The subprocess no
longer has a 60-second ceiling. The model stays tool-free and single-turn;
`--run-budget 270` is an advisory ceiling matching the full shared synthesis
allowance, while the parent timeout enforces the actual remaining allowance.
Prompt/command preparation is followed by a fresh launch check. With fewer than
30 seconds available no model subprocess is launched; the last candidate-local
rejection is preserved, otherwise `research_synthesis_timeout` is returned.
Infrastructure timeouts/unavailability still terminate research rather than
trying another candidate.

Each enrichment section has deadline
`min(active_deadline, now + remaining_enrichment)` and deducts actual elapsed
time even on exceptions. Subsequent synthesis and deferred rescue never consume
or reset enrichment time. Deferred rescue reserves a viable synthesis launch
plus remaining enrichment; recovery and evidence clocks remain independent.
Focused retrieval reserves **395 downstream seconds**: evidence 180 + publication
recovery 90 + minimum synthesis launch 30 + enrichment 90 + transition headroom 5.
The five-second margin is not a hard-real-time guarantee. Stage caps remain
adaptive and subordinate to the absolute deadline; no completion is guaranteed.

`run_cycle.py` owns the 990-second outer research bound; execution stays 600.
The application-owned `cron/radar.sh` and `cron/premarket.sh` and inspected Hermes
shell shims only exec their targets, with no shorter shell timeout. The inspected
Hermes cron records have no per-job script timeout field, its config has no
script-timeout override, and installed scheduler source defaults to 3600 seconds.
No Hermes config, core, job or schedule is changed by this implementation;
a different service-environment override would require deployment-time review.
The existing owned-process supervision and lifecycle containment are unchanged.

Synthesis now receives exact UTC and New York **AS OF** timestamps. The prompt
requires `planned_exit_at` to be timezone-aware UTC ISO 8601, strictly future,
and within **1–30 holding sessions including entry** (not calendar days), with
short **1–5** versus swing **6–30** appropriate to the setup and catalyst. The
three swing-only setup types retain their existing restriction. Historical or
malformed dates are not copied or auto-repaired. Weekday research preflight is
still provisional; the broker calendar remains authoritative. This clarification
does not establish the root cause of prior `invalid_horizon` results.

Offline regression tests exercise a rejected first candidate using 100 synthesis
seconds and 40 enrichment seconds, followed by a successful second candidate
using 160 synthesis seconds and 40 enrichment seconds (timeouts 270 then 170).
They also cover global clipping, minimum launch windows, deferred rescue,
shared-stage exhaustion, untouched dates and unchanged qualification gates.
Do not validate these budgets with live research or broker calls.

## Broker transport lifetime

The Linux broker guardian monitors the exact caller lifetime with a pidfd and
inherits any entry-lock open descriptions already held by that caller. If the
outer scheduler kills autotrader, the guardian retains those locks while it
kills and reaps owned broker descendants. The scheduler can return its timeout
before cleanup finishes; successor execution remains blocked meanwhile.
Known subprocess path fields accept PathLike arguments without stringifying
arbitrary request data. External SIGKILL/OOM or an unresumed SIGSTOP of the
guardian itself remains outside the controlled containment guarantee. Cleanup
cannot undo an order already received by the broker; ambiguous submission
continues to require authoritative reconciliation.

## Shadow calibration

Every real review cycle also writes a private, no-execution shadow decision under `test_artifacts/shadow/`. It records the exact hypothetical canonical entry, stop, target, quantity, proposal hash, rubric, both reviewer scores, and whether the proposal would have traded. Fixture and live dry runs do not enter this dataset.

The post-close routine measures shadow outcomes versus SPY and writes `calibration_report.json` for threshold ladders from 0.40 through 0.80. These files remain separate from `order_ledger.jsonl`, `trade_journal.jsonl`, operational candidate outcomes, and the public dashboard. Shadow results measure decision quality rather than guaranteed fill quality and must not be presented as actual performance.

## Credentials (not stored in this repo)

The configured Hermes MCP uses `${ALPACA_API_KEY}` and `${ALPACA_SECRET_KEY}` with `ALPACA_PAPER_TRADE=true`; consolidated volume uses `${MASSIVE_API_KEY}`. Decision reviews use the active Hermes Nous Portal OAuth session; no separate DeepSeek or Z.ai API keys are required. Dashboard deployment requires `VERCEL_TOKEN`. Put secrets in the active Hermes profile's secret store, never in prompts or source files.

## Transactional journal storage

Operational journals use `private/trading_journal.sqlite3` as the transactional read store. Operational reconciliation explicitly imports compatibility projections when an existing database is present; `verify_only` qualification does not import, initialize, checkpoint or repair business data. Its integrity scope includes every canonical operational stream, the explicitly requested stream, and every SQLite-registered custom stream; unregistered forensic backups and shadow/test files do not become business journals merely because they end in `.jsonl`. Explicitly registered or requested archive paths still receive the same strict validation. It preserves JSONL/SQLite bytes under the cooperating storage lock, permits coordination-lock creation, and returns typed repair-required for unsynchronized projections/lifecycle repair. Nonempty WAL/recovery state and divergent/corrupt histories fail closed. WAL mode, full synchronous commits, append-only sequencing, payload digests, and uniqueness constraints protect order intents, confirmed-fill closure keys, notification transitions, and replacement-protection registrations. The existing JSONL files remain durable compatibility projections for established forensic and reporting workflows; every append updates both stores under the shared ledger lock, and readers fail closed if their histories diverge. Dry-run ledgers use an isolated database under `test_artifacts/private/` and never enter operational metrics.

The initial cutover is deliberately non-rolling because old JSONL-only writers do not acquire the SQLite ledger lock:

1. Pause every process that can read or append an operational ledger.
2. Run `python3 sqlite_ledger.py migrate --root /path/to/tradey-desk`.
3. Run `python3 sqlite_ledger.py verify --root /path/to/tradey-desk` and require `"ok": true` with the expected stream and row totals.
4. Start only code containing the SQLite compatibility layer, then resume schedules.

Keep the database private. Create consistent snapshots with `python3 sqlite_ledger.py backup --root /path/to/tradey-desk --output /secure/path/trading-journal.sqlite3`; the command uses SQLite's backup API, validates the snapshot, fsyncs it, and installs it atomically. Retain snapshots off-host and periodically test restoration. The broker remains authoritative for orders and fills; migration does not weaken fresh broker reconciliation.

## Candidate outcomes

The nightly post-close job scores every researched idea against SPY after 1, 3, 5 and 10
sessions. The starting price is the first consolidated 5-minute price at least 18 minutes
after research finished, not before 09:45 ET, and on the next session when research ends
within 48 minutes of the close. SPY is read at the same bar. Session 1 is the entry day's close.

- Rows carry `entry_basis: buyable_v1`. Older rows start from the previous close, which credits
  moves the desk could not buy; they stay in the ledger but no report reads them.
- The dashboard counts each stock once per entry day and keeps traded and skipped apart.
- Costs, stops and targets are not included: this measures idea selection, not trade results.
- Entry prices are read once and follow later splits. Reads are batched, and the job reports
  `SYSTEM_FAILURE candidate_outcomes` if more than 5 and 20% of due scores are missing,
  or if 3 or more ideas from the last 7 days are still unscored and none of them recovered that
  night. An outage of new scores therefore shows on the next trading night.

## Mechanical exits (Phase 1)

`exit_engine.py` closes managed paper positions when their own plan says so,
inside the autotrader cycle (after pending/exit/protection reconciliation,
before entries, under the entry lock). Triggers: **time stop** (last planned
broker-calendar session, entry-inclusive; earlier of the session count and
`planned_exit_at`) and **earnings protection** (a confirmed StockAnalysis or
Nasdaq date today or by the next session; estimates alert only). Exit cycles
are close−22/close−2 (15:38/15:58; 12:38/12:58 on early closes) and the next
sessions' 09:58 cycle, repeating until closed.

The only mutation is `replace_order_by_id` on the live bracket take-profit:
limit = bid − 10 bps (floored to the cent), never more than 150 bps below the
bid and always above the stop (otherwise `stop_zone`, the stop owns it). The
stop leg stays live. The bid is the latest IEX trade less half the delayed
consolidated spread ([pricing](#entry-pricing)); trade ≤120 s old when read,
spread ≤600 bps, broker quantity must equal the managed quantity, at most 5 new
exits per NY day. Every action is recorded in `private/exit_decisions.jsonl`, and
each deferral saves the quote it saw and why it was refused; reconciliation and the watchdog follow the
recorded replacement and label fills `time_stop`/`earnings_protection`.
Ambiguous outcomes never retry a mutation; `exit_readback` resolves them
read-only before reconciliation. A typed replace rejection alerts
(`exit_replace_rejected`) and leaves protection untouched (no automatic
cancel-and-sell fallback in Phase 1). Positions protected by a registered
replacement OCO alert `exit_protection_unsupported`. The kill switch halts
exits too; `exit_policy.enabled=false` disables exits alone. These exits skip
model review under the AGENTS.md exception but keep deterministic validation,
a bounded limit and broker readback. Spec:
`docs/superpowers/specs/2026-12-16-mechanical-exit-engine-design.md`.

## Position/portfolio watchdog (monitoring only)

The watchdog is a read-only monitoring lane with no trading authority. The CLI now uses the concrete paper-only broker collector and bounded Massive benchmark worker. `--smoke` defaults to `test_artifacts/watchdog/smoke` and is strictly confined there: no condition transitions, outbox rows, source cutoffs, delivery or publication. `--cron` renders sanitized exception-only output for supported Hermes cron relay delivery, without inventing acknowledgment receipts. Fixture CLI invocations remain broker-unwired to prevent accidental live calls from tests.

**Activation remains gated:** reviewed credential-isolated thesis worker executables and independent review of runtime wiring are still required. No watchdog schedules have been activated by this runtime change. See [watchdog operations](docs/watchdog-operations.md) for coverage limitations and probe evidence.

## One-tree development and release

`/opt/data/projects/tradey-desk` is both the operational directory and the Git checkout. Edit, test, review, commit, and push from this directory; do not maintain a second source mirror. `origin` points to the public GitHub repository. The scheduled `cron/*.sh` wrappers also invoke this directory.

Only reviewed source/configuration/documentation should be staged by explicit path (avoid `git add .`). `.gitignore` excludes the private SQLite database and research/review files, root operational JSONL ledgers, state, generated dashboard output, and test artifacts. Existing tracked fixture and test-helper files under `test_artifacts/` are source-controlled exceptions; never put live operational records there. Review `git diff --cached --name-only` and `git diff --cached` for sensitive data before committing; verify `git ls-remote origin refs/heads/main` matches the pushed `HEAD` afterward. A Git push publishes code, whereas `deploy_dashboard.sh` separately builds and deploys sanitized dashboard output to Vercel.

## Broker launcher executable

Autotrader, dashboard portfolio reads, and managed reconciliation share the
broker launcher resolver. It defaults to `$HOME/.local/bin/uv` (persistent
`/opt/data/.local/bin/uv` on the hosted desk), independent of `PATH` and the
repository location. `UV_BIN`, when explicitly set, is passed through unchanged,
including an empty or invalid value; launch failures remain fail-closed without
falling back to another executable. The bridge arguments remain
`run --with 'fastmcp<4' python broker_mcp_bridge.py <operation>`; paper mode,
safety gates, retry policy, and process containment are unchanged.

## Local verification

Tests are explicitly classified in `tests/test_manifest.json`; the runner fails when a test module is unclassified, duplicated across tiers, or missing. It also snapshots operational ledgers and every file under `private/`, failing if a test changes their content or metadata.

Use the smallest sufficient tier while editing:

```bash
# Safety, durability, broker/data contracts, and test-architecture checks.
uv run --with 'fastmcp<4' python tests/run_tests.py fast

# Isolated vertical workflows across research, review, execution, reconciliation,
# notifications, diagnostics, dashboard projection, and the monitoring watchdog.
uv run --with 'fastmcp<4' python tests/run_tests.py scenario

# Required before release: fast + scenario + deep research-path coverage.
uv run --with 'fastmcp<4' python tests/run_tests.py full

# Raw-discovery cross-check; must report the same test count as `full`.
uv run --with 'fastmcp<4' python -m unittest discover -s tests -p 'test_*.py' -v
```

The normal tiers are deterministic and must not call live providers, brokers, or deployment services. External production-path smoke checks are separate, explicit, non-persisting release gates; a real paper-order canary is never part of the normal suite.

For behavior changes, first run the new focused regression test and observe the expected failure, then make it pass. During development run the affected module plus `fast` or `scenario`; before resuming automation run `full`, the raw-discovery cross-check, and any exact non-persisting external smoke required by the changed boundary.

Additional fixture checks remain available:

```bash
python3 alpha_radar.py --dry-run-fixture
python3 autotrader.py --dry-run-fixture
python3 candidate_outcomes.py --fixture fixtures/outcomes.json
python3 shadow_calibration.py
python3 public_dashboard.py
```

`autotrader.py --dry-run-fixture` must end with a blocker because autonomy is disabled and dry-run execution is forbidden.

Every deterministic rejection also appends a private, structured diagnostics row (`private/blocker_diagnostics.jsonl`; dry runs route to `test_artifacts/`) recording the measured values and configured threshold behind each reason — for example `spread_too_wide` stores bid, ask, midpoint, computed spread bps, quote feed, and `max_spread_bps`, so "how wide was the spread?" is answerable without exposing private detail publicly. The public dashboard publishes an allowlist-sanitized projection of these rows (measured + threshold only; identifiers, hashes, and any extra field are dropped) in its "Blocker details" activity column.

## Enabling

Do not set `enabled=true` until paper credentials, both model credentials, source verification, Alpaca readback, and the dashboard have all passed. Live brokerage is additionally hard-blocked by `broker_mode != "paper"`; changing that requires a code/config review and explicit user approval.
