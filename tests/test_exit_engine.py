"""Mechanical exit stage tests (fake bridge, fixed clock, real ledger I/O)."""
import copy
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import exit_engine as ee  # noqa: E402
import exit_ledger  # noqa: E402
from exit_policy import EarningsFacts  # noqa: E402

ET = ZoneInfo('America/New_York')
CFG = {'enabled': True, 'broker_mode': 'paper', 'max_spread_bps': 600, 'max_limit_deviation_bps': 150,
       'max_quote_age_seconds': 120,
       'exit_policy': {'enabled': True, 'triggers': ['time_stop', 'earnings_protection'],
                       'max_daily_new_exits': 3, 'exit_marketable_offset_bps': 10}}


def at(day, hhmm, sec=5):
    h, m = map(int, hhmm.split(':'))
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(h, m, sec), ET).astimezone(dt.timezone.utc)


def calendar(start='2026-11-02', end='2026-12-31'):
    out, d = [], dt.date.fromisoformat(start)
    while d <= dt.date.fromisoformat(end):
        if d.weekday() < 5 and d.isoformat() not in ('2026-11-26', '2026-12-25'):
            out.append({'date': d.isoformat(), 'open': '09:30', 'close': '16:00'})
        d += dt.timedelta(days=1)
    return out


def no_earnings(symbol, today, next_session, deadline):
    return EarningsFacts(None, None, ())


class Bridge:
    def __init__(self, test):
        self.t = test
        self.calls = []
        self.outcome = 'submitted'
        self.raise_on = set()

    def __call__(self, op, payload=None):
        self.calls.append((op, copy.deepcopy(payload)))
        if op in self.raise_on:
            raise RuntimeError('broker_mcp_failure')
        if op == 'reconcile_many':
            return {'orders': [copy.deepcopy(self.t.parents[r]) for r in payload['client_order_ids']]}
        if op == 'exit_snapshot':
            return copy.deepcopy({'captured_at': self.t.now.isoformat(), 'positions': self.t.positions,
                                  'open_orders': self.t.open_orders, 'quotes': self.t.quotes,
                                  'calendar': calendar()})
        if op in ('reprice_exit', 'exit_readback'):
            assert 'limit_price' in payload
            new = {'id': 'new-' + payload['client_order_id'], 'client_order_id': payload['client_order_id'],
                   'replaces': payload['order_id'], 'status': 'new', 'limit_price': payload.get('limit_price')}
            return {'outcome': self.outcome, 'old': None,
                    'replacement': new if self.outcome == 'submitted' else None, 'call_error': None}
        raise AssertionError(op)

    def ops(self, name):
        return [p for op, p in self.calls if op == name]


class ExitEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'private').mkdir()
        self.now = at('2026-12-16', '15:38')
        self.parents, self.positions, self.open_orders, self.quotes = {}, [], [], {}
        self.intents, self.ledger = [], []
        self.add('GEO', 15, entry='2026-12-01T15:00:00Z', holding=3, stop=30.0, target=40.0, bid=31.50, ask=31.60)
        self.add('TXT', 6, entry='2026-11-18T15:00:00Z', holding=15, stop=77.58, target=93.02, bid=85.10, ask=85.20)
        self.add('ZETA', 11, entry='2026-12-14T15:00:00Z', holding=10, stop=30.0, target=40.0, bid=34.0, ask=34.05)
        self.bridge = Bridge(self)

    def add(self, sym, qty, entry, holding, stop, target, bid, ask):
        ref = f'p-{sym}'
        plan = {'action': 'BUY', 'symbol': sym, 'quantity': qty, 'stop': stop, 'target': target,
                'holding_sessions': holding, 'planned_exit_at': None}
        self.intents.append({'client_order_id': ref, 'plan': plan})
        self.ledger.append({'client_order_id': ref, 'status': 'filled'})
        tp = {'id': f'id-tp-{sym}', 'client_order_id': f'tp-{sym}', 'symbol': sym, 'side': 'sell', 'type': 'limit',
              'qty': str(qty), 'filled_qty': '0', 'status': 'new', 'limit_price': f'{target:.2f}',
              'order_class': 'bracket', 'time_in_force': 'gtc'}
        sl = dict(tp, id=f'id-sl-{sym}', client_order_id=f'sl-{sym}', type='stop', status='held',
                  stop_price=f'{stop:.2f}', limit_price=None)
        self.parents[ref] = {'id': f'id-{ref}', 'client_order_id': ref, 'symbol': sym, 'status': 'filled',
                             'filled_at': entry, 'filled_qty': str(qty), 'legs': [tp, sl]}
        self.positions.append({'symbol': sym, 'qty': str(qty), 'side': 'long'})
        self.open_orders += [copy.deepcopy(tp), copy.deepcopy(sl)]
        self.quotes[sym] = {'bid': bid, 'ask': ask, 'timestamp': (self.now - dt.timedelta(seconds=20)).isoformat()}

    def write_state(self):
        for name, rows in (('order_ledger.jsonl', self.ledger), ('private/order_intents.jsonl', self.intents)):
            (self.root / name).write_text(''.join(json.dumps(r) + '\n' for r in rows))

    def run_stage(self, cfg=CFG, earnings=no_earnings):
        self.write_state()
        return ee.run_exit_stage(self.root, cfg, self.bridge, self.now, earnings=earnings)

    def test_overdue_positions_reprice_at_1538_with_bounded_limit(self):
        lines = self.run_stage()
        self.assertEqual(lines, ['EXIT_SUBMITTED time_stop GEO 15 @ 31.46', 'EXIT_SUBMITTED time_stop TXT 6 @ 85.01'])
        calls = self.bridge.ops('reprice_exit')
        self.assertEqual(calls[0], {'order_id': 'id-tp-GEO', 'client_order_id': 'tp-GEO-x1', 'limit_price': '31.46',
                                    'expected_limit_price': '40.00'})
        rows = exit_ledger.rows(self.root)
        self.assertEqual([r['status'] for r in rows], ['prepared', 'submitted', 'prepared', 'submitted'])
        self.assertEqual(rows[1]['replaced_order_id'], 'id-tp-GEO')
        self.assertEqual(rows[1]['replacement_order_id'], 'new-tp-GEO-x1')

    def test_held_stop_absent_from_open_listing_uses_parent_readback(self):
        # Live Alpaca shape (2026-12-16): status=open lists the active take-profit
        # leg but not its held stop sibling; the parent readback carries it.
        self.open_orders = [o for o in self.open_orders if o['type'] != 'stop']
        lines = self.run_stage()
        self.assertEqual(lines, ['EXIT_SUBMITTED time_stop GEO 15 @ 31.46', 'EXIT_SUBMITTED time_stop TXT 6 @ 85.01'])

    def test_stop_leg_not_live_in_parent_readback_defers(self):
        self.open_orders = [o for o in self.open_orders if o['type'] != 'stop']
        self.parents['p-GEO']['legs'][1]['status'] = 'canceled'
        lines = self.run_stage()
        self.assertIn('EXIT_DEFERRED exit_protection_not_ready GEO', lines)

    def test_no_action_outside_exit_cycles(self):
        self.now = at('2026-12-16', '13:18')
        self.assertEqual(self.run_stage(), [])
        self.assertEqual(self.bridge.calls, [])

    def test_daily_cap_defers_new_exits_reprices_uncapped(self):
        cfg = copy.deepcopy(CFG)
        cfg['exit_policy']['max_daily_new_exits'] = 1
        lines = self.run_stage(cfg)
        self.assertEqual(lines, ['EXIT_SUBMITTED time_stop GEO 15 @ 31.46', 'EXIT_DEFERRED exit_daily_cap TXT'])
        # Repricing the already-started GEO exit later is not capped.
        self.open_orders = [o for o in self.open_orders if o['client_order_id'] != 'tp-GEO']
        self.open_orders.append(dict(self.parents['p-GEO']['legs'][0], client_order_id='tp-GEO-x1',
                                     id='new-tp-GEO-x1', limit_price='31.46', replaces='id-tp-GEO'))
        self.quotes['GEO']['bid'] = 31.20
        self.now = at('2026-12-16', '15:58')
        self.quotes = {k: dict(v, timestamp=(self.now - dt.timedelta(seconds=5)).isoformat()) for k, v in self.quotes.items()}
        lines = self.run_stage(cfg)
        self.assertEqual(lines[0], 'EXIT_SUBMITTED time_stop GEO 15 @ 31.16')
        self.assertEqual(self.bridge.ops('reprice_exit')[-1]['client_order_id'], 'tp-GEO-x2')

    def test_policy_cap_bounds_accept_zero_to_five_only(self):
        for cap in (0, 3, 4, 5):
            cfg = copy.deepcopy(CFG)
            cfg['exit_policy']['max_daily_new_exits'] = cap
            self.assertIsNotNone(ee._policy(cfg), cap)
        for cap in (6, -1, True, 5.0, '5', None):
            cfg = copy.deepcopy(CFG)
            cfg['exit_policy']['max_daily_new_exits'] = cap
            self.assertIsNone(ee._policy(cfg), cap)

    def test_checked_in_config_daily_new_exit_cap_is_five_and_valid(self):
        live = json.loads((Path(ee.__file__).parent / 'autonomy_config.json').read_text())
        self.assertEqual(live['exit_policy']['max_daily_new_exits'], 5)
        policy = ee._policy(live)
        self.assertIsNotNone(policy)
        self.assertEqual(policy['max_daily_new_exits'], 5)

    def test_quantity_mismatch_alerts_without_mutation(self):
        self.positions[0]['qty'] = '10'
        lines = self.run_stage()
        self.assertIn('ALERT exit_quantity_mismatch GEO', lines)
        self.assertNotIn('id-tp-GEO', [c['order_id'] for c in self.bridge.ops('reprice_exit')])

    def test_stale_quote_or_wide_spread_defers(self):
        self.quotes['GEO']['timestamp'] = (self.now - dt.timedelta(seconds=500)).isoformat()
        self.quotes['TXT'] = {'bid': 80.0, 'ask': 90.0, 'timestamp': self.now.isoformat()}
        lines = self.run_stage()
        self.assertEqual(lines, ['EXIT_DEFERRED exit_quote_unusable GEO', 'EXIT_DEFERRED exit_quote_unusable TXT'])
        self.assertEqual(self.bridge.ops('reprice_exit'), [])
        self.assertEqual({r['status'] for r in exit_ledger.rows(self.root)}, {'deferred'})

    def test_stop_zone_defers_and_is_not_stuck(self):
        self.quotes['GEO'].update(bid=29.9, ask=30.0)
        lines = self.run_stage()
        self.assertIn('EXIT_DEFERRED stop_zone GEO', lines)
        self.assertNotIn('id-tp-GEO', [c['order_id'] for c in self.bridge.ops('reprice_exit')])

    def test_ambiguous_replace_outcome_no_second_mutation_and_resolution(self):
        self.bridge.outcome = 'ambiguous'
        lines = self.run_stage()
        self.assertEqual(lines[:2], ['ALERT exit_replace_ambiguous GEO', 'ALERT exit_replace_ambiguous TXT'])
        before = len(self.bridge.ops('reprice_exit'))
        self.now = at('2026-12-16', '15:58')
        self.assertEqual(self.run_stage(), ['ALERT exit_replace_unresolved GEO', 'ALERT exit_replace_unresolved TXT'])
        self.assertEqual(len(self.bridge.ops('reprice_exit')), before)
        # The pre-reconciliation resolver adopts the replacement once the broker shows it.
        self.bridge.outcome = 'submitted'
        self.assertEqual(ee.resolve_pending(self.root, self.bridge, self.now), [])
        statuses = [r['status'] for r in exit_ledger.rows(self.root) if r['symbol'] == 'GEO']
        self.assertEqual(statuses[-1], 'submitted')
        self.assertIn('tp-GEO', exit_ledger.replacement_chain(exit_ledger.rows(self.root)))

    def test_resolver_closes_not_replaced_and_inactive_positions(self):
        self.bridge.outcome = 'ambiguous'
        self.run_stage()
        self.bridge.outcome = 'not_replaced'
        self.assertEqual(ee.resolve_pending(self.root, self.bridge, self.now), [])
        self.assertEqual(ee.unresolved(exit_ledger.rows(self.root)), [])
        # A pending row whose position closed is retired without a broker call.
        self.bridge.outcome = 'ambiguous'
        self.now = at('2026-12-17', '15:38')
        self.quotes = {k: dict(v, timestamp=self.now.isoformat()) for k, v in self.quotes.items()}
        self.run_stage()
        self.ledger.append({'client_order_id': 'p-GEO', 'status': 'closed'})
        self.ledger.append({'client_order_id': 'p-TXT', 'status': 'closed'})
        self.write_state()
        calls = len(self.bridge.calls)
        self.assertEqual(ee.resolve_pending(self.root, self.bridge, self.now), [])
        self.assertEqual(len(self.bridge.calls), calls)
        self.assertEqual(ee.unresolved(exit_ledger.rows(self.root)), [])

    def test_resolver_without_pending_rows_makes_no_broker_call(self):
        self.assertEqual(ee.resolve_pending(self.root, self.bridge, self.now), [])
        self.assertEqual(self.bridge.calls, [])

    def test_typed_replace_rejection_alerts_and_keeps_stop(self):
        self.bridge.outcome = 'rejected'
        lines = self.run_stage()
        self.assertEqual(lines[:2], ['ALERT exit_replace_rejected GEO', 'ALERT exit_replace_rejected TXT'])
        self.assertEqual({op for op, _ in self.bridge.calls}, {'reconcile_many', 'exit_snapshot', 'reprice_exit'})
        failed = [r for r in exit_ledger.rows(self.root) if r['status'] == 'failed']
        self.assertEqual({r['outcome'] for r in failed}, {'rejected'})

    def test_filled_or_partial_replacement_not_repriced(self):
        tp = self.open_orders[0]
        tp['status'] = 'partially_filled'
        lines = self.run_stage()
        self.assertIn('EXIT_DEFERRED exit_protection_not_ready GEO', lines)

    def test_stuck_alert_after_three_sessions_then_daily(self):
        exit_ledger.append(self.root, {'timestamp': 'x', 'position_id': 'p-GEO', 'symbol': 'GEO', 'trigger': 'time_stop',
                                       'cycle': 'close_22', 'status': 'deferred', 'reason': 'exit_quote_unusable',
                                       'ny_date': '2026-12-11'})
        self.quotes['GEO']['timestamp'] = (self.now - dt.timedelta(seconds=500)).isoformat()
        lines = self.run_stage()
        self.assertIn('ALERT exit_stuck GEO', lines)
        self.now = at('2026-12-16', '15:58')
        self.assertNotIn('ALERT exit_stuck GEO', self.run_stage())

    def test_disabled_policy_no_calls_and_missing_policy_alerts_once_per_session(self):
        cfg = copy.deepcopy(CFG)
        cfg['exit_policy']['enabled'] = False
        self.assertEqual(self.run_stage(cfg), [])
        cfg['exit_policy'] = {'enabled': True}
        self.assertEqual(self.run_stage(cfg), ['ALERT exit_policy_unavailable'])
        self.now = at('2026-12-16', '15:58')
        self.assertEqual(self.run_stage(cfg), [])
        self.assertEqual(self.bridge.calls, [])

    def test_absent_policy_block_is_silent_and_makes_no_calls(self):
        cfg = {k: v for k, v in CFG.items() if k != 'exit_policy'}
        self.assertEqual(self.run_stage(cfg), [])
        self.assertEqual(self.bridge.calls, [])

    def test_ledger_write_failure_prevents_mutation(self):
        def boom(root, row):
            raise OSError('disk')
        original = exit_ledger.append
        exit_ledger.append = boom
        self.addCleanup(setattr, exit_ledger, 'append', original)
        with self.assertRaises(ee.ExitStageFailure):
            self.run_stage()
        self.assertEqual(self.bridge.ops('reprice_exit'), [])

    def test_earnings_protection_for_active_position_next_session(self):
        def earnings(symbol, today, next_session, deadline):
            return EarningsFacts(next_session if symbol == 'ZETA' else None, None, ())
        lines = self.run_stage(earnings=earnings)
        self.assertIn('EXIT_SUBMITTED earnings_protection ZETA 11 @ 33.96', lines)

    def test_registered_oco_protection_unsupported(self):
        (self.root / 'private/protection_orders.jsonl').write_text(json.dumps(
            {'parent_client_order_id': 'p-GEO', 'protection_client_order_id': 'r'}) + '\n')
        lines = self.run_stage()
        self.assertIn('ALERT exit_protection_unsupported GEO', lines)
        self.assertNotIn('id-tp-GEO', [c['order_id'] for c in self.bridge.ops('reprice_exit')])

    def test_unexpected_bridge_error_is_stage_failure(self):
        self.bridge.raise_on = {'exit_snapshot'}
        with self.assertRaises(ee.ExitStageFailure):
            self.run_stage()


