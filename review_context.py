"""Deterministic market, fundamental and valuation context for the trade reviewers.

Everything is point in time: completed sessions only, SEC facts by filing date
strictly before the review date, VIX lagged one full session. A figure that
cannot be derived is None and named in ``unavailable``; it is never estimated.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
REVENUE_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenuesNetOfInterestExpense",
)
INCOME_TAGS = {"operating": ("OperatingIncomeLoss",), "net": ("NetIncomeLoss", "ProfitLoss")}
MAX_REPORT_AGE = dt.timedelta(days=200)
# First match wins: narrow ranges precede the broad division they sit in.
SIC_SECTORS = (
    (1300, 1399, "XLE"), (2900, 2999, "XLE"), (1000, 1499, "XLB"), (1500, 1799, "XLI"),
    (2000, 2199, "XLP"), (2830, 2836, "XLV"), (2840, 2844, "XLP"), (2600, 2699, "XLB"), (2800, 2899, "XLB"),
    (3300, 3399, "XLB"), (3570, 3579, "XLK"), (3660, 3679, "XLK"), (3711, 3716, "XLY"), (3720, 3799, "XLI"),
    (3840, 3859, "XLV"), (3400, 3599, "XLI"), (4000, 4799, "XLI"), (4800, 4899, "XLC"), (4900, 4999, "XLU"),
    (5400, 5499, "XLP"), (5200, 5999, "XLY"), (6500, 6599, "XLRE"), (6798, 6798, "XLRE"), (6000, 6799, "XLF"),
    (7000, 7099, "XLY"), (7370, 7379, "XLK"), (8000, 8099, "XLV"),
)


def sector_etf(sic: Any) -> str | None:
    try:
        code = int(sic)
    except (TypeError, ValueError):
        return None
    return next((etf for low, high, etf in SIC_SECTORS if low <= code <= high), None)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _pct(new: float | None, old: float | None) -> float | None:
    return round((new / old - 1) * 100, 2) if new is not None and old is not None and old > 0 else None


def _completed(rows: Any, as_of: dt.datetime) -> list[tuple[dt.date, float, float, float]]:
    """(session, high, close, volume) for sessions finished by ``as_of``, oldest first."""
    now = as_of.astimezone(NY)
    out = {}
    for row in rows or []:
        values = [_number(row.get(key)) for key in ("timestamp", "high", "close", "volume")]
        if any(value is None for value in values) or values[2] <= 0 or values[3] < 0:
            continue
        day = dt.datetime.fromtimestamp(values[0] / 1000, NY).date()
        if day < now.date() or (day == now.date() and now.time() >= dt.time(16, 15)):
            out[day] = (day, values[1], values[2], values[3])
    return [out[day] for day in sorted(out)]


def _change(rows: list, sessions: int) -> float | None:
    return _pct(rows[-1][2], rows[-1 - sessions][2]) if len(rows) > sessions else None


def _vs_average(rows: list, sessions: int) -> float | None:
    return _pct(rows[-1][2], sum(row[2] for row in rows[-sessions:]) / sessions) if len(rows) >= sessions else None


def price_volume(rows: Any, as_of: dt.datetime, reference_price: Any) -> dict[str, Any] | None:
    done = _completed(rows, as_of)
    if len(done) < 21:
        return None
    prior = sum(row[3] for row in done[-21:-1]) / 20
    return {
        "last_completed_session": done[-1][0].isoformat(),
        "entry_vs_last_close_pct": _pct(_number(reference_price), done[-1][2]),
        "last_session_return_pct": _change(done, 1),
        "return_5_sessions_pct": _change(done, 5),
        "return_20_sessions_pct": _change(done, 20),
        "last_session_volume_vs_prior_20_avg": round(done[-1][3] / prior, 2) if prior > 0 else None,
        "close_vs_20_session_avg_pct": _vs_average(done, 20),
        "close_vs_50_session_avg_pct": _vs_average(done, 50),
        "entry_vs_20_session_high_pct": _pct(_number(reference_price), max(row[1] for row in done[-20:])),
    }


def market_regime(spy_rows: Any, sector: str | None, sector_rows: Any, vix: Any, as_of: dt.datetime) -> dict[str, Any] | None:
    spy = _completed(spy_rows, as_of)
    if len(spy) < 21:
        return None
    out: dict[str, Any] = {
        "last_completed_session": spy[-1][0].isoformat(),
        "spy_return_5_sessions_pct": _change(spy, 5),
        "spy_return_20_sessions_pct": _change(spy, 20),
        "spy_vs_50_session_avg_pct": _vs_average(spy, 50),
        "spy_vs_200_session_avg_pct": _vs_average(spy, 200),
    }
    peers = _completed(sector_rows, as_of) if sector else []
    if len(peers) >= 21:
        own, market = _change(peers, 20), out["spy_return_20_sessions_pct"]
        out.update({"sector_etf": sector, "sector_return_20_sessions_pct": own,
                    "sector_vs_spy_20_sessions_pct": round(own - market, 2) if own is not None and market is not None else None})
    # FRED posts a close the next day, so the newest usable one precedes the last completed session.
    known = sorted((day, value) for day, value in vix or [] if day < out["last_completed_session"] and _number(value) is not None)
    if known:
        out.update({"vix_date": known[-1][0], "vix_close": known[-1][1]})
        if len(known) > 5:
            out["vix_change_5_sessions"] = round(known[-1][1] - known[-6][1], 2)
    return out


def _periods(facts: Any, tags: tuple[str, ...], as_of: dt.datetime) -> dict[tuple[dt.date, dt.date], tuple[float, str]]:
    """{(start, end): (value, filed)} from the tag with the newest visible period."""
    gaap = ((facts or {}).get("facts") or {}).get("us-gaap") or {}
    cutoff = as_of.astimezone(NY).date().isoformat()
    best: dict = {}
    for tag in tags:
        found: dict = {}
        rows = ((gaap.get(tag) or {}).get("units") or {}).get("USD") or []
        for row in sorted((r for r in rows if str(r.get("filed") or "9999") < cutoff), key=lambda r: r["filed"]):
            value = _number(row.get("val"))
            if value is None or not row.get("start") or not row.get("end"):
                continue
            found[(dt.date.fromisoformat(row["start"]), dt.date.fromisoformat(row["end"]))] = (value, row["filed"])
        if found and (not best or max(k[1] for k in found) > max(k[1] for k in best)):
            best = found
    return best


def _quarters(periods: dict) -> dict[dt.date, tuple[float, str]]:
    """Quarter value by end date; a fourth quarter is the year less its first nine months."""
    out = {}
    for (start, end), (value, filed) in periods.items():
        if 350 <= (end - start).days <= 380:
            for (other, middle), (partial, _) in periods.items():
                if other == start and 260 <= (middle - other).days <= 285:
                    out[end] = (value - partial, filed)
    out.update({end: row for (start, end), row in periods.items() if 80 <= (end - start).days <= 100})
    return out


def _year_earlier(rows: dict, end: dt.date) -> Any:
    return next((rows[day] for day in rows if abs((end - day).days - 365) <= 10), None)


def _trailing_year(periods: dict) -> float | None:
    """Latest annual figure rolled forward by the year-to-date change."""
    annual = {end: (start, value) for (start, end), (value, _) in periods.items() if 350 <= (end - start).days <= 380}
    if not annual:
        return None
    year_end = max(annual)
    total = annual[year_end][1]
    running = [(end, start, value) for (start, end), (value, _) in periods.items() if 0 < (start - year_end).days <= 5]
    if max(end for _, end in periods) > year_end:
        if not running:
            return None
        end, start, value = max(running)
        prior = next((v for (s, e), (v, _) in periods.items()
                      if abs((start - s).days - 365) <= 10 and abs((end - e).days - 365) <= 10), None)
        if prior is None:
            return None
        total += value - prior
    return total


def fundamentals(facts: Any, as_of: dt.datetime) -> dict[str, Any] | None:
    periods = _periods(facts, REVENUE_TAGS, as_of)
    quarters = _quarters(periods)
    if not quarters:
        return None
    end = max(quarters)
    if as_of.astimezone(NY).date() - end > MAX_REPORT_AGE:
        return None
    revenue, filed = quarters[end]
    before = _year_earlier(quarters, end)
    out: dict[str, Any] = {
        "source": "sec_xbrl_company_facts", "latest_quarter_end": end.isoformat(), "filed": filed,
        "quarter_revenue_usd": round(revenue),
        "revenue_growth_yoy_pct": _pct(revenue, before[0]) if before else None,
        "trailing_12m_revenue_usd": None,
    }
    trailing = _trailing_year(periods)
    out["trailing_12m_revenue_usd"] = round(trailing) if trailing is not None else None
    for name, tags in INCOME_TAGS.items():
        income = _quarters(_periods(facts, tags, as_of))
        now, ago = income.get(end), _year_earlier(income, end)
        out[f"{name}_margin_pct"] = round(now[0] / revenue * 100, 2) if now and revenue > 0 else None
        out[f"{name}_margin_year_ago_pct"] = round(ago[0] / before[0] * 100, 2) if ago and before and before[0] > 0 else None
    income_periods = _periods(facts, INCOME_TAGS["net"], as_of)
    net = _trailing_year(income_periods) if income_periods else None
    out["trailing_12m_net_income_usd"] = round(net) if net is not None else None
    return out


def valuation(market_cap: Any, company: dict[str, Any] | None) -> dict[str, Any] | None:
    cap = _number(market_cap)
    if cap is None or cap <= 0:
        return None
    revenue = (company or {}).get("trailing_12m_revenue_usd")
    net = (company or {}).get("trailing_12m_net_income_usd")
    return {
        "market_cap_usd": round(cap),
        "price_to_sales_ttm": round(cap / revenue, 2) if revenue and revenue > 0 else None,
        "price_to_earnings_ttm": round(cap / net, 2) if net and net > 0 else None,
    }


def build_context(*, as_of: dt.datetime, reference_price: Any, stock_bars: Any, spy_bars: Any, sector: str | None,
                  sector_bars: Any, vix: Any, company_facts: Any, market_cap: Any) -> dict[str, Any]:
    company = fundamentals(company_facts, as_of)
    blocks = {
        "price_volume_and_trend": price_volume(stock_bars, as_of, reference_price),
        "market_regime": market_regime(spy_bars, sector, sector_bars, vix, as_of),
        "fundamentals": company,
        "valuation": valuation(market_cap, company),
    }
    return {
        "basis": "computed by deterministic code from completed daily sessions, SEC filings and FRED; null means not derivable",
        **blocks, "unavailable": [name for name, value in blocks.items() if value is None],
    }
