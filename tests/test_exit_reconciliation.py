"""Reconciliation follows mechanical-exit replacements of bracket take-profit legs."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import autotrader  # noqa: E402
import managed_reconciliation as m  # noqa: E402

PLAN = {'action': 'BUY', 'symbol': 'GEO', 'quantity': 15, 'stop': 30.0, 'target': 40.0,
        'horizon': '3 sessions', 'confidence': 0.6, 'thesis': 't'}
EXIT_ROW = {'timestamp': '2026-12-16T20:38:05Z', 'position_id': 'parent', 'symbol': 'GEO',
            'trigger': 'time_stop', 'cycle': 'close_22', 'status': 'submitted', 'ny_date': '2026-12-16',
            'quantity': 15, 'limit_price': '31.40', 'replaced_client_order_id': 'tp',
            'replacement_client_order_id': 'tp-x1', 'replaced_order_id': 'id-tp',
            'replacement_order_id': 'id-tp-x1'}


def leg(ref, kind, status, **kw):
    base = dict(id=f'id-{ref}', client_order_id=ref, symbol='GEO', side='sell', position_intent='sell_to_close',
                order_class='bracket', type=kind, qty='15', filled_qty='0', status=status, time_in_force='gtc')
    if kind == 'limit':
        base['limit_price'] = '40.00'
    else:
        base['stop_price'] = '30.00'
    base.update(kw)
    return base


class ExitReplacementReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write('private/broker_baseline.json', {'preexisting_symbols': []}, json_file=True)
        self.write('order_ledger.jsonl', [{'client_order_id': 'parent', 'status': 'filled'}])
        self.write('private/order_intents.jsonl', [{'client_order_id': 'parent', 'plan': PLAN}])
        self.write('trade_journal.jsonl', [{'action': 'BUY', 'symbol': 'GEO', 'quantity': 15, 'entry': 35.0,
                                            'status': 'filled'}])
        (self.root / 'private/protection_orders.jsonl').write_text('')
        self.stop = leg('sl', 'stop', 'held')
        self.old_tp = leg('tp', 'limit', 'replaced', replaced_by='id-tp-x1')
        self.new_tp = leg('tp-x1', 'limit', 'new', limit_price='31.40', replaces='id-tp')
        self.parent = dict(id='id-parent', client_order_id='parent', symbol='GEO', side='buy',
                           position_intent='buy_to_open', order_class='bracket', qty='15', filled_qty='15',
                           filled_avg_price='35.00', filled_at='2026-12-01T15:00:00Z', status='filled',
                           legs=[self.old_tp, self.stop])
        self.positions = [{'symbol': 'GEO', 'qty': '15'}]
        self.open_orders = [self.new_tp, self.stop]

    def write(self, name, rows, json_file=False):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if json_file:
            path.write_text(json.dumps(rows))
        else:
            path.write_text(''.join(json.dumps(r) + '\n' for r in rows))

    def broker(self, operation, payload):
        self.assertEqual(operation, 'reconciliation_snapshot')
        orders = {'parent': self.parent, 'tp-x1': self.new_tp}
        return copy.deepcopy({'positions': self.positions, 'open_orders': self.open_orders,
                              'orders': [orders[r] for r in payload['client_order_ids']],
                              'captured_at': '2026-12-16T20:40:00Z'})

    def test_unledgered_replacement_still_blocks(self):
        # The replaced leg has no ledgered successor (e.g. a manual broker edit).
        with self.assertRaisesRegex(m.ReconciliationBlocked, 'exit_lineage_conflict'):
            m.reconcile(self.root, self.broker)
        self.parent['legs'] = [self.new_tp, self.stop]
        with self.assertRaisesRegex(m.ReconciliationBlocked, 'managed_evidence_invalid'):
            m.reconcile(self.root, self.broker)

    def test_replaced_take_profit_old_leg_representation_is_protected(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW])
        self.assertEqual(m.reconcile(self.root, self.broker), [])

    def test_replaced_take_profit_new_leg_representation_is_protected(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW])
        self.parent['legs'] = [self.new_tp, self.stop]
        self.assertEqual(m.reconcile(self.root, self.broker), [])

    def test_replacement_with_wrong_price_or_link_blocks(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW])
        for change in ({'limit_price': '31.30'}, {'replaces': 'id-other'}, {'qty': '14'}, {'side': 'buy'}):
            self.new_tp = dict(leg('tp-x1', 'limit', 'new', limit_price='31.40', replaces='id-tp'), **change)
            self.open_orders = [self.new_tp, self.stop]
            with self.assertRaises(m.ReconciliationBlocked):
                m.reconcile(self.root, self.broker)

    def test_differing_duplicate_representation_blocks(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW])
        self.parent['legs'] = [dict(self.new_tp, status='filled', filled_qty='15'), self.stop]
        with self.assertRaisesRegex(m.ReconciliationBlocked, 'managed_order_ownership_ambiguous'):
            m.reconcile(self.root, self.broker)

    def fill(self):
        self.new_tp.update(status='filled', filled_qty='15', filled_avg_price='31.45',
                           filled_at='2026-12-16T20:38:30Z')
        self.stop['status'] = 'canceled'
        self.positions, self.open_orders = [], []

    def test_replacement_fill_journaled_once_with_time_stop_reason(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW])
        self.fill()
        written = m.reconcile(self.root, self.broker)
        self.assertEqual([(r['exit_reason'], r['quantity'], r['exit_client_order_id']) for r in written],
                         [('time_stop', 15.0, 'tp-x1')])
        self.assertEqual(m.reconcile(self.root, self.broker), [])
        sells = [r for r in autotrader.read_jsonl(self.root / 'trade_journal.jsonl') if r['action'] == 'SELL']
        self.assertEqual(len(sells), 1)

    def test_autotrader_exit_reconciler_labels_trigger_and_dedupes(self):
        self.write('private/exit_decisions.jsonl', [dict(EXIT_ROW, trigger='earnings_protection')])
        self.fill()
        self.parent['legs'] = [self.new_tp, self.stop]
        rows = autotrader.reconcile_managed_exits(
            self.root / 'order_ledger.jsonl', self.root / 'private/order_intents.jsonl',
            self.root / 'trade_journal.jsonl',
            broker=lambda op, payload: {'orders': [copy.deepcopy(self.parent)]})
        self.assertEqual([r['exit_reason'] for r in rows], ['earnings_protection'])
        self.assertEqual(m.reconcile(self.root, self.broker), [])
        sells = [r for r in autotrader.read_jsonl(self.root / 'trade_journal.jsonl') if r['action'] == 'SELL']
        self.assertEqual(len(sells), 1)

    def test_partial_fill_of_replacement_fails_closed(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW])
        self.new_tp.update(status='partially_filled', filled_qty='5')
        self.positions = [{'symbol': 'GEO', 'qty': '10'}]
        with self.assertRaises(m.ReconciliationBlocked):
            m.reconcile(self.root, self.broker)

    def two_reprices(self):
        row2 = dict(EXIT_ROW, limit_price='31.10', replaced_client_order_id='tp-x1',
                    replacement_client_order_id='tp-x2', replaced_order_id='id-tp-x1',
                    replacement_order_id='id-tp-x2', ny_date='2026-12-16')
        self.write('private/exit_decisions.jsonl', [EXIT_ROW, row2])
        self.x1 = dict(self.new_tp, status='replaced', replaced_by='id-tp-x2')
        self.x2 = leg('tp-x2', 'limit', 'new', limit_price='31.10', replaces='id-tp-x1')
        self.new_tp = self.x1
        self.open_orders = [self.x2, self.stop]
        def broker(operation, payload):
            lookup = {'parent': self.parent, 'tp-x1': self.x1, 'tp-x2': self.x2}
            return copy.deepcopy({'positions': self.positions, 'open_orders': self.open_orders,
                                  'orders': [lookup[r] for r in payload['client_order_ids']],
                                  'captured_at': '2026-12-16T20:40:00Z'})
        return broker

    def test_two_reprices_reconcile_in_every_parent_representation(self):
        for shown in ('original', 'middle', 'newest'):
            with self.subTest(shown=shown):
                broker = self.two_reprices()
                pick = {'original': self.old_tp, 'middle': self.x1, 'newest': self.x2}[shown]
                self.parent['legs'] = [pick, self.stop]
                self.assertEqual(m.reconcile(self.root, broker), [])

    def test_chain_not_rooted_in_parent_blocks(self):
        broker = self.two_reprices()
        self.parent['legs'] = [leg('foreign', 'limit', 'canceled'), self.stop]
        with self.assertRaises(m.ReconciliationBlocked):
            m.reconcile(self.root, broker)

    def test_corrupt_exit_lineage_blocks(self):
        self.write('private/exit_decisions.jsonl', [EXIT_ROW, dict(EXIT_ROW, replacement_client_order_id='tp-x9')])
        with self.assertRaisesRegex(m.ReconciliationBlocked, 'exit_lineage_conflict'):
            m.reconcile(self.root, self.broker)


if __name__ == '__main__':
    unittest.main()
