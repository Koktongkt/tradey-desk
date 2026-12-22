"""Performance-vs-benchmark dashboard data: broker history, outcomes prices, trade record."""
import asyncio
import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import broker_mcp_bridge as bridge
import candidate_outcomes
import public_dashboard as pd

NODE = shutil.which("node")


def bar(day, close):
    return {"t": f"{day}T05:00:00Z", "c": close}


def fill(ts, action, symbol, qty, notional, reason=None, candidate_id=None):
    row = {"timestamp": ts, "status": "filled", "action": action, "symbol": symbol,
           "cumulative_filled_quantity": str(qty), "cumulative_filled_notional": str(notional)}
    if reason:
        row["exit_reason"] = reason
    if candidate_id:
        row["candidate_id"] = candidate_id
    return row


TRADES = [
    fill("2026-09-08T15:00:00Z", "BUY", "AAA", 10, 1000.0),
    fill("2026-09-10T15:00:00Z", "SELL", "AAA", 10, 1100.0, "take_profit"),
    fill("2026-09-11T15:00:00Z", "BUY", "BBB", 5, 500.0),
    fill("2026-09-15T15:00:00Z", "SELL", "BBB", 5, 450.0, "protective_stop"),
    fill("2026-09-16T15:00:00Z", "BUY", "CCC", 4, 400.0),
]


class FakeAlpaca:
    def __init__(self, bars=None, history=None, errors=()):
        self.bars, self.history, self.errors, self.calls = bars or {}, history, set(errors), []

    async def call(self, name, values=None):
        self.calls.append((name, dict(values or {})))
        if name == "get_stock_bars":
            symbols = values["symbol"].split(",")
            if self.errors & set(symbols):
                return {"error": {"message": "Market data API error", "http_status": 403}}
            return {"bars": {symbol: self.bars.get(symbol, []) for symbol in symbols}}
        if name == "get_portfolio_history":
            return self.history
        return {}


class BridgeOutcomeTests(unittest.TestCase):
    def candidates(self):
        return [{"candidate_id": "c1", "symbol": "AAA", "researched_at": "2026-09-08T14:00:00Z", "price": 100, "spy_price": 500},
                {"candidate_id": "c2", "symbol": "BBB", "researched_at": "2026-09-09T14:00:00Z", "price": 50, "spy_price": 500}]

    def test_one_batched_read_with_sip_delay_and_session_alignment(self):
        days = ["2026-09-08", "2026-09-09", "2026-09-10", "2026-09-11"]
        fake = FakeAlpaca({"AAA": [bar(d, 100 + i) for i, d in enumerate(days)],
                           "BBB": [bar(d, 50 + i) for i, d in enumerate(days)],
                           "SPY": [bar(d, 500 + i) for i, d in enumerate(days)]})
        out = asyncio.run(bridge.operation(fake, "outcomes", {"candidates": self.candidates()}))
        reads = [v for n, v in fake.calls if n == "get_stock_bars"]
        self.assertEqual([sorted(v["symbol"].split(",")) for v in reads], [["AAA", "BBB", "SPY"]])
        for v in reads:  # never ask for unlicensed recent SIP data
            self.assertLess(datetime.fromisoformat(v["end"]), datetime.now(timezone.utc) - timedelta(minutes=15))
        by_id = {r["candidate_id"]: r for r in out}
        # Researched 10:00 ET: session 1 is that same day's close.
        self.assertEqual(by_id["c1"]["prices"], {"1": 100.0, "3": 102.0})
        self.assertEqual(by_id["c1"]["spy_prices"], {"1": 500.0, "3": 502.0})
        self.assertEqual(by_id["c2"]["prices"], {"1": 51.0, "3": 53.0})

    def test_research_after_the_close_starts_at_the_next_session(self):
        days = ["2026-09-08", "2026-09-09"]
        fake = FakeAlpaca({"AAA": [bar(d, 100 + i) for i, d in enumerate(days)],
                           "SPY": [bar(d, 500 + i) for i, d in enumerate(days)]})
        cand = [{"candidate_id": "late", "symbol": "AAA", "researched_at": "2026-09-08T20:30:00Z", "price": 100, "spy_price": 500}]
        out = asyncio.run(bridge.operation(fake, "outcomes", {"candidates": cand}))
        self.assertEqual(out[0]["prices"], {"1": 101.0})

    def test_benchmark_failure_raises_instead_of_publishing_nothing(self):
        fake = FakeAlpaca({"AAA": [bar("2026-09-09", 1)]}, errors={"SPY"})
        with self.assertRaises(RuntimeError):
            asyncio.run(bridge.operation(fake, "outcomes", {"candidates": self.candidates()}))

    def test_single_symbol_failure_skips_only_that_symbol(self):
        fake = FakeAlpaca({"AAA": [bar("2026-09-09", 101)], "SPY": [bar("2026-09-09", 501)]}, errors={"BBB"})
        out = asyncio.run(bridge.operation(fake, "outcomes", {"candidates": self.candidates()}))
        self.assertEqual([r["candidate_id"] for r in out], ["c1"])

    def test_incomplete_current_session_bar_is_excluded(self):
        # Fixed clock (independent of when the suite runs): 11:00 ET mid-session.
        during = datetime(2026, 9, 9, 11, 0, tzinfo=bridge.NY)
        bars = {"bars": {"X": [bar("2026-09-08", 1.0), bar("2026-09-09", 2.0)]}}
        self.assertEqual(bridge.completed_daily_bars(bars, "X", during), [("2026-09-08", 1.0)])
        after = datetime(2026, 9, 9, 16, 30, tzinfo=bridge.NY)
        self.assertEqual(bridge.completed_daily_bars(bars, "X", after), [("2026-09-08", 1.0), ("2026-09-09", 2.0)])


