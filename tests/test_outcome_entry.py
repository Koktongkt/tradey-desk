"""Candidate outcomes are scored from a price the desk could have bought at."""
import asyncio
import json
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import broker_mcp_bridge as bridge
import candidate_outcomes as co
import gate_patterns
import public_dashboard

NOW = datetime(2026, 12, 21, 22, 15, tzinfo=timezone.utc)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


class FakeAlpaca:
    def __init__(self, daily, minute, errors=(), page=100):
        self.daily, self.minute, self.errors, self.calls, self.page = daily, minute, set(errors), [], page

    async def call(self, name, values=None):
        self.calls.append(dict(values))
        names = values["symbol"].split(",")
        if self.errors & {*names, values["timeframe"]}:
            return {"error": {"message": "x", "http_status": 429}}
        if values["timeframe"] == "1Day":
            bars = {s: [{"t": f"{d}T05:00:00Z", "c": c} for d, c in self.daily.get(s, [])] for s in names}
        else:
            inside = lambda b: values["start"] <= b["t"].replace("Z", "+00:00") <= values["end"]
            bars = {s: [b for b in self.minute.get(s, []) if inside(b)] for s in names}
        return {"bars": bars, "next_page_token": "more" if len(names) > self.page else None}

    def reads(self, frame):
        return [c for c in self.calls if c["timeframe"] == frame]


def bar(stamp, price):
    return {"t": stamp, "o": price, "c": price + 5}


DAYS = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
DAILY = {"AAA": list(zip(DAYS, [100, 120, 121, 126, 130])), "SPY": list(zip(DAYS, [500, 505, 505, 510, 515]))}
MINUTE = {"AAA": [bar("2026-12-15T15:15:00Z", 111), bar("2026-12-15T15:25:00Z", 115), bar("2026-12-15T15:30:00Z", 116)],
          "SPY": [bar("2026-12-15T15:20:00Z", 501), bar("2026-12-15T15:25:00Z", 502), bar("2026-12-15T15:30:00Z", 503)]}


def candidate(**changes):
    return {"candidate_id": "c1", "symbol": "AAA", "researched_at": "2026-12-15T15:00:00Z", "price": 100, "spy_price": 500,
            "traded": False, "entry_at": "2026-12-15T15:18:00+00:00", **changes}


def outcomes(fake, *rows):
    with patch.object(bridge, "datetime", Clock):
        return asyncio.run(bridge.operation(fake, "outcomes", {"candidates": list(rows)}))


class BuyableTimeTests(unittest.TestCase):
    def test_first_moment_the_desk_could_buy(self):
        for researched, expected in (
                ("2026-12-15T15:00:00Z", "2026-12-15T10:18:00-05:00"),   # mid-session: 18 minutes later
                ("2026-12-15T13:05:00Z", "2026-12-15T09:45:00-05:00"),   # premarket: no entries before 09:45
                ("2026-12-15T14:27:00Z", "2026-12-15T09:45:00-05:00"),
                ("2026-12-15T20:12:00Z", "2026-12-15T15:30:00-05:00"),   # last usable minute
                ("2026-12-15T20:13:00Z", "2026-12-16T09:45:00-05:00"),   # too late today
                ("2026-12-18T21:30:00Z", "2026-12-21T09:45:00-05:00"),   # Friday evening
                ("2026-11-26T15:00:00Z", "2026-11-27T09:45:00-05:00"),   # Thanksgiving
                ("2026-11-27T17:30:00Z", "2026-11-30T09:45:00-05:00"),   # early close at 13:00
                ("2026-10-15T14:00:00Z", "2026-10-15T10:18:00-04:00")):  # daylight time
            with self.subTest(researched=researched):
                self.assertEqual(co.buyable_at(researched).isoformat(), expected)

    def test_unusable_times_are_not_scored(self):
        for bad in (None, "", "soon", "2026-12-15T15:00:00"):
            self.assertIsNone(co.buyable_at(bad))


