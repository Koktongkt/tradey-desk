import datetime as dt
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import exit_policy as ep  # noqa: E402

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc


def session(day, close="16:00"):
    d = dt.date.fromisoformat(day)
    o = dt.datetime.combine(d, dt.time(9, 30), ET).astimezone(UTC)
    h, m = map(int, close.split(":"))
    c = dt.datetime.combine(d, dt.time(h, m), ET).astimezone(UTC)
    return (day, o, c)


def calendar(start, end, holidays=(), early=None):
    early = early or {}
    out, d = [], dt.date.fromisoformat(start)
    stop = dt.date.fromisoformat(end)
    while d <= stop:
        iso = d.isoformat()
        if d.weekday() < 5 and iso not in holidays:
            out.append(session(iso, early.get(iso, "16:00")))
        d += dt.timedelta(days=1)
    return out


def et(day, hhmm, sec=0):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(h, m, sec), ET).astimezone(UTC)


def pos(entry, holding=3, planned=None):
    return ep.Position(position_id="p1", symbol="GEO", entry_session=dt.date.fromisoformat(entry),
                       holding_sessions=holding, planned_exit_at=planned, quantity=Decimal(15),
                       stop=Decimal("30"), target=Decimal("40"))


CAL = calendar("2026-11-16", "2026-12-31", holidays=("2026-11-26", "2026-12-25"),
               early={"2026-11-27": "13:00", "2026-12-24": "13:00"})


class LastPlannedSessionTests(unittest.TestCase):
    def test_entry_inclusive_count_skips_weekend_and_holiday(self):
        last, alerts = ep.last_planned_session(pos("2026-11-25", 3), CAL)
        # Wed 25 (1), Thu 26 holiday, Fri 27 (2), Mon 30 (3)
        self.assertEqual(last, dt.date(2026, 11, 30))
        self.assertEqual(alerts, ())

    def test_planned_exit_earlier_wins_and_alerts(self):
        planned = dt.datetime(2026, 12, 3, 21, 0, tzinfo=UTC)
        last, alerts = ep.last_planned_session(pos("2026-12-01", 5, planned), CAL)
        self.assertEqual(last, dt.date(2026, 12, 3))
        self.assertIn("horizon_disagreement", alerts)

    def test_planned_exit_agreeing_has_no_alert(self):
        planned = dt.datetime(2026, 12, 3, 20, 55, tzinfo=UTC)
        last, alerts = ep.last_planned_session(pos("2026-12-01", 3, planned), CAL)
        self.assertEqual((last, alerts), (dt.date(2026, 12, 3), ()))

    def test_missing_both_horizon_inputs_alerts_unknown(self):
        p = pos("2026-12-01", None, None)
        self.assertEqual(ep.last_planned_session(p, CAL), (None, ("horizon_unknown",)))
        d = ep.decide(p, None, et("2026-12-16", "15:38"), CAL)
        self.assertIsNone(d.trigger)
        self.assertIn("horizon_unknown", d.alerts)

    def test_calendar_not_covering_entry_falls_back_to_planned(self):
        planned = dt.datetime(2026, 11, 20, 21, 0, tzinfo=UTC)
        last, alerts = ep.last_planned_session(pos("2026-11-02", 15, planned), CAL)
        self.assertEqual(last, dt.date(2026, 11, 20))
        self.assertIn("horizon_calendar_short", alerts)

    def test_naive_datetime_rejected(self):
        with self.assertRaises(ValueError):
            ep.exit_cycle(dt.datetime(2026, 12, 16, 15, 38), CAL)


class ExitCycleTests(unittest.TestCase):
    def test_exit_cycles_normal_day(self):
        day = "2026-12-16"
        self.assertEqual(ep.exit_cycle(et(day, "15:38", 20), CAL), "close_22")
        self.assertEqual(ep.exit_cycle(et(day, "15:58", 5), CAL), "close_2")
        self.assertIsNone(ep.exit_cycle(et(day, "15:18"), CAL))
        self.assertEqual(ep.exit_cycle(et(day, "09:58", 30), CAL), "morning")
        self.assertIsNone(ep.exit_cycle(et(day, "15:44"), CAL))

    def test_exit_cycles_early_close(self):
        day = "2026-11-27"
        self.assertEqual(ep.exit_cycle(et(day, "12:38"), CAL), "close_22")
        self.assertEqual(ep.exit_cycle(et(day, "12:58"), CAL), "close_2")
        self.assertIsNone(ep.exit_cycle(et(day, "15:38"), CAL))

    def test_no_cycle_on_closed_day(self):
        self.assertIsNone(ep.exit_cycle(et("2026-11-26", "15:38"), CAL))
        self.assertIsNone(ep.exit_cycle(et("2026-12-19", "09:58"), CAL))


