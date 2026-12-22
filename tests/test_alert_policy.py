"""Alert tiers for cron failure relay (#tiers): action / transient / gate."""
import datetime as dt
import json
import unittest

import alert_policy as policy
import run_cycle

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 21, 16, 0, tzinfo=UTC)


def row(minutes_ago, decision, reason=None, mode="radar", stage="research"):
    out = {"timestamp": (NOW - dt.timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z"),
           "mode": mode, "stage": stage, "decision": decision}
    if reason:
        out["reason"] = reason
    return out


class ClassifyTests(unittest.TestCase):
    def test_tiers(self):
        cases = (
            ("BLOCKER spread_too_wide", "autotrader", "gate"),
            ("BLOCKER liquidity_failed,spread_too_wide,stale_quote", "autotrader", "gate"),
            ("BLOCKER broker_review:spread_too_wide", "autotrader", "gate"),
            ("BLOCKER consensus_hold", "autotrader", "gate"),
            ("BLOCKER stale_or_unverified_research", "autotrader", "gate"),
            ("BLOCKER liquidity_failed,unsupported_technical_setup", "radar", "gate"),
            ("SYSTEM_FAILURE research_scout_timeout", "radar", "transient"),
            ("SYSTEM_FAILURE research_source_freshness_insufficient", "premarket", "transient"),
            ("BLOCKER spread_too_wide,research_scout_timeout", "radar", "transient"),
            ("BLOCKER reviewer_unavailable", "autotrader", "action"),
            ("BLOCKER spread_too_wide,kill_switch_active", "autotrader", "action"),
            ("SYSTEM_FAILURE exit_stage", "autotrader", "action"),
            ("AUTH_FAILURE broker_mcp_unavailable", "autotrader", "action"),
            ("BLOCKER unlisted_blocker_reason", "autotrader", "action"),
            ("SYSTEM_FAILURE scheduled_task", "autotrader", "action"),
            ("SYSTEM_FAILURE some_brand_new_failure", "radar", "action"),
            (None, "autotrader", "action"),  # unrecognized / withheld output
            # Gate/transient tiers only exist for audited trading/research jobs.
            ("BLOCKER spread_too_wide", "reconcile", "action"),
            ("SYSTEM_FAILURE research_scout_timeout", "dashboard_mcp", "action"),
        )
        for line, key, expected in cases:
            with self.subTest(line=line, key=key):
                self.assertEqual(policy.classify(line, key), expected)

    def test_every_gate_and_transient_token_is_a_known_scheduler_token_with_description(self):
        known = run_cycle.ALLOWED_FAILURE_TOKENS | policy.RADAR_QUALIFICATION_TOKENS
        for token in sorted(policy.GATE_TOKENS | policy.TRANSIENT_TOKENS):
            with self.subTest(token=token):
                self.assertIn(token, known)
                self.assertIn(token, policy.DESCRIPTIONS)
        self.assertFalse(policy.GATE_TOKENS & policy.TRANSIENT_TOKENS)

    def test_action_tokens_with_next_steps(self):
        for token in ("reviewer_unavailable", "exit_stage", "broker_mcp_failure", "broker_mcp_unavailable",
                      "kill_switch_active", "managed_reconciliation", "unlisted_blocker_reason",
                      "scheduled_task", "unrecognized_output"):
            with self.subTest(token=token):
                text, next_step = policy.DESCRIPTIONS[token]
                self.assertTrue(text and next_step)


class StreakTests(unittest.TestCase):
    def test_alert_schedule_is_3_then_doubling(self):
        fires = [n for n in range(1, 60) if policy.transient_should_alert(n)]
        self.assertEqual(fires, [3, 6, 12, 24, 48])

    def test_streak_counts_trailing_transient_failures_ignoring_schedule_rows(self):
        rows = [
            row(100, "candidate_qualified"),
            row(80, "system_failure", "research_scout_timeout"),
            row(79, "skipped", "outside_window", stage="schedule"),
            row(60, "system_failure", "research_source_freshness_insufficient"),
            row(40, "system_failure", "research_scout_timeout"),
            row(0, "system_failure", "research_scout_timeout"),
            row(0, "blocked", "spread_too_wide", mode="autotrader", stage="execution"),
        ]
        streak = policy.transient_streak(rows, "radar", run_started=NOW - dt.timedelta(seconds=30))
        self.assertEqual(streak.count, 4)
        self.assertEqual(streak.since, NOW - dt.timedelta(minutes=80))

    def test_success_or_gate_outcome_resets_the_streak(self):
        for reset in (row(50, "skipped", "no_fresh_setup"), row(50, "blocked", "liquidity_failed")):
            rows = [row(70, "system_failure", "research_scout_timeout"), reset,
                    row(30, "system_failure", "research_scout_timeout"),
                    row(0, "system_failure", "research_scout_timeout")]
            with self.subTest(reset=reset["decision"]):
                self.assertEqual(policy.transient_streak(rows, "radar", NOW - dt.timedelta(seconds=30)).count, 2)

    def test_missing_current_row_is_unknown_so_caller_fails_safe(self):
        rows = [row(40, "system_failure", "research_scout_timeout")]
        self.assertIsNone(policy.transient_streak(rows, "radar", NOW - dt.timedelta(seconds=30)))
        self.assertIsNone(policy.transient_streak([], "radar", NOW - dt.timedelta(seconds=30)))


class RenderTests(unittest.TestCase):
    def test_action_message_explains_and_gives_next_step(self):
        subject, body = policy.render("Tradey autotrader", "f6c60b34cd5c", 2, "BLOCKER reviewer_unavailable",
                                      "action", detail=None, streak=None)
        self.assertEqual(subject, "⚠️ Tradey autotrader: action needed (exit 2)")
        lines = body.splitlines()
        self.assertIn(policy.DESCRIPTIONS["reviewer_unavailable"][0], lines)
        self.assertIn("Next: " + policy.DESCRIPTIONS["reviewer_unavailable"][1], lines)
        self.assertIn("Code: BLOCKER reviewer_unavailable", lines)
        self.assertEqual(lines[-1], "Details: hermes cron runs f6c60b34cd5c")

    def test_transient_message_reports_streak_and_start(self):
        today = dt.datetime.now(policy.ET).replace(hour=10, minute=20, second=0, microsecond=0)  # older days render with a date
        streak = policy.Streak(count=3, since=today.astimezone(UTC))
        subject, body = policy.render("Tradey Alpha Radar", "6c847cc3fb50", 3,
                                      "SYSTEM_FAILURE research_scout_timeout", "transient", None, streak)
        self.assertEqual(subject, "⚠️ Tradey Alpha Radar: failing 3 runs in a row (exit 3)")
        self.assertIn("Failing since 10:20 ET.", body)
        self.assertIn(policy.DESCRIPTIONS["research_scout_timeout"][0], body)

    def test_detail_lines_render_and_unknown_codes_stay_bare(self):
        _, body = policy.render("Tradey autotrader", "f6c60b34cd5c", 2, "BLOCKER unlisted_blocker_reason",
                                "action", detail=("reason", ["candidate_not_durable", "odd_new_code"]), streak=None)
        self.assertIn("Reason code: candidate_not_durable — " + policy.DESCRIPTIONS["candidate_not_durable"][0], body)
        self.assertIn("Reason code: odd_new_code", body)
        _, body = policy.render("Tradey autotrader", "f6c60b34cd5c", 1, "SYSTEM_FAILURE scheduled_task",
                                "action", detail=("crash", "KeyError", "autotrader.py:1721 run"), streak=None)
        self.assertIn("Crash: KeyError in autotrader.py:1721 (run)", body)
        _, body = policy.render("Tradey autotrader", "f6c60b34cd5c", 124, "SYSTEM_FAILURE scheduled_task",
                                "action", detail=("timeout", "600"), streak=None)
        self.assertIn("Timed out after 600s", body)

    def test_withheld_output_renders_fixed_text(self):
        subject, body = policy.render("Tradey autotrader", "f6c60b34cd5c", 1, None, "action", None, None)
        self.assertIn("action needed", subject)
        self.assertIn("Code: SYSTEM_FAILURE unrecognized_output (raw output withheld)", body)


class DetailParseTests(unittest.TestCase):
    def test_accepts_only_strict_detail_shapes(self):
        ok = {
            "DETAIL reason candidate_not_durable": ("reason", ["candidate_not_durable"]),
            "DETAIL reason a_b,c_d": ("reason", ["a_b", "c_d"]),
            "DETAIL crash KeyError autotrader.py:1721 run": ("crash", "KeyError", "autotrader.py:1721 run"),
            "DETAIL crash json.decoder.JSONDecodeError external": ("crash", "json.decoder.JSONDecodeError", "external"),
            "DETAIL crash other autotrader.py:9 <module>": ("crash", "other", "autotrader.py:9 <module>"),
            "DETAIL timeout 600": ("timeout", "600"),
        }
        for line, expected in ok.items():
            with self.subTest(line=line):
                self.assertEqual(policy.parse_detail("SYSTEM_FAILURE scheduled_task\n" + line + "\n"), expected)
        for line in ("DETAIL reason PA12345", "DETAIL reason pa_x9f", "DETAIL reason secret=abc",
                     "DETAIL crash PA3XKQ9ZZ1 autotrader.py:1 run", "DETAIL crash KeyError /srv/x/a.py:1 run",
                     "DETAIL timeout 6000000", "DETAIL anything else", "Traceback secret"):
            with self.subTest(line=line):
                self.assertIsNone(policy.parse_detail("SYSTEM_FAILURE scheduled_task\n" + line + "\n"))

    def test_detail_must_follow_the_failure_line(self):
        self.assertIsNone(policy.parse_detail("DETAIL timeout 600\nSYSTEM_FAILURE scheduled_task\n"))


class ReviewFollowupTests(unittest.TestCase):
    def test_data_outage_codes_are_transient_not_gate(self):
        for line in ("BLOCKER unknown_spread", "BLOCKER earnings_unknown", "BLOCKER earnings_unknown,spread_too_wide"):
            with self.subTest(line=line):
                self.assertEqual(policy.classify(line, "autotrader"), "transient")

    def test_gate_tier_requires_blocker_prefix(self):
        self.assertEqual(policy.classify("SYSTEM_FAILURE spread_too_wide", "autotrader"), "action")

    def test_premarket_transient_alerts_on_first_failure(self):
        self.assertTrue(policy.transient_should_alert(1, "premarket"))
        self.assertTrue(policy.transient_should_alert(2, "premarket"))
        self.assertFalse(policy.transient_should_alert(1, "radar"))

    def test_intermittent_rule_fires_once_when_4_of_last_6_runs_fail(self):
        T = lambda m: row(m, "system_failure", "research_scout_timeout")
        G = lambda m: row(m, "skipped", "no_fresh_setup")
        rows = [T(100), G(80), T(60), G(40), T(20)]
        self.assertFalse(policy.intermittent_should_alert(rows, "radar"))
        rows.append(T(0))  # 4 of last 6, streak only 2
        self.assertEqual(policy.transient_streak(rows, "radar", NOW - dt.timedelta(seconds=30)).count, 2)
        self.assertTrue(policy.intermittent_should_alert(rows, "radar"))
        rows.append(T(-20))  # still >=4 of 6, but already alerted on the crossing
        self.assertFalse(policy.intermittent_should_alert(rows, "radar"))

    def test_failing_since_includes_date_across_days(self):
        streak = policy.Streak(count=6, since=dt.datetime(2026, 12, 18, 20, 20, tzinfo=UTC))
        _, body = policy.render("Tradey Alpha Radar", "6c847cc3fb50", 3, "SYSTEM_FAILURE research_scout_timeout",
                                "transient", None, streak, now=NOW)
        self.assertIn("Failing since Fri Dec 18 15:20 ET.", body)

    def test_research_drought_sessions(self):
        # Newest candidate researched Wed Dec 16; Mon Dec 21 12:00 ET -> Thu, Fri, Mon = 3 sessions.
        newest = {"researched_at": "2026-12-16T18:00:00Z", "symbol": "ABC"}
        now = dt.datetime(2026, 12, 21, 17, 0, tzinfo=UTC)
        self.assertEqual(policy.research_drought_sessions(newest, now), 3)
        self.assertIsNone(policy.research_drought_sessions({"researched_at": "2026-12-18T18:00:00Z"}, now))  # 1
        early = dt.datetime(2026, 12, 21, 15, 0, tzinfo=UTC)  # 10:00 ET: radar has not had time today
        self.assertIsNone(policy.research_drought_sessions({"researched_at": "2026-12-17T18:00:00Z"}, early))
        self.assertIsNone(policy.research_drought_sessions(None, now))
        self.assertIsNone(policy.research_drought_sessions({"researched_at": "bad"}, now))


if __name__ == "__main__":
    unittest.main()
