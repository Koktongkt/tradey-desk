"""Weekly gate-pattern check: silent unless a safety-gate pattern recurs."""
import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import gate_patterns as gp

TODAY = dt.date(2026, 12, 18)  # Friday


def iso(day, hour=15):
    return dt.datetime(day.year, day.month, day.day, hour, 0, tzinfo=dt.timezone.utc).isoformat().replace("+00:00", "Z")


class Desk:
    def __init__(self, root):
        self.root = Path(root)
        (self.root / "private").mkdir()
        self.n = 0

    def write(self, name, row):
        with (self.root / name).open("a") as f:
            f.write(json.dumps(row) + "\n")

    def candidate(self, symbol, day, excess5=None, traded=False):
        self.n += 1
        cid, dossier = f"c{self.n:04d}", f"d{self.n:04d}"
        self.write("candidates.jsonl", {"candidate_id": cid, "dossier_hash": dossier, "symbol": symbol,
                                        "researched_at": iso(day, 14)})
        if excess5 is not None:
            self.write("candidate_outcomes.jsonl", {"candidate_id": cid, "symbol": symbol, "researched_at": iso(day, 14),
                                                    "traded": traded, "excess_5s_pct": excess5, "entry_basis": "buyable_v1"})
        return cid, dossier

    def block(self, cand, symbol, day, reasons, stage="precheck", measured=None, times=1):
        cid, dossier = cand
        for _ in range(times):
            self.write("private/gate_events.jsonl", {"timestamp": iso(day, 15), "stage": stage, "reasons": reasons,
                                                     "symbol": symbol, "candidate_id": cid, "dossier_hash": dossier,
                                                     "measured": measured or {}})


def window_days(n=10):
    days, d = [], TODAY
    while len(days) < n:
        if d.weekday() < 5 and d not in (dt.date(2026, 11, 26), dt.date(2026, 12, 25)):
            days.append(d)
        d -= dt.timedelta(days=1)
    return days


