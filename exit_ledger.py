"""Private mechanical-exit ledger: ``private/exit_decisions.jsonl``.

Each row records one exit action. Submitted rows also record the identity
of the replaced and replacement protective orders, which is how reconciliation
and the watchdog follow repriced legs and label exit fills.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from sqlite_ledger import append_jsonl, read_jsonl_stream_readonly

STREAM = "private/exit_decisions.jsonl"
STATUSES = {"prepared", "submitted", "failed", "deferred", "fallback_submitted", "superseded_by_stop", "alert"}
TRIGGERS = {"time_stop", "earnings_protection", None}
LINK_STATUSES = {"submitted", "fallback_submitted"}
REQUIRED = ("timestamp", "position_id", "symbol", "trigger", "cycle", "status", "ny_date")
OPTIONAL = ("reason", "quantity", "limit_price", "replaced_client_order_id", "replacement_client_order_id",
            "replacement_order_id", "replaced_order_id", "outcome", "expected_limit_price", "quote")


def validate(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict) or any(k not in row for k in REQUIRED):
        raise ValueError("exit_row_invalid")
    if set(row) - set(REQUIRED) - set(OPTIONAL):
        raise ValueError("exit_row_invalid")
    if row["status"] not in STATUSES or row["trigger"] not in TRIGGERS:
        raise ValueError("exit_row_invalid")
    if row["trigger"] is None and row["status"] not in {"alert", "deferred"}:
        raise ValueError("exit_row_invalid")
    if not isinstance(row["symbol"], str) or not re.fullmatch(r"[A-Z]{1,6}", row["symbol"]):
        raise ValueError("exit_row_invalid")
    try:
        dt.date.fromisoformat(str(row["ny_date"]))
        if len(str(row["ny_date"])) != 10:
            raise ValueError
    except ValueError as error:
        raise ValueError("exit_row_invalid") from error
    if not isinstance(row["position_id"], str) or not row["position_id"]:
        raise ValueError("exit_row_invalid")
    return row


def append(root: Path, row: dict[str, Any]) -> None:
    append_jsonl(Path(root) / STREAM, validate(dict(row)))


def rows(root: Path) -> list[dict[str, Any]]:
    path = Path(root) / STREAM
    if not path.exists():
        return []
    return [r for r in read_jsonl_stream_readonly(path) if isinstance(r, dict)]


def _links(rows_: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows_ if r.get("status") in LINK_STATUSES
            and r.get("replaced_client_order_id") and r.get("replacement_client_order_id")]


def replacement_chain(rows_: list[dict[str, Any]]) -> dict[str, str]:
    successor: dict[str, str] = {}
    for r in _links(rows_):
        old, new = r["replaced_client_order_id"], r["replacement_client_order_id"]
        if successor.get(old, new) != new or old == new:
            raise ValueError("exit_lineage_conflict")
        successor[old] = new
    resolved = {}
    for start in successor:
        seen, cur = {start}, successor[start]
        while cur in successor:
            if cur in seen:
                raise ValueError("exit_lineage_conflict")
            seen.add(cur)
            cur = successor[cur]
        resolved[start] = cur
    return resolved


def trigger_for(rows_: list[dict[str, Any]], client_order_id: str) -> str | None:
    for r in _links(rows_):
        if r["replacement_client_order_id"] == client_order_id:
            return r["trigger"]
    return None


def fallback_orders(rows_: list[dict[str, Any]]) -> dict[str, str]:
    return {r["replacement_client_order_id"]: r["position_id"] for r in _links(rows_)
            if r["status"] == "fallback_submitted"}


def first_submitted(rows_: list[dict[str, Any]], position_id: str) -> dt.date | None:
    dates = [dt.date.fromisoformat(r["ny_date"]) for r in rows_
             if r.get("position_id") == position_id and r.get("status") in LINK_STATUSES]
    return min(dates) if dates else None


def started_positions(rows_: list[dict[str, Any]], ny_date: dt.date) -> set[str]:
    ids = {r["position_id"] for r in rows_ if r.get("status") in LINK_STATUSES}
    return {p for p in ids if first_submitted(rows_, p) == ny_date}


def last_stuck_alert(rows_: list[dict[str, Any]], position_id: str) -> dt.date | None:
    dates = [dt.date.fromisoformat(r["ny_date"]) for r in rows_ if r.get("position_id") == position_id
             and r.get("status") == "alert" and r.get("reason") == "exit_stuck"]
    return max(dates) if dates else None


def next_client_id(old: str, attempt: int) -> str:
    base = re.sub(r"-[xb]\d+$", "", old)
    suffix = f"-x{attempt}"
    return base[:128 - len(suffix)] + suffix
