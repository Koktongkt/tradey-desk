"""Fetch and cache the inputs of ``review_context`` for live reviews.

Massive allows about five requests a minute and the autotrader's volume gate
shares them, so SPY, sector and VIX history is collected after the close and a
review spends at most two Massive calls. A review gets the complete context or
none: any failed or stale feed leaves the reviewer packet exactly as it was.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import liquidity_screen
import review_context
from research_budget import ResearchDeadlineExceeded, active_deadline, read_http_response, remaining

DIRECTORY = Path(__file__).resolve().parent / "private" / "review_context"
MARKET_SYMBOLS = ("SPY", *sorted({etf for _, _, etf in review_context.SIC_SECTORS}))
HISTORY_DAYS = 320      # Covers the 200-session average.
CHILD_SECONDS = 40      # Work budget inside the child; the parent kills it shortly after.
REFRESH_SECONDS = 230
VERSION = 1


class ContextUnavailable(RuntimeError):
    """A normalized reason; never provider text."""


def session_stamp(milliseconds: int) -> int:
    """New York midnight of a daily bar's session.

    Massive stamps bars at that midnight or, since the 2026-12-07 session, at
    21:00 the evening before. Twelve hours later is inside the session either way.
    """
    noon = dt.datetime.fromtimestamp(milliseconds / 1000, review_context.NY) + dt.timedelta(hours=12)
    return int(noon.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


class Feeds:
    """Live providers."""

    def bars(self, symbol: str, now: dt.datetime) -> list[dict]:
        import market_data
        from broker_normalization import massive_daily_bars
        end = now.astimezone(review_context.NY).date()
        query = urllib.parse.urlencode({"adjusted": "true", "sort": "asc", "limit": 5000})
        rows = massive_daily_bars(market_data._massive_json(
            f"https://api.massive.com/v2/aggs/ticker/{symbol}/range/1/day/{end - dt.timedelta(days=HISTORY_DAYS)}/{end}?{query}"))
        return [{"open": r.get("o"), "high": r.get("h"), "low": r.get("l"), "close": r.get("c"),
                 "volume": r.get("v"), "timestamp": session_stamp(r["t"])} for r in rows]

    def overview(self, symbol: str, session: str) -> dict:
        import market_data
        payload = market_data._massive_json(f"https://api.massive.com/v3/reference/tickers/{symbol}?date={session}")
        return payload["results"]

    def facts(self, cik: Any) -> dict:
        from earnings_calendar import SEC_USER_AGENT
        return self._json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json", {"User-Agent": SEC_USER_AGENT})

    def vix(self, now: dt.datetime) -> list:
        from mcp_config_process import read_mcp_env_process
        done = read_mcp_env_process("fred", timeout=remaining(30), run=subprocess.run)
        key = json.loads(done.stdout)["FRED_API_KEY"]
        query = urllib.parse.urlencode({"series_id": "VIXCLS", "file_type": "json", "api_key": key,
                                        "observation_start": (now.date() - dt.timedelta(days=60)).isoformat()})
        rows = self._json(f"https://api.stlouisfed.org/fred/series/observations?{query}", {})["observations"]
        return [[row["date"], float(row["value"])] for row in rows if row["value"] != "."]

    @staticmethod
    def _json(url: str, headers: dict) -> Any:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=remaining(30)) as response:
            return json.loads(read_http_response(response))


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")  # 0600
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, separators=(",", ":"), allow_nan=False)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def _read(path: Path, session: str) -> dict | None:
    """A cache file written for ``session``, else None."""
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    current = isinstance(value, dict) and value.get("version") == VERSION and value.get("session") == session
    return value if current else None


def _covers(rows: list[dict], session: str, now: dt.datetime) -> bool:
    done = review_context._completed(rows, now)
    return bool(done) and done[-1][0].isoformat() == session


def refresh_market(directory: Path, *, now: dt.datetime, feeds: Any, pause: float) -> dict:
    """Collect SPY, sector and VIX history for the last completed session; resumable."""
    session = liquidity_screen.completed_session(now).isoformat()
    path = directory / "market.json"
    saved = _read(path, session) or {"version": VERSION, "session": session, "bars": {}, "vix": None}
    status = "ready"
    try:
        if not saved["vix"]:
            saved["vix"] = feeds.vix(now)
            _write(path, saved)
        for index, symbol in enumerate(s for s in MARKET_SYMBOLS if s not in saved["bars"]):
            if index and pause:
                time.sleep(min(pause, remaining(pause)))
            rows = feeds.bars(symbol, now)
            if not _covers(rows, session, now):
                raise ContextUnavailable("bars_stale")
            saved["bars"][symbol] = rows
            _write(path, saved)
    except (Exception, ResearchDeadlineExceeded):  # the deadline is a BaseException
        status = "incomplete"
    for old in (directory / "symbols").glob("*.json"):
        if _read(old, session) is None:
            old.unlink(missing_ok=True)
    return {"status": status, "session": session, "symbols": len(saved["bars"])}


def _company(directory: Path, symbol: str, session: str, now: dt.datetime, feeds: Any) -> dict:
    path = directory / "symbols" / f"{symbol}.json"
    saved = _read(path, session)
    if saved is not None:
        return saved
    overview = feeds.overview(symbol, session)
    facts = None
    if overview.get("cik"):
        try:
            facts = feeds.facts(overview["cik"])
        except urllib.error.HTTPError as error:
            if error.code != 404:  # 404: the company files no XBRL facts
                raise
    tags = set(review_context.REVENUE_TAGS).union(*review_context.INCOME_TAGS.values())
    gaap = ((facts or {}).get("facts") or {}).get("us-gaap") or {}
    saved = {
        "version": VERSION, "session": session, "bars": feeds.bars(symbol, now),
        "market_cap": overview.get("market_cap"), "sector": review_context.sector_etf(overview.get("sic_code")),
        "facts": {"facts": {"us-gaap": {tag: gaap[tag] for tag in tags if tag in gaap}}},
    }
    _write(path, saved)
    return saved


def context_for(directory: Path, symbol: str, reference_price: float, *, now: dt.datetime, feeds: Any) -> dict:
    """The complete context, or ContextUnavailable."""
    session = liquidity_screen.completed_session(now).isoformat()
    market = _read(directory / "market.json", session)
    try:
        if market is None or "SPY" not in market["bars"] or not market["vix"]:
            raise ContextUnavailable("market_data_stale")
        company = _company(directory, symbol, session, now, feeds)
        sector = company["sector"]
        if sector and sector not in market["bars"]:
            raise ContextUnavailable("market_data_stale")
        return review_context.build_context(
            as_of=now, reference_price=reference_price, stock_bars=company["bars"], spy_bars=market["bars"]["SPY"],
            sector=sector, sector_bars=market["bars"].get(sector), vix=market["vix"],
            company_facts=company["facts"], market_cap=company["market_cap"])
    except ContextUnavailable:
        raise
    except ResearchDeadlineExceeded as error:
        raise ContextUnavailable("deadline") from error
    except Exception as error:
        raise ContextUnavailable(type(error).__name__) from error


def gather(symbol: str, reference_price: float, as_of: str, cfg: dict) -> tuple[dict | None, str]:
    """Run the fetch in a killable child. Never raises for a provider problem."""
    if cfg.get("review_context_enabled") is not True:
        return None, "disabled"
    request = json.dumps({"symbol": symbol, "reference_price": reference_price, "as_of": as_of})
    try:
        done = subprocess.run([sys.executable, str(Path(__file__).resolve()), "context"], input=request,
                              capture_output=True, text=True, timeout=CHILD_SECONDS + 5)
        reply = json.loads(done.stdout)
        if done.returncode == 0 and isinstance(reply["context"], dict):
            return reply["context"], "supplied"
        return None, "unavailable:" + str(reply.get("error") or "no_context")[:60]
    except subprocess.TimeoutExpired:
        return None, "unavailable:timeout"
    except Exception as error:
        return None, "unavailable:" + type(error).__name__


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["refresh"]:
        try:
            with active_deadline(time.monotonic() + REFRESH_SECONDS):
                result = refresh_market(DIRECTORY, now=dt.datetime.now(dt.timezone.utc), feeds=Feeds(), pause=13.0)
            print(f"review_context refresh {result['status']} session={result['session']} symbols={result['symbols']}")
        except (Exception, ResearchDeadlineExceeded) as error:
            print(f"review_context refresh unavailable {type(error).__name__}")
        return 0
    try:
        request = json.load(sys.stdin)
        now = dt.datetime.fromisoformat(request["as_of"].replace("Z", "+00:00"))
        with active_deadline(time.monotonic() + CHILD_SECONDS):
            value = context_for(DIRECTORY, request["symbol"], request["reference_price"], now=now, feeds=Feeds())
        print(json.dumps({"context": value}, allow_nan=False))
        return 0
    except (Exception, ResearchDeadlineExceeded) as error:
        reason = str(error) if isinstance(error, ContextUnavailable) else type(error).__name__
        print(json.dumps({"error": reason}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