class BridgeEntryTests(unittest.TestCase):
    def test_scores_from_the_buyable_price_not_the_previous_close(self):
        fake = FakeAlpaca(DAILY, MINUTE)
        row = co.measure(outcomes(fake, candidate())[0])
        # First bar at or after 10:18 ET is 10:25; SPY is read at that same bar.
        self.assertEqual((row["entry_price"], row["spy_entry"], row["entry_session"]), (115.0, 502.0, "2026-12-15"))
        self.assertEqual(row["prices"], {"1": 120.0, "3": 126.0})
        self.assertAlmostEqual(row["return_1s_pct"], (120 / 115 - 1) * 100, places=5)
        self.assertAlmostEqual(row["excess_3s_pct"], (126 / 115 - 510 / 502) * 100, places=5)
        self.assertEqual(row["entry_basis"], co.BASIS)
        self.assertEqual([c["symbol"] for c in fake.reads("5Min")], ["SPY,AAA"])
        self.assertEqual({c["adjustment"] for c in fake.calls}, {"split"})

    def test_sessions_count_from_the_entry_day(self):
        minute = {"AAA": [bar("2026-12-16T14:45:00Z", 121)], "SPY": [bar("2026-12-16T14:45:00Z", 505)]}
        row = outcomes(FakeAlpaca(DAILY, minute), candidate(researched_at="2026-12-15T20:50:00Z", entry_at="2026-12-16T14:45:00+00:00"))[0]
        self.assertEqual(row["prices"], {"1": 121.0, "3": 130.0})

    def test_known_entry_is_reused_and_follows_a_split(self):
        known = {"entry_price": 230.0, "spy_entry": 502.0, "entry_session_close": 240.0}  # stored before a 2:1 split
        fake = FakeAlpaca(DAILY, MINUTE)
        row = outcomes(fake, candidate(known_entry=known))[0]
        self.assertEqual((row["entry_price"], row["entry_session_close"]), (115.0, 120.0))
        self.assertEqual(fake.reads("5Min"), [])

    def test_a_corrected_close_does_not_move_the_entry_price(self):
        known = {"entry_price": 115.0, "spy_entry": 502.0, "entry_session_close": 119.4}
        row = outcomes(FakeAlpaca(DAILY, MINUTE), candidate(known_entry=known))[0]
        self.assertEqual((row["entry_price"], row["entry_session_close"]), (115.0, 120.0))

    def test_no_price_means_no_score(self):
        for daily, minute, errors in ((DAILY, {}, ()), (DAILY, {"AAA": MINUTE["AAA"]}, ()), (DAILY, MINUTE, ("5Min",)),
                                      ({**DAILY, "AAA": DAILY["AAA"][2:]}, MINUTE, ())):
            with self.subTest(errors=errors, minute=list(minute)):
                self.assertEqual(outcomes(FakeAlpaca(daily, minute, errors), candidate()), [])

    def test_entry_not_reached_yet_is_not_read(self):
        fake = FakeAlpaca(DAILY, MINUTE)
        self.assertEqual(outcomes(fake, candidate(entry_at="2026-12-22T14:45:00+00:00")), [])
        self.assertEqual(fake.reads("5Min"), [])

    def test_reads_stay_outside_the_unlicensed_window(self):
        fake = FakeAlpaca(DAILY, MINUTE)
        outcomes(fake, candidate(entry_at="2026-12-21T20:30:00+00:00"))
        self.assertLessEqual(max(c["end"] for c in fake.calls), "2026-12-21T21:55:00+00:00")
        self.assertLess(fake.reads("5Min")[0]["end"], "2026-12-21T21:00:00+00:00")  # regular hours only

    def test_one_bad_symbol_does_not_stop_the_others(self):
        daily = {**DAILY, "BBB": DAILY["AAA"]}
        out = outcomes(FakeAlpaca(daily, MINUTE, ("BBB",)), candidate(), candidate(candidate_id="c2", symbol="BBB"))
        self.assertEqual([r["candidate_id"] for r in out], ["c1"])

    def many(self, n):
        names = ["Q" + chr(65 + i // 26) + chr(65 + i % 26) for i in range(n)]
        daily, minute = ({**base, **{s: base["AAA"] for s in names}} for base in (DAILY, MINUTE))
        return daily, minute, [candidate(candidate_id=s, symbol=s) for s in names]

    def test_reads_are_batched_to_stay_under_the_rate_limit(self):
        daily, minute, rows = self.many(120)
        fake = FakeAlpaca(daily, minute)
        self.assertEqual(len(outcomes(fake, *rows)), 120)
        self.assertLessEqual(len(fake.calls), 16)  # one call per symbol lost most of a 368-idea run to HTTP 429

    def test_a_truncated_or_failed_batch_is_read_again_one_by_one(self):
        daily, minute, rows = self.many(4)
        self.assertEqual(len(outcomes(FakeAlpaca(daily, minute, page=2), *rows)), 4)
        self.assertEqual(len(outcomes(FakeAlpaca(daily, minute, errors=("QAB",)), *rows)), 3)

    def test_a_symbol_the_batch_leaves_out_is_read_alone(self):
        # The feed drops one of two tickers it maps to the same company (PSKY, October 2026).
        daily, minute, rows = self.many(3)
        class Dropping(FakeAlpaca):
            async def call(self, name, values=None):
                raw = await super().call(name, values)
                if "," in values["symbol"].replace("SPY,", ""):
                    raw["bars"].pop("QAB", None)
                return raw
        self.assertEqual(len(outcomes(Dropping(daily, minute), *rows)), 3)

    def test_each_idea_keeps_its_own_entry_time_inside_a_batch(self):
        out = outcomes(FakeAlpaca(DAILY, MINUTE), candidate(), candidate(candidate_id="c2", entry_at="2026-12-15T15:28:00+00:00"))
        self.assertEqual([(r["entry_price"], r["spy_entry"]) for r in out], [(115.0, 502.0), (116.0, 503.0)])

    def test_rows_without_an_entry_time_keep_the_shadow_behaviour(self):
        row = candidate()
        row.pop("entry_at")
        fake = FakeAlpaca(DAILY, MINUTE)
        out = outcomes(fake, row)[0]
        self.assertEqual((out["entry_price"], out["spy_entry"], out["prices"]), (100.0, 500.0, {"1": 120.0, "3": 126.0}))
        self.assertNotIn("entry_basis", out)
        self.assertEqual(fake.reads("5Min"), [])


class NightlyRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sent = []

    def write(self, name, *rows):
        with (self.root / name).open("a") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def rows(self):
        path = self.root / "candidate_outcomes.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def run_main(self, reply=()):
        def bridge_run(command, *, input, **_):
            self.sent.append(json.loads(input)["candidates"])
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(list(reply)))
        with patch.object(co, "ROOT", self.root), patch.object(co, "run_bridge", bridge_run), \
                patch.object(co, "broker_executable", return_value="x"), \
                patch.object(co.dt, "datetime", Clock), patch("sys.argv", ["candidate_outcomes.py"]):
            return co.main()

    def idea(self, cid, researched="2026-12-15T15:00:00Z"):
        self.write("candidates.jsonl", {"candidate_id": cid, "symbol": "AAA", "researched_at": researched, "price": 100, "spy_price": 500})

    def reply(self, **changes):
        return {"candidate_id": "c1", "symbol": "AAA", "researched_at": "2026-12-15T15:00:00Z", "entry_price": 115.0, "spy_entry": 502.0,
                "entry_basis": co.BASIS, "entry_session": "2026-12-15", "entry_session_close": 120.0,
                "prices": {"1": 120.0}, "spy_prices": {"1": 505.0}, "traded": False, **changes}

    def test_old_scores_are_rescored_from_the_new_entry(self):
        self.idea("c1")
        self.write("candidate_outcomes.jsonl", {"candidate_id": "c1", "entry_price": 100, "prices": {"1": 1, "30": 1}, "excess_1s_pct": 19.0})
        self.assertEqual(self.run_main([self.reply()]), 0)
        self.assertEqual(self.sent[0][0]["entry_at"], "2026-12-15T10:18:00-05:00")
        self.assertNotIn("known_entry", self.sent[0][0])
        self.assertEqual(self.rows()[-1]["entry_basis"], co.BASIS)

    def test_known_entries_are_sent_back_and_unchanged_rows_not_repeated(self):
        self.idea("c1")
        self.run_main([self.reply()])
        self.run_main([self.reply()])
        self.assertEqual(self.sent[1][0]["known_entry"], {"entry_price": 115.0, "spy_entry": 502.0, "entry_session_close": 120.0})
        self.assertEqual(len(self.rows()), 1)
        self.run_main([self.reply(prices={"1": 120.0, "3": 126.0}, spy_prices={"1": 505.0, "3": 510.0})])
        self.assertEqual(len(self.rows()), 2)

    def test_many_missing_scores_fail_loudly_but_keep_what_arrived(self):
        for i in range(10):
            self.idea(f"c{i}")
        with patch("builtins.print") as shown:
            self.assertEqual(self.run_main([self.reply(candidate_id=f"c{i}") for i in range(4)]), 4)
        shown.assert_called_once_with("SYSTEM_FAILURE candidate_outcomes")
        self.assertEqual(len(self.rows()), 4)

    def test_a_few_missing_scores_are_normal(self):
        for i in range(10):
            self.idea(f"c{i}")
        self.assertEqual(self.run_main([self.reply(candidate_id=f"c{i}") for i in range(6)]), 0)

    def test_ideas_not_due_yet_are_not_missing(self):
        self.idea("c1")
        self.write("candidates.jsonl", *({"candidate_id": f"new{i}", "symbol": "AAA", "price": 1, "spy_price": 1,
                                          "researched_at": NOW.isoformat()} for i in range(9)))
        self.assertEqual(self.run_main([self.reply()]), 0)

    def test_old_ideas_that_never_scored_do_not_fail_every_night(self):
        for i in range(8):
            self.idea(f"gone{i}", researched="2026-09-15T15:00:00Z")
        self.idea("c1")
        self.assertEqual(self.run_main([self.reply()]), 0)
        self.assertEqual(len(self.sent[0]), 9)  # still asked for, so a first backfill works

    def test_a_damaged_score_is_rebuilt_instead_of_stopping_the_job(self):
        whole = self.reply()
        for key in ("prices", "entry_price", "spy_entry", "entry_session_close"):
            for value in (None, "x", 0, -1):
                with self.subTest(key=key, value=value):
                    self.setUp()
                    self.idea("c1")
                    self.write("candidate_outcomes.jsonl", {**whole, key: value})
                    self.assertEqual(self.run_main([self.reply()]), 0)
                    self.assertNotIn("known_entry", self.sent[-1][0])
                    self.assertEqual(self.rows()[-1]["entry_price"], 115.0)

    def test_new_ideas_all_missing_is_reported_the_same_night(self):
        for i in range(40):
            self.idea(f"c{i}", researched="2026-12-01T15:00:00Z")
        old = [self.reply(candidate_id=f"c{i}", entry_session="2026-12-01") for i in range(40)]
        self.write("candidate_outcomes.jsonl", *old)
        for i in range(3):
            self.idea(f"n{i}", researched="2026-12-17T15:00:00Z")
        with patch("builtins.print"):
            self.assertEqual(self.run_main(old), 4)
        self.assertEqual(self.run_main([*old, self.reply(candidate_id="n0")]), 0)

    def test_a_delisted_stock_stops_being_requested(self):
        self.idea("c1", researched="2026-09-15T15:00:00Z")
        self.write("candidate_outcomes.jsonl", self.reply(entry_session="2026-09-15"))
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.sent, [])

    def test_finished_and_undated_ideas_are_not_requested(self):
        self.idea("c1")
        self.idea("c2", researched="unknown")
        self.write("candidate_outcomes.jsonl", self.reply(prices={"1": 120.0, "30": 130.0}))
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.sent, [])


