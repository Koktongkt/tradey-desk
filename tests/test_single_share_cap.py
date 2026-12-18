"""One-whole-share exception: a stock priced above the $500 position cap but no
more than max_single_share_usd ($750) may be bought as exactly one share; every
other trade keeps the normal position cap."""
import datetime as dt
import unittest
from decimal import Decimal

import alpha_radar
import autotrader
import position_caps
from support_fixtures import broker_snapshot, policy_config


def cfg(single=750):
    c = policy_config()
    c["max_position_usd"] = 500
    if single is None:
        c.pop("max_single_share_usd", None)
    else:
        c["max_single_share_usd"] = single
    return c


def snapshot(price):
    now = dt.datetime.now(dt.timezone.utc)
    return broker_snapshot(
        captured_at=now.isoformat().replace("+00:00", "Z"), cash=10000.0,
        quote={"bid": price - 0.05, "ask": price, "timestamp": now.isoformat().replace("+00:00", "Z")},
        earnings_status="upcoming", earnings_sessions_away=9,
        trading_sessions=[(now.date() + dt.timedelta(days=i)).isoformat() for i in range(31)])


def order(qty, price):
    return {"action": "BUY", "symbol": "DELL", "quantity": qty, "order_type": "limit", "limit_price": price,
            "stop": round(price * 0.95, 2), "target": round(price * 1.12, 2), "confidence": 0.9, "horizon": "3 sessions"}


class PositionCapTests(unittest.TestCase):
    def test_normal_prices_keep_the_base_cap(self):
        for price in (5, 30, 499.99, 500):
            self.assertEqual(position_caps.position_cap(cfg(), price), Decimal("500"), price)

    def test_price_above_base_up_to_single_share_cap_allows_exactly_one_share(self):
        for price in (500.01, 620, 750):
            cap = position_caps.position_cap(cfg(), price)
            self.assertEqual(cap, Decimal(str(price)))
            self.assertEqual(int(cap / Decimal(str(price))), 1)

    def test_above_single_share_cap_or_without_setting_stays_unaffordable(self):
        self.assertEqual(position_caps.position_cap(cfg(), 750.01), Decimal("500"))
        self.assertEqual(position_caps.position_cap(cfg(single=None), 620), Decimal("500"))
        self.assertEqual(position_caps.max_share_price(cfg(single=None)), Decimal("500"))
        self.assertEqual(position_caps.max_share_price(cfg()), Decimal("750"))

    def test_setting_below_base_never_shrinks_the_base_cap(self):
        self.assertEqual(position_caps.position_cap(cfg(single=300), 100), Decimal("500"))
        self.assertEqual(position_caps.max_share_price(cfg(single=300)), Decimal("500"))

    def test_invalid_prices_get_the_base_cap(self):
        for price in (None, "x", float("nan"), -1, True):
            self.assertEqual(position_caps.position_cap(cfg(), price), Decimal("500"))


class ValidationTests(unittest.TestCase):
    def errors(self, qty, price, c=None):
        e, _ = autotrader.validate_order_with_details(order(qty, price), snapshot(price), c or cfg(), 0, 0.0, set())
        return e

    def test_one_share_of_a_620_stock_passes_the_size_check(self):
        self.assertNotIn("position_size_exceeded", self.errors(1, 620.0))

    def test_two_shares_of_a_620_stock_exceed_the_cap(self):
        self.assertIn("position_size_exceeded", self.errors(2, 620.0))

    def test_normal_stock_still_capped_at_500(self):
        self.assertIn("position_size_exceeded", self.errors(6, 90.0))   # $540
        self.assertNotIn("position_size_exceeded", self.errors(5, 90.0))  # $450

    def test_without_the_setting_a_620_share_is_rejected(self):
        self.assertIn("position_size_exceeded", self.errors(1, 620.0, cfg(single=None)))


class IntakeTests(unittest.TestCase):
    def preflight(self, price, c=None):
        return alpha_radar.candidate_preflight({"price": price, "planned_exit_at": "2099-01-01T00:00:00Z"}, c or cfg())

    def test_intake_admits_prices_up_to_the_single_share_cap(self):
        self.assertNotIn("whole_share_unaffordable", self.preflight(620))
        self.assertIn("whole_share_unaffordable", self.preflight(760))
        self.assertIn("whole_share_unaffordable", self.preflight(620, cfg(single=None)))

    def test_prompts_state_the_single_share_price_limit(self):
        c = cfg()
        self.assertIn("$750", alpha_radar.research_prompt(c))
        self.assertIn("-$750 intake range", alpha_radar.discovery_prompt(c))

    def test_reviewers_see_the_exception(self):
        captured = {}

        def fake(bundle, provider, model):
            captured.update(bundle["execution_policy"])
            return None
        c = cfg()
        c["research_model"] = c["review_model"] = {"provider": "p", "model": "m"}
        original = autotrader._review_via_hermes
        autotrader._review_via_hermes = fake
        try:
            autotrader.independent_reviews({}, c)
        finally:
            autotrader._review_via_hermes = original
        self.assertEqual(captured["max_position_usd"], 500)
        self.assertEqual(captured["max_single_share_usd"], 750)
        self.assertIn("exactly one whole share", captured["single_share_rule"])


class DashboardStatusTests(unittest.TestCase):
    def test_desk_status_publishes_and_renders_the_exception(self):
        import public_dashboard
        self.assertIn("max_single_share_usd", public_dashboard.SAFE_STATUS)
        self.assertIn("1 share ≤ ${money(s.max_single_share_usd)}", public_dashboard.html_template())


if __name__ == "__main__":
    unittest.main()
