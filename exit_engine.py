"""Mechanical exit stage (Phase 1): time stop and earnings protection.

Runs inside the autotrader cycle, under the canonical entry lock, after
pending/exit/protection reconciliation. It never buys, never adds, and never
sells more than the broker-confirmed managed quantity. The only broker
mutation is repricing the live bracket take-profit leg to a bounded,
marketable limit; the stop leg stays live. Any ambiguity alerts and waits.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import entry_expiry
import exit_ledger
import exit_policy
from broker_normalization import ENTRY_QUOTE_FEED
from sqlite_ledger import read_jsonl

ET = ZoneInfo("America/New_York")
EARNINGS_BUDGET_SECONDS = 60
# Local-time prefilter (minute ranges) so non-exit cycles make no broker calls.
CANDIDATE_WINDOWS = ((9, 58), (12, 38), (12, 58), (15, 38), (15, 58))


class ExitStageFailure(RuntimeError):
    pass


def _utc(now: dt.datetime) -> str:
    return now.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _in_window(now: dt.datetime, windows=CANDIDATE_WINDOWS) -> bool:
    local = now.astimezone(ET)
    if local.weekday() > 4:
        return False
    minutes = local.hour * 60 + local.minute
    return any(0 <= minutes - (h * 60 + m) < 5 for h, m in windows)


def _policy(cfg: dict[str, Any]) -> dict[str, Any] | None:
    p = cfg.get("exit_policy")
    if not isinstance(p, dict) or not isinstance(p.get("enabled"), bool):
        return None
    triggers = p.get("triggers")
    cap, offset = p.get("max_daily_new_exits"), p.get("exit_marketable_offset_bps")
    if not isinstance(triggers, list) or not set(triggers) <= {"time_stop", "earnings_protection"}:
        return None
    if not isinstance(cap, int) or isinstance(cap, bool) or not 0 <= cap <= 5:
        return None
    if not isinstance(offset, (int, float)) or isinstance(offset, bool) or not 0 < offset <= 50:
        return None
    for key in ("max_spread_bps", "max_limit_deviation_bps", "max_quote_age_seconds"):
        value = cfg.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            return None
    if offset > cfg["max_limit_deviation_bps"]:
        return None
    return p


def _dec(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _time(value: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _row(position_id, symbol, trigger, cycle, status, now, **extra) -> dict[str, Any]:
    return {"timestamp": _utc(now), "position_id": position_id, "symbol": symbol, "trigger": trigger,
            "cycle": cycle, "status": status, "ny_date": now.astimezone(ET).date().isoformat(), **extra}


def _append(root: Path, row: dict[str, Any]) -> None:
    try:
        exit_ledger.append(root, row)
    except Exception as error:  # a ledger failure must stop before any mutation
        raise ExitStageFailure("exit_ledger_unavailable") from error


def unresolved(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prepared reprices with no definitive outcome (crash or ambiguous result)."""
    out = []
    for i, row in enumerate(rows):
        if row.get("status") != "prepared":
            continue
        later = [r for r in rows[i + 1:] if r.get("position_id") == row.get("position_id")
                 and r.get("replaced_order_id") == row.get("replaced_order_id")]
        if not any(r.get("status") == "submitted" or (r.get("status") == "failed" and r.get("outcome") != "ambiguous")
                   for r in later):
            out.append(row)
    return out


def resolve_pending(root: Path, bridge: Callable, now: dt.datetime) -> list[str]:
    """Read-only resolution of interrupted reprices; runs before reconciliation."""
    root = Path(root)
    try:
        pending = unresolved(exit_ledger.rows(root))
        active = {str(i["client_order_id"]) for i in _active_intents(root)} if pending else set()
    except Exception as error:
        raise ExitStageFailure("exit_ledger_unavailable") from error
    lines = []
    for row in pending:
        base = {k: row[k] for k in ("position_id", "symbol", "trigger", "cycle", "quantity", "limit_price",
                                    "replaced_client_order_id", "replacement_client_order_id", "replaced_order_id")
                if k in row}
        base.update(timestamp=_utc(now), ny_date=row["ny_date"])
        if row["position_id"] not in active:
            _append(root, {**base, "status": "failed", "reason": "exit_position_closed", "outcome": "position_closed"})
            continue
        try:
            result = bridge("exit_readback", {"order_id": row["replaced_order_id"],
                                              "client_order_id": row["replacement_client_order_id"],
                                              "expected_limit_price": row["expected_limit_price"],
                                              "limit_price": row["limit_price"]})
        except Exception:
            lines.append(f"ALERT exit_replace_unresolved {row['symbol']}")
            continue
        outcome = result.get("outcome") if isinstance(result, dict) else None
        if outcome == "submitted":
            new = result.get("replacement") or {}
            _append(root, {**base, "status": "submitted", "replacement_order_id": new.get("id"),
                           "replacement_client_order_id": new.get("client_order_id") or row["replacement_client_order_id"],
                           "outcome": "resolved"})
        elif outcome in {"rejected", "not_replaced"}:
            _append(root, {**base, "status": "failed", "reason": "exit_not_replaced", "outcome": "not_replaced"})
        else:
            lines.append(f"ALERT exit_replace_unresolved {row['symbol']}")
    return lines


