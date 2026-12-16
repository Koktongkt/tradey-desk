import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import broker_mcp_bridge as bridge  # noqa: E402

OLD = {"id": "tp-1", "client_order_id": "tp-ref", "symbol": "GEO", "side": "sell", "qty": "15",
       "filled_qty": "0", "status": "new", "type": "limit", "limit_price": "40.00", "replaced_by": None}
STOP = {"id": "sl-1", "client_order_id": "sl-ref", "symbol": "GEO", "side": "sell", "qty": "15",
        "filled_qty": "0", "status": "held", "type": "stop", "stop_price": "30.00"}
NEW = {"id": "tp-2", "client_order_id": "tp-ref-x1", "symbol": "GEO", "side": "sell", "qty": "15",
       "filled_qty": "0", "status": "new", "type": "limit", "limit_price": "31.40", "replaces": "tp-1"}
WRITES = {"replace_order_by_id", "cancel_order_by_id", "place_stock_order", "close_position",
          "cancel_all_orders", "close_all_positions"}


class FakeAlpaca:
    def __init__(self, handlers):
        self.handlers, self.calls = handlers, []

    async def call(self, name, values=None):
        self.calls.append((name, values))
        handler = self.handlers[name]
        return handler(values) if callable(handler) else handler

    def writes(self):
        return [c for c in self.calls if c[0] in WRITES]


def run(alpaca, op, payload):
    return asyncio.run(bridge.operation(alpaca, op, payload))


REPRICE = {"order_id": "tp-1", "client_order_id": "tp-ref-x1", "limit_price": "31.40",
           "expected_limit_price": "40.00"}


class RepriceExitTests(unittest.TestCase):
    def test_submitted_uses_exact_replace_arguments_and_reads_back(self):
        a = FakeAlpaca({"replace_order_by_id": NEW, "get_order_by_id": {**OLD, "status": "replaced", "replaced_by": "tp-2"},
                        "get_order_by_client_id": NEW})
        out = run(a, "reprice_exit", REPRICE)
        self.assertEqual(a.writes(), [("replace_order_by_id", {"order_id": "tp-1", "limit_price": "31.40",
                                                               "client_order_id": "tp-ref-x1"})])
        self.assertEqual(out["outcome"], "submitted")
        self.assertEqual(out["replacement"]["id"], "tp-2")
        self.assertNotIn("'error':", repr(out))

    def test_unchanged_old_leg_and_no_replacement_is_typed_rejection(self):
        def raise_(values):
            raise RuntimeError("422 unprocessable")
        a = FakeAlpaca({"replace_order_by_id": raise_, "get_order_by_id": OLD,
                        "get_order_by_client_id": {"error": "order not found"}})
        out = run(a, "reprice_exit", REPRICE)
        self.assertEqual((out["outcome"], out["replacement"], out["call_error"]), ("rejected", None, "RuntimeError"))
        self.assertNotIn("'error'", repr(out))

    def test_clean_call_with_lagging_readback_is_ambiguous_not_rejected(self):
        a = FakeAlpaca({"replace_order_by_id": {}, "get_order_by_id": OLD, "get_order_by_client_id": {}})
        self.assertEqual(run(a, "reprice_exit", REPRICE)["outcome"], "ambiguous")

    def test_terminal_old_leg_without_successor_is_not_replaced(self):
        for status in ("filled", "canceled", "expired"):
            a = FakeAlpaca({"replace_order_by_id": {}, "get_order_by_id": {**OLD, "status": status},
                            "get_order_by_client_id": {}})
            self.assertEqual(run(a, "reprice_exit", REPRICE)["outcome"], "not_replaced")

    def test_ignored_client_id_is_followed_through_replaced_by(self):
        other = {**NEW, "client_order_id": "broker-chosen"}
        a = FakeAlpaca({"replace_order_by_id": {}, "get_order_by_client_id": {},
                        "get_order_by_id": lambda v: {**OLD, "status": "replaced", "replaced_by": "tp-2"}
                        if v["order_id"] == "tp-1" else other})
        out = run(a, "reprice_exit", REPRICE)
        self.assertEqual((out["outcome"], out["replacement"]["client_order_id"]), ("submitted", "broker-chosen"))

    def test_replacement_field_mismatch_is_ambiguous(self):
        for change in ({"limit_price": "31.30"}, {"qty": "14"}, {"side": "buy"}, {"symbol": "GEOX"}):
            a = FakeAlpaca({"replace_order_by_id": NEW, "get_order_by_id": {**OLD, "status": "replaced"},
                            "get_order_by_client_id": {**NEW, **change}})
            self.assertEqual(run(a, "reprice_exit", REPRICE)["outcome"], "ambiguous", change)

    def test_pending_replace_is_ambiguous(self):
        a = FakeAlpaca({"replace_order_by_id": {}, "get_order_by_id": {**OLD, "status": "pending_replace"},
                        "get_order_by_client_id": {}})
        self.assertEqual(run(a, "reprice_exit", REPRICE)["outcome"], "ambiguous")

    def test_changed_old_price_without_replacement_is_ambiguous(self):
        a = FakeAlpaca({"replace_order_by_id": {}, "get_order_by_id": {**OLD, "limit_price": "39.00"},
                        "get_order_by_client_id": {}})
        self.assertEqual(run(a, "reprice_exit", REPRICE)["outcome"], "ambiguous")

    def test_replacement_not_linked_to_old_is_ambiguous(self):
        a = FakeAlpaca({"replace_order_by_id": {}, "get_order_by_id": OLD,
                        "get_order_by_client_id": {**NEW, "replaces": "other"}})
        self.assertEqual(run(a, "reprice_exit", REPRICE)["outcome"], "ambiguous")

    def test_invalid_payload_raises_before_any_call(self):
        for bad in ({**REPRICE, "limit_price": "-1"}, {**REPRICE, "client_order_id": "x" * 129},
                    {**REPRICE, "order_id": ""}):
            a = FakeAlpaca({})
            with self.assertRaises(RuntimeError):
                run(a, "reprice_exit", bad)
            self.assertEqual(a.calls, [])


