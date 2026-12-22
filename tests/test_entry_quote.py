import datetime as dt
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import alert_policy
import autotrader
import broker_mcp_bridge
import candidate_retry
import gate_patterns
import run_cycle
from broker_normalization import ENTRY_QUOTE_FEED, delayed_quote_request, entry_quote, latest_trade_request

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 21, 17, 0, tzinfo=UTC)  # Monday 12:00 ET
ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "autonomy_config.json").read_text())


def trades(price=100.0, at="2026-12-21T16:59:30.123456789Z", symbol="AMGN"):
    return {"next_page_token": None, "trades": {symbol: [{"p": price, "t": at, "s": 5, "c": ["@", "I"]}]}}


def delayed(bid=99.9, ask=100.1, at="2026-12-21T16:44:59Z", symbol="AMGN"):
    return {symbol: {"bp": bid, "ap": ask, "t": at}}


class EntryQuoteTests(unittest.TestCase):
    def quote(self, t=None, d=None, now=NOW):
        return entry_quote(trades() if t is None else t, delayed() if d is None else d, "AMGN", now)

    def test_live_trade_plus_half_the_real_spread(self):
        q = self.quote(trades(100.5))
        self.assertEqual((q["bid"], q["ask"]), (100.4, 100.6))
        self.assertEqual(q["timestamp"], "2026-12-21T16:59:30.123456789Z")
        self.assertEqual((q["last_trade"], q["delayed_bid"], q["delayed_ask"]), (100.5, 99.9, 100.1))
        self.assertAlmostEqual(q["delayed_move_bps"], 50.0, places=4)
        self.assertNotIn("unavailable", q)

    def test_prices_are_whole_cents(self):
        q = self.quote(trades(154.965), delayed(154.90, 155.01))
        self.assertEqual((q["bid"], q["ask"]), (154.91, 155.02))

    def test_delayed_quote_from_before_the_open_has_its_own_reason(self):
        early = dt.datetime(2026, 12, 21, 14, 38, tzinfo=UTC)  # 09:38 ET
        q = self.quote(trades(at="2026-12-21T14:37:50Z"), delayed(at="2026-12-21T14:22:59Z"), early)
        self.assertEqual((q["bid"], q["ask"], q["unavailable"]), (None, None, "delayed_quote_before_open"))
        at_open = self.quote(trades(at="2026-12-21T14:44:50Z"), delayed(at="2026-12-21T14:30:00Z"), dt.datetime(2026, 12, 21, 14, 45, tzinfo=UTC))
        self.assertEqual(at_open["ask"], 100.1)

    def test_unusable_inputs_never_produce_a_price(self):
        nan, inf = float("nan"), float("inf")
        cases = [({"trades": {}}, None), ({}, None), (trades(0), None), (trades(nan), None), (trades(True), None), (trades("100"), None),
                 (trades(at="bad"), None), (trades(at=None), None), (trades(at="2026-12-21T16:59:30"), None), (trades(symbol="OTHER"), None),
                 (None, {}), (None, delayed(0, 100)), (None, delayed(100.2, 100.1)), (None, delayed(nan, 100)), (None, delayed(99, inf)),
                 (None, delayed(at="bad")), (None, delayed(at="2026-12-21T16:10:00Z")), (None, delayed(at="2026-12-18T20:59:00Z")),
                 (trades(1.0), delayed(0.01, 5.0)),
                 # Another symbol's quote, in every shape the bridge could hand over.
                 (None, delayed(symbol="MSFT")), (None, {"symbol": "MSFT", "bp": 99.9, "ap": 100.1, "t": "2026-12-21T16:44:59Z"}),
                 (None, {"bp": 99.9, "ap": 100.1, "t": "2026-12-21T16:44:59Z"}), (None, {"quotes": delayed(symbol="MSFT")}), (None, []),
                 (trades(at="2026-12-21T17:00:30Z"), None), (None, delayed(at="2026-12-21T17:00:30Z")),
                 (trades(1e30), delayed(1e30, 1e30)), (trades(10**400), None), (None, delayed(99, 10**400))]
        for t, d in cases:
            with self.subTest(trade=t, delayed=d):
                q = entry_quote(trades() if t is None else t, d if d is not None else delayed(), "AMGN", NOW)
                self.assertEqual((q["bid"], q["ask"], q["unavailable"]), (None, None, "unknown_spread"))

    def test_wrapped_quote_payload_is_accepted(self):
        self.assertEqual(self.quote(d={"quotes": delayed()})["ask"], 100.1)

    def test_requests_name_the_feeds_that_were_tested(self):
        self.assertEqual(delayed_quote_request("AMGN"), {"symbol": "AMGN", "feed": "delayed_sip"})
        self.assertEqual(latest_trade_request("AMGN", NOW), {"symbol": "AMGN", "start": "2026-12-21T16:30:00Z", "end": "2026-12-21T17:00:00Z",
                                                             "limit": 1, "sort": "desc", "feed": "iex"})


