import copy
import sys
import unittest
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_watchdog_mechanical import base_fixture, observe, stop_leg, target_leg  # noqa: E402

EXIT_ROW = dict(position_id='parent', symbol='ABC', trigger='time_stop', cycle='close_22', status='submitted',
                ny_date='2026-10-07', timestamp='2026-10-07T19:38:00Z', replaced_client_order_id='target-1',
                replacement_client_order_id='target-1-x1', replaced_order_id='leg-target',
                replacement_order_id='leg-target-x1', limit_price='10.40', quantity=2)


def repriced(status='new', filled=D('0')):
    return dict(target_leg(ref='target-1-x1', leg_id='leg-target-x1', status=status, filled=filled,
                           limit=D('10.40')), replaces='leg-target')


class WatchdogExitReplacementTests(unittest.TestCase):
    def fixture(self, nested_new=False, ledger=True):
        old = dict(target_leg(status='replaced'), replaced_by='leg-target-x1')
        legs = [stop_leg(), repriced() if nested_new else old]
        op, broker, now = base_fixture(legs=legs)
        if not nested_new:
            broker.orders.append(repriced())
        if ledger:
            op.streams['private/exit_decisions.jsonl'] = [dict(EXIT_ROW)]
        return op, broker, now

    def test_valid_reprice_is_covered_without_unknown_status(self):
        for nested_new in (False, True):
            with self.subTest(nested_new=nested_new):
                op, broker, now = self.fixture(nested_new)
                before = copy.deepcopy((op, broker))
                obs = observe(op, broker, now)[0]
                self.assertEqual(obs['protection_status'], 'covered')
                self.assertNotIn('protection_order_status_unknown', obs['reasons'])
                self.assertNotIn('unexpected_exit', obs['reasons'])
                self.assertEqual((op, broker), before)

    def test_unledgered_replacement_stays_unknown(self):
        op, broker, now = self.fixture(ledger=False)
        obs = observe(op, broker, now)[0]
        self.assertEqual(obs['protection_status'], 'unknown')
        self.assertIn('protection_order_status_unknown', obs['reasons'])

    def test_ledgered_replacement_missing_from_broker_is_reported(self):
        op, broker, now = self.fixture()
        broker.orders.pop()
        from watchdog.lineage import build_lineage
        self.assertIn('referenced_protection_missing', build_lineage(op, broker).reasons)

    def test_filled_repriced_exit_is_attributed_not_unexpected(self):
        op, broker, now = self.fixture()
        broker.orders[-1] = dict(repriced(status='filled', filled=D('2')), filled_avg_price=D('10.41'))
        broker.positions = []
        obs = observe(op, broker, now)[0]
        self.assertEqual(obs['remaining_quantity'], D('0'))
        self.assertNotIn('unexpected_exit', obs['reasons'])

    def test_genuine_cancellation_still_reported(self):
        op, broker, now = base_fixture(legs=[stop_leg(status='canceled'), target_leg()])
        obs = observe(op, broker, now)[0]
        self.assertIn('protection_order_cancelled', obs['reasons'])

    def test_exit_stream_is_watchdog_additional_not_shared_default(self):
        import sqlite_ledger
        from watchdog import operational
        self.assertIn('private/exit_decisions.jsonl', operational.ADDITIONAL_STREAMS)
        self.assertNotIn('private/exit_decisions.jsonl', sqlite_ledger.DEFAULT_STREAMS)

    def test_runtime_reference_set_includes_submitted_replacements(self):
        from watchdog import runtime
        refs = runtime.exit_replacement_refs({'private/exit_decisions.jsonl': [
            dict(EXIT_ROW), dict(EXIT_ROW, status='prepared', replacement_client_order_id='target-1-x2')]})
        self.assertEqual(refs, ['target-1-x1'])


if __name__ == '__main__':
    unittest.main()