class ShareRuleTests(unittest.TestCase):
    def build(self, qualified, blocked, reason="spread_too_wide"):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        desk = Desk(td.name)
        days = window_days()
        for i in range(qualified):
            sym = f"S{chr(65 + i % 26)}{chr(65 + i // 26)}"
            cand = desk.candidate(sym, days[i % len(days)])
            if i < blocked:
                desk.block(cand, sym, days[i % len(days)], [reason],
                           measured={reason: {"spread_bps": 1000 + i}} if reason == "spread_too_wide" else None,
                           times=3)  # 20-minute re-blocks of the same candidate count once
        return desk.root

    def kinds(self, root):
        return [(f.kind, f.reason) for f in gp.find_patterns(root, TODAY)]

    def test_fires_at_or_above_40_percent_with_enough_candidates(self):
        self.assertIn(("share", "spread_too_wide"), self.kinds(self.build(20, 8)))
        finding = next(f for f in gp.find_patterns(self.build(20, 9), TODAY) if f.kind == "share")
        self.assertIn("9 of 20", finding.text)
        self.assertIn("45%", finding.text)
        self.assertIn("median", finding.text)  # measured context included

    def test_silent_below_threshold_or_sample(self):
        self.assertNotIn(("share", "spread_too_wide"), self.kinds(self.build(20, 7)))
        self.assertNotIn(("share", "spread_too_wide"), self.kinds(self.build(9, 9)))

    def test_non_gate_reasons_never_fire(self):
        for reason in ("reviewer_unavailable", "stale_or_unverified_research", "no_candidate"):
            with self.subTest(reason=reason):
                self.assertEqual(self.kinds(self.build(20, 20, reason)), [])

    def test_blocks_outside_window_are_ignored(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        desk = Desk(td.name)
        old = TODAY - dt.timedelta(days=40)
        for i in range(20):
            cand = desk.candidate(f"S{chr(65 + i)}", old if i < 10 else window_days()[0])
            if i < 10:
                desk.block(cand, f"S{chr(65 + i)}", old, ["spread_too_wide"])
        self.assertEqual([f for f in gp.find_patterns(desk.root, TODAY) if f.kind == "share"], [])


class RepeatSymbolTests(unittest.TestCase):
    def test_same_symbol_and_gate_on_three_distinct_candidates(self):
        for count, fires in ((2, False), (3, True)):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as td:
                desk = Desk(td)
                for day in window_days()[:count]:
                    desk.block(desk.candidate("LTC", day), "LTC", day, ["liquidity_failed", "spread_too_wide"])
                found = [(f.kind, f.reason, f.symbol) for f in gp.find_patterns(desk.root, TODAY)
                         if f.kind == "repeat_symbol"]
                self.assertEqual(("repeat_symbol", "spread_too_wide", "LTC") in found, fires)


class CounterfactualTests(unittest.TestCase):
    def build(self, symbols, mean, spread=1.0, repeats=1, baseline_mean=0.0, baseline_n=12):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        desk = Desk(td.name)
        days = window_days(60)[10:]  # outcomes need time to mature
        k = 0
        for i in range(symbols):
            sym = f"S{chr(65 + i % 26)}{chr(65 + i // 26)}"
            excess = mean + (spread if i % 2 else -spread)
            for _ in range(repeats):  # same stock re-researched: one independent observation
                cand = desk.candidate(sym, days[k % len(days)], excess5=excess)
                desk.block(cand, sym, days[k % len(days)], ["consensus_hold"], stage="review")
                k += 1
        for j in range(baseline_n):  # untraded, not blocked by this gate
            desk.candidate(f"B{chr(65 + j % 26)}{chr(65 + j // 26)}", days[j % len(days)],
                           excess5=baseline_mean + (1.0 if j % 2 else -1.0))
        return desk.root

    def found(self, root):
        return [f for f in gp.find_patterns(root, TODAY) if f.kind == "counterfactual"]

    def test_fires_when_blocked_stocks_beat_the_untraded_baseline_with_evidence(self):
        found = self.found(self.build(12, 3.0))
        self.assertEqual([f.reason for f in found], ["consensus_hold"])
        self.assertIn("12 stocks", found[0].text)
        self.assertIn("+3.0%", found[0].text)
        self.assertIn("baseline +0.0%", found[0].text)

    def test_silent_without_enough_evidence(self):
        cases = {"few stocks": dict(symbols=9, mean=3.0), "small edge": dict(symbols=12, mean=1.5),
                 "noisy": dict(symbols=12, mean=3.0, spread=12.0),
                 "baseline as good": dict(symbols=12, mean=3.0, baseline_mean=2.0),
                 "no baseline": dict(symbols=12, mean=3.0, baseline_n=0),
                 "clustered repeats": dict(symbols=3, mean=3.0, repeats=6)}
        for name, kw in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.found(self.build(**kw)), [])

    def test_traded_candidates_are_excluded(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        desk = Desk(td.name)
        for i, day in enumerate(window_days(60)[10:22]):
            cand = desk.candidate(f"T{chr(65 + i)}", day, excess5=4.0, traded=True)
            desk.block(cand, f"T{chr(65 + i)}", day, ["consensus_hold"], stage="review")
        self.assertEqual([f for f in gp.find_patterns(desk.root, TODAY) if f.kind == "counterfactual"], [])


class LegacyHistoryTests(unittest.TestCase):
    def test_legacy_blocker_diagnostics_and_order_ledger_rows_are_linked(self):
        with tempfile.TemporaryDirectory() as td:
            desk = Desk(td)
            days = window_days()
            for i, day in enumerate(days[:3]):
                desk.candidate("LTC", day)
                # Pre-gate_events history: symbol + timestamp only.
                desk.write("private/blocker_diagnostics.jsonl", {"timestamp": iso(day, 16), "stage": "precheck",
                                                                 "reason": "spread_too_wide", "symbol": "LTC"})
            cid, _ = desk.candidate("UNH", days[4])
            desk.write("order_ledger.jsonl", {"timestamp": iso(days[4], 16), "status": "rejected",
                                              "reason": "consensus_hold", "symbol": "UNH", "candidate_id": cid})
            events = gp.load_gate_events(desk.root)
            self.assertEqual(sorted({(e.symbol, e.reason) for e in events}),
                             [("LTC", "spread_too_wide"), ("UNH", "consensus_hold")])
            self.assertEqual(len({e.candidate for e in events if e.symbol == "LTC"}), 3)
            self.assertIn(("repeat_symbol", "spread_too_wide"),
                          [(f.kind, f.reason) for f in gp.find_patterns(desk.root, TODAY)])

    def test_legacy_row_without_matching_prior_candidate_is_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            desk = Desk(td)
            desk.write("private/blocker_diagnostics.jsonl", {"timestamp": iso(TODAY, 16), "stage": "precheck",
                                                             "reason": "spread_too_wide", "symbol": "ZZZ"})
            self.assertEqual(gp.load_gate_events(desk.root), [])


class ReviewFollowupTests(unittest.TestCase):
    def test_legacy_rows_after_gate_events_start_are_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            desk = Desk(td)
            days = window_days()
            for day in days[:3]:
                a = desk.candidate("LTC", day)
                desk.candidate("LTC", day)  # a second same-day candidate the legacy link would pick
                desk.block(a, "LTC", day, ["spread_too_wide"])
                desk.write("private/blocker_diagnostics.jsonl", {"timestamp": iso(day, 16), "stage": "precheck",
                                                                 "reason": "spread_too_wide", "symbol": "LTC"})
            events = gp.load_gate_events(desk.root)
            self.assertEqual(len(events), 3)

    def test_malformed_symbols_never_reach_the_report(self):
        with tempfile.TemporaryDirectory() as td:
            desk = Desk(td)
            for day in window_days()[:3]:
                desk.block(desk.candidate("PA3XKQ9ZZ1 secret", day), "x", day, ["spread_too_wide"])
            self.assertEqual(gp.find_patterns(desk.root, TODAY), [])


class ScheduledOutputTests(unittest.TestCase):
    def run_main(self, root):
        out = io.StringIO()
        with redirect_stdout(out):
            code = gp.main(["--scheduled"], root=root, today=TODAY)
        return code, out.getvalue()

    def test_silent_when_nothing_fires(self):
        with tempfile.TemporaryDirectory() as td:
            Desk(td)
            self.assertEqual(self.run_main(Path(td)), (0, ""))

    def test_report_is_plain_english_monitoring_only_without_identifiers(self):
        with tempfile.TemporaryDirectory() as td:
            desk = Desk(td)
            for day in window_days()[:3]:
                desk.block(desk.candidate("LTC", day), "LTC", day, ["spread_too_wide"],
                           measured={"spread_too_wide": {"spread_bps": 3025.5}})
            code, out = self.run_main(desk.root)
            self.assertEqual(code, 0)
            self.assertTrue(out.startswith("Tradey weekly gate check"))
            self.assertIn("Monitoring only", out)
            self.assertIn("LTC", out)
            for ident in ("c0001", "d0001", str(desk.root)):
                self.assertNotIn(ident, out)

    def test_unexpected_error_is_one_typed_failure_line(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = gp.main(["--scheduled"], root=Path("/nonexistent/tradey"), today=TODAY)
        self.assertEqual((code, out.getvalue()), (3, "SYSTEM_FAILURE gate_pattern_check_failed\n"))

    def test_malformed_rows_are_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            desk = Desk(td)
            (desk.root / "private" / "gate_events.jsonl").write_text("{not json\n[1,2]\n")
            self.assertEqual(self.run_main(desk.root), (0, ""))


if __name__ == "__main__":
    unittest.main()