if __name__ == '__main__':
    unittest.main()


class AutotraderWiringTests(unittest.TestCase):
    def setUp(self):
        import autotrader
        self.at = autotrader
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'private').mkdir()
        (self.root / 'autonomy_config.json').write_text(json.dumps(CFG))

    def execute(self, stage_lines, resolve_lines=(), protection=(), stage_error=None):
        import contextlib
        import io
        from unittest.mock import patch
        order = []

        def mark(name, value):
            def inner(*a, **k):
                order.append(name)
                if name == 'stage' and stage_error:
                    raise stage_error
                return list(value)
            return inner
        out = io.StringIO()
        with contextlib.ExitStack() as st:
            st.enter_context(patch.object(self.at, 'ROOT', self.root))
            st.enter_context(patch.object(self.at, 'runtime_blockers', return_value=[]))
            st.enter_context(patch.object(self.at.entry_expiry_policy, 'process', return_value=[]))
            st.enter_context(patch.object(self.at, 'reconcile_pending_orders', side_effect=mark('pending', [])))
            st.enter_context(patch.object(self.at, 'reconcile_managed_exits', side_effect=mark('exits', [])))
            st.enter_context(patch.object(self.at, 'reconcile_managed_protection', side_effect=mark('protection', protection)))
            st.enter_context(patch.object(ee, 'resolve_pending', side_effect=mark('resolve', resolve_lines)))
            st.enter_context(patch.object(ee, 'run_exit_stage', side_effect=mark('stage', stage_lines)))
            st.enter_context(patch.object(self.at, 'require_supported_activation', side_effect=AssertionError('entry path'), create=True))
            st.enter_context(contextlib.redirect_stdout(out))
            try:
                code = self.at.run(self.at.argparse.Namespace(dry_run_fixture=False, live_dry_run=False))
            except AssertionError:
                code = 'entry'
        return code, out.getvalue(), order

    def test_exit_stage_runs_after_protection_and_returns_on_output(self):
        code, out, order = self.execute(['EXIT_SUBMITTED time_stop GEO 15 @ 31.46'], ['ALERT exit_replace_unresolved TXT'])
        self.assertEqual(order, ['resolve', 'pending', 'exits', 'protection', 'stage'])
        self.assertEqual((code, out), (0, 'ALERT exit_replace_unresolved TXT\nEXIT_SUBMITTED time_stop GEO 15 @ 31.46\n'))

    def test_trade_sell_from_reconciliation_precedes_exit_stage(self):
        code, out, order = self.execute(['EXIT_SUBMITTED time_stop GEO 15 @ 31.46'],
                                        protection=[{'quantity': 15, 'symbol': 'GEO', 'entry': 31.5}])
        self.assertEqual((code, out.strip()), (0, 'TRADE SELL 15 GEO @ 31.5'))
        self.assertNotIn('stage', order)

    def test_stage_failure_is_typed_system_failure(self):
        code, out, _ = self.execute([], stage_error=ee.ExitStageFailure('exit_stage'))
        self.assertEqual((code, out.strip()), (4, 'SYSTEM_FAILURE exit_stage'))

    def test_silent_stage_continues_to_entry_path(self):
        code, out, order = self.execute([])
        self.assertEqual(order[-1], 'stage')
        self.assertNotIn('EXIT', out)


