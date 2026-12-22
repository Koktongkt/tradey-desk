"""Alert tiers and plain-English rendering for Tradey cron failure alerts.

Pure module (no I/O). The relay decides whether a non-zero cron exit pushes:

* ``gate``      a safety gate worked as designed (wide spread, reviewers held,
                earnings blackout ...). Never pushed; fully logged in the
                ledgers and watched by the weekly gate-pattern check.
* ``transient`` a research/data hiccup that usually clears on the next run.
                Pushed only when it persists: the 3rd consecutive failing run,
                then 6, 12, 24 ... (computed from decision_audit.jsonl).
* ``action``    anything else, including every unknown code. Always pushed,
                with a plain-English explanation and a next step.

Exit codes, Hermes run records, streak/incident state and the audit ledger
are untouched by tiering; only phone/Telegram delivery changes.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
AUDITED_KEYS = frozenset({"premarket", "radar", "autotrader"})
UNRECOGNIZED = "SYSTEM_FAILURE unrecognized_output (raw output withheld)"
NEUTRAL_TOKENS = frozenset({"broker_review"})  # stage prefix, not a reason
TRANSIENT_FIRST_ALERT = 3
# Once-a-day jobs: 3 in a row would be 3 trading days of silence.
TRANSIENT_FIRST_ALERT_BY_MODE = {"premarket": 1}
INTERMITTENT_WINDOW = 6
INTERMITTENT_MIN = 4
DROUGHT_MIN_SESSIONS = 2
DROUGHT_TODAY_COUNTS_AFTER = dt.time(11, 0)  # radar starts 10:00 ET

GATE_TOKENS = frozenset({
    # Quote / liquidity checks
    "spread_too_wide", "liquidity_failed", "stale_quote",
    "price_moved_since_delayed_quote", "delayed_quote_before_open",
    "limit_price_too_far_from_quote",
    # Reviewer judgment
    "consensus_hold", "model_disagreement", "low_confidence", "reviewer_veto",
    # Holdings, sizing and risk policy
    "position_already_held", "preexisting_position_conflict", "whole_share_unaffordable",
    "invalid_stop_or_target", "weak_reward_to_risk", "planned_risk_exceeded",
    "position_size_exceeded", "account_cap_exceeded", "insufficient_cash",
    "insufficient_buying_power", "daily_order_limit", "active_broker_order",
    "pending_entry_limit", "same_symbol_pending_entry", "pending_position_size_exceeded",
    "pending_planned_risk_exceeded", "price_below_minimum",
    # Instrument eligibility
    "fund_or_etn_forbidden", "otc_forbidden", "leveraged_or_inverse_etf_forbidden",
    "instrument_not_cash_equity",
    # Earnings and timing
    "near_term_earnings", "research_earnings_blackout", "earnings_blackout",
    "earnings_timestamp_unverified", "research_earnings_timestamp_unverified",
    "entry_placement_outside_session", "entry_deadline_passed",
    # Research qualification / freshness
    "stale_or_unverified_research", "no_candidate", "invalid_horizon",
    "horizon_session_mismatch", "unsupported_technical_setup", "candidate_failed_qualification",
    "research_catalyst_stale", "unchanged_opportunity", "research_policy_constraints_unmet",
})

TRANSIENT_TOKENS = frozenset({
    "research_scout_timeout", "research_scout_unavailable", "research_scout_parse_failure",
    "research_scout_schema_rejected", "research_source_freshness_insufficient",
    "research_source_retrieval_failed", "research_source_verification_failed",
    "research_focused_retrieval_timeout", "research_focused_retrieval_unavailable",
    "research_enrichment_timeout", "research_market_data_unavailable", "research_parse_failure",
    "research_synthesis_timeout", "research_synthesis_unavailable", "research_rescue_unavailable",
    "research_evidence_insufficient", "evidence_insufficient", "entry_state_busy", "entry_evidence_stale",
    "quote_timestamp_unknown", "technical_bars_unavailable", "entry_calendar_unavailable",
    # "No data" outcomes: a provider outage blocks every run, so they must not stay silent.
    "unknown_spread", "earnings_unknown",
})

# Radar qualification outcomes emitted by alpha_radar (not autotrader allowlist).
RADAR_QUALIFICATION_TOKENS = frozenset({"candidate_failed_qualification"})

_G = None  # gate/transient descriptions carry no "next step"
DESCRIPTIONS: dict[str, tuple[str, str | None]] = {
    # --- gate working --------------------------------------------------------
    "spread_too_wide": ("The quoted bid/ask spread was wider than the configured limit.", _G),
    "unknown_spread": ("No usable market price or spread for this stock.", _G),
    "liquidity_failed": ("Average daily volume is below the minimum liquidity limit.", _G),
    "stale_quote": ("The latest quote was too old to price an order safely.", _G),
    "price_moved_since_delayed_quote": ("The live price has moved too far from the 15-minute-old market quote.", _G),
    "delayed_quote_before_open": ("The 15-minute-old market quote was still from before the open.", _G),
    "limit_price_too_far_from_quote": ("The planned limit price moved too far from the live quote.", _G),
    "consensus_hold": ("Both reviewer models said HOLD, so no order was approved.", _G),
    "model_disagreement": ("The two reviewer models disagreed, so no order was approved.", _G),
    "low_confidence": ("Reviewer rubric scores were below the required confidence.", _G),
    "reviewer_veto": ("A reviewer raised a fatal flag, so no order was approved.", _G),
    "position_already_held": ("The desk already holds this stock.", _G),
    "preexisting_position_conflict": ("The account held this stock before the desk started; it is left alone.", _G),
    "whole_share_unaffordable": ("One whole share does not fit the position-size or risk limits.", _G),
    "invalid_stop_or_target": ("The derived stop/target levels were not valid for this price.", _G),
    "weak_reward_to_risk": ("Reward-to-risk was below the minimum.", _G),
    "planned_risk_exceeded": ("Planned loss at the stop exceeds the per-trade risk limit.", _G),
    "position_size_exceeded": ("The order would exceed the per-position size limit.", _G),
    "account_cap_exceeded": ("The order would exceed the desk's total exposure cap.", _G),
    "insufficient_cash": ("Not enough paper cash for this order.", _G),
    "insufficient_buying_power": ("Not enough paper buying power for this order.", _G),
    "daily_order_limit": ("Today's order limit was already reached.", _G),
    "active_broker_order": ("An open broker order already exists, so no new entry was placed.", _G),
    "pending_entry_limit": ("The maximum number of pending entry orders is already open.", _G),
    "same_symbol_pending_entry": ("An entry order for this stock is already pending.", _G),
    "pending_position_size_exceeded": ("With pending orders included, the position limit would be exceeded.", _G),
    "pending_planned_risk_exceeded": ("With pending orders included, the risk limit would be exceeded.", _G),
    "price_below_minimum": ("The share price is below the desk's minimum price.", _G),
    "fund_or_etn_forbidden": ("Funds/ETNs are not allowed on this desk.", _G),
    "otc_forbidden": ("OTC stocks are not allowed on this desk.", _G),
    "leveraged_or_inverse_etf_forbidden": ("Leveraged or inverse products are not allowed.", _G),
    "instrument_not_cash_equity": ("Only plain US stocks are allowed.", _G),
    "near_term_earnings": ("Earnings fall inside the holding period plus blackout buffer.", _G),
    "earnings_unknown": ("The next earnings date could not be verified, so entry is not allowed.", _G),
    "research_earnings_blackout": ("The candidate's earnings are inside the blackout window.", _G),
    "earnings_blackout": ("Earnings are inside the blackout window.", _G),
    "earnings_timestamp_unverified": ("The earnings date/time could not be verified.", _G),
    "research_earnings_timestamp_unverified": ("The candidate's earnings date/time could not be verified.", _G),
    "entry_placement_outside_session": ("The order would have been placed outside the trading session.", _G),
    "entry_deadline_passed": ("The entry deadline for this setup has passed.", _G),
    "stale_or_unverified_research": ("No fresh, verified research candidate was available for this cycle.", _G),
    "no_candidate": ("There is no research candidate yet.", _G),
    "invalid_horizon": ("The setup's planned holding period is not allowed.", _G),
    "horizon_session_mismatch": ("The planned holding period did not match the exchange calendar.", _G),
    "unsupported_technical_setup": ("The setup type is not supported for this horizon.", _G),
    "candidate_failed_qualification": ("The researched candidate failed the desk's qualification checks.", _G),
    "research_catalyst_stale": ("The catalyst is too old to act on.", _G),
    "unchanged_opportunity": ("This opportunity was already handled and nothing material changed.", _G),
    "research_policy_constraints_unmet": ("The candidate did not meet the research policy constraints.", _G),
    # --- transient -----------------------------------------------------------
    "research_scout_timeout": ("The research web scout ran out of time.", "If it keeps happening, check search-provider status."),
    "research_scout_unavailable": ("The research web scout could not run.", "Check the research model/provider."),
    "research_scout_parse_failure": ("The research scout returned output that could not be read.", _G),
    "research_scout_schema_rejected": ("The research scout's answer failed format validation.", _G),
    "research_source_freshness_insufficient": ("Research could not find recent enough sources.", _G),
    "research_source_retrieval_failed": ("Research source pages could not be fetched.", "Check extraction provider status."),
    "research_source_verification_failed": ("Research sources could not be verified.", _G),
    "research_focused_retrieval_timeout": ("Focused source retrieval timed out.", _G),
    "research_focused_retrieval_unavailable": ("Focused source retrieval was unavailable.", "Check extraction provider status."),
    "research_enrichment_timeout": ("Research enrichment (issuer/market data) timed out.", _G),
    "research_market_data_unavailable": ("Market data for research was unavailable.", "Check Massive/market-data status."),
    "research_parse_failure": ("The research answer could not be read.", _G),
    "research_synthesis_timeout": ("The research synthesis model timed out.", _G),
    "research_synthesis_unavailable": ("The research synthesis model was unavailable.", "Check the radar model login/status."),
    "research_rescue_unavailable": ("Evidence rescue retrieval was unavailable.", _G),
    "research_evidence_insufficient": ("Too few usable sources to judge a setup.", _G),
    "evidence_insufficient": ("Too few usable sources to judge a setup.", _G),
    "entry_state_busy": ("Another trading cycle was still running.", _G),
    "entry_evidence_stale": ("Broker evidence for the entry check was too old.", _G),
    "quote_timestamp_unknown": ("The broker quote had no usable timestamp.", _G),
    "technical_bars_unavailable": ("Daily price bars were unavailable.", "Check Massive/market-data status."),
    "entry_calendar_unavailable": ("The broker trading calendar was unavailable.", "Check Alpaca status."),
    # --- action needed -------------------------------------------------------
    "reviewer_unavailable": ("A reviewer model did not answer; trades need both reviewers, so nothing can be approved.",
                             "Check the Nous login and reviewer models (scripts/check_reviewer_readiness.py)."),
    "malformed_review": ("A reviewer returned an invalid review, so nothing was approved.",
                         "Check reviewer model output in the private reviewer diagnostics."),
    "proposal_hash_mismatch": ("A reviewer reviewed a different proposal than the one submitted.",
                               "Check reviewer model output in the private reviewer diagnostics."),
    "exit_stage": ("The mechanical exit stage (time-stop / earnings exits) failed.",
                   "Check open positions and pending exits in Alpaca paper."),
    "broker_mcp_failure": ("The desk could not talk to the broker (Alpaca paper).",
                           "Check the Alpaca MCP bridge and Alpaca status."),
    "broker_mcp_unavailable": ("Broker authentication failed (Alpaca paper).",
                               "Check the Alpaca paper API keys."),
    "broker_response_validation": ("The broker returned data the desk could not validate.",
                                   "Check Alpaca API changes; see the cron run details."),
    "kill_switch_active": ("The kill switch is on, so no new trades are placed.",
                           "Remove the KILL_SWITCH file when you want trading to resume."),
    "autonomy_disabled": ("Autonomous trading is disabled in the config.",
                          "Set enabled=true in autonomy_config.json when you want trading to resume."),
    "managed_reconciliation": ("Reconciliation of open positions and protective orders is blocked.",
                               "Run reconciliation maintenance and check stops/targets in Alpaca."),
    "pending_order_reconciliation": ("Pending broker orders could not be reconciled.",
                                     "Check open orders in Alpaca paper."),
    "managed_exit_reconciliation": ("Managed exits could not be reconciled.",
                                    "Check open positions and exits in Alpaca paper."),
    "opportunity_policy_state_unavailable": ("The opportunity policy state could not be read; new entries are paused.",
                                             "Check the private opportunity state files."),
    "research_persistence_failure": ("Research results could not be saved.",
                                     "Check disk space and the candidates ledger."),
    "dashboard_deploy_failed": ("The live dashboard deploy failed.", "Check the Vercel deployment."),
    "url_safety_compatibility_failed": ("The URL-safety check failed after a Hermes update; research extraction may be unsafe.",
                                        "Review the Hermes update before the next research run."),
    "reviewer_preflight_failed": ("The pre-open reviewer check failed.",
                                  "Fix the reviewer login/model before 09:30 ET."),
    "earnings_spending_state": ("Earnings-blackout bookkeeping could not be read.",
                                "Check the order ledger for malformed earnings rows."),
    "gate_pattern_check_failed": ("The weekly gate-pattern check could not run.", "See the cron run details."),
    "unlisted_blocker_reason": ("Blocked by a safety rule the alert system does not recognise yet.",
                                "Check the reason code below; it may need a description."),
    "scheduled_task": ("The job failed without a typed reason.", "Check the crash detail below and the cron run."),
    "unrecognized_output": ("The job failed and its output was withheld for safety.", "Check the cron run details."),
    # Unlisted entry-authority reasons that can surface via DETAIL lines.
    "candidate_not_durable": ("The research candidate was not fully saved, so it was skipped for safety.", _G),
    "candidate_binding_changed": ("The research candidate changed after it was bound, so it was skipped.", _G),
    "candidate_intake_untrusted": ("The research candidate failed intake verification.", _G),
    "candidate_state_unavailable": ("The research candidate state could not be read.", _G),
}

_TOKEN_SPLIT = re.compile(r"[:, ]")
_REASON = r"[a-z]+(?:_[a-z]+)+"
_EXC = r"(?:other|(?:[a-z_][a-z0-9_]*\.)*[A-Z][A-Za-z0-9]*(?:Error|Exception|Exit|Interrupt|Warning|Expired|Timeout))"
_FRAME = r"(?:external|[A-Za-z0-9_.-]{1,64}\.py:\d{1,7} [A-Za-z_<>][A-Za-z0-9_<>]{0,63})"
DETAIL_RE = re.compile(
    rf"DETAIL (?:reason (?P<reasons>{_REASON}(?:,{_REASON}){{0,7}})"
    rf"|crash (?P<exc>{_EXC}) (?P<frame>{_FRAME})"
    rf"|timeout (?P<timeout>\d{{1,5}}))"
)


def tokens(line: str | None) -> list[str]:
    if not line or " " not in line:
        return []
    return [t for t in _TOKEN_SPLIT.split(line.split(" ", 1)[1]) if t and t not in NEUTRAL_TOKENS]


def tier_for_tokens(toks: list[str]) -> str:
    if not toks or any(t not in GATE_TOKENS and t not in TRANSIENT_TOKENS for t in toks):
        return "action"
    return "gate" if all(t in GATE_TOKENS for t in toks) else "transient"


def classify(line: str | None, key: str) -> str:
    """Tier for a sanitized failure line (None = withheld output)."""
    if line is None or key not in AUDITED_KEYS or line.startswith("AUTH_FAILURE "):
        return "action"
    tier = tier_for_tokens(tokens(line))
    # Only an explicit BLOCKER can be a working safety gate.
    return "action" if tier == "gate" and not line.startswith("BLOCKER ") else tier


def transient_should_alert(count: int, mode: str = "") -> bool:
    first = TRANSIENT_FIRST_ALERT_BY_MODE.get(mode, TRANSIENT_FIRST_ALERT)
    if count < first or count % first:
        return False
    multiple = count // first
    return multiple & (multiple - 1) == 0


def _row_is_transient_failure(row: dict) -> bool:
    reason = row.get("reason")
    if row.get("decision") not in {"system_failure", "blocked", "failed"} or not isinstance(reason, str):
        return False
    return tier_for_tokens([t for t in re.split(r"[:,]", reason) if t and t not in NEUTRAL_TOKENS]) == "transient"


def intermittent_should_alert(rows: list[dict], mode: str) -> bool:
    """True exactly when >= 4 of the last 6 runs became transient failures (crossing only)."""
    runs = [r for r in rows if isinstance(r, dict) and r.get("mode") == mode and r.get("stage") != "schedule"]
    if not runs or not _row_is_transient_failure(runs[-1]):
        return False
    now = sum(_row_is_transient_failure(r) for r in runs[-INTERMITTENT_WINDOW:])
    before = sum(_row_is_transient_failure(r) for r in runs[-INTERMITTENT_WINDOW - 1:-1])
    return now >= INTERMITTENT_MIN and before < INTERMITTENT_MIN


def research_drought_sessions(newest: dict | None, now: dt.datetime) -> int | None:
    """Trading sessions since the newest research candidate, when >= 2 (else None)."""
    if not isinstance(newest, dict):
        return None
    researched = _when({"timestamp": newest.get("researched_at")})
    if researched is None:
        return None
    import market_calendar
    local_now = now.astimezone(ET)
    day, last = researched.astimezone(ET).date() + dt.timedelta(days=1), local_now.date()
    if local_now.time() < DROUGHT_TODAY_COUNTS_AFTER:
        last -= dt.timedelta(days=1)
    sessions = 0
    while day <= last:
        sessions += bool(market_calendar.is_trading_day(day))
        day += dt.timedelta(days=1)
    return sessions if sessions >= DROUGHT_MIN_SESSIONS else None


@dataclass(frozen=True)
class Streak:
    count: int
    since: dt.datetime


def _when(row: dict) -> dt.datetime | None:
    try:
        value = dt.datetime.fromisoformat(str(row.get("timestamp")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else None


def transient_streak(rows: list[dict], mode: str, run_started: dt.datetime) -> Streak | None:
    """Consecutive trailing transient failures for ``mode`` (schedule skips ignored).

    Returns None when the newest row for this mode is not from the current
    run, so the caller can fail safe and push.
    """
    relevant = [r for r in rows if isinstance(r, dict) and r.get("mode") == mode and r.get("stage") != "schedule"]
    if not relevant:
        return None
    newest = _when(relevant[-1])
    if newest is None or newest < run_started:
        return None
    count, since = 0, newest
    for row in reversed(relevant):
        if not _row_is_transient_failure(row):
            break
        when = _when(row)
        if when is None:
            break
        count, since = count + 1, when
    return Streak(count, since) if count else None


def parse_detail(stdout: str) -> tuple | None:
    """Strict DETAIL line that directly follows the first non-empty line."""
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    match = DETAIL_RE.fullmatch(lines[1])
    if not match:
        return None
    if match.group("reasons"):
        return ("reason", match.group("reasons").split(","))
    if match.group("exc"):
        return ("crash", match.group("exc"), match.group("frame"))
    return ("timeout", match.group("timeout"))


def _detail_lines(detail: tuple | None) -> list[str]:
    if not detail:
        return []
    if detail[0] == "reason":
        out = []
        for code in detail[1]:
            text = DESCRIPTIONS.get(code, (None, None))[0]
            out.append(f"Reason code: {code}" + (f" — {text}" if text else ""))
        return out
    if detail[0] == "crash":
        frame = detail[2]
        if frame == "external":
            return [f"Crash: {detail[1]} outside project code"]
        location, function = frame.split(" ", 1)
        return [f"Crash: {detail[1]} in {location} ({function})"]
    return [f"Timed out after {detail[1]}s"]


def render(label: str, job_id: str, returncode: int, line: str | None, tier: str,
           detail: tuple | None, streak: Streak | None, now: dt.datetime | None = None,
           intermittent: bool = False) -> tuple[str, str]:
    if intermittent:
        subject = f"⚠️ {label}: failing repeatedly ({INTERMITTENT_MIN}+ of last {INTERMITTENT_WINDOW} runs, exit {returncode})"
    elif tier == "transient" and streak:
        subject = f"⚠️ {label}: failing {streak.count} runs in a row (exit {returncode})"
    else:
        subject = f"⚠️ {label}: action needed (exit {returncode})"
    toks = tokens(line) if line else ["unrecognized_output"]
    body: list[str] = []
    seen_next: list[str] = []
    for token in toks[:3]:
        text, next_step = DESCRIPTIONS.get(token, (None, None))
        if text:
            body.append(text)
        if next_step and next_step not in seen_next:
            seen_next.append(next_step)
    if tier == "transient" and streak:
        since = streak.since.astimezone(ET)
        today = (now or dt.datetime.now(dt.timezone.utc)).astimezone(ET).date()
        stamp = f"{since:%H:%M}" if since.date() == today else f"{since:%a %b %d %H:%M}"
        body.append(f"Failing since {stamp} ET.")
    body.extend(_detail_lines(detail))
    body.extend(f"Next: {step}" for step in seen_next[:2])
    body.append(f"Code: {line or UNRECOGNIZED}")
    body.append(f"Details: hermes cron runs {job_id}")
    return subject, "\n".join(body)
