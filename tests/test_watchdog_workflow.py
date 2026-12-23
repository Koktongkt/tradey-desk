"""Task 8 scenario workflow tests: isolated vertical CLI workflows.

Real pure modules/store plus only fake external adapters. All writes stay
inside <worktree>/test_artifacts; no live network, broker, scheduler or
publication. Marker files, locks and reports live solely under the selected
output root.
"""
import copy
import fcntl
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from unittest import TestCase
from zoneinfo import ZoneInfo

from sqlite_ledger import append_jsonl, migrate_jsonl  # noqa: F401  (fixture docs)
from watchdog.store import pending_alerts, read_report, read_source_state
from watchdog.types import BrokerSnapshot

CHECKOUT = Path(__file__).resolve().parents[1]
UTC = ZoneInfo('UTC')
NOW = datetime(2026, 10, 7, 14, 5, tzinfo=UTC)  # Wednesday, inside session
DAILY_NOW = datetime(2026, 10, 7, 20, 15, tzinfo=UTC)  # close+15, first daily slot
SESSION = dict(date='2026-10-07', open='09:30', close='16:00',
               open_at='2026-10-07T09:30:00-04:00', close_at='2026-10-07T16:00:00-04:00')


def build_operational_root(base, candidate_overrides=None):
    """Isolated operational fixture root built directly (sqlite_ledger's
    _storage_root hoists test_artifacts subtrees to the shared root, so the
    ledger is constructed in place with the same schema and rows)."""
    import hashlib
    import sqlite3
    root = base / 'root'
    (root / 'private').mkdir(parents=True)
    candidate = dict(candidate_id='idea-a', dossier_hash='da', symbol='ABC',
                     thesis='grow', event_date='2026-10-30',
                     catalyst=dict(date='2026-10-30', description='earnings'),
                     assumptions=[dict(id='a1', metric='eps', operator='>', threshold='1')],
                     breakers=[dict(id='b1', metric='eps', operator='<', threshold='0.5')],
                     kpis=['k'], risks=['r'])
    if candidate_overrides:
        candidate.update(candidate_overrides)
    rows = {
        'candidates.jsonl': [candidate],
        'private/reviews.jsonl': [dict(dossier_hash='da', proposal_hash='pa', evidence_id='ea',
                                       reviews=[dict(decision='APPROVE')])],
        'private/order_intents.jsonl': [dict(client_order_id='parent',
                                             plan=dict(proposal_hash='pa', symbol='ABC', action='BUY',
                                                       planned_exit_at='2026-10-09T20:00:00Z',
                                                       stop=9, target=12, qty=2))],
    }
    canonical = {}
    for stream, entries in rows.items():
        path = root / stream
        path.write_text(''.join(json.dumps(row, sort_keys=True, separators=(',', ':')) + '\n'
                                for row in entries))
        canonical[stream] = [json.dumps(row, sort_keys=True, separators=(',', ':')) for row in entries]
    db = root / 'private/trading_journal.sqlite3'
    connection = sqlite3.connect(db)
    connection.execute('PRAGMA journal_mode=WAL')
    connection.executescript('''
        CREATE TABLE ledger_entries (
            id INTEGER PRIMARY KEY,
            stream TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            record_json TEXT NOT NULL,
            record_sha256 TEXT NOT NULL,
            appended_at TEXT NOT NULL,
            UNIQUE(stream, sequence));''')
    sequence = {}
    for stream, payloads in canonical.items():
        for payload in payloads:
            sequence[stream] = sequence.get(stream, 0) + 1
            connection.execute('INSERT INTO ledger_entries VALUES (?,?,?,?,?,?)',
                               (None, stream, sequence[stream], payload,
                                hashlib.sha256(payload.encode()).hexdigest(),
                                '2026-10-07T13:00:00+00:00'))
    connection.execute('PRAGMA user_version=1')
    connection.commit()
    connection.close()
    from sqlite_ledger import DEFAULT_STREAMS
    for stream in DEFAULT_STREAMS:
        stream_path = root / stream
        if not stream_path.exists():
            stream_path.parent.mkdir(parents=True, exist_ok=True)
            stream_path.touch()
    (root / 'private/trading_journal.sqlite3.lock').touch()
    (root / 'private/broker_baseline.json').write_text(json.dumps({'preexisting_symbols': ['LEG']}))
    return root


def broker_snapshot(complete=True, extra_symbol='LEG', stop_status='open'):
    order = dict(id='broker-parent', client_order_id='parent', symbol='ABC', side='buy',
                 type='market', status='filled', qty=D('2'), filled_qty=D('2'),
                 filled_avg_price=D('10'), legs=[])
    if stop_status is not None:
        order['legs'] = [dict(id='leg-stop', client_order_id='stop-1', symbol='ABC', side='sell',
                              type='stop', status=stop_status, qty=D('2'), filled_qty=D('0'), stop_price=D('9'))]
    positions = [dict(symbol='ABC', qty=D('2'))]
    if extra_symbol:
        positions.append(dict(symbol=extra_symbol, qty=D('1')))
    return BrokerSnapshot(
        dict(equity=D('50000'), cash=D('40000'),
             provenance=dict(equity='get_account.equity', cash='get_account.cash')),
        positions, [order], [], [dict(SESSION)],
        '2026-10-07T14:00:00+00:00', complete,
        dict(orders='complete', references='complete', activities='complete',
             account='complete', calendar='complete'))


class WorkflowCase(TestCase):
    def setUp(self):
        confined = CHECKOUT / 'test_artifacts/watchdog'
        confined.mkdir(parents=True, exist_ok=True)
        self.artifacts = Path(tempfile.mkdtemp(prefix='workflow-', dir=confined))
        self.root = build_operational_root(self.artifacts)
        self.output_root = self.artifacts / 'output'
        self.output_root.mkdir()
        self.db = self.output_root / 'private/watchdog/monitoring.sqlite3'
        self.receipts = []

    def tearDown(self):
        shutil.rmtree(self.artifacts, ignore_errors=True)

    def adapters(self, broker=None, **overrides):
        adapters = {
            'broker': (broker or (lambda: broker_snapshot())),
            'benchmark': lambda strategy: dict(return_kind='total_return',
                                               strategy_return=None, benchmark_return=None),
            'transport': lambda alert, rendered: self.receipts.append(alert) or dict(
                provider='test', message_id='m-' + alert.get('key', 'x'), status='delivered',
                verified_at='2026-10-07T14:06:00+00:00', verification='provider_readback'),
        }
        adapters.update(overrides)
        return adapters

    def input_digest(self):
        import hashlib
        db = self.root / 'private/trading_journal.sqlite3'
        return hashlib.sha256(db.read_bytes()).hexdigest()

    def thesis_adapters(self, now=NOW, checked_offset_seconds=-60):
        worker = self.artifacts / 'thesis_worker.py'
        worker.write_text(
            "import json,sys\n"
            "from datetime import datetime, timedelta\n"
            "req = json.load(sys.stdin)\n"
            "if 'classifications' in req:\n"
            "    json.dump({'classifications': [{'events': []} for _ in req['classifications']]}, sys.stdout)\n"
            "else:\n"
            "    checked = (datetime.fromisoformat(req['now']) + timedelta(seconds=%d)).isoformat()\n"
            "    json.dump({'sources': {s: {'status': 'complete', 'checked_through': checked,\n"
            "        'coverage_url': 'https://example.com/' + s + '/listing', 'urls': []}\n"
            "        for s in ('sec', 'issuer', 'earnings')}}, sys.stdout)\n" % checked_offset_seconds)
        from watchdog.thesis import JSONCommand
        return {'discover': JSONCommand([sys.executable, str(worker)]),
                'retrieve': JSONCommand([sys.executable, str(worker)]),
                'classify': JSONCommand([sys.executable, str(worker)]),
                'now': now.astimezone(timezone.utc).isoformat()}


