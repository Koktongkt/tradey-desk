"""Point-in-time reviewer context: pure derivations only, no network."""
import datetime as dt
import json
import unittest

import review_context as rc

AS_OF = dt.datetime(2026, 12, 7, 20, 18, tzinfo=dt.timezone.utc)


def bars(count, close=100.0, step=0.0, volume=1000.0, last=dt.date(2026, 12, 4)):
    days, day = [], last
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= dt.timedelta(days=1)
    days.reverse()
    out = []
    for i, d in enumerate(days):
        price = close + step * i
        stamp = int(dt.datetime(d.year, d.month, d.day, 5, tzinfo=dt.timezone.utc).timestamp() * 1000)
        out.append({"open": price, "high": price + 1, "low": price - 1, "close": price, "volume": volume, "timestamp": stamp})
    return out


def fact(start, end, value, filed, form="10-Q"):
    return {"start": start, "end": end, "val": value, "filed": filed, "form": form}


def facts(**tags):
    return {"facts": {"us-gaap": {k: {"units": {"USD": v}} for k, v in tags.items()}}}


REVENUE = [
    fact("2025-01-01", "2025-09-30", 700, "2025-11-05"),
    fact("2025-07-01", "2025-09-30", 250, "2025-11-05"),
    fact("2025-01-01", "2025-12-31", 1000, "2026-02-20", "10-K"),
    fact("2026-04-01", "2026-06-30", 290, "2026-08-05"),
    fact("2026-01-01", "2026-09-30", 910, "2026-11-05"),
    fact("2026-07-01", "2026-09-30", 325, "2026-11-05"),
]


class PriceVolumeTests(unittest.TestCase):
    def test_excludes_the_session_in_progress(self):
        rows = bars(60) + bars(1, close=500.0, last=dt.date(2026, 12, 7))
        out = rc.price_volume(rows, AS_OF, reference_price=100.0)
        self.assertEqual(out["last_completed_session"], "2026-12-04")
        self.assertEqual(out["return_20_sessions_pct"], 0.0)

    def test_relative_volume_compares_last_session_with_the_twenty_before_it(self):
        rows = bars(60)
        rows[-1]["volume"] = 3000.0
        self.assertEqual(rc.price_volume(rows, AS_OF, 100.0)["last_session_volume_vs_prior_20_avg"], 3.0)

    def test_move_since_last_close_uses_the_proposed_entry(self):
        self.assertEqual(rc.price_volume(bars(60), AS_OF, 105.0)["entry_vs_last_close_pct"], 5.0)

    def test_too_little_history_is_unavailable(self):
        self.assertIsNone(rc.price_volume(bars(15), AS_OF, 100.0))

    def test_short_listing_omits_only_the_long_average(self):
        out = rc.price_volume(bars(30), AS_OF, 100.0)
        self.assertIsNone(out["close_vs_50_session_avg_pct"])
        self.assertIsNotNone(out["close_vs_20_session_avg_pct"])


class RegimeTests(unittest.TestCase):
    def test_vix_never_uses_the_latest_unpublished_session(self):
        series = [("2026-12-02", 18.21), ("2026-12-03", 18.46), ("2026-12-04", 21.67), ("2026-12-07", 23.26)]
        out = rc.market_regime(bars(210), None, None, series, AS_OF)
        self.assertEqual((out["vix_close"], out["vix_date"]), (18.46, "2026-12-03"))

    def test_sector_is_reported_relative_to_spy(self):
        out = rc.market_regime(bars(210), "XLK", bars(210, close=100, step=1.0), [], AS_OF)
        self.assertEqual(out["sector_etf"], "XLK")
        self.assertGreater(out["sector_vs_spy_20_sessions_pct"], 0)

    def test_sic_mapping(self):
        self.assertEqual(rc.sector_etf("7372"), "XLK")
        self.assertEqual(rc.sector_etf("2834"), "XLV")
        self.assertEqual(rc.sector_etf("6022"), "XLF")
        self.assertEqual(rc.sector_etf("4911"), "XLU")
        self.assertIsNone(rc.sector_etf("9999"))
        self.assertIsNone(rc.sector_etf(None))


