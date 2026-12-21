"""Scheduler reliability: holiday-aware windows (#7) and private failure diagnostics (#8)."""
import datetime as dt
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import run_cycle

ET = ZoneInfo("America/New_York")


def first(stdout):
    lines = [line for line in stdout.splitlines() if line.strip()]
    return lines[0] if lines else ""


def at(y, mo, d, h, mi):
    return dt.datetime(y, mo, d, h, mi, tzinfo=ET)


class HolidayAwareWindowTests(unittest.TestCase):
    def test_full_holidays_close_market_premarket_and_postclose(self):
        for day in ((2026, 11, 26), (2026, 12, 25), (2027, 1, 1)):
            for window, hour, minute in (("market", 10, 0), ("premarket", 9, 0), ("postclose", 16, 30)):
                with self.subTest(day=day, window=window):
                    self.assertFalse(run_cycle.in_window(window, at(*day, hour, minute)))

    def test_dashboard_window_is_unchanged_on_holidays(self):
        self.assertTrue(run_cycle.in_window("dashboard", at(2026, 12, 25, 10, 0)))

    def test_early_close_truncates_market_window_at_1300(self):
        self.assertTrue(run_cycle.in_window("market", at(2026, 12, 24, 12, 58)))
        self.assertFalse(run_cycle.in_window("market", at(2026, 12, 24, 13, 0)))  # exclusive at the bell
        self.assertFalse(run_cycle.in_window("market", at(2026, 12, 24, 13, 18)))
        self.assertFalse(run_cycle.in_window("market", at(2026, 11, 27, 15, 58)))
        # Pre-open research and post-close bookkeeping still run on half days.
        self.assertTrue(run_cycle.in_window("premarket", at(2026, 12, 24, 9, 0)))
        self.assertTrue(run_cycle.in_window("postclose", at(2026, 12, 24, 16, 30)))

    def test_regular_sessions_are_unchanged(self):
        self.assertTrue(run_cycle.in_window("market", at(2026, 12, 23, 15, 58)))
        self.assertTrue(run_cycle.in_window("market", at(2026, 12, 28, 9, 30)))
        self.assertFalse(run_cycle.in_window("market", at(2026, 12, 23, 16, 1)))

    def test_holiday_fire_audits_outside_window_without_running_cycle(self):
        real_in_window = run_cycle.in_window
        christmas = at(2026, 12, 25, 11, 18)
        for mode in ("autotrader", "radar"):
            with self.subTest(mode=mode), patch.object(sys, "argv", ["run_cycle.py", mode]), \
                 patch("run_cycle.scheduled_slot", return_value=True), \
                 patch("run_cycle.in_window", side_effect=lambda w, now=None: real_in_window(w, christmas)), \
                 patch("run_cycle.execute") as execute, patch("run_cycle.audit_result") as audit:
                self.assertEqual(run_cycle.main(), 0)
                execute.assert_not_called()
                audit.assert_called_once_with(mode, "schedule", 0, "DECISION skipped outside_window")


class PolicyReasonRelayCoverageTests(unittest.TestCase):
    """Every non-eligible entry-policy reason the autotrader prints as a BLOCKER
    must pass the scheduler allowlist; otherwise it is replaced by an opaque
    ``SYSTEM_FAILURE scheduled_task`` alert (32 such fires in Nov-Dec 2026)."""

    def test_non_eligible_policy_reasons_are_allowlisted(self):
        import re
        root = Path(run_cycle.__file__).resolve().parent
        reasons = set()
        for name in ("opportunity_state.py", "entry_eligibility.py", "autotrader.py"):
            text = (root / name).read_text()
            for outcome, reason in re.findall(
                    r"(?:PolicyDecision|EntryDecision)\(\s*'([a-z_]+)'\s*,\s*'([a-z_]+)'", text):
                if outcome != "eligible":
                    reasons.add(reason)
        self.assertIn("unknown_history_unreconciled", reasons)  # scan sanity
        skip_only = {"already_reviewed"}  # emitted as DECISION skipped, never BLOCKER
        missing = sorted(r for r in reasons - skip_only if r not in run_cycle.ALLOWED_FAILURE_TOKENS)
        self.assertEqual(missing, [])