class RuntimeAdapterTests(WorkflowCase):
    def test_unknown_earnings_never_becomes_aggregate_complete_or_all_clear(self):
        from unittest.mock import patch
        from watchdog.cli import run_watchdog
        from watchdog.thesis import JSONCommand
        commands = {k: JSONCommand(['/usr/bin/false']) for k in ('discover', 'retrieve', 'classify')}
        commands['now'] = DAILY_NOW.isoformat()
        found = {'sources': {s: dict(status='complete', checked_through=DAILY_NOW.isoformat(), coverage_url='https://example.com/' + s, urls=[]) for s in ('sec', 'issuer')}}
        found['sources']['earnings'] = dict(status='gap', reason='earnings_event_time_unknown')
        with patch.object(JSONCommand, 'run', return_value=found):
            result = run_watchdog('daily', self.root, self.output_root,
                self.adapters(broker=lambda: broker_snapshot(extra_symbol=None), thesis=commands), DAILY_NOW, fixture=True)
        report = read_report(self.db)
        self.assertFalse(result['all_clear'])
        self.assertNotEqual(report['coverage']['status'], 'complete')
        self.assertTrue(all(a['status'] == 'unknown' for a in self.receipts if a['kind'] == 'digest'))

    def test_unknown_accounting_is_visible_in_aggregate_daily_coverage(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('daily', self.root, self.output_root,
            self.adapters(broker=lambda: broker_snapshot(extra_symbol=None), thesis=self.thesis_adapters(DAILY_NOW)), DAILY_NOW, fixture=True)
        self.assertIn('accounting_coverage_incomplete', result['reasons'])
        self.assertNotEqual(result['coverage_status'], 'complete')

    def test_known_unprotected_position_is_not_all_clear(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('mechanical', self.root, self.output_root,
            self.adapters(broker=lambda: broker_snapshot(extra_symbol=None, stop_status='canceled')), NOW, fixture=True)
        self.assertFalse(result['all_clear'])

    def test_missing_stop_without_reason_is_not_all_clear(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('mechanical', self.root, self.output_root,
            self.adapters(broker=lambda: broker_snapshot(extra_symbol=None, stop_status=None)), NOW, fixture=True)
        self.assertFalse(result['all_clear'])

    def test_expired_horizon_empty_reasons_is_not_all_clear_and_exact_boundary_is_active(self):
        import hashlib
        from watchdog.cli import run_watchdog
        for offset in (-1, 0):
            with self.subTest(planned_offset_microseconds=offset):
                path = self.root / 'private/order_intents.jsonl'
                intent = json.loads(path.read_text())
                intent['plan']['planned_exit_at'] = (NOW + timedelta(microseconds=offset)).isoformat()
                payload = json.dumps(intent, sort_keys=True, separators=(',', ':'))
                path.write_text(payload + '\n')
                with sqlite3.connect(self.root / 'private/trading_journal.sqlite3') as conn:
                    conn.execute('UPDATE ledger_entries SET record_json=?,record_sha256=? WHERE stream=?',
                        (payload, hashlib.sha256(payload.encode()).hexdigest(), 'private/order_intents.jsonl'))
                result = run_watchdog('mechanical', self.root, self.output_root / str(offset),
                    self.adapters(broker=lambda: broker_snapshot(extra_symbol=None)), NOW, fixture=True)
                self.assertEqual(result['coverage_status'], 'complete')
                self.assertEqual(result['all_clear'], offset == 0)

    def test_real_protective_registry_schema_is_an_exact_broker_obligation(self):
        from unittest.mock import patch
        from watchdog.types import OperationalSnapshot
        from watchdog.runtime import configured_broker
        from dataclasses import asdict
        import subprocess
        snapshot = OperationalSnapshot({'private/order_intents.jsonl': [dict(client_order_id='parent')],
            'private/protection_orders.jsonl': [dict(parent_client_order_id='parent', protection_client_order_id='replacement')]}, frozenset(), NOW.isoformat(), True, [])
        with patch('watchdog.runtime.read_operational', return_value=snapshot), \
                patch('watchdog.runtime._run_worker', return_value=subprocess.CompletedProcess([], 0, json.dumps(asdict(broker_snapshot()), default=str), '')) as worker:
            configured_broker(self.root, NOW)
        self.assertEqual(json.loads(worker.call_args.kwargs['input'])['refs'], ['parent', 'replacement'])

    def test_provider_gateway_failure_is_visible_but_keeps_portfolio_report(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('daily', self.root, self.output_root,
            self.adapters(thesis=self.thesis_adapters(DAILY_NOW),
                          thesis_runtime_status='provider_gateway_unavailable'), DAILY_NOW, fixture=True)
        self.assertTrue(result['committed'])
        self.assertIn('provider_gateway_unavailable', result['reasons'])
        self.assertFalse(result['all_clear'])

    def test_cron_launcher_has_mode_deadlines_and_restores_signal_handlers(self):
        import watchdog_cron
        from unittest.mock import patch
        original = lambda *_: None
        with patch('watchdog_cron.signal.getsignal', return_value=original), \
                patch('watchdog_cron.signal.signal') as handlers, \
                patch('watchdog_cron.signal.alarm') as alarm:
            with self.assertRaises(SystemExit):
                watchdog_cron.run('daily', lambda args: (_ for _ in ()).throw(SystemExit(124)))
        self.assertEqual(alarm.call_args_list[0].args, (900,))
        self.assertEqual(alarm.call_args_list[-1].args, (0,))
        self.assertEqual(handlers.call_args_list[-1].args[1], original)
        with self.assertRaises(ValueError):
            watchdog_cron.run('trade', lambda args: 0)

    def test_configured_broker_uses_read_only_worker_and_exact_operational_refs(self):
        from unittest.mock import patch
        from dataclasses import asdict
        from watchdog.runtime import configured_broker
        import subprocess
        calls = []
        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            return subprocess.CompletedProcess(argv, 0, json.dumps(asdict(broker_snapshot()), default=str), '')
        with patch('watchdog.runtime._run_worker', side_effect=run):
            result = configured_broker(self.root, NOW)
        self.assertTrue(result.complete)
        argv, kwargs = calls[0]
        self.assertEqual(argv[-2:], ['-m', 'watchdog.broker'])
        self.assertEqual(json.loads(kwargs['input'])['refs'], ['parent'])
        self.assertLessEqual(kwargs['timeout'], 90)
        self.assertNotIn('shell', kwargs)

    def test_runtime_transport_never_invents_receipts(self):
        from watchdog.runtime import RelayOutput
        output = RelayOutput()
        self.assertIsNone(output({'key': 'x'}, 'Watchdog protection unprotected'))
        self.assertIn('Watchdog protection', output.text())
        self.assertIn('unverified', output.text())

    def test_smoke_rejects_production_output_before_broker_read(self):
        from watchdog.cli import resolve_paths
        with self.assertRaisesRegex(ValueError, 'smoke_output_confined'):
            resolve_paths(CHECKOUT, CHECKOUT, smoke=True)

    def test_cli_wires_broker_and_smoke_defaults_to_confined_output(self):
        from watchdog.cli import main
        from unittest.mock import patch
        import contextlib, io
        with patch('watchdog.runtime.configured_broker', return_value=broker_snapshot()), \
                patch('watchdog.cli.run_watchdog', return_value={'status': 'ok'}) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['mechanical', '--smoke', '--now', NOW.isoformat()]), 0)
            args = run.call_args.args
            self.assertEqual(args[2], CHECKOUT / 'test_artifacts/watchdog/smoke')
            self.assertTrue(callable(args[3]['broker']))
            self.assertTrue(args[3]['broker']().complete)

    def test_cron_no_op_is_silent(self):
        from watchdog.cli import main
        from unittest.mock import patch
        import contextlib, io
        out = io.StringIO()
        with patch('watchdog.cli.run_watchdog', return_value={'status': 'no_op'}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(main(['mechanical', '--cron']), 0)
        self.assertEqual(out.getvalue(), '')

    def test_benchmark_worker_is_bounded_and_uses_existing_loader(self):
        from watchdog.runtime import configured_benchmark
        from unittest.mock import patch
        import subprocess
        strategy = {'observations': [{'date': '2026-10-06'}, {'date': '2026-10-07'}]}
        with patch('watchdog.runtime._run_worker', return_value=subprocess.CompletedProcess([], 0, '{}', '')) as run, \
                patch('watchdog.benchmark.compare_benchmark', return_value={'sample_count': 2}) as compare:
            self.assertEqual(configured_benchmark(strategy), {'sample_count': 2})
        self.assertEqual(json.loads(run.call_args.kwargs['input']), {'start': '2026-10-06', 'end': '2026-10-07'})
        self.assertLessEqual(run.call_args.kwargs['timeout'], 30)
        compare.assert_called_once_with(strategy, {})

    def test_unsubmitted_proposals_are_not_broker_reference_obligations(self):
        from watchdog.runtime import configured_broker
        from watchdog.types import OperationalSnapshot
        from unittest.mock import patch
        from dataclasses import asdict
        import subprocess
        snapshot = OperationalSnapshot({
            'order_ledger.jsonl': [dict(client_order_id='never-submitted', status='rejected')],
            'private/order_intents.jsonl': [dict(client_order_id='parent')],
            'private/protection_orders.jsonl': [dict(client_order_id='stop-live')],
        }, frozenset(), NOW.isoformat(), True, [])
        with patch('watchdog.runtime.read_operational', return_value=snapshot), \
                patch('watchdog.runtime._run_worker', return_value=subprocess.CompletedProcess(
                    [], 0, json.dumps(asdict(broker_snapshot()), default=str), '')) as run:
            configured_broker(self.root, NOW)
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['refs'], ['parent', 'stop-live'])

    def test_broker_timeout_kills_its_entire_worker_process_group(self):
        from watchdog.runtime import _run_worker
        from unittest.mock import Mock, patch
        import subprocess, signal
        process = Mock(pid=12345, returncode=0)
        process.communicate.side_effect = subprocess.TimeoutExpired('worker', 90)
        with patch('watchdog.runtime.subprocess.Popen', return_value=process) as spawn, \
                patch('watchdog.runtime.os.killpg') as kill:
            with self.assertRaises(subprocess.TimeoutExpired):
                _run_worker(['/usr/bin/python3', '-m', 'watchdog.broker'], input='{}', timeout=90,
                            cwd=CHECKOUT, capture_output=True, text=True)
        self.assertTrue(spawn.call_args.kwargs['start_new_session'])
        kill.assert_called_once_with(12345, signal.SIGKILL)
        process.wait.assert_called_once()

    def test_contention_retries_fresh_snapshot_only_within_deadline(self):
        from watchdog.runtime import configured_broker
        from unittest.mock import patch
        from dataclasses import asdict
        import subprocess
        from watchdog.operational import read_operational
        for case in ('temporary', 'persistent', 'deadline', 'corruption'):
            with self.subTest(case=case):
                ticks = [0.0]
                waits = []
                def sleep(seconds):
                    waits.append(seconds)
                    ticks[0] += seconds
                    if case == 'temporary':
                        fcntl.flock(lock, fcntl.LOCK_UN)
                with (self.root / 'private/trading_journal.sqlite3.lock').open('rb') as lock:
                    if case != 'corruption':
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    else:
                        (self.root / 'order_ledger.jsonl').write_text('{"corrupt":')
                    with patch('watchdog.runtime.read_operational', wraps=read_operational) as read, \
                         patch('watchdog.runtime._run_worker', return_value=subprocess.CompletedProcess(
                             [], 0, json.dumps(asdict(broker_snapshot()), default=str), '')) as worker:
                        if case == 'temporary':
                            self.assertTrue(configured_broker(self.root, NOW, deadline=120,
                                clock=lambda: ticks[0], sleep=sleep).complete)
                            self.assertEqual(read.call_count, 2)
                            self.assertLessEqual(worker.call_args.kwargs['timeout'], 120 - ticks[0])
                        else:
                            with self.assertRaises(ValueError) as failure:
                                configured_broker(self.root, NOW, deadline=0.2 if case == 'deadline' else 120,
                                    clock=lambda: ticks[0], sleep=sleep)
                            details = failure.exception.details
                            self.assertEqual(details['reasons'], ['operational_history_incomplete'] if case == 'corruption'
                                             else ['operational_lock_busy'])
                            self.assertEqual(details['stage'], 'operational')
                            self.assertEqual(details['attempts'], read.call_count)
                            worker.assert_not_called()
                            if case == 'corruption':
                                self.assertEqual(waits, [])
                                self.assertEqual(read.call_count, 1)
                        self.assertLessEqual(sum(waits), 0.2 if case == 'deadline' else 5)
                        self.assertLessEqual(read.call_count, 51)

    def test_worker_stages_and_remaining_budget_are_private_typed_evidence(self):
        from watchdog.runtime import configured_broker
        from unittest.mock import patch
        import subprocess
        for case, outcome in (
            ('exit', subprocess.CompletedProcess([], 3, '', 'secret-account-id')),
            ('schema', subprocess.CompletedProcess([], 0, '{"secret-account-id":1}', '')),
            ('decode', subprocess.CompletedProcess([], 0, 'secret-account-id', '')),
            ('spawn', OSError('secret-account-id')),
            ('timeout', subprocess.TimeoutExpired('secret-account-id', 0.2)),
            ('deadline', None),
        ):
            ticks = [0.0]
            def read(root):
                from watchdog.operational import read_operational
                result = read_operational(root)
                ticks[0] = 0.1 if case != 'deadline' else 0.2
                return result
            with self.subTest(case=case), patch('watchdog.runtime.read_operational', side_effect=read), \
                 patch('watchdog.runtime._run_worker', side_effect=outcome if isinstance(outcome, Exception) else None,
                       return_value=outcome) as worker:
                with self.assertRaises(ValueError) as failure:
                    configured_broker(self.root, NOW, deadline=0.2, clock=lambda: ticks[0])
                details = failure.exception.details
                self.assertEqual(details['stage'], 'worker_' + case)
                self.assertEqual(details['attempts'], 1)
                self.assertEqual(details['wait_seconds'], 0)
                self.assertEqual(details['elapsed_seconds'], ticks[0])
                self.assertNotIn('secret-account-id', str(details) + str(failure.exception))
                if case == 'deadline':
                    worker.assert_not_called()
                else:
                    self.assertLessEqual(worker.call_args.kwargs['timeout'], 0.1)
                if case == 'exit':
                    self.assertEqual(details['worker_exit'], 3)
                    self.assertEqual(details['worker_elapsed_seconds'], 0)

    def test_failed_out_of_slot_run_keeps_private_evidence_and_diagnostics_are_best_effort(self):
        from watchdog.cli import run_watchdog
        from watchdog.runtime import BrokerFailure
        from unittest.mock import patch
        outside = NOW.replace(hour=17, minute=15)
        path = self.output_root / 'private/watchdog/failure.json'
        private = dict(stage='worker_exit', attempts=2, wait_seconds=0.1,
                       elapsed_seconds=0.2, worker_exit=3, worker_elapsed_seconds=0.1,
                       reasons=['operational_lock_busy', 'secret-account-id'],
                       payload='secret-account-id', error='secret-account-id')
        def broker():
            raise BrokerFailure('broker_runtime_failed', **private)
        before = self.input_digest()
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(broker=broker), outside)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['reasons'], ['broker_adapter_failed'])
        self.assertFalse(result['committed'])
        self.assertFalse(self.db.exists())
        record = json.loads(path.read_text())
        self.assertEqual(record['reason'], 'broker_runtime_failed')
        self.assertEqual(record['stage'], 'worker_exit')
        self.assertEqual(record['worker_exit'], 3)
        self.assertEqual(record['attempts'], 2)
        self.assertEqual(record['reasons'], ['operational_lock_busy'])
        self.assertEqual(record['mode'], 'daily')
        self.assertEqual(record['slot_at'], outside.isoformat())
        self.assertLessEqual(record['started_at'], record['finished_at'])
        self.assertNotIn('secret-account-id', path.read_text() + str(result))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertLessEqual(path.stat().st_size, 4096)
        original_open = os.open
        for fault in ('writer', 'open', 'replace'):
            target = {'writer': 'watchdog.cli.write_failure', 'open': 'watchdog.diagnostics.os.open',
                      'replace': 'watchdog.diagnostics.os.replace'}[fault]
            def fail(*args, **kwargs):
                if fault == 'open' and Path(args[0]).name == 'monitor.lock':
                    return original_open(*args, **kwargs)
                raise OSError('secret-account-id')
            with self.subTest(fault=fault), patch(target, side_effect=fail):
                again = run_watchdog('daily', self.root, self.output_root, self.adapters(broker=broker), outside)
                self.assertEqual(again, result)
        self.assertEqual(self.input_digest(), before)
        self.assertEqual(list(path.parent.glob('.failure-*')), [])

    def test_live_broker_consumes_existing_active_deadline_not_a_new_budget(self):
        from watchdog.cli import run_watchdog
        from watchdog.runtime import live_adapters
        from unittest.mock import patch
        for mode, instant, active in (('mechanical', NOW, 120), ('daily', DAILY_NOW, 840)):
            ticks = [3.0]
            def configured(root, now, **kwargs):
                self.assertEqual(kwargs['deadline'], 3 + active)
                self.assertIs(kwargs['clock'], clock)
                return broker_snapshot()
            clock = lambda: ticks[0]
            with self.subTest(mode=mode), patch('watchdog.runtime.configured_broker', side_effect=configured), \
                 patch('watchdog.runtime.ProviderSession.start', side_effect=ValueError('offline')), \
                 patch('watchdog.runtime.ProviderSession.commands', return_value={}):
                with live_adapters(mode, self.root, instant, None) as adapters:
                    adapters['clock'] = clock
                    result = run_watchdog(mode, self.root, self.output_root, adapters, instant, smoke=True)
                self.assertEqual(result['status'], 'ok')

    def test_untyped_timeout_and_reference_failures_never_expose_raw_errors(self):
        from watchdog.cli import run_watchdog
        from watchdog.runtime import configured_broker
        from watchdog.types import OperationalSnapshot
        from unittest.mock import patch
        def unavailable():
            raise TimeoutError('secret-account-id')
        result = run_watchdog('mechanical', self.root, self.output_root, self.adapters(broker=unavailable), NOW)
        self.assertNotIn('secret-account-id', str(result))
        path = self.output_root / 'private/watchdog/failure.json'
        self.assertNotIn('secret-account-id', path.read_text())
        bad = OperationalSnapshot({'private/order_intents.jsonl': [{'client_order_id': 123}]},
                                  frozenset(), NOW.isoformat(), True, [])
        with patch('watchdog.runtime.read_operational', return_value=bad), \
             patch('watchdog.runtime._run_worker') as worker:
            with self.assertRaises(ValueError) as failure:
                configured_broker(self.root, NOW)
            self.assertEqual(failure.exception.details['reason'], 'broker_references_invalid')
            self.assertEqual(failure.exception.details['stage'], 'references')
            worker.assert_not_called()

    def test_real_contention_path_still_requires_authoritative_out_of_slot_calendar(self):
        from watchdog.cli import run_watchdog
        from watchdog.runtime import configured_broker
        from unittest.mock import patch
        from dataclasses import asdict
        import subprocess
        outside = NOW.replace(hour=17, minute=15)
        for case in ('temporary', 'persistent', 'missing_calendar', 'digest', 'projection'):
            ticks = [0.0]
            snapshot = broker_snapshot()
            if case == 'missing_calendar':
                snapshot.sessions = []
            with self.subTest(case=case), (self.root / 'private/trading_journal.sqlite3.lock').open('rb') as lock:
                original_db = (self.root / 'private/trading_journal.sqlite3').read_bytes()
                projection = self.root / 'order_ledger.jsonl'
                original_projection = projection.read_bytes()
                if case in ('temporary', 'persistent'):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                elif case == 'digest':
                    with sqlite3.connect(self.root / 'private/trading_journal.sqlite3') as connection:
                        connection.execute("UPDATE ledger_entries SET record_sha256='bad'")
                    connection.close()
                elif case == 'projection':
                    projection.write_text('{"corrupt":')
                before = self.input_digest()
                def sleep(seconds):
                    ticks[0] += seconds
                    if case == 'temporary':
                        fcntl.flock(lock, fcntl.LOCK_UN)
                def broker():
                    return configured_broker(self.root, outside, deadline=120, clock=lambda: ticks[0], sleep=sleep)
                with patch('watchdog.runtime._run_worker', return_value=subprocess.CompletedProcess(
                    [], 0, json.dumps(asdict(snapshot), default=str), '')) as worker:
                    result = run_watchdog('daily', self.root, self.output_root, self.adapters(broker=broker), outside,
                                          fixture=True)
                self.assertFalse(result['committed'])
                self.assertFalse(self.db.exists())
                self.assertEqual(self.input_digest(), before)
                if case in ('temporary', 'missing_calendar'):
                    self.assertEqual(result['status'], 'no_op')
                    self.assertIn('schedule_calendar_missing' if case == 'missing_calendar' else 'not_scheduled_slot', result['reasons'])
                    worker.assert_called_once()
                else:
                    self.assertEqual(result['status'], 'failed')
                    worker.assert_not_called()
                    record = json.loads((self.output_root / 'private/watchdog/failure.json').read_text())
                    self.assertEqual(record['stage'], 'operational')
                    self.assertEqual(record['reasons'], ['operational_lock_busy'] if case == 'persistent' else ['operational_history_incomplete'])
                    self.assertLessEqual(record['wait_seconds'], 5)
                    if case != 'persistent':
                        self.assertEqual(record['attempts'], 1)
                (self.root / 'private/trading_journal.sqlite3').write_bytes(original_db)
                projection.write_bytes(original_projection)

    def test_retry_oversleep_stops_before_another_read_and_records_measured_wait(self):
        from watchdog.runtime import configured_broker
        from watchdog.operational import read_operational
        from unittest.mock import patch
        ticks = [0.0]
        def sleep(seconds):
            self.assertLessEqual(seconds, 0.1)
            ticks[0] += 6
        with (self.root / 'private/trading_journal.sqlite3.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch('watchdog.runtime.read_operational', wraps=read_operational) as read, \
                 patch('watchdog.runtime._run_worker') as worker:
                with self.assertRaises(ValueError) as failure:
                    configured_broker(self.root, NOW, deadline=120, clock=lambda: ticks[0], sleep=sleep)
                self.assertEqual(failure.exception.details['wait_seconds'], 6)
                self.assertEqual(failure.exception.details['elapsed_seconds'], 6)
                self.assertEqual(read.call_count, 1)
                worker.assert_not_called()

    def test_runtime_worker_failure_is_typed_and_has_no_fake_snapshot(self):
        from watchdog.runtime import configured_broker
        from unittest.mock import patch
        import subprocess
        with patch('watchdog.runtime._run_worker', return_value=subprocess.CompletedProcess([], 3, '', 'private secret')):
            with self.assertRaisesRegex(ValueError, '^broker_runtime_failed$'):
                configured_broker(self.root, NOW)


class MechanicalWorkflowTests(WorkflowCase):
    def test_mechanical_run_commits_reports_and_delivers_alerts(self):
        from watchdog.cli import run_watchdog
        before = self.input_digest()
        inputs = (self.root / 'private/trading_journal.sqlite3').read_bytes()
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(broker=lambda: broker_snapshot(stop_status='canceled')), NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['mode'], 'mechanical')
        self.assertTrue(self.db.exists())
        report = read_report(self.db)
        self.assertEqual(report.get('mode'), 'mechanical')
        self.assertEqual(report.get('run_id'), result['run_id'])
        # Reports installed under the selected output root only.
        self.assertTrue((self.output_root / 'private/watchdog/latest.json').exists())
        # Cancelled stop must surface as a pending condition alert, delivered.
        pending = pending_alerts(self.db)
        self.assertEqual(pending, [])
        self.assertTrue(self.receipts)
        self.assertTrue(any(a.get('kind') in ('protection', 'recovery') for a in self.receipts))
        # Operational input bytes and stat immutability before/after.
        self.assertEqual(self.input_digest(), before)
        self.assertTrue(result['input_unchanged'])
        self.assertEqual((self.root / 'private/trading_journal.sqlite3').read_bytes(), inputs)

    def test_mechanical_inputs_not_mutated_by_run(self):
        from watchdog.cli import run_watchdog
        broker = broker_snapshot()
        frozen = copy.deepcopy(broker)
        run_watchdog('mechanical', self.root, self.output_root, self.adapters(broker=lambda: broker), NOW)
        self.assertEqual(broker, frozen)

    def test_legacy_holdings_and_missing_thesis_baseline_are_gaps_not_all_clear(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('mechanical', self.root, self.output_root, self.adapters(), NOW)
        self.assertFalse(result['all_clear'])
        report = read_report(self.db)
        exposure = report['portfolio']['exposure']
        self.assertTrue(any(row['symbol'] == 'LEG' for row in exposure['legacy_holdings']))
        self.assertTrue(result['reasons'] or exposure['coverage']['status'] != 'complete')

    def test_pending_protection_is_observed(self):
        from watchdog.cli import run_watchdog
        run_watchdog('mechanical', self.root, self.output_root,
                     self.adapters(broker=lambda: broker_snapshot(stop_status='canceled')), NOW)
        report = read_report(self.db)
        statuses = {p['protection_status'] for p in report['positions']}
        self.assertIn('unprotected', statuses)

    def test_incomplete_broker_snapshot_is_successful_with_gaps(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(broker=lambda: broker_snapshot(complete=False)), NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['all_clear'])
        self.assertIn('incomplete', (read_report(self.db)['coverage']['status'], *result['reasons']))

    def test_operational_input_change_after_run_is_typed(self):
        from watchdog.cli import run_watchdog
        original = self.adapters()['broker']

        def mutating_broker():
            snapshot = original()
            with (self.root / 'candidates.jsonl').open('ab') as stream:
                stream.write(b'\n')  # size change on an operational input
            return snapshot

        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(broker=mutating_broker), NOW)
        self.assertFalse(result['input_unchanged'])
        self.assertIn('operational_input_changed_after_run', result['reasons'])


