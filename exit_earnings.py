"""Earnings facts for held positions (mechanical exit, Phase 1).

Queries both trusted machine-published sources (StockAnalysis ``earningsDate``
and the Nasdaq earnings calendar for today..next session). Unlike the entry
loader, a source failure is recorded and never read as "no report".
The estimated date comes only from the cached SEC release history, read
without network access or writes.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any, Callable

import earnings_calendar as ec
from exit_policy import EarningsFacts


class _Recorder:
    def __init__(self, fn: Callable[[str], Any]):
        self.fn, self.failed, self.calls = fn, 0, 0

    def __call__(self, url: str) -> Any:
        self.calls += 1
        try:
            return self.fn(url)
        except (OSError, ValueError):
            self.failed += 1
            raise


def cached_history(path: Path = ec.DEFAULT_CACHE_PATH) -> Callable[[str], list[str]]:
    def load(symbol: str) -> list[str]:
        try:
            cache = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        entry = cache.get(str(symbol).upper()) if isinstance(cache, dict) else None
        rows = entry.get("rows") if isinstance(entry, dict) else None
        out = []
        for row in rows if isinstance(rows, list) else []:
            value = row.get("date") if isinstance(row, dict) else None
            try:
                out.append(dt.date.fromisoformat(str(value)).isoformat())
            except ValueError:
                continue
        return out
    return load


def earnings_facts(symbol: str, today: dt.date, next_session: dt.date, *,
                   get_text: Callable[[str], str] = ec._get_text,
                   get_json: Callable[[str], Any] = ec._get_json,
                   history: Callable[[str], list[str]] | None = None,
                   sleep: Callable[[float], None] = time.sleep,
                   deadline: float, clock: Callable[[], float] = time.monotonic) -> EarningsFacts:
    reasons: list[str] = []
    history = history or cached_history()
    estimated = None
    try:
        window = ec.estimate_next_window(history(symbol))
        if window:
            estimated = dt.date.fromisoformat(str(window["earliest"]))
    except (ValueError, TypeError):
        estimated = None

    if clock() >= deadline:
        return EarningsFacts(None, estimated, ("earnings_deadline_exhausted",))

    text = _Recorder(get_text)
    sa_date = None
    try:
        found = ec.stockanalysis_earnings_date(symbol, get_text=text)
        sa_date = dt.date.fromisoformat(found[0]) if found else None
    except Exception:  # noqa: BLE001 - any source error is a failure, not absence
        text.failed += 1
    sa_failed = text.failed > 0

    nasdaq_date, nasdaq_failed = None, False
    if clock() >= deadline:
        nasdaq_failed = True
        reasons.append("earnings_deadline_exhausted")
    else:
        js = _Recorder(get_json)
        try:
            found = ec.nasdaq_earnings_date(symbol, today, next_session, get_json=js, sleep=sleep)
            nasdaq_date = dt.date.fromisoformat(found[0]) if found else None
        except Exception:  # noqa: BLE001
            js.failed += 1
        # A failed day may have hidden the report unless a date was found earlier.
        nasdaq_failed = js.failed > 0 and nasdaq_date is None

    if sa_failed and nasdaq_failed:
        reasons.append("earnings_sources_unavailable")
        return EarningsFacts(None, estimated, tuple(dict.fromkeys(reasons)))
    if sa_failed or nasdaq_failed:
        reasons.append("earnings_source_partial")

    if sa_date is not None and sa_date < today:
        sa_date = None  # a stale past date must never mask an upcoming report
    dates = [d for d in (sa_date, nasdaq_date) if d is not None]
    confirmed = min(dates) if dates else None
    if sa_date and nasdaq_date and sa_date != nasdaq_date:
        reasons.append("earnings_source_disagreement")
    elif sa_date and not nasdaq_failed and nasdaq_date is None and today <= sa_date <= next_session:
        reasons.append("earnings_source_disagreement")
    return EarningsFacts(confirmed, estimated, tuple(dict.fromkeys(reasons)))