def _flatten(orders: Any) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    def visit(order):
        if isinstance(order, dict) and order.get("client_order_id"):
            found[str(order["client_order_id"])] = order
            for child in order.get("legs") or []:
                visit(child)
    for order in orders if isinstance(orders, list) else []:
        visit(order)
    return found


def _active_intents(root: Path) -> list[dict[str, Any]]:
    ledger = read_jsonl(root / "order_ledger.jsonl", strict=True)
    intents = read_jsonl(root / "private" / "order_intents.jsonl", strict=True)
    latest: dict[str, str] = {}
    for row in ledger:
        if row.get("client_order_id"):
            latest[str(row["client_order_id"])] = str(row.get("status") or "")
    return [i for i in intents if isinstance(i, dict) and isinstance(i.get("plan"), dict)
            and i["plan"].get("action") == "BUY" and latest.get(str(i.get("client_order_id"))) == "filled"]


def _registry_parents(root: Path) -> set[str]:
    path = root / "private" / "protection_orders.jsonl"
    if not path.exists():
        return set()
    return {str(r.get("parent_client_order_id")) for r in read_jsonl(path, strict=True) if isinstance(r, dict)}


def _limit_price(bid: Decimal, offset_bps: float, max_dev_bps: float) -> Decimal | None:
    raw = bid * (Decimal(1) - Decimal(str(offset_bps)) / Decimal(10000))
    limit = raw.quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    if limit < bid * (Decimal(1) - Decimal(str(max_dev_bps)) / Decimal(10000)) or limit <= 0:
        return None
    return limit


def _plain(value: Any) -> Any:
    """A quote field as the private log may keep it: finite number, short text or None."""
    if isinstance(value, str):
        return value[:40]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:  # an integer too large for a float
        return None


def _sell_quote(quote: Any, feed: Any, read_at: dt.datetime | None, closes_at: dt.datetime,
                cfg: dict[str, Any]) -> tuple[Decimal | None, dict[str, Any]]:
    """The live bid to sell at (None if unusable) and the quote record to log.

    Age counts from when the quote was read, not from the cycle's start: the
    broker calls take several seconds, so a live quote is newer than the cycle
    clock. Unlike entries there is no price-move limit: declining to sell after
    a sharp move would keep a position the plan has already closed.
    """
    quote = quote if isinstance(quote, dict) else {}
    price = lambda key: None if isinstance(quote.get(key), bool) else _dec(quote.get(key))
    bid, low, high = price("bid"), price("delayed_bid"), price("delayed_ask")
    stamp = _time(quote.get("timestamp"))
    age = (read_at - stamp).total_seconds() if read_at and stamp else None
    if feed != ENTRY_QUOTE_FEED:
        problem = "quote_feed_unavailable"
    elif quote.get("unavailable"):
        problem = str(quote["unavailable"])[:40]
    elif bid is None or low is None or high is None or not 0 < bid < 1_000_000 or not 0 < low <= high < 1_000_000:
        problem = "unknown_spread"
    elif age is None or not -5 <= age <= cfg["max_quote_age_seconds"]:
        problem = "stale_quote"
    elif (high - low) / ((high + low) / 2) * 10000 > Decimal(str(cfg["max_spread_bps"])):
        problem = "spread_too_wide"
    elif read_at >= closes_at:
        problem = "session_closed"  # a slow broker reply must not leave a new limit resting overnight
    else:
        problem = None
    record = {"problem": problem, "age_seconds": None if age is None else round(age, 1),
              "read_at": read_at.isoformat(timespec="seconds") if read_at else None,
              **{key: _plain(quote.get(key)) for key in ("bid", "timestamp", "last_trade", "delayed_bid", "delayed_ask",
                                                         "delayed_timestamp", "delayed_move_bps")}}
    return (None if problem else bid), record


