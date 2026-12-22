#!/usr/bin/env python3
"""Weekly gate-pattern check (monitoring only).

Safety gates that work as designed are not pushed to the phone. This check
looks back over the private gate ledgers and reports only when a gate shows
a *recurring* pattern worth a human review:

1. share          one gate blocks >= 40% of qualified research candidates over
                  the last 10 sessions (needs >= 10 candidates);
2. repeat_symbol  the same stock is blocked by the same gate on >= 3 separate
                  research candidates in the last 10 sessions (wasted research);
3. counterfactual candidates a gate blocked went on to beat SPY by >= +2.0%
                  on average 5 sessions later, with n >= 10 and t >= 2.0
                  (last 60 sessions; untraded candidates only).

Read-only over JSONL projections; never changes config, gates or orders.
``--scheduled``: silent when nothing fires, otherwise a plain-English report
on stdout (exit 0, delivered by the scheduler); one typed SYSTEM_FAILURE line
(exit 3) if the check itself cannot run.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo("America/New_York")

SHARE_WINDOW_SESSIONS = 10
SHARE_MIN_QUALIFIED = 10
SHARE_THRESHOLD = 0.40
REPEAT_MIN_CANDIDATES = 3
OUTCOME_WINDOW_SESSIONS = 60
OUTCOME_HORIZON = 5
OUTCOME_MIN_SYMBOLS = 10
OUTCOME_MIN_BASELINE = 10
OUTCOME_MIN_MEAN_PCT = 2.0
OUTCOME_MIN_EDGE_PCT = 1.5
OUTCOME_MIN_T = 2.0
SYMBOL_RE = re.compile(r"[A-Z][A-Z.]{0,5}")
LEGACY_LINK_MAX_AGE = dt.timedelta(days=1)
# Cadence/state outcomes, not per-candidate safety judgments.
EXCLUDED_REASONS = frozenset({"stale_or_unverified_research", "no_candidate"})
PRIMARY_MEASURE = {
    "spread_too_wide": ("spread_bps", "{:,.0f} bps"),
    "liquidity_failed": ("average_volume", "{:,.0f} shares/day"),
    "stale_quote": ("quote_age_seconds", "{:,.0f}s"),
    "price_moved_since_delayed_quote": ("delayed_move_bps", "{:,.0f} bps"),
    "limit_price_too_far_from_quote": ("deviation_bps", "{:,.0f} bps"),
    "near_term_earnings": ("earnings_sessions_away", "{:,.0f} sessions"),
}


@dataclass(frozen=True)
class Event:
    candidate: str
    symbol: str
    reason: str
    at: dt.datetime
    measured: dict


@dataclass(frozen=True)
class Finding:
    kind: str
    reason: str
    text: str
    symbol: str | None = None


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                out.append(value)
    return out


def _time(value: Any) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _gate_reasons() -> frozenset[str]:
    import alert_policy
    return alert_policy.GATE_TOKENS - EXCLUDED_REASONS


def _reasons(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    out = []
    for item in items:
        if isinstance(item, str):
            out.extend(part for part in item.replace(":", ",").split(",") if part)
    return out


def _candidates(root: Path) -> dict[str, dict]:
    """Canonical key (candidate_id, else dossier_hash) -> candidate facts."""
    out: dict[str, dict] = {}
    for row in _rows(root / "candidates.jsonl"):
        key = row.get("candidate_id") or row.get("dossier_hash")
        at = _time(row.get("researched_at"))
        symbol = row.get("symbol")
        if isinstance(key, str) and at and isinstance(symbol, str) and SYMBOL_RE.fullmatch(symbol.upper()):
            out.setdefault(key, {"key": key, "symbol": symbol.upper(), "at": at,
                                 "dossier": row.get("dossier_hash")})
    return out


def load_gate_events(root: Path) -> list[Event]:
    """Gate events linked to a research candidate, deduped per (candidate, reason).

    Sources: private/gate_events.jsonl (linked at write time), plus legacy
    history from private/blocker_diagnostics.jsonl (symbol + time linked to the
    latest prior candidate for that symbol within a day) and rejected
    order-ledger rows (candidate_id).
    """
    gates = _gate_reasons()
    candidates = _candidates(root)
    by_dossier = {c["dossier"]: c for c in candidates.values() if isinstance(c.get("dossier"), str)}
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for cand in candidates.values():
        by_symbol[cand["symbol"]].append(cand)
    for items in by_symbol.values():
        items.sort(key=lambda c: c["at"])
    found: dict[tuple[str, str], Event] = {}

    def add(cand: dict | None, reasons: list[str], at: dt.datetime | None, measured: Any) -> None:
        if cand is None or at is None:
            return
        for reason in reasons:
            if reason not in gates or (cand["key"], reason) in found:
                continue
            detail = measured.get(reason, measured) if isinstance(measured, dict) else {}
            found[(cand["key"], reason)] = Event(cand["key"], cand["symbol"], reason, at,
                                                 detail if isinstance(detail, dict) else {})

    gate_rows = _rows(root / "private" / "gate_events.jsonl")
    for row in gate_rows:
        cand = candidates.get(row.get("candidate_id")) or by_dossier.get(row.get("dossier_hash"))
        add(cand, _reasons(row.get("reasons")), _time(row.get("timestamp")), row.get("measured") or {})
    for row in _rows(root / "order_ledger.jsonl"):
        if row.get("status") == "rejected":
            add(candidates.get(row.get("candidate_id")), _reasons(row.get("reason")),
                _time(row.get("timestamp")), {})
    # Symbol-linked legacy rows only cover history before gate_events existed;
    # afterwards they duplicate exactly-linked rows (and could pick a sibling candidate).
    starts = [t for t in (_time(r.get("timestamp")) for r in gate_rows) if t]
    cutoff = min(starts) if starts else None
    for row in _rows(root / "private" / "blocker_diagnostics.jsonl"):
        at, symbol = _time(row.get("timestamp")), row.get("symbol")
        if at is None or not isinstance(symbol, str) or (cutoff and at >= cutoff):
            continue
        prior = [c for c in by_symbol.get(symbol.upper(), []) if c["at"] <= at <= c["at"] + LEGACY_LINK_MAX_AGE]
        add(prior[-1] if prior else None, _reasons(row.get("reason")), at, row.get("measured") or {})
    return list(found.values())


def session_window(today: dt.date, sessions: int) -> list[dt.date]:
    import market_calendar
    days, day = [], today
    while len(days) < sessions:
        if market_calendar.is_trading_day(day):
            days.append(day)
        day -= dt.timedelta(days=1)
    return sorted(days)


def _describe(reason: str) -> str:
    import alert_policy
    return alert_policy.DESCRIPTIONS.get(reason, ("", None))[0]


def _median_note(reason: str, events: list[Event]) -> str:
    spec = PRIMARY_MEASURE.get(reason)
    if not spec:
        return ""
    key, fmt = spec
    values = [e.measured.get(key) for e in events]
    values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)]
    if not values:
        return ""
    return f" Measured median: {fmt.format(statistics.median(values))} (n={len(values)})."


def find_patterns(root: Path, today: dt.date) -> list[Finding]:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError("desk root missing")
    candidates = _candidates(root)
    events = load_gate_events(root)
    findings: list[Finding] = []

    share_days = set(session_window(today, SHARE_WINDOW_SESSIONS))
    recent = {k for k, c in candidates.items() if c["at"].astimezone(ET).date() in share_days}
    by_reason: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        if event.candidate in recent:
            by_reason[event.reason].append(event)
    if len(recent) >= SHARE_MIN_QUALIFIED:
        for reason, items in sorted(by_reason.items()):
            share = len({e.candidate for e in items}) / len(recent)
            if share >= SHARE_THRESHOLD:
                blocked = len({e.candidate for e in items})
                findings.append(Finding("share", reason,
                    f"{reason} blocked {blocked} of {len(recent)} qualified candidates ({share:.0%}) "
                    f"in the last {SHARE_WINDOW_SESSIONS} sessions. {_describe(reason)}" + _median_note(reason, items)))
    repeats: dict[tuple[str, str], set[str]] = defaultdict(set)
    for reason, items in by_reason.items():
        for event in items:
            repeats[(event.symbol, reason)].add(event.candidate)
    for (symbol, reason), keys in sorted(repeats.items()):
        if len(keys) >= REPEAT_MIN_CANDIDATES:
            findings.append(Finding("repeat_symbol", reason,
                f"{symbol} was blocked by {reason} on {len(keys)} separate research candidates in the last "
                f"{SHARE_WINDOW_SESSIONS} sessions — research keeps picking a stock this gate rejects.", symbol))

    outcome_days = set(session_window(today, OUTCOME_WINDOW_SESSIONS))
    outcomes: dict[str, dict] = {}
    for row in _rows(root / "candidate_outcomes.jsonl"):
        if isinstance(row.get("candidate_id"), str):
            outcomes[row["candidate_id"]] = row
    field = f"excess_{OUTCOME_HORIZON}s_pct"
    untraded: dict[str, tuple[str, float]] = {}  # candidate -> (symbol, excess)
    for key, outcome in outcomes.items():
        cand = candidates.get(key)
        value = outcome.get(field)
        if (cand and outcome.get("traded") is False and cand["at"].astimezone(ET).date() in outcome_days
                and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)):
            untraded[key] = (cand["symbol"], float(value))
    blocked_by: dict[str, set[str]] = defaultdict(set)
    for event in events:
        if event.candidate in untraded:
            blocked_by[event.reason].add(event.candidate)

    def symbol_means(keys) -> list[float]:
        per: dict[str, list[float]] = defaultdict(list)
        for key in keys:
            symbol, value = untraded[key]
            per[symbol].append(value)
        return [statistics.mean(v) for v in per.values()]  # one observation per stock

    for reason, keys in sorted(blocked_by.items()):
        blocked = symbol_means(keys)
        baseline = symbol_means(set(untraded) - keys)
        if len(blocked) < OUTCOME_MIN_SYMBOLS or len(baseline) < OUTCOME_MIN_BASELINE:
            continue
        mean_b, mean_0 = statistics.mean(blocked), statistics.mean(baseline)
        se = math.sqrt(statistics.variance(blocked) / len(blocked) + statistics.variance(baseline) / len(baseline))
        t = (mean_b - mean_0) / se if se > 0 else math.inf
        if mean_b >= OUTCOME_MIN_MEAN_PCT and mean_b - mean_0 >= OUTCOME_MIN_EDGE_PCT and t >= OUTCOME_MIN_T:
            hit = sum(v > 0 for v in blocked) / len(blocked)
            findings.append(Finding("counterfactual", reason,
                f"Stocks blocked by {reason} ({len(blocked)} stocks, last {OUTCOME_WINDOW_SESSIONS} sessions) went on "
                f"to beat SPY by {mean_b:+.1f}% on average {OUTCOME_HORIZON} sessions later, vs a baseline "
                f"{mean_0:+.1f}% for other untraded candidates (t={min(t, 99):.1f}, hit rate {hit:.0%}). "
                "This gate may be costing returns — worth a review."))
    return findings


def report(findings: list[Finding], today: dt.date) -> str:
    days = session_window(today, SHARE_WINDOW_SESSIONS)
    lines = [f"Tradey weekly gate check ({days[0]:%b %d} – {days[-1]:%b %d})",
             "Monitoring only — no settings were changed. These gates worked as designed; "
             "this flags patterns that may deserve a review."]
    lines += [f"• {finding.text}" for finding in findings]
    lines.append("Evidence: private gate ledgers and candidate outcomes. Reply in chat to dig in.")
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, root: Path | None = None, today: dt.date | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    scheduled = "--scheduled" in argv
    today = today or dt.datetime.now(ET).date()
    try:
        findings = find_patterns(root or ROOT, today)
    except Exception:
        print("SYSTEM_FAILURE gate_pattern_check_failed")
        return 3
    if not scheduled:
        print(json.dumps([finding.__dict__ for finding in findings], indent=1))
        return 0
    if findings:
        print(report(findings, today))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