class CycleFailureDiagnosticsTests(unittest.TestCase):
    TRACEBACK = (
        "Traceback (most recent call last):\n"
        '  File "/srv/x/tradey-desk/autotrader.py", line 1843, in <module>\n'
        "    raise SystemExit(main())\n"
        '  File "/srv/x/tradey-desk/autotrader.py", line 1721, in run\n'
        "    print(secret)\n"
        "KeyError: 'PRIVATE-ACCOUNT-PA123456 sk-live-secret'\n"
    )

    def _execute(self, root, result=None, side_effect=None, **kwargs):
        audit = Path(root) / "decision_audit.jsonl"
        with patch.object(run_cycle, "ROOT", Path(root)), \
             patch.object(run_cycle, "DIAGNOSTICS_ENABLED", kwargs.pop("enabled", True)), \
             patch("run_cycle.subprocess.run", return_value=result, side_effect=side_effect):
            from io import StringIO
            with patch("sys.stdout", new_callable=StringIO) as out:
                code = run_cycle.execute(["x"], timeout_seconds=600, audit_mode="autotrader",
                                         audit_stage="execution", audit_path=audit, **kwargs)
        return code, out.getvalue(), audit

    def _rows(self, root):
        path = Path(root) / "private" / "cycle_failure_diagnostics.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def _tb(self, root):
        return self.TRACEBACK.replace("/srv/x/tradey-desk", str(Path(root).resolve()))

    def test_untyped_crash_records_exception_class_and_project_frame_only(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            failed = subprocess.CompletedProcess(["x"], 1, "", self._tb(td))
            code, stdout, audit = self._execute(td, failed)
            self.assertEqual(code, 1)
            self.assertEqual(first(stdout), "SYSTEM_FAILURE scheduled_task")  # public contract unchanged
            audit_row = json.loads(audit.read_text())
            self.assertEqual(audit_row["decision"], "failed")
            self.assertNotIn("reason", audit_row)
            (row,) = self._rows(td)
            self.assertEqual(row["mode"], "autotrader")
            self.assertEqual(row["stage"], "execution")
            self.assertEqual(row["returncode"], 1)
            self.assertFalse(row["timed_out"])
            self.assertEqual(row["exception_type"], "KeyError")
            self.assertEqual(row["last_frame"], {"file": "autotrader.py", "line": 1721, "function": "run"})
            self.assertEqual(row["stdout_lines"], 0)
            raw = (Path(td) / "private" / "cycle_failure_diagnostics.jsonl").read_text()
            for secret in ("PRIVATE-ACCOUNT", "PA123456", "sk-live", str(Path(td).resolve()), "print(secret)"):
                self.assertNotIn(secret, raw)
            mode = stat.S_IMODE(os.stat(Path(td) / "private" / "cycle_failure_diagnostics.jsonl").st_mode)
            self.assertEqual(mode, 0o600)

    def test_exception_type_is_only_the_line_after_the_last_frame_and_class_shaped(self):
        cases = (
            ("KeyError: boom\nPA3XKQ9ZZ1\n", "KeyError"),
            ("PA3XKQ9ZZ1\n", "other"),
            ("alpaca_key_pkabcdef: rejected\n", "other"),
            ("json.decoder.JSONDecodeError: Expecting value\n", "json.decoder.JSONDecodeError"),
        )
        for tail, expected in cases:
            with self.subTest(tail=tail), tempfile.TemporaryDirectory() as td:
                os.mkdir(Path(td) / "private", 0o700)
                stderr = ("Traceback (most recent call last):\n"
                          f'  File "{Path(td).resolve()}/autotrader.py", line 9, in run\n'
                          "    x()\n" + tail)
                self._execute(td, subprocess.CompletedProcess(["x"], 1, "", stderr))
                (row,) = self._rows(td)
                self.assertEqual(row["exception_type"], expected)
                raw = (Path(td) / "private" / "cycle_failure_diagnostics.jsonl").read_text()
                self.assertNotIn("PA3XKQ9ZZ1", raw)
                self.assertNotIn("pkabcdef", raw)

    def test_last_frame_is_the_innermost_project_frame_never_stdlib(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            stderr = ("Traceback (most recent call last):\n"
                      f'  File "{Path(td).resolve()}/autotrader.py", line 77, in load\n'
                      "    json.loads(x)\n"
                      '  File "/usr/lib/python3.13/json/decoder.py", line 345, in decode\n'
                      "    obj, end = self.raw_decode(s)\n"
                      "json.decoder.JSONDecodeError: Expecting value\n")
            self._execute(td, subprocess.CompletedProcess(["x"], 1, "", stderr))
            (row,) = self._rows(td)
            self.assertEqual(row["last_frame"], {"file": "autotrader.py", "line": 77, "function": "load"})
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            stderr = ("Traceback (most recent call last):\n"
                      '  File "/usr/lib/python3.13/json/decoder.py", line 345, in decode\n'
                      "    obj\nValueError: x\n")
            self._execute(td, subprocess.CompletedProcess(["x"], 1, "", stderr))
            (row,) = self._rows(td)
            self.assertEqual(row["last_frame"], {"file": "external"})

    def test_unlisted_clean_blocker_is_reported_as_typed_blocker(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            failed = subprocess.CompletedProcess(["x"], 2, "BLOCKER candidate_not_durable\n", "")
            code, stdout, audit = self._execute(td, failed)
            self.assertEqual((code, first(stdout)), (2, "BLOCKER unlisted_blocker_reason"))
            audit_row = json.loads(audit.read_text())
            self.assertEqual((audit_row["decision"], audit_row["reason"]), ("blocked", "unlisted_blocker_reason"))
            (row,) = self._rows(td)
            self.assertEqual(row["stdout_prefix"], "BLOCKER")
            self.assertEqual(row["unrecognized_tokens"], ["candidate_not_durable"])
            self.assertIsNone(row["exception_type"])
            import cron_failure_relay as relay
            self.assertEqual(relay.failure_line(stdout, "autotrader"), "BLOCKER unlisted_blocker_reason")

    def test_identifier_bearing_blocker_stays_opaque(self):
        for line in ("BLOCKER reopening_commit:claim_missing_for_ab12\n", "BLOCKER deadbeefcafe0011\n",
                     "BLOCKER candidate_not_durable\nextra line\n"):
            with self.subTest(line=line), tempfile.TemporaryDirectory() as td:
                os.mkdir(Path(td) / "private", 0o700)
                code, stdout, _ = self._execute(td, subprocess.CompletedProcess(["x"], 2, line, ""))
                self.assertEqual((code, first(stdout)), (2, "SYSTEM_FAILURE scheduled_task"))
                (row,) = self._rows(td)
                self.assertNotIn("ab12", json.dumps(row))
                self.assertNotIn("deadbeef", json.dumps(row))

    def test_failure_path_adds_one_strict_detail_line_when_enabled(self):
        cases = (
            (subprocess.CompletedProcess(["x"], 2, "BLOCKER candidate_not_durable\n", ""), None,
             ["BLOCKER unlisted_blocker_reason", "DETAIL reason candidate_not_durable"]),
            (None, subprocess.TimeoutExpired(["x"], 600),
             ["SYSTEM_FAILURE scheduled_task", "DETAIL timeout 600"]),
            (subprocess.CompletedProcess(["x"], 2, "BLOCKER deadbeefcafe0011\n", ""), None,
             ["SYSTEM_FAILURE scheduled_task"]),  # nothing safe to add
            (subprocess.CompletedProcess(["x"], 2, "BLOCKER spread_too_wide\n", ""), None,
             ["BLOCKER spread_too_wide"]),  # typed lines need no detail
        )
        for result, side_effect, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as td:
                os.mkdir(Path(td) / "private", 0o700)
                _, stdout, _ = self._execute(td, result, side_effect=side_effect)
                self.assertEqual(stdout.splitlines(), expected)
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            _, stdout, _ = self._execute(td, subprocess.CompletedProcess(["x"], 1, "", self._tb(td)))
            self.assertEqual(stdout.splitlines(),
                             ["SYSTEM_FAILURE scheduled_task", "DETAIL crash KeyError autotrader.py:1721 run"])
            import alert_policy
            self.assertEqual(alert_policy.parse_detail(stdout),
                             ("crash", "KeyError", "autotrader.py:1721 run"))

    def test_detail_line_absent_outside_scheduled_process(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            _, stdout, _ = self._execute(td, subprocess.CompletedProcess(["x"], 2, "BLOCKER candidate_not_durable\n", ""),
                                         enabled=False)
            self.assertEqual(stdout.splitlines(), ["BLOCKER unlisted_blocker_reason"])

    def test_identifier_shaped_tokens_are_never_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            line = "SYSTEM_FAILURE accountsecretabc123,sk_live_abcdef1234567890,pa_x9f,odd_reason_code\n"
            self._execute(td, subprocess.CompletedProcess(["x"], 4, line, ""))
            (row,) = self._rows(td)
            self.assertEqual(row["unrecognized_tokens"], ["odd_reason_code"])
            raw = (Path(td) / "private" / "cycle_failure_diagnostics.jsonl").read_text()
            self.assertNotIn("accountsecret", raw)
            self.assertNotIn("1234567890", raw)

    def test_disabled_outside_scheduled_cli(self):
        self.assertFalse(run_cycle.DIAGNOSTICS_ENABLED)
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            self._execute(td, subprocess.CompletedProcess(["x"], 1, "", self.TRACEBACK), enabled=False)
            self.assertEqual(self._rows(td), [])

    def test_timeout_is_recorded_as_timed_out(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            code, stdout, _ = self._execute(td, side_effect=subprocess.TimeoutExpired(["x"], 600))
            self.assertEqual((code, first(stdout)), (124, "SYSTEM_FAILURE scheduled_task"))
            (row,) = self._rows(td)
            self.assertTrue(row["timed_out"])
            self.assertEqual(row["returncode"], 124)

    def test_typed_failures_write_no_diagnostic(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            failed = subprocess.CompletedProcess(["x"], 2, "BLOCKER spread_too_wide\n", "")
            code, stdout, _ = self._execute(td, failed)
            self.assertEqual((code, first(stdout)), (2, "BLOCKER spread_too_wide"))
            self.assertEqual(self._rows(td), [])

    def test_diagnostic_write_failure_never_changes_outcome(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            failed = subprocess.CompletedProcess(["x"], 1, "", self.TRACEBACK)
            with patch("run_cycle._append_cycle_failure_row", side_effect=OSError("disk full")):
                code, stdout, _ = self._execute(td, failed)
            self.assertEqual((code, first(stdout)), (1, "SYSTEM_FAILURE scheduled_task"))

    def test_symlinked_diagnostic_path_is_not_followed(self):
        with tempfile.TemporaryDirectory() as td:
            os.mkdir(Path(td) / "private", 0o700)
            outside = Path(td) / "outside.jsonl"
            outside.write_text("")
            os.symlink(outside, Path(td) / "private" / "cycle_failure_diagnostics.jsonl")
            failed = subprocess.CompletedProcess(["x"], 1, "", self.TRACEBACK)
            code, _, _ = self._execute(td, failed)
            self.assertEqual(code, 1)
            self.assertEqual(outside.read_text(), "")


if __name__ == "__main__":
    unittest.main()
