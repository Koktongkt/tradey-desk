"""Deterministic consolidated market-data reads for risk validation."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import subprocess
import urllib.parse
import urllib.request
from research_budget import remaining, read_http_response, raise_if_expired_timeout
from enrichment_diagnostics import span, traced
from zoneinfo import ZoneInfo

from broker_normalization import average_volume, massive_daily_bars
from mcp_config_process import read_mcp_env_process


@traced('config', 'massive')
def configured_massive_key() -> str:
    try:
        completed = read_mcp_env_process("massive", timeout=remaining(30), run=subprocess.run)
    except subprocess.TimeoutExpired as error:
        raise_if_expired_timeout(error)
        raise
    if completed.returncode != 0:
        raise RuntimeError("massive_mcp_config_unavailable")
    value = json.loads(completed.stdout)
    key = value.get("MASSIVE_API_KEY") if isinstance(value, dict) else None
    if not key:
        raise RuntimeError("massive_credentials_unavailable")
    return str(key)


def _massive_json(url: str):
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {configured_massive_key()}", "User-Agent": "TradeyDesk/1.0"},
    )
    try:
        with span('open', 'massive'):
            response = urllib.request.urlopen(request, timeout=remaining(30))
        with response:
            with span('body', 'massive'):
                body = read_http_response(response)
            with span('json', 'massive'):
                return json.loads(body)
    except OSError as error:
        raise_if_expired_timeout(error)
        raise


def synchronized_completed_close_prices(symbol: str, now_ms: int | None = None) -> dict[str, float | str]:
    """Return stock and SPY closes from one consolidated completed-session response."""
    normalized = symbol.upper()
    if not re.fullmatch(r"[A-Z]{1,6}", normalized) or normalized == "SPY":
        raise ValueError("invalid_symbol")
    now = (
        dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc)
        if now_ms is not None
        else dt.datetime.now(dt.timezone.utc)
    )
    market_now = now.astimezone(ZoneInfo("America/New_York"))
    session_date = market_now.date()
    if (market_now.hour, market_now.minute) < (16, 15):
        session_date -= dt.timedelta(days=1)

    for _ in range(10):
        if session_date.weekday() >= 5:
            session_date -= dt.timedelta(days=1)
            continue
        query = urllib.parse.urlencode({"adjusted": "true"})
        url = f"https://api.massive.com/v2/aggs/grouped/locale/us/market/stocks/{session_date.isoformat()}?{query}"
        payload = _massive_json(url)
        rows = {
            row.get("T"): row
            for row in payload.get("results", [])
            if isinstance(row, dict) and row.get("T") in {normalized, "SPY"}
        }
        if set(rows) == {normalized, "SPY"} and payload.get("status") in {"OK", "DELAYED"}:
            stock_close, spy_close = rows[normalized].get("c"), rows["SPY"].get("c")
            stock_time, spy_time = rows[normalized].get("t"), rows["SPY"].get("t")
            if (
                isinstance(stock_close, (int, float)) and not isinstance(stock_close, bool)
                and math.isfinite(stock_close) and stock_close > 0
                and isinstance(spy_close, (int, float)) and not isinstance(spy_close, bool)
                and math.isfinite(spy_close) and spy_close > 0
                and isinstance(stock_time, (int, float)) and not isinstance(stock_time, bool)
                and math.isfinite(stock_time) and stock_time >= 0 and stock_time == spy_time
            ):
                captured_at = dt.datetime.fromtimestamp(stock_time / 1000, dt.timezone.utc)
                if captured_at.astimezone(ZoneInfo("America/New_York")).date() != session_date:
                    session_date -= dt.timedelta(days=1)
                    continue
                return {
                    "price": float(stock_close),
                    "spy_price": float(spy_close),
                    "market_prices_at": captured_at.isoformat().replace("+00:00", "Z"),
                    "market_price_feed": "massive_consolidated_completed_daily",
                }
        session_date -= dt.timedelta(days=1)
    raise RuntimeError("massive_synchronized_prices_unavailable")


def grouped_daily_closes(session_date: dt.date) -> dict[str, list[float]] | None:
    """Whole-market ``{ticker: [close, volume]}`` for one session; None if unpublished."""
    query = urllib.parse.urlencode({"adjusted": "true"})
    payload = _massive_json(f"https://api.massive.com/v2/aggs/grouped/locale/us/market/stocks/{session_date.isoformat()}?{query}")
    if not isinstance(payload, dict) or payload.get("status") not in {"OK", "DELAYED"}:
        return None
    out = {}
    for row in payload.get("results") or []:
        if not isinstance(row, dict) or not isinstance(row.get("T"), str):
            continue
        close, volume, stamp = (row.get(key) for key in ("c", "v", "t"))
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (close, volume, stamp)):
            continue
        if close <= 0 or volume < 0 or dt.datetime.fromtimestamp(stamp / 1000, ZoneInfo("America/New_York")).date() != session_date:
            continue
        out[row["T"]] = [float(close), float(volume)]
    return out or None


def consolidated_daily_bars(symbol: str, now_ms: int | None = None) -> list[dict[str, float | int]]:
    normalized = symbol.upper()
    if not re.fullmatch(r"[A-Z]{1,6}", normalized):
        raise ValueError("invalid_symbol")
    now = (
        dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc)
        if now_ms is not None
        else dt.datetime.now(dt.timezone.utc)
    )
    start = (now.date() - dt.timedelta(days=60)).isoformat()
    end = now.date().isoformat()
    query = urllib.parse.urlencode({"adjusted": "true", "sort": "desc", "limit": 40})
    url = f"https://api.massive.com/v2/aggs/ticker/{normalized}/range/1/day/{start}/{end}?{query}"
    payload = _massive_json(url)
    market_now = now.astimezone(ZoneInfo("America/New_York"))
    current_complete = market_now.weekday() < 5 and (market_now.hour, market_now.minute) >= (16, 15)
    completed = []
    for bar in massive_daily_bars(payload):
        values = [bar.get(key) for key in ("o", "h", "l", "c", "v", "t")]
        if not all(not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) for value in values):
            continue
        timestamp = int(bar["t"])
        bar_date = dt.datetime.fromtimestamp(timestamp / 1000, dt.timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
        if bar_date > market_now.date() or (bar_date == market_now.date() and not current_complete):
            continue
        completed.append({
            "open": float(bar["o"]), "high": float(bar["h"]), "low": float(bar["l"]),
            "close": float(bar["c"]), "volume": float(bar["v"]), "timestamp": timestamp,
        })
    return sorted(completed, key=lambda bar: bar["timestamp"])


def consolidated_average_volume(symbol: str, now_ms: int | None = None) -> float | None:
    return average_volume(consolidated_daily_bars(symbol, now_ms=now_ms))