class OperationalInputDigestTests(WorkflowCase):
    def test_digests_cover_sqlite_wal_and_shm_when_present(self):
        from watchdog.cli import _input_digests, _input_unchanged
        db = self.root / 'private/trading_journal.sqlite3'
        wal = Path(str(db) + '-wal')
        shm = Path(str(db) + '-shm')
        self.assertFalse(wal.exists())  # fixture db was checkpointed on close
        # A prior run's digest snapshot only records WAL sidecars that exist.
        digests = _input_digests(self.root)
        self.assertNotIn(str(wal), digests)
        # WAL/-shm sidecars are covered once they exist.
        wal.write_bytes(b'wal-frame-bytes')
        shm.write_bytes(b'shm-bytes')
        digests = _input_digests(self.root)
        self.assertIn(str(wal), digests)
        self.assertIn(str(shm), digests)
        import hashlib
        self.assertEqual(digests[str(wal)]['sha256'],
                         hashlib.sha256(b'wal-frame-bytes').hexdigest())
        self.assertEqual(digests[str(shm)]['size'], len(b'shm-bytes'))
        # A WAL change between before/after snapshots is detected.
        before = _input_digests(self.root)
        wal.write_bytes(b'wal-frame-bytes-changed')
        self.assertFalse(_input_unchanged(before, self.root))

    def test_wal_write_mid_run_is_detected_without_main_db_change(self):
        import hashlib
        from watchdog.cli import run_watchdog
        db_path = self.root / 'private/trading_journal.sqlite3'
        self.assertFalse(Path(str(db_path) + '-wal').exists())
        main_sha_before = hashlib.sha256(db_path.read_bytes()).hexdigest()
        original = self.adapters()['broker']
        held = {}
        def wal_writing_broker():
            snapshot = original()
            conn = sqlite3.connect(db_path)
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute(
                'INSERT INTO ledger_entries (stream, sequence, record_json, record_sha256, appended_at) '
                'VALUES (?,?,?,?,?)',
                ('private/order_intents.jsonl', 999, json.dumps({'noise': True}),
                 'deadbeef', '2026-10-07T14:01:00+00:00'))
            conn.commit()
            held['conn'] = conn  # stay open: change lives in -wal, not main db
            return snapshot
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(broker=wal_writing_broker), NOW)
        try:
            self.assertFalse(result['input_unchanged'])
            self.assertIn('operational_input_changed_after_run', result['reasons'])
            self.assertEqual(result['all_clear'], False)
            # The main-db digest alone would have missed this mutation.
            self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), main_sha_before)
        finally:
            held['conn'].close()


