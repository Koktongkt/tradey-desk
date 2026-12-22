# Improvement backlog

Living list of improvement ideas for the research → review → trade pipeline.
Source: read-only desk review of 2026-12-21 (ledgers to that date), plus
follow-ups found while shipping the first items. Figures are snapshots with
the caveats noted; re-measure before acting on any of them.

Every item goes through the usual process: pause writers → tests first →
independent review → release. Items marked **decision** need the owner's
call before work starts (money, policy or trading behaviour).

## Shipped

| Item | Commit | Notes |
|---|---|---|
| Pre-open reviewer preflight (07:35 ET) | `8cd6a8e` | Catches reviewer auth/model outages before the open (Dec 14–16 outage cost ~3 sessions). |
| Holiday/half-day-aware schedule windows | `8cd6a8e` | Thanksgiving produced 19 `entry_calendar_unavailable` failures. Broker calendar stays authoritative. |
| Expose opaque `unspecified` failures | `8cd6a8e` | Typed private cycle-failure diagnostics; v3 entry-authority reasons allowlisted. |
| Tiered cron alerts | `9dea57e` | Gate / transient / action tiers; research-drought escalation; strict `DETAIL` line. 30-day replay: 458 failure exits → 90 pushes. |
| Private gate events | `9dea57e` | `private/gate_events.jsonl`: one row per block with candidate link and measured values. Plain owner-only file, never the SQLite journal. |
| Liquidity screen before research; volume limit 500k → 400k | this release | Was item 4. One daily whole-market table, 8 leads requested, best 5 tradeable kept. 30-day replay at 400k: 177 of 1,153 leads and 19 of 157 dossiers dropped; no run left with fewer than 2 leads. |
| Entry pricing: IEX trade + delayed consolidated spread | this release | Was item 2. Free on the current plan. 30-day replay: 22 of 23 volume-qualified dossiers that were spread-blocked and never reviewed get a usable price. |
| Weekly gate-pattern check (Fri 17:45 ET) | `9dea57e` | Silent unless a gate pattern recurs: share ≥40%, repeat symbol, per-stock counterfactual vs untraded baseline. |

## Open — ranked by expected impact

### 1. Offline study of stop/exit design
- **Why:** 16 of 20 closed paper trades exited at the protective stop (avg −6.3%).
  Win rate 20% vs ~35% needed at ~1.8–2.0 reward/risk. 7 of the 16 stopped names
  were above entry 5 sessions later. n=20, p≈0.12: suggestive, not proof.
- **Current:** stops at 1.25×ATR (momentum) / 1.5×ATR (swing), set right after the
  catalyst, when intraday ranges are widest.
- **Do:** replay all qualified dossiers (~354) on daily and intraday bars with planned
  risk held constant at $40 (a wider stop means fewer shares, not more risk). Compare:
  2–2.5×ATR, daily-close-triggered stops, time-stop only, next-day pullback entry.
  Pre-register the metric before running.
- **Type:** analysis only. Any policy change is a **decision**.

### 2. Exit quotes still come from IEX — **decision**
- **Why:** entries now use the latest IEX trade plus the delayed consolidated spread
  (shipped); mechanical exits still read the IEX bid/ask, which is often far from the
  market. `exit_quote_unusable` deferred 4 exits in 30 days.
- **Do:** measure IEX bid error at past exit moments first, then decide whether to reuse
  `entry_quote` for exits.

### 3. Give reviewers the inputs their rubric scores
- **Why:** market regime, fundamental trajectory and valuation carry 25% (short) / 40%
  (swing) of rubric weight, but no deterministic input exists for them. ~70 "missing
  evidence" fatal flags across 155 reviews; "regime missing" alone in six spellings.
- **Do:** a compact deterministic context block: SPY and sector trend, VIX (FRED);
  revenue growth and margins (SEC XBRL); one valuation multiple; catalyst-day
  relative volume. Or re-weight the rubric. Either way, normalise flags to a fixed
  code list.