class ExitReadbackTests(unittest.TestCase):
    def test_readback_classifies_without_writes(self):
        a = FakeAlpaca({"get_order_by_id": {**OLD, "status": "replaced", "replaced_by": "tp-2"},
                        "get_order_by_client_id": NEW})
        out = run(a, "exit_readback", {"order_id": "tp-1", "client_order_id": "tp-ref-x1",
                                       "expected_limit_price": "40.00", "limit_price": "31.40"})
        self.assertEqual((out["outcome"], a.writes()), ("submitted", []))
        a = FakeAlpaca({"get_order_by_id": OLD, "get_order_by_client_id": {}})
        out = run(a, "exit_readback", {"order_id": "tp-1", "client_order_id": "tp-ref-x1",
                                       "expected_limit_price": "40.00", "limit_price": "31.40"})
        self.assertEqual((out["outcome"], a.writes()), ("not_replaced", []))


class NoFallbackTests(unittest.TestCase):
    def test_fallback_operation_is_not_exposed(self):
        a = FakeAlpaca({})
        with self.assertRaisesRegex(RuntimeError, "unknown operation"):
            run(a, "exit_fallback", {"symbol": "GEO"})
        self.assertEqual(a.calls, [])


class ExitSnapshotTests(unittest.TestCase):
    def test_snapshot_reads_only_and_caps_symbols(self):
        a = FakeAlpaca({"get_all_positions": [{"symbol": "GEO", "qty": "15"}], "get_orders": [OLD],
                        "get_stock_latest_quote": {"quotes": {"GEO": {"bp": 31.5, "ap": 31.6, "t": "2026-12-16T20:38:00Z"}}},
                        "get_calendar": [{"date": "2026-12-16", "open": "09:30", "close": "16:00"}]})
        out = run(a, "exit_snapshot", {"symbols": ["GEO"], "calendar_start": "2026-11-01"})
        self.assertEqual(a.writes(), [])
        self.assertEqual(out["quotes"]["GEO"]["bid"], 31.5)
        self.assertEqual(out["calendar"][0]["date"], "2026-12-16")
        cal = [c for c in a.calls if c[0] == "get_calendar"][0][1]
        self.assertEqual(cal["start"], "2026-11-01")
        with self.assertRaises(RuntimeError):
            run(FakeAlpaca({}), "exit_snapshot", {"symbols": [f"S{i}" for i in range(21)], "calendar_start": "2026-11-01"})
        with self.assertRaises(RuntimeError):
            run(FakeAlpaca({}), "exit_snapshot", {"symbols": ["GEO"], "calendar_start": "2020-01-01"})


if __name__ == "__main__":
    unittest.main()