class BridgeHistoryTests(unittest.TestCase):
    def test_history_block_uses_ny_session_dates_and_total_return_spy(self):
        # Alpaca 1D stamps are New York midnight (04:00Z in September).
        history = {"timestamp": [1788494400, 1788580800], "equity": [10000.0, 10012.5]}
        fake = FakeAlpaca({"SPY": [bar("2026-09-04", 700), bar("2026-09-05", 707)]}, history)
        out = asyncio.run(bridge._history_block(fake, "2026-09-01"))
        self.assertEqual(out["history"]["equity"], [["2026-09-04", 10000.0], ["2026-09-05", 10012.5]])
        spy_call = [v for n, v in fake.calls if n == "get_stock_bars"][0]
        self.assertEqual(spy_call["adjustment"], "all")
        hist_call = [v for n, v in fake.calls if n == "get_portfolio_history"][0]
        self.assertEqual(hist_call["timeframe"], "1D")
        self.assertIn("end", hist_call)  # start alone would default to a one-month window

    def test_history_failure_is_reported_not_raised(self):
        fake = FakeAlpaca({}, {"timestamp": [1], "equity": []})
        self.assertEqual(asyncio.run(bridge._history_block(fake, "2026-09-01")),
                         {"history": None, "history_error": "portfolio_history_invalid"})
        self.assertEqual(asyncio.run(bridge._history_block(fake, None)), {})


class PerformanceHistoryTests(unittest.TestCase):
    def snapshot(self):
        days = ["2026-09-04", "2026-09-08", "2026-09-09", "2026-09-10"]
        return {"history": {"equity": [[d, v] for d, v in zip(days, [10000, 10100, 9900, 10200])],
                            "spy": [[d, v] for d, v in zip(days, [500, 490, 480, 495])]}}

    def test_rebases_both_lines_at_the_session_before_the_first_fill(self):
        h = pd.performance_history(self.snapshot(), TRADES)
        self.assertTrue(h["available"])
        self.assertEqual(h["base_date"], "2026-09-04")
        self.assertEqual(h["points"][-1], {"d": "2026-09-10", "equity": 10200.0, "spy": 9900.0})
        since = h["windows"]["since_start"]
        self.assertEqual((since["portfolio_pct"], since["spy_pct"], since["excess_pct"]), (2.0, -1.0, 3.0))
        self.assertEqual(h["max_drawdown_pct"], {"portfolio": -1.98, "spy": -4.0})
        self.assertIsNone(h["windows"]["1m"])  # not enough sessions; never extrapolated
        self.assertEqual(h["markers"][0], {"d": "2026-09-08", "fills": [{"symbol": "AAA", "side": "buy", "reason": None}]})

    def test_missing_or_malformed_history_is_unavailable(self):
        self.assertFalse(pd.performance_history(None, TRADES)["available"])
        self.assertFalse(pd.performance_history({"history": None, "history_error": "x"}, TRADES)["available"])
        bad = {"history": {"equity": [["2026-09-04", float("nan")], ["2026-09-08", "1"]], "spy": [["2026-09-04", 1]]}}
        self.assertEqual(pd.performance_history(bad, TRADES)["reason"], "insufficient_history")

    def test_trade_record_uses_average_cost_round_trips(self):
        r = pd.trade_record(TRADES)
        self.assertEqual((r["closed_trades"], r["open_positions"], r["wins"], r["losses"]), (2, 1, 1, 1))
        self.assertEqual(r["realized_pnl_usd"], 50.0)
        self.assertEqual(r["exit_reasons"], {"target": 1, "stop": 1})
        self.assertEqual(r["win_rate_pct"], 50.0)
        self.assertEqual(r["recent"][0]["symbol"], "BBB")

    def test_history_start_is_a_week_before_the_first_fill(self):
        self.assertEqual(pd.history_start(TRADES), "2026-09-01")
        self.assertIsNone(pd.history_start([]))

    def test_holdings_gain_public_plan_fields(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "private").mkdir()
            (root / "order_ledger.jsonl").write_text(json.dumps({"client_order_id": "p1", "status": "filled"}) + "\n")
            plan = {"action": "BUY", "symbol": "CCC", "stop": 90.0, "target": 120.0, "holding_sessions": 3,
                    "planned_exit_at": "2026-09-18T20:00:00Z", "thesis": "PRIVATE"}
            (root / "private/order_intents.jsonl").write_text(json.dumps({"client_order_id": "p1", "plan": plan}) + "\n")
            (root / "trade_journal.jsonl").write_text("".join(json.dumps(t) + "\n" for t in TRADES))
            snap = {"summary": {"total_balance_usd": 10000.0}, "holdings": [{"symbol": "CCC", "market_value": 410.0}]}
            data = pd.build_data(root, portfolio_snapshot=snap)
        holding = data["live_portfolio"]["holdings"][0]
        self.assertEqual({k: holding[k] for k in ("stop", "target", "planned_exit", "holding_sessions", "entry_date", "weight_pct")},
                         {"stop": 90.0, "target": 120.0, "planned_exit": "2026-09-18", "holding_sessions": 3,
                          "entry_date": "2026-09-16", "weight_pct": 4.1})
        self.assertNotIn("PRIVATE", json.dumps(data))
        self.assertEqual((data["performance"]["closed_trades"], data["performance"]["open_positions"]), (2, 1))