class GateTests(unittest.TestCase):
    def gate(self, quote, feed=ENTRY_QUOTE_FEED, limit=100.1, cfg=CFG):
        order = {"action": "BUY", "symbol": "AMGN", "limit_price": limit, "quantity": 1, "order_type": "limit"}
        errors, details = autotrader.validate_order_with_details(order, {"quote": quote, "quote_feed": feed}, cfg, 0)
        return errors, details

    def fresh(self, price=100.0, bid=99.9, ask=100.1):
        now = dt.datetime.now(UTC)
        with patch("broker_normalization.SESSION_OPEN", dt.time(0, 0)):
            q = entry_quote(trades(price, now.isoformat()), delayed(bid, ask, now.isoformat()), "AMGN", now)
        return q

    QUOTE_REASONS = {"quote_feed_unavailable", "unknown_spread", "spread_too_wide", "stale_quote", "quote_timestamp_unknown",
                     "limit_price_too_far_from_quote", "price_moved_since_delayed_quote"}

    def test_good_quote_passes_every_quote_gate(self):
        self.assertEqual(self.QUOTE_REASONS & set(self.gate(self.fresh())[0]), set())

    def test_real_spread_still_limited(self):
        errors, details = self.gate(self.fresh(bid=96.0, ask=104.0), limit=104.0)
        self.assertIn("spread_too_wide", errors)
        self.assertEqual(details["spread_too_wide"]["quote_feed"], ENTRY_QUOTE_FEED)

    def test_spread_limit_uses_the_consolidated_quote_itself(self):
        # 608 bps consolidated; re-centred on a trade 1.4% higher it would look like 599.
        errors, details = self.gate(self.fresh(price=101.4, bid=96.96, ask=103.04), limit=104.44)
        self.assertIn("spread_too_wide", errors)
        self.assertEqual((details["spread_too_wide"]["bid"], details["spread_too_wide"]["ask"], details["spread_too_wide"]["spread_bps"]), (96.96, 103.04, 608.0))

    def test_unavailable_quote_reports_only_its_real_reason_with_inputs(self):
        for reason in ("delayed_quote_before_open", "unknown_spread"):
            quote = {"bid": None, "ask": None, "timestamp": None, "last_trade": None, "delayed_bid": 99.0, "delayed_ask": 98.0, "delayed_timestamp": "x", "unavailable": reason}
            errors, details = self.gate(quote)
            self.assertEqual(self.QUOTE_REASONS & set(errors) | {reason}, {reason})
            self.assertIn(reason, errors)
            self.assertEqual(details[reason], {"quote_feed": ENTRY_QUOTE_FEED, "last_trade": None, "timestamp": None, "delayed_bid": 99.0, "delayed_ask": 98.0, "delayed_timestamp": "x"})

    def test_missing_live_price_blocks_even_with_a_good_delayed_quote(self):
        plan = {"action": "BUY", "symbol": "AMGN", "limit_price": 150.0, "quantity": 1, "order_type": "limit"}
        for side in ("bid", "ask"):
            for bad in (None, 0, -1.0, float("nan"), True, "100"):
                with self.subTest(side=side, bad=bad):
                    snap = {"quote": {**self.fresh(), side: bad}, "quote_feed": ENTRY_QUOTE_FEED}
                    self.assertIn("unknown_spread", autotrader.broker_review_validation(plan, snap, CFG, 0, 0.0, set(), [])[0])
        self.assertNotIn("unknown_spread", self.gate(self.fresh())[0])

    def test_trade_age_is_enforced_before_review_and_before_the_order_but_not_between(self):
        # The old snapshot ages while reviewers work; the fresh snapshot decides.
        quote = {**self.fresh(), "timestamp": (dt.datetime.now(UTC) - dt.timedelta(seconds=130)).isoformat()}
        plan = {"action": "BUY", "symbol": "AMGN", "limit_price": 100.1, "quantity": 1, "order_type": "limit"}
        snap = {"quote": quote, "quote_feed": ENTRY_QUOTE_FEED}
        self.assertIn("stale_quote", autotrader.pre_review_validation(plan, snap, CFG, 0, 0.0, set())[0])
        self.assertIn("stale_quote", autotrader.broker_review_validation(plan, snap, CFG, 0, 0.0, set(), [])[0])
        errors, details = autotrader.post_review_validation(plan, snap, CFG, 0, 0.0, set(), [])
        self.assertNotIn("stale_quote", errors)
        self.assertNotIn("stale_quote", details)
        self.assertIn("incomplete_trade_plan", errors)

    def test_price_that_moved_more_than_the_limit_is_blocked(self):
        errors, details = self.gate(self.fresh(price=98.4), limit=98.5)
        self.assertIn("price_moved_since_delayed_quote", errors)
        self.assertEqual(details["price_moved_since_delayed_quote"], {"delayed_move_bps": 160.0, "max_delayed_quote_move_bps": 150})
        self.assertNotIn("price_moved_since_delayed_quote", self.gate(self.fresh(price=98.6), limit=98.7)[0])

    def test_missing_cross_check_fails_closed(self):
        for bad in (None, float("nan"), "5", True):
            with self.subTest(bad=bad):
                self.assertIn("price_moved_since_delayed_quote", self.gate({**self.fresh(), "delayed_move_bps": bad})[0])
        base = {k: v for k, v in CFG.items() if k != "max_delayed_quote_move_bps"}
        for cfg in (base, *({**base, "max_delayed_quote_move_bps": bad} for bad in (None, "150", True, -1, float("inf"), float("nan")))):
            with self.subTest(limit=cfg.get("max_delayed_quote_move_bps", "missing")):  # even with no move at all
                self.assertIn("price_moved_since_delayed_quote", self.gate(self.fresh(), cfg=cfg)[0])

    def test_old_trade_is_stale(self):
        quote = {**self.fresh(), "timestamp": (dt.datetime.now(UTC) - dt.timedelta(seconds=130)).isoformat()}
        self.assertIn("stale_quote", self.gate(quote)[0])

    def test_plain_iex_quote_is_no_longer_accepted_for_entries(self):
        self.assertEqual(CFG["allowed_quote_feeds"], [ENTRY_QUOTE_FEED])
        self.assertEqual((CFG["max_delayed_quote_move_bps"], CFG["max_spread_bps"], CFG["max_quote_age_seconds"]), (150, 600, 120))
        self.assertIn("quote_feed_unavailable", self.gate(self.fresh(), feed="alpaca_iex")[0])

    def test_sizing_reports_why_there_is_no_price(self):
        for reason in ("delayed_quote_before_open", "unknown_spread"):
            details = {}
            with patch.object(autotrader, "classify_horizon", return_value=({"assigned_rubric": "swing_6_30"}, [])):
                proposal, errors = autotrader.build_canonical_proposal({"symbol": "AMGN"}, {"quote": {"bid": None, "ask": None, "unavailable": reason}}, CFG, 0.0, details=details)
            self.assertIsNone(proposal)
            self.assertEqual(errors, [reason])
            self.assertIn("delayed_timestamp", details[reason])

    def test_new_reasons_are_known_everywhere(self):
        for reason in ("price_moved_since_delayed_quote", "delayed_quote_before_open"):
            with self.subTest(reason=reason):
                self.assertIn(reason, run_cycle.ALLOWED_FAILURE_TOKENS)
                self.assertIn(reason, alert_policy.GATE_TOKENS)
                self.assertIn(reason, alert_policy.DESCRIPTIONS)
                self.assertIn(reason, candidate_retry.RETRYABLE_EXECUTION_REASONS)
        self.assertEqual(gate_patterns.PRIMARY_MEASURE["price_moved_since_delayed_quote"][0], "delayed_move_bps")


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_snapshot_prices_entries_from_trade_and_delayed_quote(self):
        from test_broker_bridge import _FakeAlpaca, _FixedDateTime
        calls = []

        class Fake(_FakeAlpaca):
            async def call(self, name, values=None):
                calls.append((name, values))
                if name == "get_stock_trades": return trades(100.5, "2026-09-01T13:59:58Z", "AAPL")
                if name == "get_stock_latest_quote": return delayed(at="2026-09-01T13:45:00Z", symbol="AAPL")
                return await super().call(name, values)

        for op, payload in (("snapshot", {"symbol": "AAPL"}), ("review", {"order": {"symbol": "AAPL"}})):
            calls.clear()
            with self.subTest(op=op), patch("broker_mcp_bridge.datetime", _FixedDateTime), patch("broker_mcp_bridge.consolidated_daily_bars", return_value=[]):
                snap = await broker_mcp_bridge.operation(Fake(), op, payload)
                self.assertEqual((snap["quote"]["bid"], snap["quote"]["ask"], snap["quote_feed"]), (100.4, 100.6, ENTRY_QUOTE_FEED))
                self.assertEqual([v for n, v in calls if n == "get_stock_latest_quote"], [{"symbol": "AAPL", "feed": "delayed_sip"}])
                self.assertEqual([v["feed"] for n, v in calls if n == "get_stock_trades"], ["iex"])


class ReviewerContextTests(unittest.TestCase):
    def test_reviewers_are_told_the_delayed_fields_are_expected(self):
        seen = {}
        with patch.object(autotrader, "_review_via_hermes", side_effect=lambda bundle, *a: seen.update(bundle)):
            autotrader.independent_reviews({}, CFG)
        text = seen["execution_policy"]["quote_basis"]
        self.assertIn("15 minutes old by design", text)
        self.assertIn("quote.timestamp", text)


if __name__ == "__main__":
    unittest.main()
