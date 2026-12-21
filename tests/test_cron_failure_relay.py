"""Cron failure relay: restore sanitized Tradey failure lines without patching Hermes."""
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cron_failure_relay as relay  # noqa: E402


class Recorder:
    def __init__(self, ok=True):
        self.calls = []
        self.ok = ok

    def __call__(self, target, subject, body):
        self.calls.append((target, subject, body))
        return self.ok


def run_child(body, key="autotrader", sender=None, env_target=None):
    with tempfile.TemporaryDirectory() as td:
        script = Path(td) / "child.py"
        script.write_text(body)
        out, err = io.StringIO(), io.StringIO()
        sender = sender or Recorder()
        rc = relay.run([key, str(script), "--probe"], sender=sender, stdout=out, stderr=err,
                       target=env_target or "telegram:1")
        return rc, out.getvalue(), err.getvalue(), sender


class FailureLineTests(unittest.TestCase):
    def test_accepts_tradey_failure_events(self):
        for line in ("BLOCKER stale_or_unverified_research",
                     "BLOCKER invalid_horizon,near_term_earnings",
                     "SYSTEM_FAILURE exit_stage",
                     "SYSTEM_FAILURE dashboard_deploy_failed",
                     "AUTH_FAILURE broker_auth",
                     "SYSTEM_FAILURE url_safety_compatibility_failed keenable_scheme,blocked_host"):
            with self.subTest(line=line):
                self.assertEqual(relay.failure_line(line + "\n"), line)

    def test_uses_first_nonempty_line_only(self):
        self.assertEqual(relay.failure_line("\nBLOCKER exit_stage\nTraceback secret=abc\n"),
                         "BLOCKER exit_stage")

    def test_rejects_free_text_and_credential_like_tokens(self):
        for text in ("Traceback (most recent call last):",
                     "BLOCKER Invalid Key ABCDEF",
                     "SYSTEM_FAILURE token=ghp_abc",
                     "SYSTEM_FAILURE a1b2c3d4e5f6a7b8c9d0e1",
                     "SYSTEM_FAILURE key20261218secret",
                     "SYSTEM_FAILURE abcdefghijklmnopqrstuvwxyz",
                     "BLOCKER " + "a_" * 200,
                     ""):
            with self.subTest(text=text):
                self.assertIsNone(relay.failure_line(text))

    def test_watchdog_fixed_sentences_pass(self):
        line = "Watchdog daily interrupted/deadline exceeded; observation and delivery unverified."
        self.assertEqual(relay.failure_line(line + "\n", key="watchdog_daily"), line)


