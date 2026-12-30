"""Fetching, caching and wiring of reviewer context. No network, no models."""
import datetime as dt
import json
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import review_context
import review_context_source as source
import test_concurrent_workflow as workflow
from test_review_context import REVENUE, bars, facts

NOW = dt.datetime(2026, 12, 7, 20, 18, tzinfo=dt.timezone.utc)  # Monday; Friday 12-04 is complete
SESSION = "2026-12-04"
CFG = {"review_context_enabled": True}


class Feeds:
    """Counts requests; any name in ``broken`` raises."""

    def __init__(self, broken=(), sec_status=None, last=dt.date(2026, 12, 4)):
        self.calls, self.broken, self.sec_status, self.last = [], set(broken), sec_status, last

    def _call(self, name):
        self.calls.append(name)
        if name in self.broken:
            raise OSError("down")

    def bars(self, symbol, now):
        self._call(symbol)
        return bars(210, last=self.last)

    def overview(self, symbol, session):
        self._call("overview")
        return {"market_cap": 12100.0, "sic_code": "7372", "cik": "0001"}

    def facts(self, cik):
        self._call("sec")
        if self.sec_status:
            raise urllib.error.HTTPError("https://data.sec.gov/x", self.sec_status, "x", {}, None)
        return facts(Revenues=REVENUE)

    def vix(self, now):
        self._call("vix")
        return [["2026-12-03", 18.46]]


class SourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name) / "review_context"

    def refresh(self, feeds):
        return source.refresh_market(self.dir, now=NOW, feeds=feeds, pause=0)

    def context(self, feeds, now=NOW):
        return source.context_for(self.dir, "ZETA", 100.0, now=now, feeds=feeds)

    def test_refresh_fetches_market_once_per_session(self):
        feeds = Feeds()
        self.assertEqual(self.refresh(feeds)["status"], "ready")
        self.assertEqual(len(feeds.calls), len(source.MARKET_SYMBOLS) + 1)
        self.refresh(feeds)
        self.assertEqual(len(feeds.calls), len(source.MARKET_SYMBOLS) + 1)

    def test_interrupted_refresh_resumes_with_only_what_is_missing(self):
        self.assertEqual(self.refresh(Feeds(broken={"XLK"}))["status"], "incomplete")
        feeds = Feeds()
        self.assertEqual(self.refresh(feeds)["status"], "ready")
        self.assertNotIn("SPY", feeds.calls)
        self.assertIn("XLK", feeds.calls)

    def test_bars_missing_the_last_session_are_not_saved(self):
        self.assertEqual(self.refresh(Feeds(last=dt.date(2026, 12, 3)))["status"], "incomplete")
        with self.assertRaisesRegex(source.ContextUnavailable, "market_data_stale"):
            self.context(Feeds())

    def test_complete_context_uses_two_massive_calls_then_the_cache(self):
        self.refresh(Feeds())
        feeds = Feeds()
        out = self.context(feeds)
        self.assertEqual(out["unavailable"], [])
        self.assertEqual(out["market_regime"]["sector_etf"], "XLK")
        self.assertEqual(sorted(feeds.calls), ["ZETA", "overview", "sec"])
        again = Feeds()
        self.assertEqual(self.context(again), out)
        self.assertEqual(again.calls, [])

    def test_market_table_from_an_earlier_session_is_refused(self):
        self.refresh(Feeds())
        with self.assertRaisesRegex(source.ContextUnavailable, "market_data_stale"):
            self.context(Feeds(), now=NOW + dt.timedelta(days=1))

    def test_any_failed_feed_gives_no_context_at_all(self):
        self.refresh(Feeds())
        for name in ("ZETA", "overview", "sec"):
            with self.subTest(name=name), self.assertRaises(source.ContextUnavailable):
                self.context(Feeds(broken={name}))
        with self.assertRaises(source.ContextUnavailable):
            self.context(Feeds(sec_status=503))

    def test_company_without_sec_facts_is_reported_not_treated_as_an_outage(self):
        self.refresh(Feeds())
        self.assertEqual(self.context(Feeds(sec_status=404))["unavailable"], ["fundamentals"])

    def test_damaged_cache_is_an_outage_not_a_crash(self):
        self.refresh(Feeds())
        for text in ("{", "[]", '{"session":"%s"}' % SESSION):
            (self.dir / "market.json").write_text(text)
            with self.subTest(text=text), self.assertRaises(source.ContextUnavailable):
                self.context(Feeds())

    def test_cache_is_owner_only(self):
        self.refresh(Feeds())
        self.assertEqual((self.dir / "market.json").stat().st_mode & 0o777, 0o600)


class BarDateTests(unittest.TestCase):
    """Massive stamps a daily bar at New York midnight or at 21:00 the evening before."""

    def dates(self, *stamps):
        import market_data
        rows = [{"o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": int(s.timestamp() * 1000)} for s in stamps]
        with patch.object(market_data, "_massive_json", return_value={"status": "DELAYED", "results": rows}):
            out = source.Feeds().bars("SPY", NOW)
        return [dt.datetime.fromtimestamp(r["timestamp"] / 1000, review_context.NY).date().isoformat() for r in out]

    def test_both_stamp_styles_give_the_real_session(self):
        at = lambda *parts: dt.datetime(*parts, tzinfo=review_context.NY)
        self.assertEqual(self.dates(at(2026, 12, 4), at(2026, 12, 6, 21), at(2026, 12, 28, 21), at(2026, 7, 1)),
                         ["2026-12-04", "2026-12-07", "2026-12-29", "2026-07-01"])

    def test_unfinished_session_stamped_the_evening_before_is_still_excluded(self):
        rows = bars(60) + [dict(bars(1)[0], close=500.0, timestamp=source.session_stamp(
            int(dt.datetime(2026, 12, 6, 21, tzinfo=review_context.NY).timestamp() * 1000)))]
        out = review_context.price_volume(rows, NOW, 100.0)
        self.assertEqual((out["last_completed_session"], out["return_20_sessions_pct"]), ("2026-12-04", 0.0))