class DailyWorkflowTests(WorkflowCase):
    def adapters(self, broker=None, **overrides):
        return super().adapters(broker or (lambda: broker_snapshot(extra_symbol=None)), **overrides)

    def test_daily_partitions_source_cutoffs_outbox_and_marker(self):
        from watchdog.cli import run_watchdog
        adapters = self.adapters(thesis=self.thesis_adapters())
        result = run_watchdog('daily', self.root, self.output_root, adapters, DAILY_NOW)
        self.assertEqual(result['status'], 'ok')
        report = read_report(self.db)
        for key in ('actual', 'research', 'decisions', 'shadow'):
            self.assertIn(key, report['attribution'])
        # Source cutoffs advanced through the committed thesis rows.
        state = read_source_state(self.db)
        self.assertEqual(set(state.get('ABC', {})), {'sec', 'issuer', 'earnings'})
        # Exactly one daily digest per session date in the outbox (acked rows
        # remain in the outbox with a receipt, so query the table directly).
        import sqlite3
        with sqlite3.connect(self.db) as conn:
            digests = [json.loads(row[0]) for row in conn.execute(
                "SELECT payload FROM alert_outbox WHERE instr(payload, '\"kind\":\"digest\"') > 0")]
        self.assertEqual(len(digests), 1)
        # Complete thesis inspection cannot erase unknown accounting history.
        self.assertIn('accounting_coverage_incomplete', result['reasons'])
        self.assertFalse(result['all_clear'])
        self.assertEqual(digests[0].get('status'), 'unknown')
        # Completion marker exists only after report commit, stamped by the
        # trusted `now`, not by broker capture time.
        marker = self.output_root / 'private/watchdog/completions/2026-10-07.json'
        self.assertTrue(marker.exists())
        stamped = json.loads(marker.read_text())
        self.assertEqual(stamped['run_id'], result['run_id'])
        self.assertEqual(stamped['session_date'], '2026-10-07')
        self.assertIn('2026-10-07T20:15', stamped['completed_at'])
        self.assertNotIn('2026-10-07T14:00', stamped['completed_at'])

    def test_daily_commits_autotrader_activity_for_the_session(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(), DAILY_NOW)
        self.assertEqual(result['status'], 'ok')
        value = read_report(self.db)['portfolio']['autotrader_activity']
        self.assertEqual((0, 20), (value['runs'], value['expected']))

    def test_activity_failure_never_blocks_the_daily_safety_report(self):
        from unittest.mock import patch
        from watchdog.cli import run_watchdog
        with patch('watchdog.activity.summarize', side_effect=RuntimeError('boom')):
            result = run_watchdog('daily', self.root, self.output_root, self.adapters(), DAILY_NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(result['completion_marker'])
        self.assertIsNone(read_report(self.db)['portfolio']['autotrader_activity'])

    def test_completion_marker_only_after_successful_report_commit(self):
        from watchdog.cli import run_watchdog
        def broken_install(db):
            raise ValueError('report_install_failed')
        result = run_watchdog('daily', self.root, self.output_root,
                              self.adapters(thesis=self.thesis_adapters(),
                                            install_reports=broken_install), DAILY_NOW)
        self.assertNotEqual(result['status'], 'ok')
        self.assertFalse((self.output_root / 'private/watchdog/completions/2026-10-07.json').exists())
        # Pending alerts are retained for the bounded next-slot retry.
        self.assertTrue(pending_alerts(self.db))
        # Next eligible slot with repaired reporting: marker written, drained.
        result2 = run_watchdog('daily', self.root, self.output_root,
                               self.adapters(thesis=self.thesis_adapters()), DAILY_NOW)
        self.assertEqual(result2['status'], 'ok')
        self.assertTrue((self.output_root / 'private/watchdog/completions/2026-10-07.json').exists())

    def _outbox_digest_count(self):
        with sqlite3.connect(self.db) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM alert_outbox WHERE instr(payload, '\"kind\":\"digest\"') > 0"
            ).fetchone()[0]

    def test_next_slot_retry_is_reporting_only_with_stable_run_identity(self):
        from watchdog.cli import run_watchdog
        def broken_install(db):
            raise ValueError('report_install_failed')
        result = run_watchdog('daily', self.root, self.output_root,
                              self.adapters(thesis=self.thesis_adapters(),
                                            install_reports=broken_install), DAILY_NOW)
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(pending_alerts(self.db))
        source_state_before = read_source_state(self.db)
        report_run_id = read_report(self.db).get('run_id')
        # Next eligible daily slot (close+45) with repaired reporting: the
        # retry must reuse the stable session-date run identity, skip thesis
        # retrieval/recommit, drain pending alerts and install reports.
        later = datetime(2026, 10, 7, 20, 45, tzinfo=UTC)
        result2 = run_watchdog('daily', self.root, self.output_root,
                               self.adapters(thesis=self.thesis_adapters(now=later)), later)
        self.assertEqual(result2['status'], 'ok')
        self.assertEqual(result2['run_id'], result['run_id'])
        self.assertEqual(result2['run_id'], report_run_id)
        self.assertFalse(result2.get('committed_now', True))
        self.assertTrue(result2.get('reporting_retry'))
        # Thesis retrieval/recommit skipped: source state untouched by the retry.
        self.assertEqual(read_source_state(self.db), source_state_before)
        self.assertEqual(read_report(self.db).get('run_id'), report_run_id)
        # Reports installed, alerts drained, marker written with the retry `now`.
        self.assertTrue((self.output_root / 'private/watchdog/latest.json').exists())
        self.assertEqual(pending_alerts(self.db), [])
        self.assertTrue(self.receipts)
        marker = json.loads((self.output_root / 'private/watchdog/completions/2026-10-07.json').read_text())
        self.assertIn('2026-10-07T20:45', marker['completed_at'])
        # No second daily digest for the same session date.
        self.assertEqual(self._outbox_digest_count(), 1)

    def test_second_slot_after_successful_daily_is_still_reporting_only(self):
        from watchdog.cli import run_watchdog
        first = run_watchdog('daily', self.root, self.output_root,
                             self.adapters(thesis=self.thesis_adapters()), DAILY_NOW)
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(self._outbox_digest_count(), 1)
        source_state_before = read_source_state(self.db)
        later = datetime(2026, 10, 7, 20, 45, tzinfo=UTC)
        second = run_watchdog('daily', self.root, self.output_root, self.adapters(), later)
        self.assertEqual(second['status'], 'ok')
        self.assertEqual(second['run_id'], first['run_id'])
        self.assertFalse(second.get('committed_now', True))
        self.assertTrue(second.get('reporting_retry'))
        self.assertEqual(read_source_state(self.db), source_state_before)
        self.assertEqual(self._outbox_digest_count(), 1)

    def test_daily_without_thesis_worker_is_typed_blocker_not_crash(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(), DAILY_NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['all_clear'])
        self.assertIn('thesis_worker_blocker', result['reasons'])

    def test_daily_outside_eligible_slot_is_silent_no_op(self):
        from watchdog.cli import run_watchdog
        late = datetime(2026, 10, 7, 21, 50, tzinfo=UTC)
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(), late)
        self.assertEqual(result['status'], 'no_op')
        self.assertFalse(self.db.exists())


