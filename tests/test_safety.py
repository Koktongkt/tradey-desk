import datetime as dt
import hashlib
import json
import subprocess
import tempfile
import threading
import unittest
from runtime_paths import hermes_cli
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import autotrader


def _protective_exit_parent(ref, **stop_overrides):
    return {
        "client_order_id": ref, "status": "filled", "symbol": "AAPL",
        "side": "buy", "position_intent": "buy_to_open", "order_class": "bracket",
        "legs": [
            {"client_order_id": "take-profit", "status": "canceled", "side": "sell",
             "position_intent": "sell_to_close", "order_class": "bracket", "type": "limit",
             "symbol": "AAPL", "qty": "1", "filled_qty": "0"},
            {"client_order_id": "stop-loss", "status": "filled", "side": "sell",
             "position_intent": "sell_to_close", "order_class": "bracket", "type": "stop",
             "symbol": "AAPL", "qty": "1", "filled_qty": "1",
             "filled_avg_price": "97.75", "filled_at": "2026-09-10T17:44:20Z",
             **stop_overrides},
        ],
    }


class TradeySafetyTests(unittest.TestCase):
    def setUp(self):
        # Entry predicates inspect policy activation even when execution is
        # disabled. Give their default ROOT an owned unactivated fixture.
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(autotrader,'ROOT',root))
        self.cfg = {
            "enabled": False,
            "broker_mode": "paper",
            "account_cap_usd": 500,
            "max_daily_orders": 2,
            "max_position_usd": 100,
            "min_price_usd": 10,
            "min_average_volume": 1000000,
            "max_spread_bps": 35,
            "allowed_quote_feeds": ["alpaca_iex"],
            "max_limit_deviation_bps": 35,
            "max_planned_risk_per_trade_usd": 25,
            "min_reward_risk": 2.0,
            "min_approval_confidence": 0.75,
            "max_research_age_minutes": 60,
            "earnings_blackout_sessions": 2,
            "allowed_instruments": ["cash_equity"],
            "banned_instruments": ["options", "margin", "crypto", "otc", "penny_stock", "illiquid_stock", "leveraged_etf", "inverse_etf"],
            "kill_switch_path": "KILL_SWITCH",
        }
        self.snapshot = {
            "buying_power": 1000.0,
            "cash": 1000.0,
            "positions": [],
            "open_orders": [],
            "asset": {"symbol": "AAPL", "tradable": True, "class": "us_equity", "exchange": "NASDAQ", "name":"Apple Inc.", "fractionable": False},
            "quote": {"bid": 99.95, "ask": 100.05, "timestamp": "2026-08-29T14:00:00Z"},
            "quote_feed": "alpaca_iex",
            "average_volume": 10_000_000,
            "volume_feed": "massive_consolidated",
            "earnings_status": "upcoming",
            "earnings_sessions_away": 8,
        }
        self.decision = {"action":"BUY","symbol":"AAPL","quantity":1,"order_type":"limit","limit_price":100.05,"stop":98.0,"target":104.2,"horizon":"5 sessions","confidence":0.82,"thesis":"Catalyst with liquid tape","risk_reward":2.075}

    def test_consensus_rejection_reasons_and_order_suppression(self):
        cases = (
            ("action disagreement", {"action": "HOLD"}, "model_disagreement", True),
            ("reviewer unavailable", None, "reviewer_unavailable", True),
            ("level disagreement", {"stop": 90.0, "target": 120.0}, "level_disagreement", False),
        )
        for label, overrides, reason, check_order in cases:
            with self.subTest(case=label):
                first = dict(self.decision)
                other = None if overrides is None else dict(self.decision, **overrides)
                result = autotrader.consensus(first, other, dict(self.cfg))
                self.assertFalse(result["approved"])
                self.assertEqual(result["reason"], reason)
                if check_order:
                    self.assertIsNone(result["order"])

    def test_fractional_quantity_can_reach_consensus(self):
        fractional = dict(self.decision, quantity=0.5)
        result = autotrader.consensus(fractional, fractional, self.cfg)
        self.assertTrue(result["approved"])
        self.assertEqual(result["order"]["quantity"], 0.5)

    def test_malformed_consensus_numbers_fail_closed(self):
        for field, value, reason in (
            ("quantity", float("inf"), "malformed_or_low_confidence"),
            ("quantity", 0.1234567891, "malformed_or_low_confidence"),
            ("limit_price", float("nan"), "malformed_or_low_confidence"),
            ("stop", float("nan"), "level_disagreement"),
        ):
            with self.subTest(field=field, value=value):
                invalid = dict(self.decision, **{field: value})
                result = autotrader.consensus(invalid, invalid, self.cfg)
                self.assertFalse(result["approved"])
                self.assertEqual(result["reason"], reason)

    def test_oversized_integer_quantity_fails_closed_without_crashing(self):
        invalid = dict(self.decision, quantity=10**1000)
        result = autotrader.consensus(invalid, invalid, self.cfg)
        self.assertTrue(result["approved"])
        errors = autotrader.validate_order(invalid, self.snapshot, self.cfg, daily_orders=0)
        self.assertIn("position_size_exceeded", errors)

    def test_low_confidence_dual_hold_is_classified_as_consensus_hold(self):
        hold = dict(self.decision, action="HOLD", confidence=0.1)
        result = autotrader.consensus(hold, hold, self.cfg)
        self.assertFalse(result["approved"])
        self.assertEqual(result["reason"], "consensus_hold")


    def test_fractional_buy_policy_asset_and_cap(self):
        cases = (
            ("valid under cap", 0.5, True, True, True, None),
            ("broker not fractionable", 0.5, False, True, False, "asset_not_fractionable"),
            ("position cap", 1.01, True, True, False, "position_size_exceeded"),
            ("policy disabled", 0.5, True, False, False, "fractional_shares_disabled"),
        )
        for label, quantity, fractionable, enabled, fresh_quote, error in cases:
            with self.subTest(case=label):
                order = dict(self.decision, quantity=quantity)
                snap = dict(self.snapshot, asset={**self.snapshot["asset"], "fractionable": fractionable},
                            quote=dict(self.snapshot["quote"]))
                if fresh_quote:
                    snap["quote"]["timestamp"] = autotrader.utcnow()
                cfg = dict(self.cfg)
                if enabled:
                    cfg["allow_fractional_shares"] = True
                errors = autotrader.validate_order(order, snap, cfg, daily_orders=0)
                if error is None:
                    self.assertEqual(errors, [])
                else:
                    self.assertIn(error, errors)


    def test_unknown_buying_power_fails_closed(self):
        snap = dict(self.snapshot, buying_power=None)
        errors = autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0)
        self.assertIn("unknown_buying_power", errors)

    def test_unknown_cash_and_etf_are_rejected(self):
        snap=dict(self.snapshot,cash=None,asset={**self.snapshot["asset"],"name":"Example 3x Bull ETF"})
        errors=autotrader.validate_order(self.decision,snap,self.cfg,daily_orders=0)
        self.assertIn("unknown_cash",errors)
        self.assertIn("fund_or_etn_forbidden",errors)

    def test_active_broker_orders_block_same_and_other_symbols(self):
        for label, symbol, status in (("other accepted", "MSFT", "accepted"),
                                      ("same new", "AAPL", "new")):
            with self.subTest(case=label):
                snap = dict(self.snapshot, open_orders=[{"symbol": symbol, "status": status}])
                self.assertIn("active_broker_order", autotrader.validate_order(
                    dict(self.decision), snap, dict(self.cfg), daily_orders=0))

    def test_valid_protective_exit_does_not_block_another_symbol(self):
        snap = dict(
            self.snapshot,
            positions=[{"symbol": "ZS", "qty": "3", "market_value": "480"}],
            open_orders=[{
                "symbol": "ZS", "status": "accepted", "side": "sell",
                "position_intent": "sell_to_close", "order_class": "oco", "qty": "3",
            }],
        )
        self.assertNotIn(
            "active_broker_order",
            autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0),
        )

    def test_oversized_or_untyped_exit_order_still_blocks(self):
        position = [{"symbol": "ZS", "qty": "3", "market_value": "480"}]
        for order in (
            {"symbol": "ZS", "status": "accepted", "side": "sell", "position_intent": "sell_to_close", "order_class": "oco", "qty": "4"},
            {"symbol": "ZS", "status": "accepted", "side": "sell", "qty": "3"},
        ):
            snap = dict(self.snapshot, positions=position, open_orders=[order])
            self.assertIn(
                "active_broker_order",
                autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0),
            )

    def test_preexisting_position_symbol_is_not_tradeable(self):
        errors = autotrader.validate_order(
            self.decision, self.snapshot, self.cfg, daily_orders=0,
            managed_exposure_usd=0.0, preexisting_symbols={"AAPL"},
        )
        self.assertIn("preexisting_position_conflict", errors)

    def test_account_cap_includes_existing_tradey_exposure(self):
        errors = autotrader.validate_order(
            self.decision, self.snapshot, self.cfg, daily_orders=0,
            managed_exposure_usd=450.0, preexisting_symbols=set(),
        )
        self.assertIn("account_cap_exceeded", errors)

    def test_baseline_is_required_and_returns_uppercase_symbols(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "baseline.json"
            with self.assertRaises(RuntimeError):
                autotrader.load_baseline_symbols(path)
            path.write_text('{"preexisting_symbols":["aapl","MSFT"]}')
            self.assertEqual(autotrader.load_baseline_symbols(path), {"AAPL", "MSFT"})

    def test_managed_exposure_uses_only_net_open_tradey_symbols(self):
        positions = [
            {"symbol": "NEW", "qty": "2", "market_value": "120"},
            {"symbol": "OLD", "qty": "9", "market_value": "5000"},
        ]
        journal = [
            {"symbol": "NEW", "action": "BUY", "quantity": 2, "status": "filled"},
            {"symbol": "CLOSED", "action": "BUY", "quantity": 1, "status": "filled"},
            {"symbol": "CLOSED", "action": "SELL", "quantity": 1, "status": "filled"},
        ]
        exposure, errors = autotrader.managed_exposure(positions, journal)
        self.assertEqual(exposure, 120.0)
        self.assertEqual(errors, [])

    def test_managed_exposure_fails_closed_when_journal_position_missing_at_broker(self):
        journal = [{"symbol": "NEW", "action": "BUY", "quantity": 1, "status": "filled"}]
        exposure, errors = autotrader.managed_exposure([], journal)
        self.assertEqual(exposure, 0.0)
        self.assertIn("managed_position_reconciliation_failed", errors)

    def test_sell_cannot_open_short(self):
        sell=dict(self.decision,action="SELL",stop=102.0,target=96.0,risk_reward=2.0)
        self.assertIn("short_sale_forbidden",autotrader.validate_order(sell,self.snapshot,self.cfg,daily_orders=0))

    def test_live_dry_run_may_review_stale_but_intact_research(self):
        candidate = {"sources": [{}, {}], "sources_verified_at": "now"}
        with patch("autotrader._dossier_intact", return_value=True):
            self.assertFalse(autotrader.research_acceptable(candidate, self.cfg, age_minutes=90, allow_stale=False))
            self.assertTrue(autotrader.research_acceptable(candidate, self.cfg, age_minutes=90, allow_stale=True))

    def test_live_dry_run_can_reach_reviews_but_never_enables_execution(self):
        # Isolate the fixture from an operator's real production kill switch.
        with tempfile.TemporaryDirectory() as td:
            kill = Path(td) / "KILL_SWITCH"
            cfg = dict(self.cfg, enabled=False, kill_switch_path=str(kill))
            self.assertEqual(autotrader.runtime_blockers(cfg, ignore_disabled=True), [])
            self.assertIn("autonomy_disabled", autotrader.runtime_blockers(cfg))
            kill.write_text("fixture hold")
            self.assertIn("kill_switch_active",
                          autotrader.runtime_blockers(cfg, ignore_disabled=True))

    def test_fixture_dry_run_writes_only_test_artifacts(self):
        source_root = Path(autotrader.__file__).resolve().parent
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "fixtures").mkdir()
            (root / "fixtures" / "dry_run_bundle.json").write_text(
                (source_root / "fixtures" / "dry_run_bundle.json").read_text()
            )
            cfg = autotrader.load_json(source_root / "autonomy_config.json")
            # This legacy dry-run fixture predates forward-only deadline metadata.
            # Preserve its original isolation assertions; real activated config is
            # covered by test_three_runtime with broker-native calendar projection.
            for key in ('pending_entry_policy','max_pending_entry_parents','entry_expiry_policy'):
                cfg.pop(key,None)
            cfg["kill_switch_path"] = str(root / "KILL_SWITCH")
            (root / "autonomy_config.json").write_text(json.dumps(cfg))

            with patch.object(autotrader, "ROOT", root):
                rc = autotrader.run(SimpleNamespace(dry_run_fixture=True, live_dry_run=False))

            self.assertEqual(rc, 2)
            self.assertFalse((root / "order_ledger.jsonl").exists())
            self.assertFalse((root / "private" / "reviews.jsonl").exists())
            fixture_rows = [
                json.loads(line)
                for line in (root / "test_artifacts" / "dry_run_order_ledger.jsonl").read_text().splitlines()
            ]
            self.assertEqual([row["status"] for row in fixture_rows], ["proposed", "rejected"])
            self.assertEqual(fixture_rows[-1]["reason"], ["dry_run_no_execution"])
            self.assertTrue((root / "test_artifacts" / "dry_run_reviews.jsonl").exists())

    def test_any_dry_run_uses_test_artifact_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger, reviews, disagreements = autotrader.output_paths(root, dry_run=True)
            self.assertEqual(ledger, root / "test_artifacts" / "dry_run_order_ledger.jsonl")
            self.assertEqual(reviews, root / "test_artifacts" / "dry_run_reviews.jsonl")
            self.assertEqual(disagreements, root / "test_artifacts" / "dry_run_disagreements.jsonl")

    def test_kill_switch_blocks_even_when_disabled_flag_changes(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "KILL_SWITCH"
            p.touch()
            cfg = dict(self.cfg, enabled=True, kill_switch_path=str(p))
            self.assertIn("kill_switch_active", autotrader.runtime_blockers(cfg))


    def test_reward_risk_and_spread_are_deterministic(self):
        bad = dict(self.decision, target=101.0)
        snap = dict(self.snapshot, quote={"bid":99.0,"ask":101.0,"timestamp":"2026-08-29T14:00:00Z"})
        errors = autotrader.validate_order(bad, snap, self.cfg, daily_orders=0)
        self.assertIn("weak_reward_to_risk", errors)
        self.assertIn("spread_too_wide", errors)

    def test_order_metric_normalization_overwrites_stale_model_ratio(self):
        order = dict(self.decision, limit_price=450.0, stop=408.0, target=510.0, risk_reward=1.84)
        normalized = autotrader.normalize_order_metrics(order)
        self.assertAlmostEqual(normalized["risk_reward"], 60 / 42)

    def test_horizon_classifier_verified_sessions_claim_and_timezone(self):
        cases = (
            ("verified five", "2026-09-08T20:00:00Z", 5,
             ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-08"],
             {"holding_sessions": 5, "assigned_rubric": "short_1_5"}, []),
            ("claim mismatch", "2026-09-09T20:00:00Z", 5,
             ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-08", "2026-09-09"],
             None, ["horizon_session_mismatch"]),
            ("New York exit date", "2026-09-09T00:30:00Z", None,
             ["2026-09-08", "2026-09-09"], 1, []),
        )
        for label, exit_at, claim, sessions, expected, expected_errors in cases:
            with self.subTest(case=label):
                candidate: dict = {"planned_exit_at": exit_at}
                if claim is not None:
                    candidate["claimed_holding_sessions"] = claim
                result, errors = autotrader.classify_horizon(candidate, {"trading_sessions": list(sessions)})
                self.assertEqual(errors, expected_errors)
                if expected is None:
                    self.assertIsNone(result)
                elif isinstance(expected, dict):
                    self.assertEqual(result, expected)
                else:
                    self.assertIsNotNone(result)
                    self.assertEqual((result or {})["holding_sessions"], expected)


    def test_deterministic_levels_by_setup_family(self):
        cases = (
            ("momentum", "breakout", "short_1_5", {"stop": 95.0, "target": 109.0, "atr_14": 4.0, "level_method": "atr_momentum"}),
            ("swing", "strategic_rerating", "swing_6_30", {"stop": 94.0, "target": 112.0, "atr_14": 4.0, "level_method": "atr_swing"}),
            ("pullback", "pullback_to_support", "short_1_5", {"stop": 97.6, "target": 102.0, "atr_14": 4.0, "level_method": "recent_structure"}),
        )
        for label, setup, rubric, expected in cases:
            with self.subTest(case=label):
                bars = [
                    {"open": 100.0, "high": 102.0, "low": 98.0, "close": 100.0, "timestamp": f"2026-08-{day:02d}"}
                    for day in range(1, 21)
                ]
                levels, errors = autotrader.derive_technical_levels(100.0, bars, setup, rubric)
                self.assertEqual(errors, [])
                self.assertEqual(levels, expected)


    def test_deterministic_levels_fail_closed_on_bad_bars(self):
        levels, errors = autotrader.derive_technical_levels(100.0, [{"high": 1}], "breakout", "short_1_5")
        self.assertIsNone(levels)
        self.assertEqual(errors, ["technical_bars_unavailable"])

    def test_canonical_proposal_uses_ask_and_stop_risk_for_integer_quantity(self):
        candidate = {
            "symbol": "AAPL", "stop": 1.0, "target": 1000.0,
            "planned_exit_at": "2026-09-04T20:00:00Z",
            "setup_type": "post_news_momentum", "thesis": "verified catalyst",
        }
        snapshot = dict(
            self.snapshot,
            quote={**self.snapshot["quote"], "ask": 100.0},
            trading_sessions=["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"],
            technical_bars=[
                {"open": 100.0, "high": 102.0, "low": 98.0, "close": 100.0, "timestamp": f"2026-08-{day:02d}"}
                for day in range(1, 21)
            ],
            technical_bars_feed="massive_consolidated_completed_daily",
        )
        cfg = dict(self.cfg, max_position_usd=500, account_cap_usd=10_000)
        proposal, errors = autotrader.build_canonical_proposal(candidate, snapshot, cfg, managed_exposure_usd=0)
        self.assertEqual(errors, [])
        self.assertEqual(proposal["limit_price"], 100.0)
        self.assertEqual(proposal["stop"], 95.0)
        self.assertEqual(proposal["target"], 109.0)
        self.assertEqual(proposal["quantity"], 5)
        self.assertEqual(proposal["planned_risk_usd"], 25.0)
        self.assertEqual(proposal["position_value_usd"], 500.0)
        self.assertEqual(proposal["level_method"], "atr_momentum")
        self.assertEqual(proposal["assigned_rubric"], "short_1_5")
        self.assertEqual(len(proposal["proposal_hash"]), 64)

    def test_rubric_score_is_deterministic_and_horizon_specific(self):
        scores = {
            "catalyst": 5, "price_volume_confirmation": 4, "technical_structure": 3,
            "market_regime": 2, "fundamental_trajectory": 1, "valuation_expectations": 0,
        }
        self.assertAlmostEqual(autotrader.rubric_confidence("short_1_5", scores), 0.68)
        self.assertAlmostEqual(autotrader.rubric_confidence("swing_6_30", scores), 0.56)

    def test_immutable_review_aggregation_uses_lower_deterministic_score(self):
        proposal = {"proposal_hash": "abc", "symbol": "AAPL", "assigned_rubric": "short_1_5"}
        first = {
            "proposal_hash": "abc", "decision": "APPROVE", "component_scores": {
                "catalyst": 4, "price_volume_confirmation": 4, "technical_structure": 4,
                "market_regime": 4, "fundamental_trajectory": 4, "valuation_expectations": 4,
            }, "fatal_flags": [], "reason_codes": ["supported"],
        }
        second = {**first, "component_scores": {key: 3 for key in first["component_scores"]}}
        result = autotrader.aggregate_proposal_reviews(proposal, [first, second], {"min_approval_confidence": 0.55})
        self.assertTrue(result["approved"])
        self.assertEqual(result["order"]["confidence"], 0.6)
        self.assertEqual(result["reviewer_confidences"], [0.8, 0.6])

    def test_immutable_review_hash_mismatch_fails_closed(self):
        proposal = {"proposal_hash": "abc", "symbol": "AAPL", "assigned_rubric": "short_1_5"}
        review = {
            "proposal_hash": "wrong", "decision": "APPROVE", "component_scores": {
                "catalyst": 5, "price_volume_confirmation": 5, "technical_structure": 5,
                "market_regime": 5, "fundamental_trajectory": 5, "valuation_expectations": 5,
            }, "fatal_flags": [], "reason_codes": [],
        }
        result = autotrader.aggregate_proposal_reviews(proposal, [review, review], {"min_approval_confidence": 0.55})
        self.assertFalse(result["approved"])
        self.assertEqual(result["reason"], "proposal_hash_mismatch")

    def test_limit_price_must_remain_close_to_execution_quote(self):
        order = dict(self.decision, limit_price=101.0)
        snap = dict(self.snapshot, quote={"bid":99.95,"ask":100.05,"timestamp":autotrader.utcnow()})
        self.assertIn("limit_price_too_far_from_quote", autotrader.validate_order(order, snap, self.cfg, daily_orders=0))

    def test_planned_stop_loss_cannot_exceed_fixed_risk_budget(self):
        order = dict(self.decision, quantity=3, limit_price=100.0, stop=90.0, target=120.0)
        snap = dict(self.snapshot, quote={"bid":99.95,"ask":100.0,"timestamp":autotrader.utcnow()})
        cfg = dict(self.cfg, max_position_usd=500, min_reward_risk=1.6)
        errors = autotrader.validate_order(order, snap, cfg, daily_orders=0)
        self.assertIn("planned_risk_exceeded", errors)

    def test_explicitly_allowed_iex_quote_enforces_spread_gate(self):
        snap = dict(
            self.snapshot,
            quote={"bid":99.0,"ask":101.0,"timestamp":autotrader.utcnow()},
            quote_feed="alpaca_iex",
        )
        errors = autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0)
        self.assertNotIn("quote_feed_unavailable", errors)
        self.assertIn("spread_too_wide", errors)

    def test_unapproved_quote_feed_fails_closed(self):
        snap = dict(self.snapshot, quote_feed="unknown_feed")
        errors = autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0)
        self.assertIn("quote_feed_unavailable", errors)

    def test_liquidity_requires_consolidated_volume_provenance(self):
        snap = dict(self.snapshot, volume_feed="alpaca_iex")
        errors = autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0)
        self.assertIn("consolidated_volume_unavailable", errors)
        self.assertNotIn("liquidity_failed", errors)

    def test_non_finite_broker_market_data_fails_closed(self):
        snap = dict(
            self.snapshot,
            average_volume=float("nan"),
            quote={"bid":float("nan"),"ask":100.05,"timestamp":autotrader.utcnow()},
        )
        errors = autotrader.validate_order(self.decision, snap, self.cfg, daily_orders=0)
        self.assertIn("liquidity_failed", errors)
        self.assertIn("unknown_spread", errors)

    def test_stale_quote_is_rejected(self):
        snap=dict(self.snapshot,quote={"bid":99.95,"ask":100.05,"timestamp":"2020-01-01T00:00:00Z"})
        cfg=dict(self.cfg,max_quote_age_seconds=120)
        self.assertIn("stale_quote",autotrader.validate_order(self.decision,snap,cfg,daily_orders=0))

    def test_earnings_status_and_holding_period_blackout(self):
        cases = (
            ("reported", "reported", None, None, None),
            ("blackout boundary", "upcoming", 2, None, "near_term_earnings"),
            ("holding period plus buffer", "upcoming", 6, 5, "near_term_earnings"),
            ("unknown", "unknown", None, None, "earnings_unknown"),
        )
        for label, status, away, holding, error in cases:
            with self.subTest(case=label):
                snap = dict(self.snapshot, earnings_status=status, earnings_sessions_away=away)
                order = dict(self.decision)
                if holding is not None:
                    order["holding_sessions"] = holding
                errors = autotrader.validate_order(order, snap, dict(self.cfg), daily_orders=0)
                if error is None:
                    self.assertNotIn("near_term_earnings", errors)
                    self.assertNotIn("earnings_unknown", errors)
                else:
                    self.assertIn(error, errors)


    def test_earnings_buffer_excludes_entry_session_from_distance(self):
        import alpha_radar
        import broker_mcp_bridge

        now = dt.datetime(2026, 10, 12, 16, 10, tzinfo=dt.timezone.utc)
        calendar = [{"date": f"2026-10-{day:02d}"} for day in
                    (12, 13, 14, 15, 16, 19, 20, 21, 22, 23, 26, 27, 28)]
        candidate = {"planned_exit_at": "2026-10-23T20:00:00Z",
                     "earnings_event_at": "2026-10-28"}
        status, away = broker_mcp_bridge.earnings_state(candidate["earnings_event_at"], calendar, now)
        snap = dict(self.snapshot, earnings_status=status, earnings_sessions_away=away,
                    trading_sessions=[row["date"] for row in calendar])
        horizon, errors = autotrader.classify_horizon(candidate, snap)
        self.assertEqual(errors, [])
        self.assertIsNotNone(horizon)
        assert horizon is not None
        self.assertEqual(horizon["holding_sessions"], 10)
        self.assertEqual(away, 12)
        self.assertIsNone(alpha_radar.earnings_intake_blocker(candidate, self.cfg, now))
        order = dict(self.decision, **horizon, planned_exit_at=candidate["planned_exit_at"])
        gates = (
            autotrader.pre_review_validation(order, snap, self.cfg, 0, 0, set()),
            autotrader.post_review_validation(order, snap, self.cfg, 0, 0, set(), []),
            autotrader.broker_review_validation(order, snap, self.cfg, 0, 0, set(), []),
        )
        for gate_errors, _ in gates:
            self.assertNotIn("near_term_earnings", gate_errors)

    def test_earnings_buffer_boundary_uses_broker_sessions(self):
        import broker_mcp_bridge

        cases = (
            # Two sessions after exit are blocked; the third is outside buffer.
            ("multi_day", "2026-10-12", "2026-10-23",
             [f"2026-10-{day:02d}" for day in
              (12, 13, 14, 15, 16, 19, 20, 21, 22, 23, 26, 27, 28)], 10),
            ("same_day_weekend", "2026-10-23", "2026-10-23",
             ["2026-10-23", "2026-10-26", "2026-10-27", "2026-10-28"], 1),
            # Labor Day is absent from the authoritative-calendar fixture.
            ("same_day_holiday", "2026-09-04", "2026-09-04",
             ["2026-09-04", "2026-09-08", "2026-09-09", "2026-09-10"], 1),
        )
        for label, entry, exit_date, sessions, expected_holding in cases:
            now = dt.datetime.fromisoformat(entry + "T15:00:00+00:00")
            calendar = [{"date": day} for day in sessions]
            horizon, errors = autotrader.classify_horizon(
                {"planned_exit_at": exit_date + "T19:45:00Z"},
                {"trading_sessions": sessions})
            self.assertEqual(errors, [])
            assert horizon is not None
            self.assertEqual(horizon["holding_sessions"], expected_holding)
            for event_date in sessions:
                with self.subTest(case=label, event=event_date):
                    status, away = broker_mcp_bridge.earnings_state(event_date, calendar, now)
                    assert away is not None
                    snap = dict(self.snapshot, earnings_status=status, earnings_sessions_away=away)
                    order = dict(self.decision, **horizon)
                    gate_errors = autotrader.validate_order(order, snap, self.cfg, daily_orders=0)
                    should_block = sessions.index(event_date) <= sessions.index(exit_date) + 2
                    self.assertEqual("near_term_earnings" in gate_errors, should_block)

    def test_outside_window_lower_bound_is_strict_and_broker_owned_at_all_gates(self):
        # Catches accepting an insufficient lower bound or candidate/model proof.
        for lower, safe in ((None, False), (True, False), (-1, False), (4, False), (5, True)):
            snap = dict(self.snapshot, earnings_status='outside_window', earnings_sessions_away=None,
                        earnings_sessions_lower_bound=lower)
            order = dict(self.decision, holding_sessions=3, earnings_sessions_lower_bound=999)
            gates = (autotrader.pre_review_validation(order, snap, self.cfg, 0, 0, set()),
                     autotrader.post_review_validation(order, snap, self.cfg, 0, 0, set(), []),
                     autotrader.broker_review_validation(order, snap, self.cfg, 0, 0, set(), []))
            for errors, _ in gates:
                self.assertEqual('earnings_unknown' not in errors, safe)
            bundle = autotrader.authoritative_bundle(order, snap, '2026-09-01T14:00:00Z')
            self.assertNotIn('earnings_sessions_lower_bound', bundle['candidate'])
            self.assertEqual(bundle['broker_snapshot'].get('earnings_sessions_lower_bound'), lower)
            self.assertEqual(autotrader.replace_broker_fields(order, snap)['earnings_sessions_lower_bound'], lower)
        missing = autotrader.replace_broker_fields({'earnings_sessions_lower_bound': 999}, {})
        self.assertIsNone(missing['earnings_sessions_lower_bound'])

    def test_snapshot_failure_provisions_missing_private_artifact_parent(self):
        # Catches reliance on an ignored directory left by an earlier run.
        artifact_root = Path(__file__).resolve().parents[1] / 'test_artifacts/broker-calendar-snapshot'
        artifact_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=artifact_root) as td:
            source_root = Path(td)
            (source_root / 'tests').mkdir(mode=0o700)
            (source_root / 'test_artifacts').mkdir(mode=0o700)
            missing_parent = source_root / 'test_artifacts/broker-calendar-snapshot'
            self.assertFalse(missing_parent.exists())
            with patch.dict(globals(), __file__=str(source_root / 'tests/test_safety.py')):
                self.test_snapshot_failure_classification_does_not_invent_authentication()
            self.assertTrue(missing_parent.is_dir())
            self.assertEqual(missing_parent.stat().st_mode & 0o777, 0o700)

    def test_snapshot_failure_classification_does_not_invent_authentication(self):
        # Catches the original unconditional AUTH_FAILURE classification.
        from test_blocker_diagnostics import _setup_root, _snapshot
        artifact_root = Path(__file__).resolve().parents[1] / 'test_artifacts/broker-calendar-snapshot'
        artifact_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=artifact_root) as td:
            root = Path(td) / 'test_artifacts'
            root.mkdir(mode=0o700)
            _setup_root(root, _snapshot())
            with patch.object(autotrader, 'ROOT', root), patch.object(autotrader, '_broker_bridge', side_effect=RuntimeError('private token /secret/account')), patch.object(autotrader, 'reconcile_managed_protection', return_value=[]):
                import contextlib, io
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = autotrader.run(autotrader.argparse.Namespace(dry_run_fixture=False, live_dry_run=False))
            self.assertEqual(output.getvalue(), 'SYSTEM_FAILURE broker_mcp_failure\n')
            self.assertEqual(code, 4)

    def test_broker_nulls_replace_model_values(self):
        model_claim = {"buying_power":999999,"positions":[{"symbol":"FAKE"}],"asset":{"tradable":True}}
        snap = {"buying_power":None,"positions":[],"asset":None}
        merged = autotrader.replace_broker_fields(model_claim, snap)
        self.assertIsNone(merged["buying_power"])
        self.assertEqual(merged["positions"], [])
        self.assertIsNone(merged["asset"])

    def test_pending_order_intents_use_latest_ledger_status(self):
        intents = [
            {"client_order_id": "tradey-open", "plan": self.decision},
            {"client_order_id": "tradey-done", "plan": self.decision},
        ]
        ledger = [
            {"client_order_id": "tradey-open", "status": "placed"},
            {"client_order_id": "tradey-open", "status": "new"},
            {"client_order_id": "tradey-done", "status": "placed"},
            {"client_order_id": "tradey-done", "status": "filled"},
        ]
        self.assertEqual(autotrader.pending_order_intents(ledger, intents), [intents[0]])

    def test_shared_numeric_precision_rejects_bool_nonfinite_and_excess_digits(self):
        self.assertTrue(autotrader._valid_positive_decimal(1.234, 3))
        self.assertFalse(autotrader._valid_positive_decimal(True, 3))
        self.assertFalse(autotrader._valid_positive_decimal(float("inf"), 3))
        self.assertFalse(autotrader._valid_positive_decimal(1.2345, 3))
        self.assertFalse(autotrader._valid_positive_decimal(0, 3))

    def test_shared_latest_order_statuses_preserve_missing_and_empty_references(self):
        ledger = [
            {"client_order_id": "open", "status": "placed"},
            {"client_order_id": "open", "status": "filled"},
            {"client_order_id": "empty", "status": None},
            {"client_order_id": None, "status": "placed"},
        ]
        self.assertEqual(
            autotrader._latest_order_statuses(ledger),
            {"open": "filled", "empty": ""},
        )

    def test_daily_order_count_deduplicates_order_lifecycle_rows(self):
        class SessionDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                instant = cls(2026, 9, 16, 14, tzinfo=dt.timezone.utc)
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

        # Legacy ledger timestamps and the NY quota day must refer to the same
        # fixed session, even when the host's UTC and NY dates differ.
        with patch("autotrader.dt.datetime", SessionDateTime), tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ledger.jsonl"
            today = autotrader.utcnow()[:10]
            rows = [
                {"timestamp": today + "T10:00:00Z", "status": "placed", "client_order_id": "same"},
                {"timestamp": today + "T10:01:00Z", "status": "filled", "client_order_id": "same"},
            ]
            path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
            self.assertEqual(autotrader._daily_order_count(path), 1)

    def test_pending_fill_is_reconciled_and_journaled_on_later_cycle(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-pending"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "new"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            broker = lambda operation, payload: {
                "client_order_id": ref, "status": "filled", "symbol": self.decision["symbol"],
                "side": self.decision["action"].lower(), "qty": str(self.decision["quantity"]),
                "type": "limit", "order_class": "bracket",
                "filled_qty": str(self.decision["quantity"]), "filled_avg_price": "100.01",
            }
            autotrader.reconcile_pending_orders(ledger, intents, journal, broker)
            self.assertEqual(json.loads(journal.read_text())["status"], "filled")
            self.assertEqual(json.loads(ledger.read_text().splitlines()[-1])["status"], "filled")

    def test_filled_bracket_stop_is_journaled_as_sell_and_parent_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            journal.write_text(json.dumps({
                "symbol": "AAPL", "action": "BUY", "quantity": 1, "entry": 100.01,
                "status": "filled",
            }) + "\n")
            calls = []
            def broker(operation, payload):
                calls.append((operation, payload))
                return {"orders": [_protective_exit_parent(ref)]}

            updates = autotrader.reconcile_managed_exits(ledger, intents, journal, broker)

            rows = [json.loads(line) for line in journal.read_text().splitlines()]
            self.assertEqual(calls, [("reconcile_many", {"client_order_ids": [ref]})])
            self.assertEqual(len(updates), 1)
            self.assertEqual(rows[-1]["action"], "SELL")
            self.assertEqual(rows[-1]["entry"], 97.75)
            self.assertEqual(rows[-1]["exit_reason"], "protective_stop")
            self.assertEqual(rows[-1]["timestamp"], "2026-09-10T17:44:20Z")
            self.assertEqual(json.loads(ledger.read_text().splitlines()[-1])["status"], "closed")

    def test_unlinked_sell_fill_cannot_suppress_parent_exit_reconciliation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            journal.write_text("\n".join(json.dumps(row) for row in [
                {"symbol": "AAPL", "action": "BUY", "quantity": 1, "status": "filled"},
                {"symbol": "AAPL", "action": "SELL", "quantity": 1, "status": "filled"},
            ]) + "\n")
            broker = lambda operation, payload: {"orders": [_protective_exit_parent(ref)]}

            updates = autotrader.reconcile_managed_exits(ledger, intents, journal, broker)

            self.assertEqual(len(updates), 1)
            self.assertEqual(len(journal.read_text().splitlines()), 3)
            self.assertEqual(updates[0]["parent_client_order_id"], ref)
            self.assertEqual(json.loads(ledger.read_text().splitlines()[-1])["status"], "closed")

    def test_partial_protective_exit_fails_closed_without_closing_parent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            journal.write_text(json.dumps({"symbol": "AAPL", "action": "BUY", "quantity": 1, "status": "filled"}) + "\n")
            broker = lambda operation, payload: {"orders": [
                _protective_exit_parent(ref, filled_qty="0.5")
            ]}

            with self.assertRaisesRegex(RuntimeError, "managed_exit_reconciliation_invalid"):
                autotrader.reconcile_managed_exits(ledger, intents, journal, broker)

            self.assertEqual(len(journal.read_text().splitlines()), 1)
            self.assertEqual(json.loads(ledger.read_text().splitlines()[-1])["status"], "filled")

    def test_filled_parent_without_leg_list_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            journal.write_text(json.dumps({"symbol": "AAPL", "action": "BUY", "quantity": 1, "status": "filled"}) + "\n")
            broker = lambda operation, payload: {"orders": [{
                "client_order_id": ref, "status": "filled", "symbol": "AAPL",
                "side": "buy", "position_intent": "buy_to_open", "order_class": "bracket",
            }]}

            with self.assertRaisesRegex(RuntimeError, "managed_exit_reconciliation_invalid"):
                autotrader.reconcile_managed_exits(ledger, intents, journal, broker)

    def test_duplicate_parent_responses_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            parent = {"client_order_id": ref, "status": "filled"}
            broker = lambda operation, payload: {"orders": [parent, parent]}

            with self.assertRaisesRegex(RuntimeError, "managed_exit_reconciliation_invalid"):
                autotrader.reconcile_managed_exits(ledger, intents, journal, broker)

            self.assertFalse(journal.exists())

    def test_parent_specific_closure_key_recovers_ledger_without_duplicate_sell(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            leg_ref = "stop-loss"
            filled_at = "2026-09-10T17:44:20Z"
            closure_key = autotrader.hashlib.sha256(f"{ref}|{leg_ref}|{filled_at}".encode()).hexdigest()
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            journal.write_text(json.dumps({
                "symbol": "AAPL", "action": "SELL", "quantity": 1, "status": "filled",
                "closure_key": closure_key, "parent_client_order_id": ref,
            }) + "\n")
            updates = autotrader.reconcile_managed_exits(
                ledger, intents, journal, lambda operation, payload: {"orders": [
                    _protective_exit_parent(ref, client_order_id=leg_ref, filled_at=filled_at)
                ]},
            )

            self.assertEqual(updates, [])
            self.assertEqual(len(journal.read_text().splitlines()), 1)
            self.assertEqual(json.loads(ledger.read_text().splitlines()[-1])["status"], "closed")

    def test_concurrent_exit_reconciliation_journals_one_sell(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = root / "ledger.jsonl"
            intents = root / "intents.jsonl"
            journal = root / "journal.jsonl"
            ref = "tradey-filled"
            ledger.write_text(json.dumps({"client_order_id": ref, "status": "filled"}) + "\n")
            (root / "private").mkdir(exist_ok=True)
            intents.write_text(json.dumps({"client_order_id": ref, "plan": self.decision}) + "\n")
            journal.write_text(json.dumps({"symbol": "AAPL", "action": "BUY", "quantity": 1, "status": "filled"}) + "\n")
            parent = _protective_exit_parent(ref)
            barrier = threading.Barrier(2)
            real_sha256 = autotrader.hashlib.sha256
            def synchronized_sha256(value=b""):
                if isinstance(value, bytes) and value.startswith(f"{ref}|".encode()):
                    barrier.wait(timeout=5)
                return real_sha256(value)
            results = []
            errors = []
            def worker():
                try:
                    results.append(autotrader.reconcile_managed_exits(
                        ledger, intents, journal,
                        lambda operation, payload: {"orders": [parent]},
                    ))
                except Exception as error:
                    errors.append(error)

            with patch("autotrader.hashlib.sha256", side_effect=synchronized_sha256):
                threads = [threading.Thread(target=worker) for _ in range(2)]
                for thread in threads: thread.start()
                for thread in threads: thread.join(timeout=10)

            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(errors, [])
            self.assertEqual(sum(len(result) for result in results), 1)
            self.assertEqual(len(journal.read_text().splitlines()), 2)
            self.assertEqual(len(ledger.read_text().splitlines()), 2)

    def test_idempotency_reference_is_stable(self):
        a = autotrader.idempotency_ref(self.decision, "2026-08-29")
        b = autotrader.idempotency_ref(dict(reversed(list(self.decision.items()))), "2026-08-29")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("tradey-"))

    def test_fill_journal_requires_confirmed_fill(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"trade_journal.jsonl"
            autotrader.journal_confirmed_fill(path, self.decision, {"status":"partially_filled","filled_qty":"0.5"})
            self.assertFalse(path.exists())
            autotrader.journal_confirmed_fill(path, self.decision, {"status":"filled","filled_qty":"1","filled_avg_price":"100.02"})
            row=json.loads(path.read_text().strip())
            self.assertEqual(row["status"], "filled")
            self.assertEqual(row["entry"], 100.02)
    def test_authoritative_bundle_contains_only_deterministic_broker_snapshot(self):
        snapshot = dict(self.snapshot, account_id="secret", invented="value")
        bundle = autotrader.authoritative_bundle({"symbol": "AAPL", "average_volume": 99, "volume_feed": "claimed"}, snapshot, "2026-08-29T14:00:00Z")
        self.assertEqual(set(bundle["broker_snapshot"]), set(autotrader.BROKER_FIELDS) | {"captured_at"})
        self.assertNotIn("account_id", bundle["broker_snapshot"])
        self.assertNotIn("invented", bundle["broker_snapshot"])
        self.assertNotIn("average_volume", bundle["candidate"])
        self.assertNotIn("volume_feed", bundle["candidate"])

    def test_nous_reviewer_uses_explicit_model_and_no_tools(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout='{"proposal_hash":"abc","decision":"HOLD","component_scores":{"catalyst":2,"price_volume_confirmation":2,"technical_structure":2,"market_regime":2,"fundamental_trajectory":2,"valuation_expectations":2},"fatal_flags":["weak_setup"],"reason_codes":["insufficient_confirmation"]}\n\nsession_id: test',
            stderr="",
        )
        proposal = {"proposal_hash": "abc", "assigned_rubric": "short_1_5", "symbol": "AAPL"}
        with patch("autotrader.subprocess.run", return_value=completed) as run:
            result = autotrader._review_via_hermes(
                {"proposal": proposal, "rubric_weights": autotrader.RUBRIC_WEIGHTS["short_1_5"]},
                "nous",
                "deepseek/deepseek-v4.1-flash",
            )
        self.assertEqual(result["decision"], "HOLD")
        self.assertEqual(result["proposal_hash"], "abc")
        cmd = run.call_args.args[0]
        self.assertIn("--provider", cmd)
        self.assertEqual(cmd[cmd.index("--provider") + 1], "nous")
        self.assertEqual(cmd[cmd.index("-m") + 1], "deepseek/deepseek-v4.1-flash")
        self.assertEqual(cmd[cmd.index("-t") + 1], "")
        self.assertIn("--safe-mode", cmd)
        prompt = run.call_args.kwargs["input"]
        self.assertIn("Fail closed with HOLD when evidence is incomplete", prompt)
        self.assertIn("Do not alter or repeat executable order fields", prompt)
        self.assertIn("component_scores", prompt)
        self.assertIn("integer from 0 through 5", prompt)
        self.assertIn("proposal_hash", prompt)
        self.assertIn("Raw bar arrays are intentionally excluded", prompt)
        self.assertIn("must not treat their absence as a fatal evidence gap", prompt)
        self.assertNotIn("choose a whole-share quantity", prompt)

    def test_reviewer_request_seam_preserves_command_and_immutable_bundle(self):
        bundle = {"proposal": {"proposal_hash": "abc"}, "evidence": {"z": 1, "a": 2}}
        cmd, prompt = autotrader._review_request(bundle, "nous", "model-pin")
        self.assertEqual(cmd, [
            hermes_cli(), "chat", "-Q", "--source", "tool",
            "--provider", "nous", "-m", "model-pin", "-t", "", "--safe-mode",
            "--max-turns", "1", "--query-file", "-",
        ])
        self.assertTrue(prompt.endswith("Evidence:\n" + json.dumps(bundle, sort_keys=True, separators=(",", ":"))))
        self.assertIn("Raw bar arrays are intentionally excluded", prompt)
        # Golden digest of the entire HEAD reviewer prompt for this fixed evidence bundle.
        self.assertEqual(hashlib.sha256(prompt.encode()).hexdigest(),
                         "d307ce65f0bf3d4d28ce008d64b535bd661029966edea1ed459b6dfd6ee117ed")

    def test_safe_mode_reviewer_avoids_gateway_client_unsupported_flags(self):
        # --safe-mode routes `hermes chat` through the gateway transport client,
        # which refuses these flags with exit 2 before any model call.
        cmd, _ = autotrader._review_request({"proposal": {"proposal_hash": "abc"}}, "nous", "model-pin")
        self.assertIn("--safe-mode", cmd)
        unsupported = {"--run-budget", "--image", "--worktree", "-w", "--no-restore-cwd", "--verbose", "-v", "--compact"}
        self.assertFalse(unsupported & set(cmd), sorted(unsupported & set(cmd)))
        self.assertFalse(any(token.startswith("--run-budget=") for token in cmd))

    def _reviewer_diagnostics(self):
        path = autotrader.ROOT / "private" / "reviewer_diagnostics.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_reviewer_launch_refusal_is_recorded_privately_and_fails_closed(self):
        refused = subprocess.CompletedProcess([], 2, "", "Error: Unsupported gateway CLI options: --run-budget. No local fallback or policy changes were made.\n  --run-budget: use `agent.run_budget_seconds` in config.yaml\n")
        with patch("autotrader.subprocess.run", return_value=refused):
            result = autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "z-ai/glm-5.3-flash")
        self.assertIsNone(result)
        rows = self._reviewer_diagnostics()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["stage"], "review")
        self.assertEqual(row["model"], "z-ai/glm-5.3-flash")
        self.assertEqual(row["attempt"], "initial")
        self.assertEqual(row["outcome"], "nonzero_exit")
        self.assertEqual(row["returncode"], 2)
        self.assertEqual(row["stderr_category"], "unsupported_cli_option")
        self.assertTrue(row["stderr_first_line"].startswith("Error: Unsupported gateway CLI options: --run-budget"))
        self.assertIsInstance(row["duration_ms"], int)
        self.assertNotIn("abc", json.dumps(row))  # no evidence/prompt content
        path = autotrader.ROOT / "private" / "reviewer_diagnostics.jsonl"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_reviewer_timeout_launch_error_and_repair_are_classified(self):
        with patch("autotrader.subprocess.run", side_effect=subprocess.TimeoutExpired(["hermes"], 150)):
            self.assertIsNone(autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "m-a"))
        with patch("autotrader.subprocess.run", side_effect=FileNotFoundError("hermes")):
            self.assertIsNone(autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "m-b"))
        malformed = subprocess.CompletedProcess([], 0, "not json", "")
        repaired = subprocess.CompletedProcess([], 0, '{"decision":"HOLD"}', "")
        with patch("autotrader.subprocess.run", side_effect=[malformed, repaired]):
            self.assertEqual(autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "m-c"), {"decision": "HOLD"})
        rows = [(r["model"], r["attempt"], r["outcome"]) for r in self._reviewer_diagnostics()]
        self.assertEqual(rows, [("m-a", "initial", "timeout"), ("m-b", "initial", "launch_error"),
                                ("m-c", "initial", "parse_failed"), ("m-c", "repair", "ok")])

    def test_reviewer_diagnostic_write_failure_never_changes_review_result(self):
        ok = subprocess.CompletedProcess([], 0, '{"decision":"HOLD"}', "")
        failed = subprocess.CompletedProcess([], 1, "", "boom")
        with patch("autotrader._append_reviewer_diagnostic_row", side_effect=OSError("disk")):
            with patch("autotrader.subprocess.run", return_value=ok):
                self.assertEqual(autotrader._review_via_hermes({"proposal": {}}, "nous", "m"), {"decision": "HOLD"})
            with patch("autotrader.subprocess.run", return_value=failed):
                self.assertIsNone(autotrader._review_via_hermes({"proposal": {}}, "nous", "m"))

    def test_reviewer_output_without_exact_decision_is_unavailable_not_persisted_raw(self):
        # Anything persisted to reviews.jsonl must satisfy the strict history
        # reader; otherwise one bad row stops every later radar reuse scan.
        import review_history
        good = {"proposal_hash": "abc", "decision": "HOLD", "component_scores": {}, "fatal_flags": [], "reason_codes": []}
        variants = [dict(good, decision=None), dict(good, decision=""), dict(good, decision="HOLD "),
                    dict(good, decision="hold"), dict(good, decision="REJECT"), dict(good, decision=1),
                    {k: v for k, v in good.items() if k != "decision"}, {"action": "HOLD"}, {"error": "x"}]
        for variant in variants:
            with self.subTest(variant=variant):
                completed = subprocess.CompletedProcess([], 0, json.dumps(variant), "")
                with patch("autotrader.subprocess.run", return_value=completed) as run:
                    result = autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "m")
                self.assertIsNone(result)
                self.assertEqual(run.call_count, 1)  # no extra repair call
                review_history.validated_reviews([{"dossier_hash": "d", "reviews": [result, good]}], "d")
        outcomes = [r["outcome"] for r in self._reviewer_diagnostics()]
        self.assertEqual(outcomes, ["invalid_decision"] * len(variants))

    def test_reviewer_exact_decisions_pass_through_unchanged(self):
        for decision in ("APPROVE", "HOLD"):
            value = {"proposal_hash": "abc", "decision": decision, "component_scores": {"catalyst": 3}, "fatal_flags": [], "reason_codes": ["r"]}
            completed = subprocess.CompletedProcess([], 0, json.dumps(value), "")
            with patch("autotrader.subprocess.run", return_value=completed):
                self.assertEqual(autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "m"), value)

    def test_repaired_reviewer_output_is_also_admitted_strictly(self):
        malformed = subprocess.CompletedProcess([], 0, "not json", "")
        bad_repair = subprocess.CompletedProcess([], 0, '{"decision": "REJECT"}', "")
        with patch("autotrader.subprocess.run", side_effect=[malformed, bad_repair]) as run:
            self.assertIsNone(autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "m"))
        self.assertEqual(run.call_count, 2)
        self.assertEqual([(r["attempt"], r["outcome"]) for r in self._reviewer_diagnostics()],
                         [("initial", "parse_failed"), ("repair", "invalid_decision")])

    def test_reviewer_process_seam_passes_exact_input_and_timeout(self):
        completed = subprocess.CompletedProcess([], 0, '{"decision":"HOLD"}', "")
        with patch("autotrader.subprocess.run", return_value=completed) as launch:
            self.assertIs(autotrader._run_reviewer_process(["review"], "prompt", 19), completed)
        launch.assert_called_once_with(["review"], input="prompt", capture_output=True,
                                       text=True, timeout=19, cwd=autotrader.ROOT)

    def test_reviewer_retries_once_only_to_reformat_unparseable_output(self):
        malformed = subprocess.CompletedProcess(args=[], returncode=0, stdout="APPROVE; scores catalyst five", stderr="")
        repaired = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout='{"proposal_hash":"abc","decision":"HOLD","component_scores":{"catalyst":2,"price_volume_confirmation":2,"technical_structure":2,"market_regime":2,"fundamental_trajectory":2,"valuation_expectations":2},"fatal_flags":["original_not_machine_readable"],"reason_codes":["format_repaired"]}',
            stderr="",
        )
        bundle = {"proposal": {"proposal_hash": "abc"}}
        with patch("autotrader.subprocess.run", side_effect=[malformed, repaired]) as run:
            result = autotrader._review_via_hermes(bundle, "nous", "z-ai/glm-5.3-flash")
        self.assertEqual(result["decision"], "HOLD")
        self.assertEqual(run.call_count, 2)
        repair_prompt = run.call_args_list[1].kwargs["input"]
        self.assertIn("formatting repair only", repair_prompt.lower())
        self.assertIn("Do not reconsider", repair_prompt)
        self.assertIn("APPROVE; scores catalyst five", repair_prompt)
        self.assertEqual(hashlib.sha256(repair_prompt.encode()).hexdigest(),
                         "14f4b9a02cd18a0681c958e9d06dca19296424dcb8a515700cac365d697d7398")

    def test_reviewer_does_not_retry_model_or_process_failure(self):
        failed = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="failure")
        with patch("autotrader.subprocess.run", return_value=failed) as run:
            result = autotrader._review_via_hermes({"proposal": {"proposal_hash": "abc"}}, "nous", "z-ai/glm-5.3-flash")
        self.assertIsNone(result)
        self.assertEqual(run.call_count, 1)

    def test_reviewer_prompt_defines_limit_deviation_against_fresh_executable_quote(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout='{"proposal_hash":"abc","decision":"HOLD","component_scores":{},"fatal_flags":[],"reason_codes":[]}',
            stderr="",
        )
        with patch("autotrader.subprocess.run", return_value=completed) as run:
            autotrader._review_via_hermes({"proposal":{"proposal_hash":"abc"}},"nous","z-ai/glm-5.3-flash")
        prompt=run.call_args.kwargs["input"]
        self.assertIn("BUY against the fresh ask and SELL against the fresh bid",prompt)
        self.assertIn("Never compare the limit with a model-authored research price",prompt)

    def test_shadow_recording_runs_only_for_real_cycles_and_uses_isolated_path(self):
        candidate = {"candidate_id": "cand", "spy_price": 500.0}
        proposal = {"proposal_hash": "hash"}
        aggregate = {"approved": False}
        with tempfile.TemporaryDirectory() as td, patch.object(autotrader, "ROOT", Path(td)), patch("autotrader.record_shadow_decision") as record:
            autotrader.record_shadow_if_live(SimpleNamespace(dry_run_fixture=True, live_dry_run=False), candidate, proposal, aggregate, "now")
            autotrader.record_shadow_if_live(SimpleNamespace(dry_run_fixture=False, live_dry_run=True), candidate, proposal, aggregate, "now")
            self.assertEqual(record.call_count, 0)
            autotrader.record_shadow_if_live(SimpleNamespace(dry_run_fixture=False, live_dry_run=False), candidate, proposal, aggregate, "now")
            self.assertEqual(record.call_count, 1)
            self.assertEqual(record.call_args.args[0], Path(td) / "test_artifacts" / "shadow" / "decisions.jsonl")

    def test_config_pins_two_distinct_nous_reviewer_models(self):
        cfg = autotrader.load_json(Path(autotrader.__file__).resolve().parent / "autonomy_config.json")
        self.assertIs(cfg["allow_fractional_shares"], False)
        self.assertEqual(cfg["max_position_usd"], 750)
        self.assertEqual(cfg["max_single_share_usd"], 1250)
        self.assertEqual(cfg["allowed_quote_feeds"], ["alpaca_iex_trade_delayed_sip_spread"])
        self.assertEqual(cfg["max_delayed_quote_move_bps"], 150)
        self.assertEqual(cfg["max_limit_deviation_bps"], 150)
        self.assertEqual(cfg["max_spread_bps"], 600)
        self.assertEqual(cfg["max_planned_risk_per_trade_usd"], 40)
        self.assertEqual(cfg["min_reward_risk"], 1.6)
        self.assertEqual(cfg["min_approval_confidence"], 0.52)
        self.assertEqual(
            cfg["research_model"],
            {"provider": "nous", "model": "deepseek/deepseek-v4.1-flash-1214", "checkpoint": "DeepSeek-V4.1-Flash-1214"},
        )
        self.assertEqual(
            cfg["review_model"],
            {"provider": "nous", "model": "z-ai/glm-5.3-flash", "checkpoint": "GLM-5.3-Flash"},
        )

    def test_independent_reviews_dispatch_both_configured_models(self):
        cfg = {
            "research_model": {"provider": "nous", "model": "deepseek/deepseek-v4.1-flash"},
            "review_model": {"provider": "nous", "model": "z-ai/glm-5.3-flash"},
            "max_position_usd": 500,
            "allow_fractional_shares": False,
            "min_reward_risk": 1.6,
            "min_approval_confidence": 0.52,
            "max_limit_deviation_bps": 35,
        }
        bundle = {"candidate": {"symbol": "AAPL"}}
        with patch("autotrader._review_via_hermes", side_effect=[{"reviewer": "A"}, {"reviewer": "B"}]) as review:
            results = autotrader.independent_reviews(bundle, cfg)
        self.assertEqual(results, [{"reviewer": "A"}, {"reviewer": "B"}])
        autotrader_rule = ("quantity x limit_price must not exceed max_position_usd, except that a stock whose "
                           "limit_price is above max_position_usd and at most max_single_share_usd may be bought "
                           "as exactly one whole share")
        for call in review.call_args_list:
            self.assertEqual(
                call.args[0]["execution_policy"],
                {
                    "max_position_usd": 500,
                    "max_single_share_usd": 500.0,
                    "single_share_rule": autotrader_rule,
                    "allow_fractional_shares": False,
                    "min_reward_risk": 1.6,
                    "min_approval_confidence": 0.52,
                    "max_limit_deviation_bps": 35,
                    "limit_deviation_reference": "fresh_executable_side_quote",
                    "limit_deviation_formula": "abs(approved_limit-reference)/reference*10000",
                    "quote_basis": "bid/ask is the latest live IEX trade plus or minus half the consolidated spread; quote.timestamp is that live trade. delayed_* fields are about 15 minutes old by design, are used only for the spread and a price cross-check, and are not evidence of a stale quote",
                    "candidate_prices_authoritative": False,
                },
            )
        calls = {(call.args[1], call.args[2]) for call in review.call_args_list}
        self.assertEqual(calls, {
            ("nous", "deepseek/deepseek-v4.1-flash"),
            ("nous", "z-ai/glm-5.3-flash"),
        })


if __name__ == "__main__":
    unittest.main()