class RunCycleExitAuditTests(unittest.TestCase):
    def test_exit_lines_are_audited_and_announced(self):
        import contextlib
        import io
        import subprocess
        from unittest.mock import patch
        import run_cycle
        with tempfile.TemporaryDirectory() as tmp:
            audit = Path(tmp) / 'audit.jsonl'
            stdout = 'EXIT_SUBMITTED time_stop GEO 15 @ 31.46\nALERT exit_stuck TXT\n'
            done = subprocess.CompletedProcess(['x'], 0, stdout, '')
            out = io.StringIO()
            with patch.object(run_cycle.subprocess, 'run', return_value=done), contextlib.redirect_stdout(out):
                self.assertEqual(run_cycle.execute(['x'], audit_mode='autotrader', audit_stage='execution',
                                                   audit_path=audit), 0)
            row = json.loads(audit.read_text().splitlines()[-1])
            self.assertEqual((row['decision'], row['symbol'], row['reason']), ('exit_submitted', 'GEO', 'time_stop'))
            text = out.getvalue()
            self.assertIn('Mechanical exit submitted', text)
            self.assertIn('SELL 15 GEO', text)
            self.assertIn('Exit alert: exit_stuck TXT', text)
        self.assertIsNotNone(run_cycle.parse_failure_event('SYSTEM_FAILURE exit_stage'))