class CandidateTradedFlagTests(unittest.TestCase):
    def test_traded_by_candidate_id_or_legacy_fill_soon_after_research(self):
        buys = [fill("2026-09-10T15:00:00Z", "BUY", "AAA", 1, 1, candidate_id="c1"),
                fill("2026-09-12T15:00:00Z", "BUY", "BBB", 1, 1)]
        self.assertTrue(candidate_outcomes._bought_soon_after({"symbol": "BBB", "researched_at": "2026-09-11T14:00:00Z"}, buys))
        self.assertFalse(candidate_outcomes._bought_soon_after({"symbol": "BBB", "researched_at": "2026-08-01T14:00:00Z"}, buys))
        # A later unrelated research of a traded symbol is not "traded".
        self.assertFalse(candidate_outcomes._bought_soon_after({"symbol": "AAA", "researched_at": "2026-09-09T14:00:00Z"}, buys))


@unittest.skipUnless(NODE, "node is required for the render harness")
class PerformanceRenderTests(unittest.TestCase):
    def render(self, data):
        script = pd.html_template().split("<script>", 1)[1].split("</script>", 1)[0]
        harness = ("const nodes={};global.document={querySelector:s=>nodes[s]||(nodes[s]={value:'week',innerHTML:'',"
                   "addEventListener(){},insertAdjacentHTML(){}})};global.fetch=async()=>({ok:true,json:async()=>("
                   + json.dumps(data) + ")});\n" + script + "\nsetImmediate(()=>console.log(nodes['#app'].innerHTML));")
        return subprocess.run([NODE, "-e", harness], text=True, capture_output=True, check=True).stdout

    def data(self):
        snap = PerformanceHistoryTests().snapshot()
        return {"performance": {"qualified_candidates": 10, "confirmed_trades": 5, "closed_trades": 2, "open_positions": 1},
                "reviews": {"total_dual_model_reviews": 8, "agreements": 3, "disagreements": 2, "unavailable": 2},
                "desk_status": {"enabled": True}, "outcome_horizons": {},
                "live_portfolio": {"captured_at": "2026-09-10T20:00:00Z", "holdings": [
                    {"symbol": "CCC", "quantity": 4, "average_entry_price": 100, "current_price": 99.5, "market_value": 398,
                     "unrealized_pl_usd": -2.1, "unrealized_return_pct": -0.5, "stop": 90, "target": 120,
                     "planned_exit": "2026-09-09", "weight_pct": 3.98}],
                    "summary": {"total_balance_usd": 10000.0, "cash_usd": 9602.0, "positions_value_usd": 398.0}},
                "performance_history": pd.performance_history(snap, TRADES), "trade_record": pd.trade_record(TRADES),
                "watchdog": {}, "decision_audit": [], "recent_orders": [], "blocker_diagnostics": [], "researched_candidates": []}

    def test_scorecard_chart_record_and_funnel_render(self):
        page = self.render(self.data())
        for text in ("Since start vs S&amp;P 500", "+3.00", "Performance vs S&amp;P 500", 'id="perf-chart"', "<svg",
                     'class="ln-spy"', 'class="ln-port"', "dividends reinvested", "Trade record", "50%",
                     "Reviewer unavailable", "Closed trades", "1 open", "−$2.10", "$100.00 → $99.50", "overdue",
                     "$90.00 / $120.00", "not proof of stock-picking skill"):
            self.assertIn(text, page)
        self.assertLess(page.index("Current balance"), page.index("Live portfolio vs SPY"))
        self.assertNotIn("$-", page)

    def test_unavailable_history_degrades_to_message(self):
        data = self.data()
        data["performance_history"] = {"available": False, "reason": "history_unavailable"}
        page = self.render(data)
        self.assertIn("Daily equity history is unavailable", page)
        self.assertNotIn('id="perf-chart"', page)


if __name__ == "__main__":
    unittest.main()
