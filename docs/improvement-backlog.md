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
| Liquidity screen before research; volume limit 500k → 400k | `2f04272` | Was item 4. One daily whole-market table, 8 leads requested, best 5 tradeable kept. 30-day replay at 400k: 177 of 1,153 leads and 19 of 157 dossiers dropped; no run left with fewer than 2 leads. |
| Entry pricing: IEX trade + delayed consolidated spread | `304c370` | Was item 2. Free on the current plan. 30-day replay: 22 of 23 volume-qualified dossiers that were spread-blocked and never reviewed get a usable price. |
| Exit pricing and exit clock fix | `738d0f7` | Was item 2. Quote age was measured from the cycle start, about 7 s before the quote was read, so live quotes were refused as future-dated (ZETA, 2026-12-18, twice). Replay of 330 past exit moments with that delay: 38% would have been accepted. Bids now come from the IEX trade less half the consolidated spread: 94% of 783 moments sell versus 75% for the IEX bid without the delay. |
| Weekly gate-pattern check (Fri 17:45 ET) | `9dea57e` | Silent unless a gate pattern recurs: share ≥40%, repeat symbol, per-stock counterfactual vs untraded baseline. |

## Open — ranked by expected impact

### 1. Stop/exit study — done 2026-12-22, no rule change
- **Result:** none of 8 alternatives passed the pre-registered test. Keep current stops,
  targets and holding periods. Details: [exit-study-2026-12-22.md](exit-study-2026-12-22.md).
- **Shadow-track only:** 2.5×ATR stop with a 5-session limit (+$3.07 per idea vs current
  rules, Holm p 0.24). Re-test on ideas dated after 2026-12-07 only, same script and rules.
- **Entry-delay study, also done:** the move before the desk can buy is an overnight gap, not
  desk delay, so no speed change. Details:
  [entry-delay-study-2026-12-22.md](entry-delay-study-2026-12-22.md).
- **Main open problem:** from a buyable price, past ideas beat SPY by only +0.3% over 5
  sessions, 95% CI −0.8% to +1.5% (225 ideas). No edge is demonstrated. (+0.8%, quoted
  earlier the same day, counted two winners twice.)
- **Scorecard fixed (`bdf4a92`):** `candidate_outcomes` now starts at the first price the
  desk could have bought at. See the README section "Candidate outcomes". Left from review: on a
  rate limit, wait before reading symbols one by one (today the job fails loudly and runs again);
  3 permanently unscorable ideas in one week would repeat the alert for up to 4 trading nights;
  a stock dividend of 4% or less is treated as a price correction, so that idea's return is off.

### 2. Quiet stocks at exit time
- **Why:** after the exit-pricing release about 6% of past exit moments still have no usable
  price, nearly all because IEX had no trade in the last 2 minutes (GEO, 2026-12-17 09:58).
- **Now:** the exit waits for the next cycle and the stop stays live.
- **Do:** read the saved quotes in `private/exit_decisions.jsonl` after a few weeks of real
  exits. Only then consider an older trade or another source for the last slot of the day.
- **Optional hardening (review notes, not blocking):** defer one symbol if `_sell_quote` ever
  raises, and refuse a reprice in the last few seconds before the close.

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

From `candidate_outcomes`: 282 symbol-days since September; windows overlap. **These figures
start from the previous close, so they include moves the desk could not buy** (see item 1).
The ledger now holds buyable-price scores; redo any comparison on those before relying on it.
- All qualified candidates: +1.85% mean excess vs SPY at 5 sessions, 55% hit rate; fades
  to ~0 by 10 sessions.
- By reviewer verdict at 5 sessions: both approve +4.7%, split +3.5%, both hold +0.4%.
- Funnel (30 days to 2026-12-21): 147 qualified dossiers → 8 orders → 4 fills.
  Lifetime closed paper trades to 2026-12-21: 27 closed, 8 wins / 19 losses, −$45.23
  (19 stops, 6 targets, 2 time exits). An earlier version said 20 closed, 4 wins, −$183; it
  missed the six September entries and the ZETA exit.
