"""Pure mechanical exit policy (Phase 1: time stop, earnings protection).

No I/O. Sessions use the ``entry_expiry.sessions`` shape:
``(iso_date, open_utc, close_utc)`` with aware datetimes.

Earnings sources publish dates without a session time. A confirmed report
dated *today* is therefore treated as imminent while the session is open,
which is conservative: a same-day pre-open report has already happened and
the exit then only follows the news.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Sequence
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
Session = tuple[str, dt.datetime, dt.datetime]
Cycle = Literal["close_22", "close_2", "morning"]
SLOT_WINDOW = dt.timedelta(minutes=5)
MORNING = dt.time(9, 58)
CLOSE_CYCLES = ("close_22", "close_2")


@dataclass(frozen=True)
class Position:
    position_id: str
    symbol: str
    entry_session: dt.date
    holding_sessions: int | None
    planned_exit_at: dt.datetime | None
    quantity: Decimal
    stop: Decimal
    target: Decimal


@dataclass(frozen=True)
class EarningsFacts:
    confirmed_date: dt.date | None
    estimated_date: dt.date | None
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    position_id: str
    symbol: str
    trigger: Literal["time_stop", "earnings_protection"] | None
    due_session: dt.date | None
    alerts: tuple[str, ...]


def _aware(value: dt.datetime) -> dt.datetime:
    if not isinstance(value, dt.datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("exit_policy_naive_datetime")
    return value


def _dates(sessions: Sequence[Session]) -> list[dt.date]:
    return [dt.date.fromisoformat(row[0]) for row in sessions]


def last_planned_session(position: Position, sessions: Sequence[Session]) -> tuple[dt.date | None, tuple[str, ...]]:
    alerts: list[str] = []
    counted = None
    holding = position.holding_sessions
    if isinstance(holding, int) and not isinstance(holding, bool) and holding >= 1:
        dates = _dates(sessions)
        if dates and dates[0] <= position.entry_session:
            held = [d for d in dates if d >= position.entry_session]
            if len(held) >= holding and held[0] == position.entry_session:
                counted = held[holding - 1]
        if counted is None:
            alerts.append("horizon_calendar_short")
    planned = None
    if position.planned_exit_at is not None:
        planned = _aware(position.planned_exit_at).astimezone(ET).date()
    if counted is None and planned is None:
        return None, ("horizon_unknown",)
    if counted is not None and planned is not None and counted != planned:
        alerts.append("horizon_disagreement")
    candidates = [d for d in (counted, planned) if d is not None]
    return min(candidates), tuple(alerts)


def _today(now: dt.datetime, sessions: Sequence[Session]) -> Session | None:
    day = now.astimezone(ET).date().isoformat()
    for row in sessions:
        if row[0] == day:
            return row
    return None


def exit_cycle(now: dt.datetime, sessions: Sequence[Session]) -> Cycle | None:
    now = _aware(now).replace(second=0, microsecond=0)
    row = _today(now, sessions)
    if row is None:
        return None
    _, opened, closed = row
    if not opened <= now < closed:
        return None
    for name, minutes in (("close_22", 22), ("close_2", 2)):
        slot = closed - dt.timedelta(minutes=minutes)
        if slot <= now < slot + SLOT_WINDOW:
            return name  # type: ignore[return-value]
    local = now.astimezone(ET)
    morning = dt.datetime.combine(local.date(), MORNING, ET)
    if morning <= local < morning + SLOT_WINDOW:
        return "morning"
    return None


def _next_session(today: dt.date, sessions: Sequence[Session]) -> dt.date | None:
    later = [d for d in _dates(sessions) if d > today]
    return later[0] if later else None


def decide(position: Position, earnings: EarningsFacts | None, now: dt.datetime,
           sessions: Sequence[Session]) -> Decision:
    cycle = exit_cycle(now, sessions)
    if cycle is None:
        return Decision(position.position_id, position.symbol, None, None, ())
    today = now.astimezone(ET).date()
    nxt = _next_session(today, sessions)
    alerts: list[str] = []
    last, horizon_alerts = last_planned_session(position, sessions)
    alerts.extend(horizon_alerts)
    time_due = last is not None and (last < today or (last == today and cycle in CLOSE_CYCLES))
    earnings_due = False
    if earnings is not None:
        alerts.extend(earnings.reasons)
        confirmed = earnings.confirmed_date
        if confirmed == today:
            earnings_due = True
        elif confirmed is not None and nxt is not None and today < confirmed <= nxt and cycle in CLOSE_CYCLES:
            earnings_due = True
        estimated = earnings.estimated_date
        if not earnings_due and confirmed is None and estimated is not None and nxt is not None \
                and today <= estimated <= nxt:
            alerts.append("earnings_estimated_imminent")
    trigger = None
    if earnings_due:
        trigger = "earnings_protection"
        if time_due:
            alerts.append("horizon_due")
    elif time_due:
        trigger = "time_stop"
    # Alert-only findings are reported once per session, at the close-22 cycle.
    shown = tuple(dict.fromkeys(alerts)) if cycle == "close_22" else ()
    return Decision(position.position_id, position.symbol, trigger, today if trigger else None, shown)


def is_stuck(first_submitted: dt.date, today: dt.date, sessions: Sequence[Session]) -> bool:
    return sum(1 for d in _dates(sessions) if first_submitted < d <= today) >= 3