class GatherTests(unittest.TestCase):
    def gather(self, cfg=CFG, **run):
        with patch.object(source.subprocess, "run", **run) as child:
            return source.gather("ZETA", 100.0, NOW.isoformat(), cfg), child

    def done(self, code, out):
        return subprocess.CompletedProcess([], code, out, "secret")

    def test_switched_off_never_starts_a_child(self):
        (context, status), child = self.gather(cfg={})
        self.assertEqual((context, status), (None, "disabled"))
        child.assert_not_called()

    def test_success(self):
        value = {"unavailable": [], "basis": "x"}
        (context, status), child = self.gather(return_value=self.done(0, json.dumps({"context": value})))
        self.assertEqual((context, status), (value, "supplied"))
        self.assertLessEqual(child.call_args.kwargs["timeout"], 45)

    def test_every_failure_means_no_context(self):
        outcomes = [
            dict(side_effect=subprocess.TimeoutExpired("x", 1)), dict(side_effect=OSError("x")),
            dict(return_value=self.done(1, '{"error":"market_data_stale"}')), dict(return_value=self.done(0, "junk")),
            dict(return_value=self.done(0, '{"context":null}')), dict(return_value=self.done(0, "[]")),
        ]
        for run in outcomes:
            with self.subTest(run=str(run)):
                (context, status), _ = self.gather(**run)
                self.assertIsNone(context)
                self.assertTrue(status.startswith("unavailable:"))
                self.assertNotIn("secret", status)


class WiringTests(unittest.TestCase):
    def cycle(self, result):
        case = workflow.ConcurrentWorkflowTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        (case.root / "private").chmod(0o700)  # as live; the recorder refuses anything looser
        with patch.object(source, "gather", **result) as gather:
            code, out = case.execute()
        return case, code, out, gather

    def test_context_reaches_reviewers_and_leaves_the_order_alone(self):
        plain, code, out, _ = self.cycle(dict(return_value=(None, "disabled")))
        self.assertEqual(code, 0, out)
        self.assertNotIn("review_context", plain.review_bundle)
        case, code, out, gather = self.cycle(dict(return_value=({"unavailable": []}, "supplied")))
        self.assertEqual(code, 0, out)
        self.assertEqual(case.review_bundle.pop("review_context"), {"unavailable": []})
        self.assertEqual(case.review_bundle["proposal"], plain.review_bundle["proposal"])
        self.assertEqual(gather.call_args.args[1], case.review_bundle["proposal"]["limit_price"])

    def test_outage_or_crash_reviews_the_same_packet_as_before(self):
        plain, *_ = self.cycle(dict(return_value=(None, "disabled")))
        for result in (dict(return_value=(None, "unavailable:timeout")), dict(side_effect=RuntimeError("bug"))):
            case, code, out, _ = self.cycle(result)
            self.assertEqual(code, 0, out)
            self.assertEqual(case.review_bundle, plain.review_bundle)

    def test_what_reviewers_saw_is_recorded_privately(self):
        case, *_ = self.cycle(dict(return_value=({"unavailable": []}, "supplied")))
        row = json.loads((case.root / "private/review_context.jsonl").read_text().splitlines()[-1])
        self.assertEqual((row["status"], row["context"]), ("supplied", {"unavailable": []}))
        self.assertEqual(row["proposal_hash"], case.review_bundle["proposal"]["proposal_hash"])

    def test_live_config_switch(self):
        cfg = json.loads((Path(__file__).resolve().parents[1] / "autonomy_config.json").read_text())
        self.assertIs(cfg["review_context_enabled"], True)

    def test_refresh_runs_after_close_and_before_premarket_research(self):
        import run_cycle
        for mode, expected in (("premarket", ["context", "alpha_radar.py"]), ("autotrader", ["autotrader.py"])):
            seen = []
            with patch("sys.argv", ["run_cycle.py", mode]), patch.object(run_cycle, "scheduled_slot", return_value=True), \
                    patch.object(run_cycle, "in_window", return_value=True), patch.object(run_cycle, "completed_today", return_value=False), \
                    patch.object(run_cycle, "mark_completed"), patch.object(run_cycle, "refresh_liquidity_table"), \
                    patch.object(run_cycle, "execute", side_effect=lambda cmd, **_: seen.append(Path(cmd[1]).name) or 0), \
                    patch.object(run_cycle, "refresh_review_context", side_effect=lambda: seen.append("context")):
                run_cycle.main()
            self.assertEqual(seen, expected)

    def test_refresh_never_starts_outside_a_real_scheduled_process(self):
        import run_cycle
        with patch.object(run_cycle.subprocess, "run") as child:
            run_cycle.refresh_review_context()
        child.assert_not_called()


if __name__ == "__main__":
    unittest.main()