- **Keep:** the dual-model consensus rule and confidence threshold unchanged.

### 4. Skip cash-merger targets before research
- **Why:** upside is capped by the deal price. Left over from the liquidity screen
  (shipped); frequency not yet measured.
- **Do:** count merger targets among past leads first; add a check only if it is material.

### 5. Research system failures (~21% of meaningful radar fires)
- **Why:** mainly `research_source_freshness_insufficient` (21) and discovery hitting
  its 165 s cap (18, ~8% of discovery runs). These also cause the knock-on
  `stale_or_unverified_research` blocks (72 in 30 days).
- **Do:** run the existing research forensics on these first; only then consider
  budget or source changes. Act only on multi-day ledger patterns, not single fires.

## Follow-ups from the alert-tiers release (small)

- **`research_acceptable` type guard.** A fresh candidate with a non-list `sources`
  raises `TypeError` (exit 1 instead of a clean block). Fails safe, with no order path,
  and is effectively unreachable: radar rejects non-list sources before saving, and
  the dossier hash is checked. Trading code: bundle a one-line type check (with tests)
  into the next autotrader change. Low priority.
- **Drought marker timing.** The once-per-day "no fresh research" marker is written
  before delivery; a failed push loses that day's alert. Write it after a successful send.
- **Drought message wording.** It points at the radar job even when the radar runs fine
  but nothing qualifies. Mention both causes.
- **Intermittent-rule hysteresis.** A repeating fail-fail-fail-pass-pass pattern
  re-crosses ~every 5 runs. Minor: the streak rule already alerts there.
- **Weekly check coverage:**
  - The share-rule denominator counts candidates the autotrader never evaluated, so shares are understated.
  - Radar-stage gate blocks (e.g. `candidate_failed_qualification`) are not in gate events yet.
  - The same stock can appear in both the blocked group and the baseline.

## Follow-ups from the entry-pricing release (small, non-blocking)

- **Older tests still use the retired feed.** `test_safety` and `test_opportunity_execution`
  configure `alpaca_iex`, so they exercise the legacy quote branch. Move them to the entry feed.
- **Old trade reported as a sizing failure.** Sizing runs before the 120 s age check, so a
  quiet, high-priced stock can be logged as `whole_share_unaffordable` instead of
  `stale_quote`. It still blocks, with no review paid.

## Follow-ups from the liquidity-screen release (small, non-blocking)

- **Table with missing sessions.** Up to 6 absent sessions still count as ready; if one
  held a volume spike, a lead the autotrader would pass can be dropped until the next refresh.
- **Split plus a rise on the same day.** Older volume is scaled by the price fall, not the
  true split ratio, so a stock just above the limit can be dropped after a split.
- **Unusual file damage.** Deeply nested JSON or huge integers escape the damaged-file
  handling (`RecursionError` / `OverflowError`). Atomic writes make this very unlikely.
- **Partial search, all leads dropped.** Reported as a healthy "no fresh setup" instead of
  an incomplete search. The private run file still records both facts.

## Findings that argue against a change

- **Reviewer split vs consensus:** the raw pooled figure (+3.5% at 5 sessions for
  split verdicts, n=58) did not survive per-stock averaging (t≈1.3) and a baseline
  (other untraded candidates also beat SPY). Not evidence to loosen consensus.
- **Leave alone:** consensus rule, confidence threshold, reuse-first logic (136 reuses
  saved model calls), sizing caps.

## Signal-quality snapshot (for context)

From `candidate_outcomes`: 282 symbol-days since September; close-to-close from research
time, not executable fills; windows overlap.
- All qualified candidates: +1.85% mean excess vs SPY at 5 sessions, 55% hit rate; fades
  to ~0 by 10 sessions.
- By reviewer verdict at 5 sessions: both approve +4.7%, split +3.5%, both hold +0.4%.
- Funnel (30 days to 2026-12-21): 147 qualified dossiers → 8 orders → 4 fills.
  Lifetime closed paper trades: 4 wins / 16 losses, −$183.