class PathSafetyTests(WorkflowCase):
    def test_fixture_mode_cannot_choose_operational_output(self):
        from watchdog.cli import run_watchdog
        with self.assertRaises(ValueError):
            run_watchdog('mechanical', self.root, CHECKOUT, self.adapters(), NOW, fixture=True)
        with self.assertRaises(ValueError):
            run_watchdog('mechanical', self.root, CHECKOUT / 'private', self.adapters(), NOW, fixture=True)

    def test_external_root_is_rejected(self):
        from watchdog.cli import run_watchdog
        with self.assertRaises(ValueError):
            run_watchdog('mechanical', Path(tempfile.gettempdir()) / 'not-tradey', self.output_root,
                         self.adapters(), NOW)

    def test_operational_output_overlap_is_rejected(self):
        from watchdog.cli import run_watchdog
        with self.assertRaises(ValueError):
            run_watchdog('mechanical', self.root, self.root / 'private', self.adapters(), NOW)
        with self.assertRaises(ValueError):
            run_watchdog('mechanical', self.root, self.output_root.parent, self.adapters(), NOW)

    def test_symlink_escape_is_rejected(self):
        from watchdog.cli import run_watchdog
        escape = self.artifacts / 'escape-link'
        escape.symlink_to(Path(tempfile.gettempdir()))
        with self.assertRaises(ValueError):
            run_watchdog('mechanical', self.root, escape / 'out', self.adapters(), NOW)

    def test_unknown_cli_action_fails_closed_without_writes(self):
        from watchdog.cli import main
        marker = self.artifacts / 'cli-untouched'
        marker.mkdir()
        before = sorted(p.name for p in marker.iterdir())
        self.assertEqual(main(['explode', '--root', str(self.root),
                               '--output-root', str(self.output_root)]), 2)
        self.assertEqual(sorted(p.name for p in marker.iterdir()), before)
        self.assertFalse((self.output_root / 'private/watchdog').exists())

    def test_cli_fixture_flag_confines_roots(self):
        from watchdog.cli import main
        confined = CHECKOUT / 'test_artifacts/watchdog'
        rc = main(['mechanical', '--fixture', '--root', str(self.root),
                   '--output-root', str(confined / 'cli-should-not-write')])
        self.assertNotEqual(rc, 0)
        self.assertFalse((confined / 'cli-should-not-write' / 'private').exists())