class DecideTests(unittest.TestCase):
    def test_time_stop_due_on_last_session_close_cycles_only(self):
        p = pos("2026-12-14", 3)  # 14,15,16
        self.assertEqual(ep.decide(p, None, et("2026-12-16", "15:38"), CAL).trigger, "time_stop")
        self.assertEqual(ep.decide(p, None, et("2026-12-16", "15:58"), CAL).trigger, "time_stop")
        self.assertIsNone(ep.decide(p, None, et("2026-12-16", "09:58"), CAL).trigger)
        self.assertIsNone(ep.decide(p, None, et("2026-12-16", "10:18"), CAL).trigger)
        self.assertIsNone(ep.decide(p, None, et("2026-12-15", "15:38"), CAL).trigger)

    def test_overdue_position_due_at_morning_and_close_cycles(self):
        p = pos("2026-12-01", 3)
        d = ep.decide(p, None, et("2026-12-16", "09:58"), CAL)
        self.assertEqual((d.trigger, d.due_session), ("time_stop", dt.date(2026, 12, 16)))
        self.assertEqual(ep.decide(p, None, et("2026-12-16", "15:38"), CAL).trigger, "time_stop")
        self.assertIsNone(ep.decide(p, None, et("2026-12-16", "11:18"), CAL).trigger)

    def test_earnings_confirmed_next_session_triggers_and_wins(self):
        p = pos("2026-12-14", 3)
        facts = ep.EarningsFacts(confirmed_date=dt.date(2026, 12, 17), estimated_date=None, reasons=())
        d = ep.decide(p, facts, et("2026-12-16", "15:38"), CAL)
        self.assertEqual(d.trigger, "earnings_protection")
        self.assertIn("horizon_due", d.alerts)
        # The session before only: no morning exit for a next-session report.
        self.assertIsNone(ep.decide(pos("2026-12-14", 10), facts, et("2026-12-16", "09:58"), CAL).trigger)

    def test_earnings_over_weekend_counts_for_friday(self):
        facts = ep.EarningsFacts(dt.date(2026, 12, 21), None, ())
        self.assertEqual(ep.decide(pos("2026-12-14", 10), facts, et("2026-12-18", "15:38"), CAL).trigger,
                         "earnings_protection")

    def test_earnings_today_is_imminent_before_close(self):
        facts = ep.EarningsFacts(dt.date(2026, 12, 16), None, ())
        p = pos("2026-12-14", 10)
        self.assertEqual(ep.decide(p, facts, et("2026-12-16", "09:58"), CAL).trigger, "earnings_protection")
        self.assertEqual(ep.decide(p, facts, et("2026-12-16", "15:38"), CAL).trigger, "earnings_protection")

    def test_earnings_far_or_past_does_not_trigger(self):
        p = pos("2026-12-14", 10)
        for day in (dt.date(2026, 12, 18), dt.date(2026, 12, 15)):
            facts = ep.EarningsFacts(day, None, ())
            self.assertIsNone(ep.decide(p, facts, et("2026-12-16", "15:38"), CAL).trigger)

    def test_estimated_only_alerts(self):
        facts = ep.EarningsFacts(None, dt.date(2026, 12, 17), ())
        d = ep.decide(pos("2026-12-14", 10), facts, et("2026-12-16", "15:38"), CAL)
        self.assertIsNone(d.trigger)
        self.assertIn("earnings_estimated_imminent", d.alerts)

    def test_source_reasons_become_alerts_at_close_cycle_only(self):
        facts = ep.EarningsFacts(None, None, ("earnings_sources_unavailable",))
        p = pos("2026-12-14", 10)
        self.assertIn("earnings_sources_unavailable", ep.decide(p, facts, et("2026-12-16", "15:38"), CAL).alerts)
        self.assertEqual(ep.decide(p, facts, et("2026-12-16", "09:58"), CAL).alerts, ())

    def test_outside_cycle_returns_nothing(self):
        d = ep.decide(pos("2026-12-01", 3), None, et("2026-12-16", "13:18"), CAL)
        self.assertEqual((d.trigger, d.alerts), (None, ()))


class StuckTests(unittest.TestCase):
    def test_is_stuck_three_sessions(self):
        self.assertTrue(ep.is_stuck(dt.date(2026, 12, 14), dt.date(2026, 12, 17), CAL))
        self.assertFalse(ep.is_stuck(dt.date(2026, 12, 14), dt.date(2026, 12, 16), CAL))

    def test_is_stuck_skips_holiday(self):
        # Tue 22 start; Wed 23, Thu 24, Fri 25 holiday, Mon 28: third session is 28.
        self.assertFalse(ep.is_stuck(dt.date(2026, 12, 22), dt.date(2026, 12, 25), CAL))
        self.assertTrue(ep.is_stuck(dt.date(2026, 12, 22), dt.date(2026, 12, 28), CAL))


if __name__ == "__main__":
    unittest.main()
