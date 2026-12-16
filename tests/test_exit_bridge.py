import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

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


async def NO_SLEEP(seconds):
    return None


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


FALLBACK = {"symbol": "GEO", "quantity": 15, "limit_price": "31.40", "client_order_id": "tp-ref-b1",
            "order_ids": ["tp-1", "sl-1"]}


class ExitFallbackTests(unittest.TestCase):
    def fake(self, statuses, positions_qty=("15", "15")):
        state = {"pos": list(positions_qty), "orders": dict(statuses)}

        def get_order(values):
            oid = values["order_id"]
            base = OLD if oid == "tp-1" else STOP
            return {**base, "status": state["orders"][oid]}

        def positions(values):
            qty = state["pos"].pop(0) if len(state["pos"]) > 1 else state["pos"][0]
            return [{"symbol": "GEO", "qty": qty, "side": "long"}]

        def cancel(values):
            state["orders"][values["order_id"]] = "canceled"
            if values["order_id"] == "tp-1":
                state["orders"]["sl-1"] = "canceled"
            return {}
        placed = {"id": "b-1", "client_order_id": "tp-ref-b1", "symbol": "GEO", "side": "sell", "qty": "15",
                  "status": "new", "type": "limit", "limit_price": "31.40"}
        return FakeAlpaca({"get_order_by_id": get_order, "get_all_positions": positions,
                           "cancel_order_by_id": cancel, "place_stock_order": placed,
                           "get_order_by_client_id": placed})

    def test_cancel_confirm_then_simple_limit_sell(self):
        a = self.fake({"tp-1": "new", "sl-1": "held"})
        with patch.object(bridge.asyncio, "sleep", new=NO_SLEEP):
            out = run(a, "exit_fallback", FALLBACK)
        self.assertEqual([c[0] for c in a.writes()], ["cancel_order_by_id", "place_stock_order"])
        self.assertEqual(a.writes()[1][1], {"symbol": "GEO", "side": "sell", "type": "limit", "qty": 15,
                                            "time_in_force": "day", "limit_price": "31.40",
                                            "client_order_id": "tp-ref-b1", "position_intent": "sell_to_close"})
        self.assertEqual(out["placed"]["id"], "b-1")

    def test_position_change_aborts_without_placement(self):
        a = self.fake({"tp-1": "new", "sl-1": "held"}, positions_qty=("15", "10"))
        with patch.object(bridge.asyncio, "sleep", new=NO_SLEEP):
            with self.assertRaisesRegex(RuntimeError, "exit_fallback_unsafe"):
                run(a, "exit_fallback", FALLBACK)
        self.assertNotIn("place_stock_order", [c[0] for c in a.calls])

    def test_leg_not_terminal_aborts_without_placement(self):
        a = self.fake({"tp-1": "new", "sl-1": "held"})
        a.handlers["cancel_order_by_id"] = lambda values: {}
        with patch.object(bridge.asyncio, "sleep", new=NO_SLEEP):
            with self.assertRaisesRegex(RuntimeError, "exit_fallback_unsafe"):
                run(a, "exit_fallback", FALLBACK)
        self.assertNotIn("place_stock_order", [c[0] for c in a.calls])

    def test_stop_left_live_is_cancelled_too(self):
        a = self.fake({"tp-1": "new", "sl-1": "held"})
        statuses = {"tp-1": "new", "sl-1": "held"}

        def cancel_one(values):
            statuses[values["order_id"]] = "canceled"
            return {}
        a.handlers["cancel_order_by_id"] = cancel_one
        a.handlers["get_order_by_id"] = lambda v: {**(OLD if v["order_id"] == "tp-1" else STOP),
                                                   "status": statuses[v["order_id"]]}
        with patch.object(bridge.asyncio, "sleep", new=NO_SLEEP):
            run(a, "exit_fallback", FALLBACK)
        self.assertEqual([c[1]["order_id"] for c in a.writes() if c[0] == "cancel_order_by_id"], ["tp-1", "sl-1"])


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
