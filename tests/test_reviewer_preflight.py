"""Pre-open reviewer readiness probe (#6): exact production argv, no evidence, no writes."""
import datetime as dt
import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import autotrader

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_reviewer_readiness", ROOT / "scripts/check_reviewer_readiness.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

ET = ZoneInfo("America/New_York")
CFG = {
    "research_model": {"provider": "nous", "model": "deepseek/deepseek-v4.1-flash-1214"},
    "review_model": {"provider": "nous", "model": "z-ai/glm-5.3-flash"},
}
TRADING_DAY = dt.datetime(2026, 12, 21, 7, 35, tzinfo=ET)
HOLIDAY = dt.datetime(2026, 12, 25, 7, 35, tzinfo=ET)


def done(cmd, rc=0, out='{"ok":true}', err=""):
    return subprocess.CompletedProcess(cmd, rc, out, err)


class Recorder:
    def __init__(self, responses):
        self.responses = responses  # model -> list of results/exceptions
        self.calls = []

    def __call__(self, cmd, prompt, timeout):
        model = cmd[cmd.index("-m") + 1]
        self.calls.append((model, cmd, prompt, timeout))
        item = self.responses[model].pop(0)
        if isinstance(item, BaseException):
            raise item
        return item(cmd) if callable(item) else item


class ReviewerPreflightTests(unittest.TestCase):
    def run_main(self, responses, argv=("--scheduled",), now=TRADING_DAY):
        runner = Recorder(responses)
        from io import StringIO
        import tempfile
        import durable_jsonl
        with tempfile.TemporaryDirectory() as td, \
             patch("sys.stdout", new_callable=StringIO) as out, \
             patch.object(probe, "ROOT", Path(td)), patch.object(autotrader, "ROOT", Path(td)), \
             patch.object(durable_jsonl, "append_jsonl", side_effect=AssertionError("no ledger writes")), \
             patch.object(autotrader, "append_jsonl", side_effect=AssertionError("no ledger writes")), \
             patch.object(autotrader, "_append_reviewer_diagnostic_row", side_effect=AssertionError("no ledger writes")):
            code = probe.main(list(argv), runner=runner, now=now, cfg=CFG, sleep=lambda _: None)
            self.assertEqual(list(Path(td).iterdir()), [])  # nothing created under the desk root
        return code, out.getvalue(), runner

    def test_uses_exact_production_reviewer_argv_and_fixed_prompt(self):
        code, out, runner = self.run_main({
            "deepseek/deepseek-v4.1-flash-1214": [done],
            "z-ai/glm-5.3-flash": [done],
        })
        self.assertEqual((code, out), (0, ""))
        for model, cmd, prompt, timeout in runner.calls:
            expected, _ = autotrader._review_request({}, "nous", model)
            self.assertEqual(cmd, expected)
            self.assertEqual(prompt, probe.PROBE_PROMPT)
            self.assertEqual(timeout, 150)  # production per-review bound
        self.assertEqual(sorted(c[0] for c in runner.calls),
                         ["deepseek/deepseek-v4.1-flash-1214", "z-ai/glm-5.3-flash"])

    def test_auth_failure_after_retry_emits_one_typed_line(self):
        auth = lambda cmd: done(cmd, 1, "", "Error: 401 Unauthorized: not logged in")
        code, out, runner = self.run_main({
            "deepseek/deepseek-v4.1-flash-1214": [done],
            "z-ai/glm-5.3-flash": [auth, auth],
        })
        self.assertEqual(code, 3)
        self.assertEqual(out, "SYSTEM_FAILURE reviewer_preflight_failed review_reviewer_auth\n")
        self.assertEqual(len(runner.calls), 3)  # healthy reviewer is not retried

    def test_transient_failure_recovered_by_single_retry_is_silent(self):
        code, out, _ = self.run_main({
            "deepseek/deepseek-v4.1-flash-1214": [subprocess.TimeoutExpired(["x"], 90), done],
            "z-ai/glm-5.3-flash": [done],
        })
        self.assertEqual((code, out), (0, ""))

    def test_categories_for_each_failure_shape(self):
        cases = (
            (subprocess.TimeoutExpired(["x"], 90), "timeout"),
            (OSError("missing"), "launch_error"),
            (lambda c: done(c, 0, "I am fine"), "bad_response"),
            (lambda c: done(c, 0, '{"ok":false}'), "bad_response"),
            (lambda c: done(c, 2, "", "unrecognized arguments: --safe-mode"), "unsupported_cli_option"),
            (lambda c: done(c, 1, "", "HTTP 429 rate limit"), "rate_limited"),
            (lambda c: done(c, 1, "", "model_not_found"), "model_not_found"),
            (lambda c: done(c, 1, "", ""), "nonzero_exit"),
        )
        for failure, category in cases:
            with self.subTest(category=category):
                code, out, _ = self.run_main({
                    "deepseek/deepseek-v4.1-flash-1214": [failure, failure],
                    "z-ai/glm-5.3-flash": [done],
                })
                self.assertEqual(code, 3)
                self.assertEqual(out, f"SYSTEM_FAILURE reviewer_preflight_failed research_reviewer_{category}\n")

    def test_both_failing_reports_both_slots_in_order(self):
        bad = lambda c: done(c, 1, "", "")
        code, out, _ = self.run_main({
            "deepseek/deepseek-v4.1-flash-1214": [bad, bad],
            "z-ai/glm-5.3-flash": [subprocess.TimeoutExpired(["x"], 90)] * 2,
        })
        self.assertEqual(out, "SYSTEM_FAILURE reviewer_preflight_failed "
                              "research_reviewer_nonzero_exit,review_reviewer_timeout\n")

    def test_scheduled_mode_skips_exchange_holidays_without_model_calls(self):
        code, out, runner = self.run_main({}, now=HOLIDAY)
        self.assertEqual((code, out, runner.calls), (0, "", []))

    def test_invalid_reviewer_config_fails_closed_without_calls(self):
        runner = Recorder({})
        from io import StringIO
        with patch("sys.stdout", new_callable=StringIO) as out:
            code = probe.main(["--scheduled"], runner=runner, now=TRADING_DAY,
                              cfg={"research_model": {"provider": "nous"}}, sleep=lambda _: None)
        self.assertEqual(code, 3)
        self.assertEqual(out.getvalue(), "SYSTEM_FAILURE reviewer_preflight_failed config_invalid\n")
        self.assertEqual(runner.calls, [])

    def test_manual_mode_prints_json_report(self):
        code, out, _ = self.run_main({
            "deepseek/deepseek-v4.1-flash-1214": [done],
            "z-ai/glm-5.3-flash": [done],
        }, argv=())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"passed": True, "reviewers": {"research_reviewer": "ok", "review_reviewer": "ok"}})

    def test_failure_line_is_relay_forwardable(self):
        import cron_failure_relay as relay
        line = "SYSTEM_FAILURE reviewer_preflight_failed research_reviewer_auth,review_reviewer_timeout"
        self.assertEqual(relay.failure_line(line, "reviewer_preflight"), line)
        self.assertIn("reviewer_preflight", relay.JOBS)


if __name__ == "__main__":
    unittest.main()
