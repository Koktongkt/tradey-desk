"""Deterministic NYSE regular-session calendar for scheduler windows.

Scope: this module only *narrows* when scheduled jobs start (holidays and
13:00 early closes). It never authorizes trading: the autotrader's broker
calendar gates (``entry_calendar_*``, ``entry_placement_outside_session``)
remain authoritative. Unscheduled closures (e.g. national days of mourning)
are intentionally not modelled; the broker gates still fail closed on them.

Rules verified against the Alpaca market calendar for 2027-2028 (2026-12-21)
and the published 2026 NYSE schedule.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

REGULAR_CLOSE = dt.time(16, 0)
EARLY_CLOSE = dt.time(13, 0)


def _easter(year: int) -> dt.date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return dt.date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> dt.date:
    last = dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: dt.date) -> dt.date:
    """Saturday holidays close the prior Friday; Sunday holidays the next Monday."""
    if day.weekday() == 5:
        return day - dt.timedelta(days=1)
    if day.weekday() == 6:
        return day + dt.timedelta(days=1)
    return day


@lru_cache(maxsize=64)
def holidays(year: int) -> frozenset[dt.date]:
    days = set()
    new_year = dt.date(year, 1, 1)
    if new_year.weekday() != 5:  # NYSE does not close the prior Dec 31 for a Saturday New Year
        days.add(_observed(new_year))
    days.add(_nth_weekday(year, 1, 0, 3))            # Martin Luther King Jr. Day
    days.add(_nth_weekday(year, 2, 0, 3))            # Washington's Birthday
    days.add(_easter(year) - dt.timedelta(days=2))   # Good Friday
    days.add(_last_weekday(year, 5, 0))              # Memorial Day
    if year >= 2022:
        days.add(_observed(dt.date(year, 6, 19)))    # Juneteenth
    days.add(_observed(dt.date(year, 7, 4)))         # Independence Day
    days.add(_nth_weekday(year, 9, 0, 1))            # Labor Day
    days.add(_nth_weekday(year, 11, 3, 4))           # Thanksgiving
    days.add(_observed(dt.date(year, 12, 25)))       # Christmas
    return frozenset(d for d in days if d.year == year)


@lru_cache(maxsize=64)
def early_closes(year: int) -> frozenset[dt.date]:
    days = {_nth_weekday(year, 11, 3, 4) + dt.timedelta(days=1)}  # day after Thanksgiving
    for candidate in (dt.date(year, 7, 3), dt.date(year, 12, 24)):
        if candidate.weekday() <= 3:  # Monday-Thursday only
            days.add(candidate)
    return frozenset(d for d in days if d not in holidays(year))


def is_trading_day(day: dt.date) -> bool:
    return day.weekday() < 5 and day not in holidays(day.year)


def regular_close(day: dt.date) -> dt.time | None:
    """Regular-session close in exchange local time, or None when closed."""
    if not is_trading_day(day):
        return None
    return EARLY_CLOSE if day in early_closes(day.year) else REGULAR_CLOSE
