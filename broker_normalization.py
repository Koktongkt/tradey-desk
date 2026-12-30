"""Pure normalization helpers for nested Alpaca MCP responses."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
import math
from typing import Any
from zoneinfo import ZoneInfo


def tool_arguments(properties: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    aliases = {
        "symbol": ["symbol", "symbol_or_asset_id", "symbols", "symbol_or_symbols"],
        "type": ["type", "order_type"],
    }
    numeric_strings = {"qty", "limit_price", "take_profit_limit_price", "stop_loss_stop_price"}
    arguments: dict[str, Any] = {}
    for logical, value in values.items():
        for parameter in aliases.get(logical, [logical]):
            if parameter in properties:
                arguments[parameter] = str(value) if logical in numeric_strings else value
                break
        else:
            raise RuntimeError(f"unsupported_tool_parameter:{logical}")
    return arguments


def find_mapping_with_keys(value: Any, keys: set[str]) -> dict[str, Any]:
    if isinstance(value, dict):
        if keys.issubset(value):
            return value
        for nested in value.values():
            found = find_mapping_with_keys(nested, keys)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = find_mapping_with_keys(nested, keys)
            if found:
                return found
    return {}


def symbol_mapping(value: Any, symbol: str) -> dict[str, Any]:
    target = symbol.upper()
    if isinstance(value, dict):
        for key, nested in value.items():
            if str(key).upper() == target and isinstance(nested, dict):
                return nested
        if any(key in value for key in ("bid_price", "ask_price", "bp", "ap", "tradable", "asset_class")):
            return value
        for nested in value.values():
            found = symbol_mapping(nested, target)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = symbol_mapping(nested, target)
            if found:
                return found
    return {}


def symbol_bars(value: Any, symbol: str) -> list[dict[str, Any]]:
    target = symbol.upper()
    if isinstance(value, dict):
        for key, nested in value.items():
            if str(key).upper() == target and isinstance(nested, list):
                return [bar for bar in nested if isinstance(bar, dict)]
        for nested in value.values():
            found = symbol_bars(nested, target)
            if found:
                return found
    return []


def daily_bars_request(symbol: str, start: str, end: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "timeframe": "1Day",
        "start": start,
        "end": end,
        "limit": 40,
        "feed": "iex",
    }


# Entry and exit pricing. IEX's own bid/ask is one venue and is often far from the market,
# but its trades print at market prices. So: live price from the latest IEX trade,
# spread from the consolidated quote the data plan serves 15 minutes late.
ENTRY_QUOTE_FEED = "alpaca_iex_trade_delayed_sip_spread"
SESSION_OPEN = time(9, 30)
DELAYED_QUOTE_MAX_AGE = timedelta(minutes=45)


def latest_trade_request(symbol: str, now: datetime) -> dict[str, Any]:
    """Latest IEX trade, odd lots included (the "latest trade" tools omit them)."""
    stamp = lambda value: value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"symbol": symbol, "start": stamp(now - timedelta(minutes=30)), "end": stamp(now), "limit": 1, "sort": "desc", "feed": "iex"}


def delayed_quote_request(symbol: str) -> dict[str, Any]:
    return {"symbol": symbol, "feed": "delayed_sip"}


def _price(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 1_000_000:
        return None  # also rejects NaN and infinity
    return float(value)


def _moment(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _exact_quote(payload: Any, symbol: str) -> dict[str, Any]:
    """This symbol's quote only; ``symbol_mapping`` may fall back to another one."""
    if isinstance(payload, dict) and isinstance(payload.get("quotes"), dict):
        payload = payload["quotes"]
    found = payload.get(symbol) if isinstance(payload, dict) else None
    return found if isinstance(found, dict) else {}