class FundamentalTests(unittest.TestCase):
    def test_growth_and_trailing_revenue(self):
        out = rc.fundamentals(facts(Revenues=REVENUE), AS_OF)
        self.assertEqual(out["latest_quarter_end"], "2026-09-30")
        self.assertEqual(out["revenue_growth_yoy_pct"], 30.0)
        self.assertEqual(out["trailing_12m_revenue_usd"], 1210)

    def test_filing_on_or_after_the_review_date_is_invisible(self):
        rows = [dict(r, filed="2026-12-07") if r["filed"] == "2026-11-05" else r for r in REVENUE]
        rows.append(fact("2025-04-01", "2025-06-30", 232, "2025-08-05"))
        out = rc.fundamentals(facts(Revenues=rows), AS_OF)
        self.assertEqual(out["latest_quarter_end"], "2026-06-30")
        self.assertEqual(out["revenue_growth_yoy_pct"], 25.0)

    def test_newest_tag_wins_over_an_abandoned_one(self):
        old = [fact("2020-07-01", "2020-09-30", 5, "2020-11-06")]
        out = rc.fundamentals(facts(Revenues=old, RevenueFromContractWithCustomerExcludingAssessedTax=REVENUE), AS_OF)
        self.assertEqual(out["latest_quarter_end"], "2026-09-30")

    def test_fourth_quarter_is_annual_minus_nine_months(self):
        rows = REVENUE[:3] + [fact("2024-10-01", "2024-12-31", 240, "2025-02-20")]
        out = rc.fundamentals(facts(Revenues=rows), dt.datetime(2026, 3, 2, 15, tzinfo=dt.timezone.utc))
        self.assertEqual(out["latest_quarter_end"], "2025-12-31")
        self.assertEqual(out["revenue_growth_yoy_pct"], 25.0)

    def test_margin_uses_the_same_quarter(self):
        income = [fact("2026-07-01", "2026-09-30", 65, "2026-11-05"), fact("2025-07-01", "2025-09-30", 25, "2025-11-05")]
        out = rc.fundamentals(facts(Revenues=REVENUE, OperatingIncomeLoss=income), AS_OF)
        self.assertEqual((out["operating_margin_pct"], out["operating_margin_year_ago_pct"]), (20.0, 10.0))

    def test_stale_or_missing_reports_are_unavailable(self):
        self.assertIsNone(rc.fundamentals(facts(Revenues=REVENUE), dt.datetime(2027, 9, 1, tzinfo=dt.timezone.utc)))
        self.assertIsNone(rc.fundamentals({"facts": {}}, AS_OF))
        self.assertIsNone(rc.fundamentals(None, AS_OF))

    def test_zero_prior_revenue_gives_no_growth_figure(self):
        rows = [dict(r, val=0) if r["end"] == "2025-09-30" else r for r in REVENUE]
        self.assertIsNone(rc.fundamentals(facts(Revenues=rows), AS_OF)["revenue_growth_yoy_pct"])


class AssembleTests(unittest.TestCase):
    def build(self, **over):
        parts = dict(as_of=AS_OF, reference_price=100.0, stock_bars=bars(210), spy_bars=bars(210), sector="XLK",
                     sector_bars=bars(210), vix=[("2026-12-03", 18.46)], company_facts=facts(Revenues=REVENUE), market_cap=12100.0)
        return rc.build_context(**{**parts, **over})

    def test_valuation_from_market_cap_and_trailing_revenue(self):
        self.assertEqual(self.build()["valuation"]["price_to_sales_ttm"], 10.0)

    def test_missing_inputs_are_named_not_invented(self):
        out = self.build(company_facts=None, market_cap=None)
        self.assertIsNone(out["fundamentals"])
        self.assertIsNone(out["valuation"])
        self.assertEqual(out["unavailable"], ["fundamentals", "valuation"])

    def test_non_finite_input_never_reaches_reviewers(self):
        rows = bars(210)
        rows[-1]["close"] = float("nan")
        json.dumps(self.build(stock_bars=rows, market_cap=float("inf")), allow_nan=False)


if __name__ == "__main__":
    unittest.main()
