"""Deterministic NYSE regular-session calendar (scheduler pre-filter only).

Expected vectors:
* 2027 and 2028 were read back from the Alpaca market calendar on 2026-12-21
  (weekdays absent from the broker calendar = holidays; ``close`` 13:00 = early close).
* 2026 follows the published NYSE schedule and the desk's own ledger evidence
  (Thanksgiving 2026-11-26 failed every entry with ``entry_calendar_unavailable``;
  2026-11-27 entries after 13:00 failed ``entry_placement_outside_session``).
"""
import datetime as dt
import unittest

import market_calendar

D = dt.date


class HolidayVectorTests(unittest.TestCase):
    EXPECTED_HOLIDAYS = {
        2026: {D(2026, 1, 1), D(2026, 1, 19), D(2026, 2, 16), D(2026, 4, 3), D(2026, 5, 25),
               D(2026, 6, 19), D(2026, 7, 3), D(2026, 9, 7), D(2026, 11, 26), D(2026, 12, 25)},
        2027: {D(2027, 1, 1), D(2027, 1, 18), D(2027, 2, 15), D(2027, 3, 26), D(2027, 5, 31),
               D(2027, 6, 18), D(2027, 7, 5), D(2027, 9, 6), D(2027, 11, 25), D(2027, 12, 24)},
        2028: {D(2028, 1, 17), D(2028, 2, 21), D(2028, 4, 14), D(2028, 5, 29), D(2028, 6, 19),
               D(2028, 7, 4), D(2028, 9, 4), D(2028, 11, 23), D(2028, 12, 25)},
    }
    EXPECTED_EARLY = {
        2026: {D(2026, 11, 27), D(2026, 12, 24)},
        2027: {D(2027, 11, 26)},
        2028: {D(2028, 7, 3), D(2028, 11, 24)},
    }

    def test_full_day_holidays_match_vectors(self):
        for year, expected in self.EXPECTED_HOLIDAYS.items():
            with self.subTest(year=year):
                self.assertEqual(market_calendar.holidays(year), frozenset(expected))

    def test_early_closes_match_vectors(self):
        for year, expected in self.EXPECTED_EARLY.items():
            with self.subTest(year=year):
                self.assertEqual(market_calendar.early_closes(year), frozenset(expected))

    def test_saturday_new_year_is_not_observed_on_prior_friday(self):
        self.assertTrue(market_calendar.is_trading_day(D(2027, 12, 31)))
        self.assertEqual(market_calendar.regular_close(D(2027, 12, 31)), dt.time(16, 0))


class SessionCloseTests(unittest.TestCase):
    def test_regular_close_values(self):
        self.assertEqual(market_calendar.regular_close(D(2026, 12, 23)), dt.time(16, 0))
        self.assertEqual(market_calendar.regular_close(D(2026, 12, 24)), dt.time(13, 0))
        self.assertIsNone(market_calendar.regular_close(D(2026, 12, 25)))
        self.assertIsNone(market_calendar.regular_close(D(2026, 12, 26)))  # Saturday

    def test_weekends_are_never_trading_days(self):
        self.assertFalse(market_calendar.is_trading_day(D(2026, 12, 19)))
        self.assertFalse(market_calendar.is_trading_day(D(2026, 12, 20)))


if __name__ == "__main__":
    unittest.main()