def entry_quote(trades: Any, delayed: Any, symbol: str, now: datetime) -> dict[str, Any]:
    """Estimated live bid/ask for an entry or exit, or no prices plus an ``unavailable`` reason.

    ``timestamp`` is the live trade's time. ``delayed_move_bps`` is how far that
    trade is from the delayed midpoint, for the caller's cross-check.
    """
    rows, late = symbol_bars(trades, symbol), _exact_quote(delayed, symbol)
    trade = rows[0] if rows else {}
    last, traded_at = _price(trade.get("p")), _moment(trade.get("t"))
    bid, ask, quoted_at = _price(late.get("bp")), _price(late.get("ap")), _moment(late.get("t"))
    quote: dict[str, Any] = {
        "bid": None, "ask": None, "timestamp": trade.get("t"), "last_trade": last,
        "delayed_bid": bid, "delayed_ask": ask, "delayed_timestamp": late.get("t"),
    }
    local = now.astimezone(ZoneInfo("America/New_York"))
    opened = datetime.combine(local.date(), SESSION_OPEN, local.tzinfo)
    if quoted_at is not None and quoted_at < opened and now - opened < timedelta(minutes=16):
        return {**quote, "unavailable": "delayed_quote_before_open"}
    latest = now + timedelta(seconds=5)  # clock tolerance; anything later is bad data
    if (last is None or traded_at is None or traded_at > latest or bid is None or ask is None or ask < bid
            or quoted_at is None or not opened <= quoted_at <= latest or now - quoted_at > DELAYED_QUOTE_MAX_AGE):
        return {**quote, "unavailable": "unknown_spread"}
    half = (Decimal(str(ask)) - Decimal(str(bid))) / 2
    cents = lambda value: float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    live_bid, live_ask = cents(Decimal(str(last)) - half), cents(Decimal(str(last)) + half)
    if live_bid <= 0:
        return {**quote, "unavailable": "unknown_spread"}
    return {**quote, "bid": live_bid, "ask": live_ask, "delayed_move_bps": round(abs(last / ((bid + ask) / 2) - 1) * 10000, 4)}


def massive_daily_bars(value: Any) -> list[dict[str, Any]]:
    """Extract Massive's consolidated daily aggregate rows."""
    if not isinstance(value, dict) or value.get("status") not in {"OK", "DELAYED"}:
        return []
    results = value.get("results")
    return [bar for bar in results if isinstance(bar, dict)] if isinstance(results, list) else []


def daily_bar_session(timestamp_ms: float) -> date:
    """New York session of a Massive per-ticker daily bar.

    Bars are stamped at that session's midnight or, since the 2026-12-07 session,
    at 21:00 the evening before; no session's own stamp falls that late.
    """
    stamp = datetime.fromtimestamp(timestamp_ms / 1000, ZoneInfo("America/New_York"))
    return stamp.date() + timedelta(days=1) if stamp.hour >= 21 else stamp.date()


def completed_session_average_volume(bars: list[dict[str, Any]], now_ms: int | None = None) -> float | None:
    """Average only completed sessions, excluding today's partial daily bar."""
    current_ms = now_ms if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    market_tz = ZoneInfo("America/New_York")
    market_now = datetime.fromtimestamp(current_ms / 1000, timezone.utc).astimezone(market_tz)
    current_session_complete = market_now.weekday() < 5 and (market_now.hour, market_now.minute) >= (16, 15)
    completed = []
    for bar in bars:
        timestamp = bar.get("t")
        if not isinstance(timestamp, (int, float)):
            continue
        bar_date = daily_bar_session(timestamp)
        if bar_date < market_now.date() or (bar_date == market_now.date() and current_session_complete):
            completed.append(bar)
    return average_volume(completed)


def average_volume(bars: list[dict[str, Any]]) -> float | None:
    volumes = []
    for bar in bars:
        volume = bar.get("v") if bar.get("v") is not None else bar.get("volume")
        if volume is None:
            continue
        try:
            normalized = float(volume)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(normalized) or normalized < 0:
            return None
        volumes.append(normalized)
    return sum(volumes) / len(volumes) if volumes else None
