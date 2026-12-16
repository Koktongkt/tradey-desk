import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import exit_earnings as ee  # noqa: E402

TODAY = dt.date(2026, 12, 16)
NEXT = dt.date(2026, 12, 17)


def sa_page(date_text):
    return f'<script>{{"earningsDate":"{date_text}"}}</script>'


def nasdaq_payload(symbol):
    return {"data": {"rows": [{"symbol": symbol}]}}


class Fake:
    def __init__(self, sa=None, nasdaq=None, sa_error=False, nasdaq_error_days=()):
        self.sa, self.nasdaq, self.sa_error = sa, nasdaq or {}, sa_error
        self.nasdaq_error_days = set(nasdaq_error_days)
        self.calls = []

    def get_text(self, url):
        self.calls.append(url)
        if self.sa_error:
            raise OSError("down")
        return sa_page(self.sa) if self.sa else "<html></html>"

    def get_json(self, url):
        self.calls.append(url)
        day = url.rsplit("=", 1)[1]
        if day in self.nasdaq_error_days:
            raise OSError("down")
        return nasdaq_payload(self.nasdaq[day]) if day in self.nasdaq else {"data": {"rows": []}}


def facts(fake, history=(), deadline=None, clock=None):
    kwargs = {}
    if clock is not None:
        kwargs["clock"] = clock
    return ee.earnings_facts("GEO", TODAY, NEXT, get_text=fake.get_text, get_json=fake.get_json,
                             history=lambda symbol: list(history), sleep=lambda s: None,
                             deadline=deadline if deadline is not None else 1e18, **kwargs)


class EarningsFactsTests(unittest.TestCase):
    def test_both_sources_agree_is_confirmed(self):
        f = facts(Fake(sa="Dec 17, 2026", nasdaq={"2026-12-17": "GEO"}))
        self.assertEqual((f.confirmed_date, f.reasons), (NEXT, ()))

    def test_disagreement_uses_earlier_and_records(self):
        f = facts(Fake(sa="Feb 25, 2027", nasdaq={"2026-12-17": "GEO"}))
        self.assertEqual(f.confirmed_date, NEXT)
        self.assertIn("earnings_source_disagreement", f.reasons)

    def test_sa_beyond_window_and_nasdaq_empty_is_not_disagreement(self):
        f = facts(Fake(sa="Feb 25, 2027"))
        self.assertEqual((f.confirmed_date, f.reasons), (dt.date(2027, 2, 25), ()))

    def test_stale_past_sa_date_does_not_hide_upcoming_nasdaq_date(self):
        f = facts(Fake(sa="Oct 30, 2026", nasdaq={"2026-12-17": "GEO"}))
        self.assertEqual(f.confirmed_date, NEXT)

    def test_sa_in_window_but_nasdaq_clean_miss_is_disagreement_keeps_date(self):
        f = facts(Fake(sa="Dec 17, 2026"))
        self.assertEqual(f.confirmed_date, NEXT)
        self.assertIn("earnings_source_disagreement", f.reasons)

    def test_one_source_fails_other_used_partial(self):
        f = facts(Fake(sa_error=True, nasdaq={"2026-12-16": "GEO"}))
        self.assertEqual(f.confirmed_date, TODAY)
        self.assertIn("earnings_source_partial", f.reasons)
        f = facts(Fake(sa="Dec 17, 2026", nasdaq_error_days={"2026-12-16"}))
        self.assertEqual(f.confirmed_date, NEXT)
        self.assertIn("earnings_source_partial", f.reasons)

    def test_both_fail_never_means_no_report(self):
        f = facts(Fake(sa_error=True, nasdaq_error_days={"2026-12-16", "2026-12-17"}))
        self.assertIsNone(f.confirmed_date)
        self.assertIn("earnings_sources_unavailable", f.reasons)

    def test_sa_no_field_and_nasdaq_no_row_is_clean_absence(self):
        f = facts(Fake())
        self.assertEqual((f.confirmed_date, f.reasons), (None, ()))

    def test_nasdaq_scans_only_today_to_next_session(self):
        fake = Fake()
        ee.earnings_facts("GEO", dt.date(2026, 12, 18), dt.date(2026, 12, 21), get_text=fake.get_text,
                          get_json=fake.get_json, history=lambda s: [], sleep=lambda s: None, deadline=1e18)
        days = [u.rsplit("=", 1)[1] for u in fake.calls if "nasdaq" in u]
        self.assertEqual(days, ["2026-12-18", "2026-12-21"])

    def test_estimated_from_history_window_start(self):
        f = facts(Fake(), history=["2026-09-18", "2026-06-18"])
        self.assertIsNotNone(f.estimated_date)
        self.assertGreater(f.estimated_date, dt.date(2026, 9, 18))

    def test_deadline_exhausted_before_calls(self):
        fake = Fake(sa="Dec 17, 2026")
        f = facts(fake, deadline=5.0, clock=lambda: 10.0)
        self.assertEqual(fake.calls, [])
        self.assertIsNone(f.confirmed_date)
        self.assertIn("earnings_deadline_exhausted", f.reasons)

    def test_cached_history_reader_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "earnings_cache.json"
            self.assertEqual(ee.cached_history(path)("GEO"), [])
            self.assertFalse(path.exists())
            path.write_text(json.dumps({"GEO": {"checked_at": "x", "rows": [{"date": "2026-09-18"}, {"date": "bad"}]}}))
            before = path.read_bytes()
            self.assertEqual(ee.cached_history(path)("geo"), ["2026-09-18"])
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