class ReaderTests(unittest.TestCase):
    def row(self, cid, value, day="2026-12-15", symbol="AAA", traded=False, basis=co.BASIS, researched="2026-12-15T15:00:00Z"):
        out = {"candidate_id": cid, "symbol": symbol, "researched_at": researched, "entry_session": day, "traded": traded, "excess_5s_pct": value}
        return {**out, "entry_basis": basis} if basis else out

    def test_old_and_new_scores_never_mix(self):
        rows = [self.row("a", 9.0, basis=None), self.row("b", 1.0), self.row("b", 2.0), self.row("b", 8.0, basis=None), "junk", {}]
        self.assertEqual({k: v["excess_5s_pct"] for k, v in co.scored(rows).items()}, {"b": 2.0})

    def test_a_stock_counts_once_per_entry_day(self):
        rows = [self.row("late", 1.0, researched="2026-12-15T17:00:00Z", traded=True), self.row("first", 3.0),
                self.row("other-day", 5.0, day="2026-12-16"), self.row("other-stock", 7.0, symbol="BBB")]
        out = co.one_per_entry(rows)
        self.assertEqual([(r["candidate_id"], r["traded"]) for r in out], [("first", True), ("other-day", False), ("other-stock", False)])
        self.assertFalse(rows[1]["traded"])  # input untouched

    def test_dashboard_averages_only_buyable_scores_once_each(self):
        with tempfile.TemporaryDirectory() as td:
            rows = [self.row("old", 50.0, basis=None), self.row("a", 2.0), self.row("a2", 40.0, researched="2026-12-15T18:00:00Z"),
                    self.row("b", 4.0, symbol="BBB", traded=True)]
            (Path(td) / "candidate_outcomes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            data = public_dashboard.build_data(Path(td))
        self.assertEqual(data["performance"]["avg_excess_5s_pct"], 3.0)
        self.assertEqual(data["outcome_horizons"]["5"], {"traded": {"count": 1, "avg_excess_pct": 4.0}, "skipped": {"count": 1, "avg_excess_pct": 2.0}})
        self.assertNotIn("entry_session", data["outcomes"][0])

    def test_dashboard_says_where_scores_start(self):
        self.assertIn("first price the desk could have bought at", public_dashboard.html_template())


if __name__ == "__main__":
    unittest.main()