def run_exit_stage(root: Path, cfg: dict[str, Any], bridge: Callable, now: dt.datetime, *,
                   earnings: Callable | None = None) -> list[str]:
    root = Path(root)
    if now.tzinfo is None:
        raise ExitStageFailure("exit_clock_invalid")
    if not _in_window(now):
        return []
    if "exit_policy" not in cfg:
        return []  # feature not configured; a present but malformed block alerts
    policy = _policy(cfg)
    if policy is None:
        return ["ALERT exit_policy_unavailable"] if _in_window(now, ((15, 38),)) else []
    if not policy["enabled"]:
        return []
    if earnings is None:
        import exit_earnings

        def default_earnings(symbol, today, next_session, deadline):
            return exit_earnings.earnings_facts(symbol, today, next_session, deadline=deadline)
        earnings = default_earnings
    try:
        return _run(root, cfg, policy, bridge, now, earnings)
    except ExitStageFailure:
        raise
    except Exception as error:
        raise ExitStageFailure("exit_stage") from error


def _run(root, cfg, policy, bridge, now, earnings) -> list[str]:
    rows = exit_ledger.rows(root)
    chain = exit_ledger.replacement_chain(rows)
    intents = _active_intents(root)
    if not intents:
        return []
    refs = [str(i["client_order_id"]) for i in intents]
    response = bridge("reconcile_many", {"client_order_ids": refs})
    parents = {str(o.get("client_order_id")): o for o in (response or {}).get("orders", []) if isinstance(o, dict)}
    if set(parents) != set(refs):
        raise ExitStageFailure("exit_stage")
    today = now.astimezone(ET).date()
    entries = {}
    for ref in refs:
        filled_at = _time(parents[ref].get("filled_at"))
        if filled_at is None:
            raise ExitStageFailure("exit_stage")
        entries[ref] = filled_at.astimezone(ET).date()
    start = max(min(entries.values()), today - dt.timedelta(days=110))
    symbols = sorted({str(i["plan"]["symbol"]) for i in intents})
    snapshot = bridge("exit_snapshot", {"symbols": symbols, "calendar_start": start.isoformat()})
    returned = time.monotonic()
    captured_at = _time(snapshot.get("captured_at"))
    if captured_at is not None and (captured_at - now).total_seconds() < -5:
        captured_at = None  # a read time before this cycle began would hide a stale quote
    sessions = entry_expiry.sessions(snapshot.get("calendar"))
    cycle = exit_policy.exit_cycle(now, sessions)
    if cycle is None:
        return []
    closes_at = next(s[2] for s in sessions if s[0] == today.isoformat())  # present: exit_cycle found it
    later = [dt.date.fromisoformat(s[0]) for s in sessions if dt.date.fromisoformat(s[0]) > today]
    next_session = later[0] if later else None
    positions = {str(p.get("symbol")): p for p in snapshot.get("positions") or [] if isinstance(p, dict)}
    opened = _flatten(snapshot.get("open_orders"))
    registry = _registry_parents(root)
    pending_refs = {r["position_id"] for r in unresolved(rows)}
    new_today = exit_ledger.started_positions(rows, today)
    deadline = time.monotonic() + EARNINGS_BUDGET_SECONDS
    lines: list[str] = []

    for intent in intents:
        ref, plan = str(intent["client_order_id"]), intent["plan"]
        symbol = str(plan["symbol"])
        planned = _time(plan.get("planned_exit_at")) if plan.get("planned_exit_at") else None
        holding = plan.get("holding_sessions")
        facts = exit_policy.Position(ref, symbol, entries[ref], holding if isinstance(holding, int) else None,
                                     planned, Decimal(str(plan["quantity"])), Decimal(str(plan["stop"])),
                                     Decimal(str(plan["target"])))
        started = [r for r in rows if r.get("position_id") == ref and r.get("status") in exit_ledger.LINK_STATUSES]
        facts_e = None
        if "earnings_protection" in policy["triggers"] and next_session is not None:
            facts_e = earnings(symbol, today, next_session, deadline)
        decision = exit_policy.decide(facts, facts_e, now, sessions)
        lines += [f"ALERT {a} {symbol}" for a in decision.alerts]
        trigger = decision.trigger if decision.trigger in policy["triggers"] else None
        if started:
            trigger = started[0]["trigger"]
        if trigger is None:
            continue
        if ref in pending_refs:
            lines.append(f"ALERT exit_replace_unresolved {symbol}")
            continue
        if ref in registry:
            lines.append(f"ALERT exit_protection_unsupported {symbol}")
            continue
        first_seen = [dt.date.fromisoformat(r["ny_date"]) for r in rows if r.get("position_id") == ref
                      and r.get("status") in {"deferred", "prepared", "submitted", "failed"}]
        defer_reason = None
        read_at = captured_at and captured_at + dt.timedelta(seconds=time.monotonic() - returned)
        bid, record = _sell_quote((snapshot.get("quotes") or {}).get(symbol), snapshot.get("quote_feed"), read_at, closes_at, cfg)

        def defer(reason):
            _append(root, _row(ref, symbol, trigger, cycle, "deferred", now, reason=reason, quote=record))
            lines.append(f"EXIT_DEFERRED {reason} {symbol}")

        quantity = Decimal(str(plan["quantity"]))
        held = _dec((positions.get(symbol) or {}).get("qty"))
        if held != quantity or quantity != quantity.to_integral_value():
            lines.append(f"ALERT exit_quantity_mismatch {symbol}")
            continue
        legs = parents[ref].get("legs") or []
        tp0 = [leg for leg in legs if (leg.get("type") or leg.get("order_type")) == "limit"]
        sl0 = [leg for leg in legs if (leg.get("type") or leg.get("order_type")) == "stop"]
        current_ref = chain.get(str(tp0[0].get("client_order_id")), str(tp0[0].get("client_order_id"))) if len(tp0) == 1 else None
        tp = opened.get(current_ref) if current_ref else None
        sl_ref = str(sl0[0].get("client_order_id")) if len(sl0) == 1 else None
        # Alpaca's status=open listing omits a bracket's held stop leg; this
        # cycle's parent readback (reconcile_many) carries its live status.
        sl = (opened.get(sl_ref) or sl0[0]) if sl_ref else None
        ready = (tp is not None and sl is not None and tp.get("status") == "new"
                 and _dec(tp.get("filled_qty") or 0) == 0 and _dec(tp.get("qty")) == quantity
                 and str(tp.get("side")) == "sell" and str(tp.get("symbol")) == symbol
                 and sl.get("status") in {"held", "new"} and _dec(sl.get("qty")) == quantity)
        limit: Decimal | None = None
        if not ready:
            defer_reason = "exit_protection_not_ready"
        elif bid is None:
            defer_reason = "exit_quote_unusable"
        else:
            limit = _limit_price(bid, policy["exit_marketable_offset_bps"], cfg["max_limit_deviation_bps"])
            stop = _dec(sl.get("stop_price")) or facts.stop
            if limit is None:
                defer_reason = "exit_quote_unusable"
            elif limit <= stop:
                defer_reason = "stop_zone"
        if (first_seen and defer_reason != "stop_zone"
                and exit_policy.is_stuck(min(first_seen), today, sessions)
                and exit_ledger.last_stuck_alert(rows, ref) != today):
            _append(root, _row(ref, symbol, None, cycle, "alert", now, reason="exit_stuck"))
            lines.append(f"ALERT exit_stuck {symbol}")
        if defer_reason:
            defer(defer_reason)
            continue
        if not started and ref not in new_today and len(new_today) >= policy["max_daily_new_exits"]:
            defer("exit_daily_cap")
            continue
        old_limit = _dec(tp.get("limit_price"))
        if old_limit == limit:
            continue
        attempt = len([r for r in rows if r.get("position_id") == ref and r.get("status") == "prepared"]) + 1
        new_ref = exit_ledger.next_client_id(current_ref, attempt)
        detail = {"quantity": int(quantity), "limit_price": f"{limit:.2f}", "replaced_client_order_id": current_ref,
                  "replacement_client_order_id": new_ref, "replaced_order_id": str(tp.get("id"))}
        _append(root, _row(ref, symbol, trigger, cycle, "prepared", now, expected_limit_price=f"{old_limit:.2f}", **detail))
        result: Any = None
        try:
            result = bridge("reprice_exit", {"order_id": str(tp.get("id")), "client_order_id": new_ref,
                                             "limit_price": f"{limit:.2f}", "expected_limit_price": f"{old_limit:.2f}"})
            outcome = result.get("outcome") if isinstance(result, dict) else None
        except Exception:
            outcome = None
        if outcome == "submitted":
            new = result.get("replacement") or {}
            detail["replacement_client_order_id"] = new.get("client_order_id") or new_ref
            _append(root, _row(ref, symbol, trigger, cycle, "submitted", now, replacement_order_id=new.get("id"),
                               outcome="submitted", **detail))
            if ref not in new_today and not started:
                new_today.add(ref)
            lines.append(f"EXIT_SUBMITTED {trigger} {symbol} {int(quantity)} @ {limit:.2f}")
        elif outcome == "not_replaced":
            # The leg filled or was cancelled first; reconciliation journals it.
            _append(root, _row(ref, symbol, trigger, cycle, "failed", now, reason="exit_not_replaced",
                               outcome="not_replaced", **detail))
        elif outcome == "rejected":
            _append(root, _row(ref, symbol, trigger, cycle, "failed", now, reason="exit_replace_rejected",
                               outcome="rejected", **detail))
            lines.append(f"ALERT exit_replace_rejected {symbol}")
        else:
            _append(root, _row(ref, symbol, trigger, cycle, "failed", now, reason="exit_replace_ambiguous",
                               outcome="ambiguous", **detail))
            lines.append(f"ALERT exit_replace_ambiguous {symbol}")
    return lines