class DeliveryAndLockTests(WorkflowCase):
    def adapters(self, broker=None, **overrides):
        # Pending protection guarantees at least one durable outbox row.
        return super().adapters(broker or (lambda: broker_snapshot(stop_status='canceled')), **overrides)

    def test_ack_only_on_genuine_receipt_ambiguous_stays_pending(self):
        from watchdog.cli import run_watchdog
        run_watchdog('mechanical', self.root, self.output_root,
                     self.adapters(transport=lambda alert, rendered: None), NOW)
        pending = pending_alerts(self.db)
        self.assertTrue(pending)  # ambiguous/no-ack transport keeps rows pending

        def genuine(alert, rendered):
            self.assertTrue(rendered.startswith('Watchdog '))
            return dict(provider='test', message_id='m1', status='delivered',
                        verified_at='2026-10-07T14:06:00+00:00', verification='provider_readback')

        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(transport=genuine), NOW)
        self.assertEqual(pending_alerts(self.db), [])
        self.assertEqual(result['delivered'], len(pending))
        self.assertEqual(result['pending'], 0)

    def test_equivalent_run_skip_still_drains_outbox(self):
        from watchdog.cli import run_watchdog
        first = run_watchdog('mechanical', self.root, self.output_root,
                             self.adapters(transport=lambda a, r: None), NOW)
        self.assertTrue(pending_alerts(self.db))
        count_before = len(pending_alerts(self.db))
        # Same trusted now: identical run identity/digest, no duplicate alerts,
        # but the outbox is still drained by the delivery wrapper.
        second = run_watchdog('mechanical', self.root, self.output_root, self.adapters(), NOW)
        self.assertEqual(second['run_id'], first['run_id'])
        self.assertEqual(second['committed'], False)
        self.assertEqual(len(self.receipts), count_before)
        self.assertEqual(pending_alerts(self.db), [])

    def test_monitoring_lock_is_isolated_from_trading_lock(self):
        from watchdog.cli import run_watchdog
        lock_dir = self.output_root / 'private/watchdog'
        lock_dir.mkdir(parents=True)
        with (lock_dir / 'monitor.lock').open('w') as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = run_watchdog('mechanical', self.root, self.output_root, self.adapters(), NOW)
            self.assertEqual(result['status'], 'skipped')
            self.assertIn('monitoring_lock_busy', result['reasons'])
        # The watchdog never takes the trading writer lock exclusively.
        trading = self.root / 'private/trading_journal.sqlite3.lock'
        with trading.open('rb') as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
        self.assertFalse(self.db.exists())

    def test_outer_wall_clock_budget_kills_run_before_commit(self):
        from watchdog.cli import run_watchdog
        def slow_broker():
            time.sleep(0.4)
            return broker_snapshot()
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(broker=slow_broker), NOW,
                              budgets={'outer': 0.1, 'active': 0.1, 'reserve': 0.0})
        self.assertEqual(result['status'], 'budget_exceeded')
        self.assertFalse(self.db.exists())
        self.assertIn('outer_deadline_exceeded', result['reasons'])

    def test_run_budget_constants(self):
        from watchdog.cli import run_budgets
        self.assertEqual(run_budgets('mechanical'), {'outer': 120, 'active': 120, 'reserve': 0})
        self.assertEqual(run_budgets('daily'), {'outer': 900, 'active': 840, 'reserve': 60})
        with self.assertRaises(ValueError):
            run_budgets('weekly')

    def test_digest_identity_conflict_is_typed(self):
        from watchdog.cli import run_watchdog
        run_watchdog('mechanical', self.root, self.output_root,
                     self.adapters(broker=lambda: broker_snapshot(stop_status='open')), NOW)
        # A same-identity content change is a typed failed result with the
        # store reason, not a raw ValueError escaping the run wrapper.
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(broker=lambda: broker_snapshot(stop_status='canceled')), NOW)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['run_id'], 'mechanical:20261007T140500Z')
        self.assertIn('run_identity_conflict', result['reasons'])
        self.assertFalse(result['committed'])
        self.assertFalse(result['all_clear'])

    def test_smoke_sends_nothing_and_publishes_nothing(self):
        from watchdog.cli import run_watchdog
        sent = []
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(transport=lambda a, r: sent.append(a)), NOW, smoke=True)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(sent, [])
        self.assertFalse((self.output_root / 'private/watchdog/latest.json').exists())
        self.assertFalse((self.output_root / 'public').exists())


