"""Deterministic validation of model-proposed thesis criteria (monitoring only).

Research synthesis may propose `thesis_criteria`. This module turns a valid
proposal into the structured fields the watchdog thesis lane consumes
(assumptions, breakers, kpis, risks, event_date). It is all-or-nothing, never
raises and never rejects a candidate: an absent or invalid proposal only
records `thesis_criteria_status`, so compliance can be measured before any
trading gate is ever considered. Reviewers never receive these fields.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

MONITORING_FIELDS = ('assumptions', 'breakers', 'kpis', 'risks', 'event_date', 'thesis_criteria_status')
OPERATORS = ('<', '<=', '>', '>=', '==')
ID = re.compile(r'[a-z][a-z0-9_]{0,15}')
METRIC = re.compile(r'[a-z][a-z0-9_]{1,47}')
NEW_YORK = ZoneInfo('America/New_York')


class _Invalid(ValueError):
    pass


def _threshold(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise _Invalid('invalid_threshold')
    if isinstance(value, float) and not math.isfinite(value):
        raise _Invalid('invalid_threshold')
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise _Invalid('invalid_threshold') from None
    if not number.is_finite():
        raise _Invalid('invalid_threshold')
    return str(value).strip() if isinstance(value, str) else str(value)


def _criteria(rows, reason):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 5:
        raise _Invalid(reason)
    result = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or not ID.fullmatch(row['id'])
                or not isinstance(row.get('metric'), str) or not METRIC.fullmatch(row['metric'])
                or row.get('operator') not in OPERATORS):
            raise _Invalid(reason)
        result.append(dict(id=row['id'], metric=row['metric'], operator=row['operator'],
                           threshold=_threshold(row.get('threshold'))))
    return result


def _texts(rows, reason):
    if (not isinstance(rows, list) or not 1 <= len(rows) <= 5
            or any(not isinstance(x, str) or not x.strip() or len(x) > 300 for x in rows)):
        raise _Invalid(reason)
    return [x.strip() for x in rows]


def _research_date(researched_at) -> dt.date:
    when = dt.datetime.fromisoformat(str(researched_at).replace('Z', '+00:00'))
    if when.tzinfo is None:
        raise _Invalid('researched_at_unknown')
    return when.astimezone(NEW_YORK).date()


def normalize(raw, researched_at) -> dict:
    """Return monitoring fields plus thesis_criteria_status; never raises."""
    if raw is None:
        return dict(thesis_criteria_status='missing')
    try:
        if not isinstance(raw, dict):
            raise _Invalid('invalid_shape')
        assumptions = _criteria(raw.get('assumptions'), 'invalid_assumptions')
        breakers = _criteria(raw.get('breakers'), 'invalid_breakers')
        ids = [row['id'] for row in assumptions + breakers]
        if len(ids) != len(set(ids)):
            raise _Invalid('duplicate_criterion_ids')
        kpis, risks = _texts(raw.get('kpis'), 'invalid_kpis'), _texts(raw.get('risks'), 'invalid_risks')
        event = raw.get('catalyst_event')
        if (not isinstance(event, dict) or not isinstance(event.get('date'), str)
                or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', event['date'])):
            raise _Invalid('invalid_catalyst_date')
        try:
            event_date = dt.date.fromisoformat(event['date'])
        except ValueError:
            raise _Invalid('invalid_catalyst_date') from None
        if not isinstance(event.get('description'), str) or not event['description'].strip():
            raise _Invalid('invalid_catalyst_date')
        today = _research_date(researched_at)
        # A past trigger already reported in evidence or a scheduled upcoming
        # event; the label must agree with the research date, never guessed.
        if ((event.get('timing') == 'past' and event_date > today)
                or (event.get('timing') == 'upcoming' and event_date < today)
                or event.get('timing') not in ('past', 'upcoming')):
            raise _Invalid('catalyst_timing_inconsistent')
    except _Invalid as error:
        return dict(thesis_criteria_status=str(error))
    except (TypeError, ValueError, AttributeError):
        return dict(thesis_criteria_status='invalid_shape')
    return dict(assumptions=assumptions, breakers=breakers, kpis=kpis, risks=risks,
                event_date=event_date.isoformat(), thesis_criteria_status='complete')


def apply(candidate: dict) -> dict:
    """Replace any model-authored monitoring fields with validated ones."""
    result = {k: v for k, v in candidate.items() if k != 'thesis_criteria' and k not in MONITORING_FIELDS}
    result.update(normalize(candidate.get('thesis_criteria'), candidate.get('researched_at')))
    return result
