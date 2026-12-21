"""Private gate events: one row per autotrader block, linked to the candidate,
with measured values (log gaps: un-measured gates + missing candidate link)."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import autotrader
from support_fixtures import policy_config as _cfg
import os
from test_blocker_diagnostics import _candidate, _quote, _run_in_root, _snapshot
from test_blocker_diagnostics import _setup_root as _base_setup_root


def _setup_root(root, snapshot, quote=None):
    _base_setup_root(root, snapshot, quote)
    os.chmod(Path(root) / "private", 0o700)  # production private/ is owner-only



def _events(root, base="private"):
    path = Path(root) / base / "gate_events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _cand(root):
    return json.loads((Path(root) / "candidates.jsonl").read_text().splitlines()[-1])


class GateEventTests(unittest.TestCase):
    def assert_linked(self, row, root):
        cand = _cand(root)
        self.assertEqual(row["symbol"], "DELL")
        self.assertEqual(row["dossier_hash"], cand["dossier_hash"])
        self.assertIn("timestamp", row)

    def test_precheck_block_has_candidate_link_and_measured_values(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(98.0, 105.0))
            _setup_root(root, snap)
            code, out, _ = _run_in_root(root, snap)
            self.assertEqual((code, out.strip()), (2, "BLOCKER spread_too_wide"))
            (row,) = _events(root)
            self.assert_linked(row, root)
            self.assertEqual((row["stage"], row["reasons"]), ("precheck", ["spread_too_wide"]))
            self.assertGreater(row["measured"]["spread_too_wide"]["spread_bps"], 600)

    def test_stale_research_records_age(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "autonomy_config.json").write_text(json.dumps(_cfg()))
            (root / "private").mkdir(mode=0o700)
            cand = _candidate(root)
            cand["sources_verified_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=120)
                                           ).isoformat().replace("+00:00", "Z")
            autotrader.append_jsonl(root / "candidates.jsonl", cand)
            code, out, calls = _run_in_root(root, _snapshot())
            self.assertEqual((code, out.strip(), calls), (2, "BLOCKER stale_or_unverified_research", []))
            (row,) = _events(root)
            self.assertEqual((row["stage"], row["reasons"]), ("research_freshness", ["stale_or_unverified_research"]))
            measured = row["measured"]["stale_or_unverified_research"]
            self.assertAlmostEqual(measured["research_age_minutes"], 120, delta=2)
            self.assertEqual(measured["max_research_age_minutes"], 60)

    def test_whole_share_unaffordable_records_binding_limit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(1999.9, 2000.0))
            _setup_root(root, snap)
            code, out, _ = _run_in_root(root, snap)
            self.assertEqual((code, out.strip()), (2, "BLOCKER whole_share_unaffordable"))
            (row,) = _events(root)
            self.assert_linked(row, root)
            self.assertEqual((row["stage"], row["reasons"]), ("proposal", ["whole_share_unaffordable"]))
            measured = row["measured"]["whole_share_unaffordable"]
            self.assertEqual(measured["ask"], 2000.0)
            self.assertEqual(measured["binding_limit"], "position")
            self.assertEqual(measured["max_shares_by_limit"]["position"], 0)

    def test_review_hold_records_decisions_without_review_text(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot()
            _setup_root(root, snap)
            proposal, _ = autotrader.build_canonical_proposal(
                _cand(root), autotrader.authoritative_bundle({}, snap, snap["captured_at"])["broker_snapshot"],
                _cfg(), 0.0)
            hold = {"proposal_hash": proposal["proposal_hash"], "decision": "HOLD", "fatal_flags": ["weak"],
                    "reason_codes": ["secret_reasoning_code"],
                    "component_scores": {k: 2 for k in autotrader.RUBRIC_WEIGHTS["short_1_5"]}}
            with patch("autotrader.independent_reviews", return_value=[hold, hold]), \
                 patch("autotrader.record_shadow_decision"):
                code, out, _ = _run_in_root(root, snap)
            self.assertEqual((code, out.strip()), (2, "BLOCKER consensus_hold"))
            (row,) = _events(root)
            self.assertEqual((row["stage"], row["reasons"]), ("review", ["consensus_hold"]))
            self.assertEqual(row["measured"]["consensus_hold"]["decisions"], ["HOLD", "HOLD"])
            self.assertNotIn("secret_reasoning_code", json.dumps(row))

    def test_event_write_failure_never_changes_outcome(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(98.0, 105.0))
            _setup_root(root, snap)
            with patch("autotrader._append_gate_event_row", side_effect=OSError("disk full")):
                code, out, _ = _run_in_root(root, snap)
            self.assertEqual((code, out.strip()), (2, "BLOCKER spread_too_wide"))

    def test_live_dry_run_events_go_to_test_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(98.0, 105.0))
            _setup_root(root, snap)
            _run_in_root(root, snap, live_dry_run=True)
            self.assertEqual(_events(root), [])
            self.assertTrue(_events(root, "test_artifacts"))

    def test_gate_events_bypass_trading_ledger_and_are_owner_only(self):
        # Review blockers: a monitoring stream inside the SQLite journal broke the
        # watchdog snapshot and let a torn monitoring line halt trading reads.
        import stat
        from sqlite_ledger import read_jsonl_readonly
        from watchdog.operational import read_operational
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(98.0, 105.0))
            _setup_root(root, snap)
            before = read_operational(root).reasons
            _run_in_root(root, snap)
            path = root / "private" / "gate_events.jsonl"
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with path.open("a") as handle:
                handle.write('{"torn":')  # torn final line
            read_jsonl_readonly(root / "candidates.jsonl")  # must not raise
            snapshot = read_operational(root)
            self.assertNotIn("private/gate_events.jsonl", snapshot.streams)
            self.assertEqual(snapshot.reasons, before)
            import sqlite3
            db = root / "private" / "trading_journal.sqlite3"
            if db.exists():
                with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
                    streams = {r[0] for r in con.execute("select distinct stream from ledger_entries")}
                self.assertFalse(any("gate_events" in s for s in streams), streams)

    def test_malformed_candidate_cannot_turn_a_block_into_a_crash(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "autonomy_config.json").write_text(json.dumps(_cfg()))
            (root / "private").mkdir(mode=0o700)
            cand = _candidate(root)
            cand["sources"] = 7  # not sized; stale so research_acceptable short-circuits
            cand["sources_verified_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=120)
                                           ).isoformat().replace("+00:00", "Z")
            autotrader.append_jsonl(root / "candidates.jsonl", cand)
            code, out, _ = _run_in_root(root, _snapshot())
            self.assertEqual((code, out.strip()), (2, "BLOCKER stale_or_unverified_research"))

    def test_gate_events_never_reach_public_dashboard(self):
        import public_dashboard
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(98.0, 105.0))
            _setup_root(root, snap)
            _run_in_root(root, snap)
            dossier = _cand(root)["dossier_hash"]
            self.assertTrue(_events(root))
            self.assertNotIn(dossier, json.dumps(public_dashboard.build_data(root), default=str))

    def test_proposal_details_out_param_does_not_change_result(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap = _snapshot(quote=_quote(1999.9, 2000.0))
            _setup_root(root, snap)
            bundle = autotrader.authoritative_bundle({}, snap, snap["captured_at"])["broker_snapshot"]
            plain = autotrader.build_canonical_proposal(_cand(root), bundle, _cfg(), 0.0)
            details = {}
            detailed = autotrader.build_canonical_proposal(_cand(root), bundle, _cfg(), 0.0, details=details)
            self.assertEqual(plain, detailed)
            self.assertIn("whole_share_unaffordable", details)


if __name__ == "__main__":
    unittest.main()
