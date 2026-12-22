import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import broker_mcp_bridge


class _FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 9, 1, 14, 0, tzinfo=tz or timezone.utc)


class _FakeAlpaca:
    async def call(self, name, values=None):
        responses = {
            "get_account_info": {"cash": "1000", "buying_power": "1000"},
            "get_all_positions": [],
            "get_orders": [],
            "get_asset": {"symbol": "AAPL", "tradable": True, "asset_class": "us_equity", "exchange": "NASDAQ", "name": "Apple Inc.", "fractionable": True},
            "get_stock_trades": {"next_page_token": None, "trades": {"AAPL": [{"p": 100.05, "t": "2026-09-01T14:00:00Z"}]}},
            "get_stock_latest_quote": {"AAPL": {"bp": 100.0, "ap": 100.1, "t": "2026-09-01T13:45:00Z"}},
            "get_calendar": [dict(date=date,open="09:30",close="16:00") for date in ("2026-09-01","2026-09-02","2026-09-03","2026-09-04","2026-09-08")],
            "get_stock_bars": {
                "AAPL": [{"t": f"2026-09-{index:02d}", "c": 100 + index} for index in range(1, 31)],
                "SPY": [{"t": f"2026-09-{index:02d}", "c": 500 + index} for index in range(1, 31)],
            },
        }
        return responses[name]


class BrokerBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_portfolio_returns_sanitized_holdings_and_spy_relative_day_return(self):
        class PortfolioAlpaca:
            async def call(self, name, values=None):
                responses = {
                    "get_account_info": {
                        "id": "private-account-id", "account_number": "private-number",
                        "equity": "10100", "last_equity": "10000",
                    },
                    "get_all_positions": [{
                        "asset_id": "private-asset-id", "symbol": "AAPL", "side": "long",
                        "qty": "2", "avg_entry_price": "100", "current_price": "110",
                        "market_value": "220", "cost_basis": "200", "unrealized_pl": "20",
                        "unrealized_plpc": "0.10", "unrealized_intraday_pl": "4",
                        "change_today": "0.02",
                    }],
                    "get_stock_snapshot": {"AAPL": {}, "SPY": {
                        "dailyBar": {"c": 505}, "prevDailyBar": {"c": 500},
                    }},
                }
                return responses[name]

        with patch("broker_mcp_bridge.datetime", _FixedDateTime):
            result = await broker_mcp_bridge.operation(PortfolioAlpaca(), "portfolio", {})

        self.assertEqual(result["summary"]["day_return_pct"], 1.0)
        self.assertEqual(result["summary"]["spy_day_return_pct"], 1.0)
        self.assertEqual(result["summary"]["day_excess_pct"], 0.0)
        self.assertEqual(result["summary"]["day_pl_usd"], 100.0)
        self.assertEqual(result["holdings"], [{
            "symbol": "AAPL", "quantity": 2.0, "average_entry_price": 100.0,
            "current_price": 110.0, "market_value": 220.0, "cost_basis": 200.0,
            "unrealized_pl_usd": 20.0, "unrealized_return_pct": 10.0,
            "day_pl_usd": 4.0, "day_return_pct": 2.0,
        }])
        self.assertNotIn("private", str(result).lower())

    async def test_portfolio_ignores_invalid_positions_and_keeps_empty_holdings(self):
        class InvalidPortfolioAlpaca:
            async def call(self, name, values=None):
                return {
                    "get_account_info": {"equity": "10000", "last_equity": "10000"},
                    "get_all_positions": [{"symbol": "../AAPL", "qty": "nan"}],
                    "get_stock_snapshot": {"SPY": {"dailyBar": {"c": 0}, "prevDailyBar": {"c": 500}}},
                }[name]

        result = await broker_mcp_bridge.operation(InvalidPortfolioAlpaca(), "portfolio", {})
        self.assertEqual(result["holdings"], [])
        self.assertIsNone(result["summary"]["spy_day_return_pct"])
        self.assertIsNone(result["summary"]["day_excess_pct"])

    async def test_portfolio_balance_uses_account_fields_independently_of_day_baseline(self):
        cases = (
            ("nested_no_baseline", {"equity": "10100.12", "cash": "9800.12", "long_market_value": "320", "short_market_value": "-20", "buying_power": "90000"}, (10100.12, 9800.12, 300.0, 0.0)),
            ("zero", {"equity": 0, "cash": 0, "long_market_value": 0, "short_market_value": 0}, (0.0, 0.0, 0.0, 0.0)),
            ("difference", {"equity": 100, "cash": 50, "long_market_value": 40, "short_market_value": 0}, (100.0, 50.0, 40.0, 10.0)),
            ("cash_only", {"cash": "25"}, (None, 25.0, None, None)),
            ("missing", {}, (None, None, None, None)),
            ("missing_short", {"equity": 100, "cash": 50, "long_market_value": 50}, (100.0, 50.0, None, None)),
            ("unsigned_short", {"equity": 100, "cash": 50, "long_market_value": 60, "short_market_value": 10}, (100.0, 50.0, None, None)),
            ("overflow_sum", {"long_market_value": "1e308", "short_market_value": 0, "cash": "1e308", "equity": 100}, (100.0, 1e308, 1e308, None)),
        ) + tuple((f"invalid_{value!r}", {key: value for key in ("equity", "cash", "long_market_value", "short_market_value")}, (None, None, None, None)) for value in (None, "", "bad", "nan", "inf", "-inf", True, False, [], {}))
        for label, account, expected in cases:
            with self.subTest(case=label):
                class BalanceAlpaca:
                    async def call(self, name, values=None):
                        return {"get_account_info": {"data": {"account": {"id": "private-id", **account}}},
                                "get_all_positions": [{"symbol": "FILTERED", "market_value": "999999"}],
                                "get_stock_snapshot": {}}[name]
                result = await broker_mcp_bridge.operation(BalanceAlpaca(), "portfolio", {})
                summary = result["summary"]
                self.assertIn("total_balance_usd", summary)
                self.assertEqual(tuple(summary[key] for key in ("total_balance_usd", "cash_usd", "positions_value_usd", "balance_reconciliation_difference_usd")), expected)
                self.assertIsNone(summary["day_return_pct"])
                self.assertEqual(result["holdings"], [])
                self.assertNotIn("private", str(result))

    async def test_snapshot_projection_cases(self):
        technical = [{"open": 99.0, "high": 101.0, "low": 98.0, "close": 100.0, "volume": 1_000_000.0, "timestamp": 1}]
        cases = (
            ("test_snapshot_uses_massive_volume_and_explicit_provenance", {"symbol": "AAPL", "earnings_sessions_away": 8}, [{"volume": 12_000_000}], False,
             {"average_volume": 12_000_000, "volume_feed": "massive_consolidated", "quote_feed": "alpaca_iex_trade_delayed_sip_spread"}),
            ("test_snapshot_returns_completed_consolidated_technical_bars", {"symbol": "AAPL"}, technical, False,
             {"technical_bars": technical, "average_volume": 1_000_000.0, "technical_bars_feed": "massive_consolidated_completed_daily"}),
            ("test_snapshot_returns_exchange_sessions_through_planned_exit", {"symbol": "AAPL", "planned_exit_at": "2026-09-03T20:00:00Z", "earnings_event_at": "2026-09-01T20:05:00Z"}, [{"volume": 12_000_000}], True,
             {"trading_sessions": ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-08"]}),
            ("test_snapshot_accepts_date_only_earnings_and_counts_exchange_sessions", {"symbol": "AAPL", "earnings_event_at": "2026-09-03"}, [{"volume": 12_000_000}], True,
             {"earnings_status": "upcoming", "earnings_sessions_away": 2}),
        )
        from contextlib import nullcontext
        from copy import deepcopy
        for name, payload, bars, fixed, expected in cases:
            with self.subTest(case=name), patch("broker_mcp_bridge.consolidated_daily_bars", return_value=deepcopy(bars)), (
                patch("broker_mcp_bridge.datetime", _FixedDateTime)
            ):
                result = await broker_mcp_bridge.operation(_FakeAlpaca(), "snapshot", deepcopy(payload))
                for field, value in expected.items():
                    self.assertEqual(result[field], value)

    def test_earnings_state_distinguishes_reported_same_day_and_upcoming(self):
        cases = (
            ("reported_timestamp", "2026-09-01T20:05:00Z", (), ("reported", None)),
            ("reported_date_only", "2026-09-01", (), ("reported", None)),
            ("same_day_date_only", "2026-09-02", (), ("upcoming", 0)),
            ("upcoming_broker_sessions", "2026-09-04T20:05:00Z",
             ("2026-09-02", "2026-09-03", "2026-09-04"), ("upcoming", 2)),
        )
        for label, event, dates, expected in cases:
            with self.subTest(case=label):
                now = datetime(2026, 9, 2, 14, 0, tzinfo=timezone.utc)
                calendar = [{"date": date} for date in dates]
                self.assertEqual(broker_mcp_bridge.earnings_state(event, calendar, now), expected)

    async def test_distant_earnings_keeps_bounded_calendar_and_nonexact_proof(self):
        # Catches extending the calendar to earnings, and publishing a partial
        # calendar count as an exact distance. Labor Day is deliberately absent.
        dates = ['2026-09-01', '2026-09-02', '2026-09-03', '2026-09-04',
                 '2026-09-08', '2026-09-09', '2026-09-10']
        requests = []
        class Calendar(_FakeAlpaca):
            async def call(self, name, values=None):
                if name == 'get_calendar':
                    requests.append(values)
                    return [dict(date=d, open='09:30', close='16:00') for d in dates]
                return await super().call(name, values)
        with patch('broker_mcp_bridge.datetime', _FixedDateTime), patch('broker_mcp_bridge.consolidated_daily_bars', return_value=[]):
            for op, event in (('snapshot','2027-01-24'), ('review','2026-11-15')):
                snap = await broker_mcp_bridge.operation(Calendar(), op, {
                    'symbol': 'AAPL', 'planned_exit_at': '2026-09-03T20:00:00Z',
                    'earnings_event_at': event, 'earnings_blackout_sessions': 2})
                self.assertEqual(snap['earnings_status'], 'outside_window')
                self.assertIsNone(snap['earnings_sessions_away'])
                self.assertEqual(snap['earnings_sessions_lower_bound'], 6)
        self.assertEqual(len(requests), 2)
        for request in requests:
            self.assertEqual(request['start'], '2026-09-01')
            self.assertEqual(request['end'], '2026-09-17')
            self.assertLessEqual(request['end'], '2026-11-30')

    async def test_actual_snapshot_blackout_matrix_reaches_every_validation_gate(self):
        import autotrader
        from test_safety import TradeySafetyTests
        fixture = TradeySafetyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        # Literal exchange sessions spanning Labor Day; exit is Sept 3.
        dates = ['2026-09-01', '2026-09-02', '2026-09-03', '2026-09-04',
                 '2026-09-08', '2026-09-09', '2026-09-10']
        class Calendar(_FakeAlpaca):
            async def call(self, name, values=None):
                if name == 'get_calendar':
                    return [dict(date=d, open='09:30', close='16:00') for d in dates]
                return await super().call(name, values)
        cases = [('2026-09-01', 'near_term_earnings'), ('2026-09-04', 'near_term_earnings'),
                 ('2026-09-08', 'near_term_earnings'), ('2026-09-09', None),
                 ('2027-01-24', None), (None, 'earnings_unknown'),
                 ('bad', 'earnings_unknown'), ('2027-01-24T10:00:00', 'earnings_unknown')]
        for event, expected in cases:
            with self.subTest(event=event), patch('broker_mcp_bridge.datetime', _FixedDateTime), patch('broker_mcp_bridge.consolidated_daily_bars', return_value=[]):
                snap = await broker_mcp_bridge.operation(Calendar(), 'snapshot', {
                    'symbol': 'AAPL', 'planned_exit_at': '2026-09-03T20:00:00Z', 'earnings_event_at': event})
            horizon, errors = autotrader.classify_horizon({'planned_exit_at': '2026-09-03T20:00:00Z'}, snap)
            self.assertEqual(horizon, {'holding_sessions': 3, 'assigned_rubric': 'short_1_5'})
            self.assertEqual(errors, [])
            order = dict(fixture.decision, **horizon)
            # Malicious model distance/proof cannot override the broker fields.
            order.update(earnings_sessions_away=999, earnings_sessions_lower_bound=999)
            for gate_errors, _ in (
                autotrader.pre_review_validation(order, snap, fixture.cfg, 0, 0, set()),
                autotrader.post_review_validation(order, snap, fixture.cfg, 0, 0, set(), []),
                autotrader.broker_review_validation(order, snap, fixture.cfg, 0, 0, set(), [])):
                actual = set(gate_errors) & {'near_term_earnings', 'earnings_unknown'}
                self.assertEqual(actual, {expected} if expected else set())

    async def test_calendar_requires_actual_sessions_after_exit_not_day_padding(self):
        # Catches a valid-looking truncated response, including a holiday gap.
        for dates in (['2026-09-01', '2026-09-02'],
                      ['2026-09-02', '2026-09-03', '2026-09-04', '2026-09-08'],
                      ['2026-09-01', '2026-09-02', '2026-09-03', '2026-09-04']):
            class Calendar(_FakeAlpaca):
                async def call(self, name, values=None):
                    if name == 'get_calendar':
                        return [dict(date=d, open='09:30', close='16:00') for d in dates]
                    return await super().call(name, values)
            with self.subTest(dates=dates), patch('broker_mcp_bridge.datetime', _FixedDateTime), patch('broker_mcp_bridge.consolidated_daily_bars', return_value=[]):
                with self.assertRaisesRegex(RuntimeError, 'entry_calendar_unavailable'):
                    await broker_mcp_bridge.operation(Calendar(), 'snapshot', {
                        'symbol': 'AAPL', 'planned_exit_at': '2026-09-03T20:00:00Z',
                        'earnings_event_at': '2026-09-10', 'earnings_blackout_sessions': 2})

    def test_earnings_state_never_claims_exact_distance_outside_calendar(self):
        now = datetime(2026, 9, 1, 14, tzinfo=timezone.utc)
        rows = [{'date': '2026-09-01'}, {'date': '2026-09-02'}]
        self.assertEqual(broker_mcp_bridge.earnings_state('2027-01-24', rows, now), ('outside_window', None))
        for event in (None, 'bad', '2027-01-24T10:00:00'):
            self.assertEqual(broker_mcp_bridge.earnings_state(event, rows, now), ('unknown', None))

    async def test_reconcile_many_fetches_all_parent_brackets_in_one_session(self):
        class OrdersAlpaca:
            def __init__(self):
                self.calls = []

            async def call(self, name, values=None):
                self.calls.append((name, values))
                return {"client_order_id": values["client_order_id"], "status": "filled", "legs": []}

        alpaca = OrdersAlpaca()
        result = await broker_mcp_bridge.operation(
            alpaca, "reconcile_many", {"client_order_ids": ["tradey-a", "tradey-b"]},
        )

        self.assertEqual(result, {"orders": [
            {"client_order_id": "tradey-a", "status": "filled", "legs": []},
            {"client_order_id": "tradey-b", "status": "filled", "legs": []},
        ]})
        self.assertEqual(alpaca.calls, [
            ("get_order_by_client_id", {"client_order_id": "tradey-a"}),
            ("get_order_by_client_id", {"client_order_id": "tradey-b"}),
        ])

    async def test_snapshot_projects_regular_calendar_and_verified_funding(self):
        calls=[]
        class CalendarAlpaca(_FakeAlpaca):
            async def call(self,name,values=None):
                calls.append((name,values))
                if name=='get_calendar':
                    return [dict(date='2026-09-01',open='09:30',close='16:00',session_close='2000'),
                            dict(date='2026-09-02',open='09:30',close='16:00'),
                            dict(date='2026-09-03',open='09:30',close='16:00')]
                if name=='get_account_info':return dict(cash='1000',buying_power='3200',multiplier='4')
                return await super().call(name,values)
        with patch('broker_mcp_bridge.datetime',_FixedDateTime),patch('broker_mcp_bridge.consolidated_daily_bars',return_value=[]):
            snap=await broker_mcp_bridge.operation(CalendarAlpaca(),'snapshot',{'symbol':'AAPL','planned_exit_at':'2026-09-01T20:00:00Z'})
        self.assertEqual(snap.get('cash_semantics'),'gross')
        self.assertEqual(snap.get('buying_power_semantics'),'available_net')
        self.assertEqual(snap.get('trading_calendar'),[
            dict(date='2026-09-01',open='09:30',close='16:00'),dict(date='2026-09-02',open='09:30',close='16:00'),
            dict(date='2026-09-03',open='09:30',close='16:00')])
        self.assertIn(('get_orders',{'status':'open','nested':True,'limit':500}),calls)
        request=next(values for name,values in calls if name=='get_calendar')
        self.assertGreaterEqual(request['end'],'2026-09-08')

    async def test_snapshot_and_reconciliation_reject_truncated_or_malformed_open_list(self):
        for raw in ([{'client_order_id':str(i)} for i in range(500)],{'unexpected':[]},[None]):
            for op,payload in (('snapshot',{'symbol':'AAPL'}),('reconciliation_snapshot',{'client_order_ids':[]})):
                class BadOrders(_FakeAlpaca):
                    async def call(self,name,values=None):
                        if name=='get_orders':return raw
                        return await super().call(name,values)
                with self.subTest(op=op,size=len(raw)),patch('broker_mcp_bridge.consolidated_daily_bars',return_value=[]):
                    with self.assertRaisesRegex(RuntimeError,'managed_open_orders_unverified'):
                        await broker_mcp_bridge.operation(BadOrders(),op,payload)

    async def test_calendar_missing_malformed_or_unbounded_fails_closed(self):
        good=[dict(date='2026-09-01',open='09:30',close='16:00'),dict(date='2026-09-02',open='09:30',close='16:00')]
        for rows in ([],good[:1],{'data': good, 'has_more': True},[dict(good[0],close=None),good[1]],
                     [dict(good[0],close='2000'),good[1]],list(reversed(good)),[good[0],good[0]],
                     [dict(good[0],date='2026-09-99'),good[1]]):
            class BadCalendar(_FakeAlpaca):
                async def call(self,name,values=None):
                    if name=='get_calendar':return rows
                    return await super().call(name,values)
            with self.subTest(rows=rows),patch('broker_mcp_bridge.datetime',_FixedDateTime),patch('broker_mcp_bridge.consolidated_daily_bars',return_value=[]):
                with self.assertRaisesRegex(RuntimeError,'entry_calendar_(invalid|unavailable)'):
                    await broker_mcp_bridge.operation(BadCalendar(),'snapshot',{'symbol':'AAPL'})
        with patch('broker_mcp_bridge.datetime',_FixedDateTime),patch('broker_mcp_bridge.consolidated_daily_bars',return_value=[]):
            with self.assertRaisesRegex(RuntimeError,'entry_calendar_unavailable'):
                await broker_mcp_bridge.operation(_FakeAlpaca(),'snapshot',{'symbol':'AAPL','planned_exit_at':'2030-01-01T20:00:00Z'})

    async def test_snapshot_funding_preserves_numeric_domain_fail_closed(self):
        for field in ('cash','buying_power'):
            for value in (True,False,'nan','inf',-1,{},[]):
                class InvalidFunding(_FakeAlpaca):
                    async def call(self,name,values=None):
                        if name=='get_account_info':return {'cash':'1000','buying_power':'1000',field:value}
                        return await super().call(name,values)
                with self.subTest(field=field,value=value),patch('broker_mcp_bridge.datetime',_FixedDateTime),patch('broker_mcp_bridge.consolidated_daily_bars',return_value=[]):
                    snap=await broker_mcp_bridge.operation(InvalidFunding(),'snapshot',{'symbol':'AAPL'})
                    self.assertIsNone(snap[field])

    async def test_shadow_outcome_read_supports_thirty_sessions(self):
        rows = await broker_mcp_bridge.operation(_FakeAlpaca(), "outcomes", {"candidates": [{
            "candidate_id": "shadow-a", "symbol": "AAPL", "researched_at": "2026-09-01T14:00:00Z",
            "price": 100.0, "spy_price": 500.0, "traded": False,
        }]})
        self.assertIn("30", rows[0]["prices"])
        self.assertIn("30", rows[0]["spy_prices"])


    async def test_snapshot_emits_trusted_entry_observation_with_unchanged_call_budget(self):
        calls = []
        positions = [{"symbol": "AAPL", "side": "long", "qty": "2",
                      "avg_entry_price": "100", "current_price": "110",
                      "market_value": "220", "cost_basis": "200"}]

        class EntryAlpaca(_FakeAlpaca):
            async def call(self, name, values=None):
                calls.append(name)
                if name == "get_all_positions":
                    return positions
                return await super().call(name, values)

        with patch("broker_mcp_bridge.datetime", _FixedDateTime), \
                patch("broker_mcp_bridge.consolidated_daily_bars", return_value=[]):
            snap = await broker_mcp_bridge.operation(EntryAlpaca(), "snapshot", {"symbol": "AAPL"})
        self.assertEqual(calls, ["get_account_info", "get_all_positions", "get_orders",
                                 "get_asset", "get_stock_trades", "get_stock_latest_quote", "get_calendar"])
        observation = snap["entry_observation"]
        self.assertEqual(observation["version"], 1)
        for stamp in (observation["started_at"], observation["finished_at"]):
            self.assertTrue(stamp.endswith("Z"))
        import hashlib
        digest = hashlib.sha256(json.dumps(
            positions[0], sort_keys=True, separators=(",", ":"),
            allow_nan=False).encode()).hexdigest()
        self.assertEqual(observation["position_digests"], [digest])
        self.assertGreater(observation["duration_seconds"], 0.0)
        self.assertTrue(observation["positions_complete"])
        self.assertTrue(observation["open_orders_complete"])
        # Broker-owned rebinding carries the observation to the decision layer.
        import autotrader
        self.assertIn("entry_observation", autotrader.BROKER_FIELDS)
        rebound = autotrader.replace_broker_fields({}, snap)
        self.assertEqual(rebound["entry_observation"], observation)
        self.assertEqual(autotrader.authoritative_bundle({}, snap, snap["captured_at"])
                         ["broker_snapshot"]["entry_observation"], observation)

    async def test_snapshot_get_all_positions_transport_is_strict_on_both_paths(self):
        # The old behavior normalized malformed non-envelope position payloads
        # to an empty list via listish(); entry authorization must fail closed.
        for label, raw in (("dict", {"unexpected": []}), ("mixed_list", [None]),
                           ("string", "nope"), ("empty_object", {})):
            class BadPositions(_FakeAlpaca):
                async def call(self, name, values=None):
                    if name == "get_all_positions":
                        return raw
                    return await super().call(name, values)
            with self.subTest(case=label), \
                    patch("broker_mcp_bridge.datetime", _FixedDateTime), \
                    patch("broker_mcp_bridge.consolidated_daily_bars", return_value=[]):
                with self.assertRaisesRegex(RuntimeError, "managed_positions_unverified"):
                    await broker_mcp_bridge.operation(BadPositions(), "snapshot", {"symbol": "AAPL"})

    async def test_snapshot_malformed_position_rows_fail_entry_observation(self):
        for label, row in (("short", {"symbol": "AAPL", "side": "short", "qty": "5"}),
                           ("missing_side", {"symbol": "AAPL", "qty": "5"}),
                           ("zero_qty", {"symbol": "AAPL", "side": "long", "qty": "0"})):
            class BadRow(_FakeAlpaca):
                async def call(self, name, values=None):
                    if name == "get_all_positions":
                        return [row]
                    return await super().call(name, values)
            with self.subTest(case=label), \
                    patch("broker_mcp_bridge.datetime", _FixedDateTime), \
                    patch("broker_mcp_bridge.consolidated_daily_bars", return_value=[]):
                with self.assertRaises(RuntimeError):
                    await broker_mcp_bridge.operation(BadRow(), "snapshot", {"symbol": "AAPL"})

    async def test_portfolio_and_reconciliation_position_consumers_keep_original_semantics(self):
        # Dashboard projection still filters unsupported rows without raising.
        class MixedPositions(_FakeAlpaca):
            async def call(self, name, values=None):
                if name == "get_all_positions":
                    return [{"symbol": "AAPL", "side": "long", "qty": "2",
                             "avg_entry_price": "100", "current_price": "110",
                             "market_value": "220", "cost_basis": "200"},
                            {"symbol": "../BAD", "qty": "nan"}]
                if name == "get_stock_snapshot":
                    return {"SPY": {"dailyBar": {"c": 505}, "prevDailyBar": {"c": 500}}}
                if name == "get_account_info":
                    return {"equity": "10100", "last_equity": "10000"}
                return await super().call(name, values)

        result = await broker_mcp_bridge.operation(MixedPositions(), "portfolio", {})
        self.assertEqual([row["symbol"] for row in result["holdings"]], ["AAPL"])


if __name__ == "__main__":
    unittest.main()
