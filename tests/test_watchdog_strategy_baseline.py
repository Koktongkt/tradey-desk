"""Strategy accounting baseline: inception bootstrap, persistence and broker window.

Root cause covered here: the daily watchdog read its strategy baseline from a
field nothing ever wrote, so every run fed an empty baseline into accounting.
That emitted baseline_invalid, discarded every fill as outside the baseline,
rebuilt zero shares and reported false managed/broker quantity discrepancies.
"""
import json
import sqlite3
import subprocess
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import patch

from watchdog import accounting
from watchdog.reports import public_summary
from test_watchdog_accounting import fixture
from test_watchdog_workflow import DAILY_NOW, NOW, WorkflowCase, broker_snapshot

CAPTURED = '2026-08-30T03:48:54.609809Z'
PAPER = dict(captured_at=CAPTURED, broker_mode='paper', preexisting_symbols=[])


class InceptionBaselineTests(TestCase):
    def test_clean_paper_account_yields_inception_baseline(self):
        baseline = accounting.inception_baseline(PAPER)
        self.assertEqual(baseline['mode'], 'inception')
        self.assertEqual(baseline['at'], baseline['inception_at'])
        self.assertEqual(datetime.fromisoformat(baseline['at']), datetime.fromisoformat('2026-08-30T03:48:54.609809+00:00'))
        self.assertEqual(baseline['initial_capital'], '10000')
        self.assertEqual(baseline['opening_positions'], [])
        self.assertEqual(baseline['adjustments'], [])
        self.assertIn(CAPTURED, baseline['version'])
        self.assertIn('broker_baseline.json', baseline['provenance'])

    def test_unprovable_inputs_yield_no_baseline(self):
        for bad in (dict(PAPER, preexisting_symbols=['LEG']), dict(PAPER, broker_mode='live'),
                    {k: v for k, v in PAPER.items() if k != 'captured_at'},
                    dict(PAPER, captured_at='2026-08-30T03:48:54'), dict(PAPER, preexisting_symbols=None),
                    None, [], {'preexisting_symbols': ['LEG']}):
            with self.subTest(bad=bad):
                self.assertIsNone(accounting.inception_baseline(bad))

    def test_inception_baseline_replays_fills_without_false_discrepancies(self):
        lineage, broker, _ = fixture()
        baseline = accounting.inception_baseline(dict(PAPER, captured_at='2026-10-01T20:00:00Z'))
        result = accounting.account_strategy(lineage, broker, baseline, [])
        for reason in ('baseline_invalid', 'execution_outside_baseline', 'managed_quantity_discrepancy',
                       'broker_quantity_discrepancy', 'activity_interval_not_enclosing'):
            self.assertNotIn(reason, result['reasons'])
        # No independent history inventory is supplied: honest unknown, not error.
        self.assertEqual(result['coverage']['status'], 'unknown')
        self.assertIn('executions_coverage_unknown', result['reasons'])

    def test_empty_baseline_still_reports_its_cascade(self):
        lineage, broker, _ = fixture()
        result = accounting.account_strategy(lineage, broker, {}, [])
        self.assertEqual(result['coverage']['status'], 'error')
        self.assertIn('managed_quantity_discrepancy', result['reasons'])


class CoverageReasonPublicationTests(TestCase):
    def test_strategy_coverage_carries_its_reasons(self):
        lineage, broker, _ = fixture()
        result = accounting.account_strategy(lineage, broker, {}, [])
        self.assertEqual(result['coverage']['reasons'], result['reasons'])

    def test_public_summary_publishes_accounting_reason_codes(self):
        lineage, broker, _ = fixture()
        strategy = accounting.account_strategy(lineage, broker, {}, [])
        summary = public_summary(dict(portfolio=dict(strategy=strategy)))
        published = summary['strategy']['coverage']['reasons']
        self.assertNotIn('unknown_diagnostic', published)
        for reason in ('baseline_invalid', 'managed_quantity_discrepancy', 'broker_quantity_discrepancy',
                       'execution_outside_baseline'):
            self.assertIn(reason, published)

    def test_every_accounting_reason_is_publicly_named(self):
        import re
        from pathlib import Path
        from watchdog.reports import REASONS
        source = Path(accounting.__file__).read_text()
        codes = set(re.findall(r"(?:reasons|errors)\.append\('([a-z_]+)'\)", source))
        codes |= {key + '_coverage_unknown' for key in ('executions', 'fees', 'distribution', 'corporate_actions')}
        self.assertEqual(sorted(codes - REASONS), [])