class SmokeDryRunTests(WorkflowCase):
    def adapters(self, broker=None, **overrides):
        # Pending protection guarantees the old smoke path would have written
        # condition state and outbox rows.
        return super().adapters(broker or (lambda: broker_snapshot(stop_status='canceled')), **overrides)

    def test_smoke_is_dry_run_commit_no_condition_state_or_outbox(self):
        import sqlite3
        from watchdog.cli import run_watchdog
        result = run_watchdog('mechanical', self.root, self.output_root, self.adapters(), NOW, smoke=True)
        self.assertEqual(result['status'], 'ok')
        # Run evidence is committed, but the real-alert state machine is not.
        self.assertTrue(self.db.exists())
        self.assertEqual(read_report(self.db).get('mode'), 'mechanical')
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM alert_outbox').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM condition_state').fetchone()[0], 0)
        self.assertEqual(pending_alerts(self.db), [])

    def test_smoke_cannot_suppress_a_real_alert(self):
        from watchdog.cli import run_watchdog
        # Smoke probes the same condition first: it must not arm the 24h
        # quiet window that would silence the real alert for that condition.
        run_watchdog('mechanical', self.root, self.output_root, self.adapters(), NOW, smoke=True)
        # Mechanical runs are eligible at :05 only; one hour later the same
        # condition is unchanged and still inside the 24h quiet window, so an
        # old smoke run that had armed condition state would silence it.
        later = datetime(2026, 10, 7, 15, 5, tzinfo=UTC)
        result = run_watchdog('mechanical', self.root, self.output_root, self.adapters(), later)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(pending_alerts(self.db), [])
        self.assertTrue(self.receipts)

    def test_smoke_output_may_nest_under_test_artifacts_watchdog_only(self):
        import shutil
        from watchdog.cli import run_watchdog
        probe_root = CHECKOUT / 'test_artifacts/watchdog/smoke-overlap-probe'
        shutil.rmtree(probe_root, ignore_errors=True)
        try:
            root = build_operational_root(probe_root)
            output = root / 'smoke-out'
            result = run_watchdog('mechanical', root, output, self.adapters(), NOW, smoke=True)
            self.assertEqual(result['status'], 'ok')
            # The documented test_artifacts/watchdog exception is smoke-only:
            # a real run may never nest output inside the operational root.
            with self.assertRaises(ValueError):
                run_watchdog('mechanical', root, output, self.adapters(), NOW)
        finally:
            shutil.rmtree(probe_root, ignore_errors=True)


