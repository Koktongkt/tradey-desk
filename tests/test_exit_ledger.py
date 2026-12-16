import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import exit_ledger as el  # noqa: E402


def row(status="submitted", **kw):
    base = {"timestamp": "2026-12-16T20:38:00Z", "position_id": "p1", "symbol": "GEO", "trigger": "time_stop",
            "cycle": "close_22", "status": status, "ny_date": "2026-12-16"}
    base.update(kw)
    return base


class ExitLedgerTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / "test_artifacts"
        base.mkdir(mode=0o700, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=base)
        self.root = Path(self.tmp.name)
        (self.root / "test_artifacts").mkdir()
        self.root = self.root / "test_artifacts"
        (self.root / "private").mkdir(mode=0o700)

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_and_read_round_trip(self):
        self.assertEqual(el.rows(self.root), [])
        el.append(self.root, row("prepared", quantity=15, limit_price="31.40"))
        el.append(self.root, row(replaced_client_order_id="a", replacement_client_order_id="b",
                                 replacement_order_id="id-b"))
        got = el.rows(self.root)
        self.assertEqual([r["status"] for r in got], ["prepared", "submitted"])
        self.assertTrue((self.root / el.STREAM).exists())

    def test_schema_validation(self):
        for bad in (row(status="bogus"), row(trigger="whim"), row(symbol="geo!"), {"status": "prepared"},
                    row(ny_date="12/16/2026"), row(unexpected="x")):
            with self.assertRaises(ValueError):
                el.append(self.root, bad)
        self.assertEqual(el.rows(self.root), [])

    def test_alert_rows_may_have_no_trigger(self):
        el.append(self.root, row("alert", trigger=None, reason="exit_stuck"))
        self.assertEqual(el.rows(self.root)[0]["reason"], "exit_stuck")

    def test_replacement_chain_resolves_multi_step(self):
        rows = [row(replaced_client_order_id="A", replacement_client_order_id="B"),
                row(replaced_client_order_id="B", replacement_client_order_id="C")]
        self.assertEqual(el.replacement_chain(rows), {"A": "C", "B": "C"})

    def test_replacement_fork_or_cycle_raises(self):
        with self.assertRaisesRegex(ValueError, "exit_lineage_conflict"):
            el.replacement_chain([row(replaced_client_order_id="A", replacement_client_order_id="B"),
                                  row(replaced_client_order_id="A", replacement_client_order_id="C")])
        with self.assertRaisesRegex(ValueError, "exit_lineage_conflict"):
            el.replacement_chain([row(replaced_client_order_id="A", replacement_client_order_id="B"),
                                  row(replaced_client_order_id="B", replacement_client_order_id="A")])

    def test_failed_rows_do_not_create_chain_links(self):
        rows = [row("failed", replaced_client_order_id="A", replacement_client_order_id="B")]
        self.assertEqual(el.replacement_chain(rows), {})

    def test_trigger_for_any_chain_member_and_fallback(self):
        rows = [row(replaced_client_order_id="A", replacement_client_order_id="B", trigger="earnings_protection"),
                row("fallback_submitted", replaced_client_order_id="B", replacement_client_order_id="F")]
        self.assertEqual(el.trigger_for(rows, "B"), "earnings_protection")
        self.assertEqual(el.trigger_for(rows, "F"), "time_stop")
        self.assertIsNone(el.trigger_for(rows, "A"))
        self.assertEqual(el.fallback_orders(rows), {"F": "p1"})

    def test_started_and_first_submitted_and_stuck_alert(self):
        rows = [row("submitted", ny_date="2026-12-15", position_id="p1"),
                row("submitted", ny_date="2026-12-16", position_id="p1"),
                row("deferred", ny_date="2026-12-16", position_id="p2"),
                row("submitted", ny_date="2026-12-16", position_id="p3"),
                row("alert", trigger=None, reason="exit_stuck", ny_date="2026-12-16", position_id="p1")]
        self.assertEqual(el.started_positions(rows, dt.date(2026, 12, 16)), {"p3"})
        self.assertEqual(el.first_submitted(rows, "p1"), dt.date(2026, 12, 15))
        self.assertIsNone(el.first_submitted(rows, "p2"))
        self.assertEqual(el.last_stuck_alert(rows, "p1"), dt.date(2026, 12, 16))

    def test_next_client_id_bounded(self):
        self.assertEqual(el.next_client_id("abc", 2), "abc-x2")
        self.assertLessEqual(len(el.next_client_id("z" * 128, 99)), 128)
        self.assertEqual(el.next_client_id("abc-x2", 3), "abc-x3")


if __name__ == "__main__":
    unittest.main()