class RunTests(unittest.TestCase):
    def test_success_passes_stdout_through_without_sending(self):
        rc, out, _, sender = run_child("print('Alpha Radar: No new qualified candidate (no_fresh_setup).')\n",
                                       key="radar")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "Alpha Radar: No new qualified candidate (no_fresh_setup).\n")
        self.assertEqual(sender.calls, [])

    def test_blocker_is_relayed_verbatim_and_exit_code_preserved(self):
        rc, out, _, sender = run_child(
            "import sys\nprint('BLOCKER stale_or_unverified_research')\nsys.exit(2)\n")
        self.assertEqual(rc, 2)
        self.assertEqual(out, "BLOCKER stale_or_unverified_research\n")
        [(target, subject, body)] = sender.calls
        self.assertEqual(target, "telegram:1")
        self.assertIn("Tradey autotrader", subject)
        self.assertIn("blocked", subject)
        self.assertIn("exit 2", subject)
        self.assertTrue(body.startswith("BLOCKER stale_or_unverified_research\n"))
        self.assertIn("hermes cron runs f6c60b34cd5c", body)

    def test_system_failure_subject(self):
        rc, _, _, sender = run_child("import sys\nprint('SYSTEM_FAILURE exit_stage')\nsys.exit(4)\n")
        self.assertEqual(rc, 4)
        self.assertIn("system failure", sender.calls[0][1])

    def test_unrecognized_output_is_withheld(self):
        rc, out, _, sender = run_child(
            "import sys\nprint('Traceback: password=hunter2 ALPACA_KEY=PKABC')\nsys.exit(1)\n")
        self.assertEqual(rc, 1)
        self.assertIn("hunter2", out)  # local run record unchanged
        [(_, subject, body)] = sender.calls
        self.assertNotIn("hunter2", subject + body)
        self.assertNotIn("PKABC", subject + body)
        self.assertIn("SYSTEM_FAILURE unrecognized_output", body)

    def test_crash_without_output_still_alerts(self):
        rc, _, _, sender = run_child("raise SystemExit(3)\n")
        self.assertEqual(rc, 3)
        self.assertIn("SYSTEM_FAILURE unrecognized_output", sender.calls[0][2])

    def test_delivery_failure_does_not_change_exit_code(self):
        rc, _, err, _ = run_child("import sys\nprint('BLOCKER exit_stage')\nsys.exit(2)\n",
                                  sender=Recorder(ok=False))
        self.assertEqual(rc, 2)
        self.assertIn("failure_relay: delivery_failed", err)

    def test_comma_separated_targets_each_receive_the_alert(self):
        rc, _, err, sender = run_child("import sys\nprint('BLOCKER exit_stage')\nsys.exit(2)\n",
                                       env_target="telegram:1,push")
        self.assertEqual(rc, 2)
        self.assertEqual([call[0] for call in sender.calls], ["telegram:1", "push"])
        self.assertEqual(len({call[1:] for call in sender.calls}), 1)  # identical subject/body
        self.assertEqual(err, "")

    def test_one_failed_target_is_named_and_others_still_send(self):
        class PushDown(Recorder):
            def __call__(self, target, subject, body):
                super().__call__(target, subject, body)
                return target != "push"

        rc, _, err, sender = run_child("import sys\nprint('BLOCKER exit_stage')\nsys.exit(2)\n",
                                       sender=PushDown(), env_target="push,telegram:1")
        self.assertEqual(rc, 2)
        self.assertEqual([call[0] for call in sender.calls], ["push", "telegram:1"])
        self.assertIn("failure_relay: delivery_failed push", err)
        self.assertNotIn("telegram", err)

    def test_targets_parse_trims_and_dedupes(self):
        self.assertEqual(relay.targets(" telegram:1 , push,,push "), ["telegram:1", "push"])

    def test_default_targets_are_phone_push_plus_telegram_during_cutover(self):
        self.assertEqual(relay.targets(relay.DEFAULT_TARGET), ["push", "telegram:242847883"])

    def test_child_receives_arguments(self):
        rc, out, _, _ = run_child("import sys,json\nprint(json.dumps(sys.argv[1:]))\n")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), ["--probe"])

    def test_unknown_job_key_fails_closed(self):
        out, err, sender = io.StringIO(), io.StringIO(), Recorder()
        rc = relay.run(["nope", "x.py"], sender=sender, stdout=out, stderr=err, target="telegram:1")
        self.assertEqual(rc, 2)
        self.assertEqual(out.getvalue(), "SYSTEM_FAILURE failure_relay_misconfigured\n")
        self.assertIn("SYSTEM_FAILURE failure_relay_misconfigured", sender.calls[0][2])

    def test_send_command_shape(self):
        seen = {}

        class Done:
            returncode = 0

        def runner(cmd, **kwargs):
            seen["cmd"], seen["kwargs"] = cmd, kwargs
            return Done()

        self.assertTrue(relay.send("telegram:9", "subj", "body", runner=runner, hermes="/x/hermes"))
        self.assertEqual(seen["cmd"], ["/x/hermes", "send", "-q", "-t", "telegram:9", "-s", "subj", "body"])
        self.assertLessEqual(seen["kwargs"]["timeout"], 60)

    def test_send_tolerates_missing_binary(self):
        def runner(cmd, **kwargs):
            raise FileNotFoundError(cmd[0])
        self.assertFalse(relay.send("telegram:9", "s", "b", runner=runner, hermes="/missing"))


class WiringTests(unittest.TestCase):
    SCHEDULED = {
        "cron/premarket.sh": "premarket", "cron/radar.sh": "radar",
        "cron/autotrader.sh": "autotrader", "cron/postclose.sh": "postclose",
        "cron/dashboard_mcp.sh": "dashboard_mcp", "cron/reconcile.sh": "reconcile",
        "cron/url_safety_check.sh": "url_safety",
        "cron/reviewer_preflight.sh": "reviewer_preflight",
        "scripts/tradey_watchdog_mechanical.sh": "watchdog_mechanical",
        "scripts/tradey_watchdog_daily.sh": "watchdog_daily",
    }

    def test_every_scheduled_wrapper_routes_through_relay(self):
        for relative, key in self.SCHEDULED.items():
            with self.subTest(wrapper=relative):
                text = (ROOT / relative).read_text()
                self.assertRegex(text, r'exec "\$PYTHON" "\$ROOT/cron_failure_relay.py" ' + re.escape(key) + r' ')
                self.assertIn(key, relay.JOBS)

    def test_job_ids_are_distinct_hermes_ids(self):
        ids = [job_id for job_id, _ in relay.JOBS.values()]
        self.assertEqual(len(ids), len(set(ids)))
        for job_id in ids:
            self.assertRegex(job_id, r"^[0-9a-f]{12}$")


if __name__ == "__main__":
    unittest.main()