class StrategyBaselineWorkflowTests(WorkflowCase):
    def write_paper_baseline(self, captured_at=CAPTURED):
        (self.root / 'private/broker_baseline.json').write_text(json.dumps(dict(PAPER, captured_at=captured_at)))

    def test_daily_run_uses_and_persists_inception_baseline(self):
        from watchdog.cli import run_watchdog
        self.write_paper_baseline()
        broker = lambda: broker_snapshot(extra_symbol=None)
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(broker=broker), DAILY_NOW)
        self.assertTrue(result['committed'], result)
        report = read_report_db(self.db)
        strategy = report['portfolio']['strategy']
        self.assertEqual(strategy['baseline_mode'], 'inception')
        self.assertIn(CAPTURED, strategy['baseline_version'])
        self.assertNotIn('baseline_invalid', strategy['reasons'])
        persisted = report['portfolio']['strategy_baseline']
        self.assertEqual(persisted['version'], strategy['baseline_version'])
        with sqlite3.connect(self.db) as c:
            rows = c.execute("SELECT version FROM thesis_versions WHERE position_id='__strategy__'").fetchall()
        self.assertEqual(rows, [(persisted['version'],)])

    def reconciled_broker(self):
        """Funded paper account: one pre-inception $10,000 journal, no trades."""
        def snapshot():
            broker = broker_snapshot(extra_symbol=None)
            broker.positions = []
            broker.sessions = broker.sessions + [dict(date='2026-10-08', open='09:30', close='16:00',
                open_at='2026-10-08T09:30:00-04:00', close_at='2026-10-08T16:00:00-04:00')]
            broker.account.update(equity=D(10000), cash=D(10000))
            broker.activities = [dict(id='fund', activity_type='JNLC', date='2026-08-31', net_amount=D(10000),
                                      created_at='2026-08-30T03:43:40+00:00',
                                      provenance=dict(id='a.id', date='a.date', net_amount='a.net_amount'))]
            broker.coverage.update(interval=dict(start='2026-08-29T00:00:00+00:00', end='2026-10-08T20:15:00+00:00'),
                                   positions='complete', account='complete', account_cashflows='complete',
                                   fees='complete', distribution='complete', corporate_actions='complete', reasons=[])
            return broker
        return snapshot

    def test_daily_run_persists_account_baseline(self):
        from watchdog.cli import run_watchdog
        self.write_paper_baseline()
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(broker=self.reconciled_broker()), DAILY_NOW)
        self.assertTrue(result['committed'], result)
        report = read_report_db(self.db)
        persisted = report['portfolio']['account_baseline']
        self.assertEqual(persisted['equity'], '10000')
        self.assertEqual(report['portfolio']['account']['baseline_version'], persisted['version'])
        self.assertNotIn('account_baseline_unknown', report['portfolio']['account']['reasons'])

    def test_prior_snapshots_reach_accounting_unwrapped(self):
        from watchdog import accounting
        from watchdog.cli import run_watchdog
        seen = {}
        real_strategy, real_account = accounting.account_strategy, accounting.account_overview

        def strategy(lineage, broker, baseline, prior):
            seen['strategy'] = prior
            return real_strategy(lineage, broker, baseline, prior)

        def account(broker, prior, *args):
            seen['account'] = prior
            return real_account(broker, prior, *args)
        self.write_paper_baseline()
        adapters = self.adapters(broker=self.reconciled_broker())
        run_watchdog('daily', self.root, self.output_root, adapters, DAILY_NOW)
        with patch.object(accounting, 'account_strategy', strategy), patch.object(accounting, 'account_overview', account):
            run_watchdog('daily', self.root, self.output_root, adapters, DAILY_NOW + timedelta(days=1))
        self.assertEqual(seen['strategy'][0].get('scope'), 'actual_managed_strategy')
        self.assertEqual(seen['account'][0].get('scope'), 'full_account_secondary')

    def test_approved_thesis_backfill_reaches_the_thesis_lane(self):
        from watchdog.cli import run_watchdog
        criteria = dict(thesis='Backfilled thesis', catalyst='Deal', event_date='2026-10-01',
                        assumptions=[dict(id='a1', metric='eps', operator='>', threshold='1'),
                                     dict(id='a2', metric='margin', operator='>=', threshold='10')],
                        breakers=[dict(id='b1', metric='eps', operator='<', threshold='0.5'),
                                  dict(id='b2', metric='margin', operator='<', threshold='5')],
                        kpis=['eps'], risks=['competition'])
        rows = [dict(position_id='parent', candidate_id='idea-a', dossier_hash='da', version='backfill-v1',
                     approved=True, approved_at='2026-10-07T12:00:00Z', criteria=criteria)]
        (self.root / 'private/thesis_baseline_overrides.json').write_text(json.dumps(rows))
        result = run_watchdog('daily', self.root, self.output_root,
                              self.adapters(broker=lambda: broker_snapshot(extra_symbol=None),
                                            thesis=self.thesis_adapters(DAILY_NOW)), DAILY_NOW, fixture=True)
        self.assertTrue(result['committed'], result)
        thesis = read_report_db(self.db)['thesis']
        self.assertEqual([row['baseline_version'] for row in thesis], ['backfill-v1'])

    def test_legacy_inventory_keeps_baseline_unset(self):
        from watchdog.cli import run_watchdog
        result = run_watchdog('daily', self.root, self.output_root, self.adapters(), DAILY_NOW)
        self.assertTrue(result['committed'], result)
        report = read_report_db(self.db)
        self.assertIn('baseline_invalid', report['portfolio']['strategy']['reasons'])
        self.assertNotIn('strategy_baseline', report['portfolio'])

    def captured_payload(self):
        from watchdog.runtime import configured_broker
        calls = []

        def run(argv, **kwargs):
            calls.append(json.loads(kwargs['input']))
            return subprocess.CompletedProcess(argv, 0, json.dumps(asdict(broker_snapshot()), default=str), '')
        with patch('watchdog.runtime._run_worker', side_effect=run):
            configured_broker(self.root, NOW)
        return calls[0]

    def test_broker_window_reaches_back_before_inception(self):
        old = (NOW - timedelta(days=120)).isoformat()
        self.write_paper_baseline(old)
        start = datetime.fromisoformat(self.captured_payload()['start'])
        self.assertLess(start, datetime.fromisoformat(old))

    def test_broker_window_keeps_90_days_without_inception(self):
        start = datetime.fromisoformat(self.captured_payload()['start'])
        self.assertEqual(start, NOW - timedelta(days=90))

    def test_recent_inception_never_shrinks_the_90_day_window(self):
        self.write_paper_baseline((NOW - timedelta(days=5)).isoformat())
        start = datetime.fromisoformat(self.captured_payload()['start'])
        self.assertEqual(start, NOW - timedelta(days=90))


def read_report_db(db):
    from watchdog.store import read_report
    return read_report(db)