class DailySeamTests(DailyWorkflowTests):
    def test_captures_observation_completion_and_bounds_worker_checked_through(self):
        from watchdog.cli import run_watchdog
        # A worker stamping its own inspection wall-time is pinned to
        # checked_through <= the supplied trusted now: a whole run must never
        # abort with source_cutoff_future, and a worker claiming a future
        # inspection is a typed per-source gap, never a cutoff.
        def slow_broker():
            time.sleep(0.2)
            return broker_snapshot(extra_symbol=None)
        result = run_watchdog('daily', self.root, self.output_root,
                              self.adapters(broker=slow_broker,
                                            thesis=self.thesis_adapters(checked_offset_seconds=3600)),
                              DAILY_NOW)
        self.assertEqual(result['status'], 'ok')
        report = read_report(self.db)
        row = next(t for t in report['thesis'] if t['position_id'] == 'parent')
        # checked_through an hour past completion is rejected per source.
        self.assertTrue(all(v['status'] == 'coverage_incomplete' for v in row['coverage'].values()))
        # Coverage is stamped at observation completion, not run start.
        self.assertGreater(report['coverage']['captured_at'], '2026-10-07T20:15:00+00:00')
        state = read_source_state(self.db)
        self.assertEqual(state.get('ABC', {}), {})

    def test_daily_retry_detection_is_mode_aware(self):
        from watchdog.cli import run_watchdog
        from watchdog.store import commit_observation
        from watchdog.types import RunObservation
        first = run_watchdog('daily', self.root, self.output_root,
                             self.adapters(thesis=self.thesis_adapters()), DAILY_NOW)
        self.assertEqual(first['status'], 'ok')
        # A later inter-mode (mechanical) run lands on the same monitoring db
        # (clock override / cron lag scenario). The daily retry check must key
        # on the latest daily run, not the absolute latest run of any mode.
        commit_observation(self.db, RunObservation(
            run_id='mechanical:20261007T203500Z', session_date='2026-10-07', mode='mechanical',
            positions=[], portfolio={}, attribution={}, thesis=[],
            coverage={'status': 'unknown', 'captured_at': '2026-10-07T20:35:00+00:00'}, reasons=[]))
        later = datetime(2026, 10, 7, 20, 45, tzinfo=UTC)
        second = run_watchdog('daily', self.root, self.output_root, self.adapters(), later)
        self.assertEqual(second['status'], 'ok')
        self.assertTrue(second.get('reporting_retry'))
        self.assertFalse(second.get('committed_now', True))
        self.assertEqual(second['run_id'], first['run_id'])
        self.assertEqual(self._outbox_digest_count(), 1)

    def test_daily_wires_candidate_baselines_for_exactly_linked_positions(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('daily', self.root, self.output_root,
                              self.adapters(thesis=self.thesis_adapters()), DAILY_NOW)
        self.assertEqual(result['status'], 'ok')
        report = read_report(self.db)
        row = next(t for t in report['thesis'] if t['position_id'] == 'parent')
        # The exactly linked candidate's dossier drives the baseline.
        self.assertEqual(row['baseline_status'], 'complete')
        self.assertEqual(row['status'], 'no_material_change_observed')
        import sqlite3
        with sqlite3.connect(self.db) as conn:
            supplied = conn.execute(
                "SELECT payload FROM thesis_versions WHERE kind='supplied'").fetchall()
        self.assertTrue(supplied)

    def test_candidate_string_catalyst_without_event_date_is_typed_baseline_gap(self):
        import shutil
        from watchdog.cli import run_watchdog
        # Lineage projects the candidate catalyst and event_date verbatim; a
        # plain-string catalyst with no event_date cannot be dated, so the lane
        # records an explicit baseline_incomplete gap, never a guessed date.
        base = self.artifacts / 'string-catalyst'
        base.mkdir()
        root = build_operational_root(base, candidate_overrides={'catalyst': 'earnings', 'event_date': None})
        output = self.artifacts / 'string-catalyst-out'
        output.mkdir()
        db = output / 'private/watchdog/monitoring.sqlite3'
        try:
            result = run_watchdog('daily', root, output,
                                  self.adapters(thesis=self.thesis_adapters()), DAILY_NOW)
            self.assertEqual(result['status'], 'ok')
            report = read_report(db)
            row = next(t for t in report['thesis'] if t['position_id'] == 'parent')
            self.assertEqual(row['baseline_status'], 'baseline_incomplete')
            self.assertEqual(row['status'], 'baseline_incomplete')
            self.assertFalse(result['all_clear'])
        finally:
            shutil.rmtree(base, ignore_errors=True)
            shutil.rmtree(output, ignore_errors=True)


class TransportBucketTests(WorkflowCase):
    def adapters(self, broker=None, **overrides):
        return super().adapters(broker or (lambda: broker_snapshot(stop_status='canceled')), **overrides)

    def test_transport_exception_is_a_distinct_typed_bucket(self):
        from watchdog.cli import run_watchdog
        def exploding(alert, rendered):
            raise RuntimeError('transport socket down')
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(transport=exploding), NOW)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(pending_alerts(self.db))
        self.assertEqual(result['delivery']['reasons'], ['transport_exception_delivery_pending'])
        self.assertEqual(result['delivery']['delivered'], 0)

    def test_no_readback_transport_stays_ambiguous(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('mechanical', self.root, self.output_root,
                              self.adapters(transport=lambda a, r: None), NOW)
        self.assertTrue(pending_alerts(self.db))
        self.assertEqual(result['delivery']['reasons'], ['ambiguous_delivery_possible_duplicates'])
