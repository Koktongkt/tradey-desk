"""Monitoring-only structured thesis criteria (user-approved design).

Research synthesis may return thesis_criteria; a deterministic all-or-nothing
validator turns it into the fields the watchdog thesis lane needs. It never
rejects or blocks a candidate, never reaches reviewers, and records a status
on every candidate so compliance can be measured before any gate is considered.
"""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import alpha_radar
import thesis_criteria
from watchdog.thesis import approved_baselines, baseline_from_candidate

RESEARCHED = '2026-12-03T15:00:00Z'


def raw(**changes):
    value = dict(
        assumptions=[dict(id='a1', metric='revenue_growth_yoy_pct', operator='>=', threshold=20, basis='guide [1]'),
                     dict(id='a2', metric='adjusted_ebitda_margin_pct', operator='>=', threshold='21.5')],
        breakers=[dict(id='b1', metric='revenue_growth_yoy_pct', operator='<', threshold=15),
                  dict(id='b2', metric='net_revenue_retention_pct', operator='<', threshold=100)],
        kpis=['Reported revenue growth', 'Adjusted EBITDA margin'],
        risks=['Tealium integration', 'Customer concentration'],
        catalyst_event=dict(date='2026-12-02', timing='past', description='Tealium deal and FY27 guide'))
    value.update(changes)
    return value


class NormalizeTests(unittest.TestCase):
    def test_valid_criteria_become_monitoring_fields(self):
        fields = thesis_criteria.normalize(raw(), RESEARCHED)
        self.assertEqual(fields['thesis_criteria_status'], 'complete')
        self.assertEqual(fields['assumptions'][0], dict(id='a1', metric='revenue_growth_yoy_pct', operator='>=', threshold='20'))
        self.assertEqual(fields['assumptions'][1]['threshold'], '21.5')
        self.assertEqual(fields['event_date'], '2026-12-02')
        self.assertEqual(fields['kpis'], ['Reported revenue growth', 'Adjusted EBITDA margin'])

    def test_missing_criteria_is_recorded_not_rejected(self):
        self.assertEqual(thesis_criteria.normalize(None, RESEARCHED), dict(thesis_criteria_status='missing'))

    def test_invalid_criteria_store_nothing_partial(self):
        bad = raw()
        cases = {
            'invalid_assumptions': raw(assumptions=bad['assumptions'][:1]),
            'invalid_breakers': raw(breakers=[dict(bad['breakers'][0], operator='!=') , bad['breakers'][1]]),
            'invalid_threshold': raw(breakers=[dict(bad['breakers'][0], threshold=True), bad['breakers'][1]]),
            'duplicate_criterion_ids': raw(breakers=[dict(bad['breakers'][0], id='a1'), bad['breakers'][1]]),
            'invalid_kpis': raw(kpis=[]),
            'invalid_risks': raw(risks=['ok', 'x' * 301]),
            'invalid_catalyst_date': raw(catalyst_event=dict(date='Dec 2', timing='past', description='x')),
            'catalyst_timing_inconsistent': raw(catalyst_event=dict(date='2026-12-20', timing='past', description='x')),
            'invalid_shape': 'not an object',
        }
        for reason, value in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(thesis_criteria.normalize(value, RESEARCHED), dict(thesis_criteria_status=reason))

    def test_upcoming_catalyst_must_not_be_in_the_past(self):
        late = raw(catalyst_event=dict(date='2026-11-01', timing='upcoming', description='Investor day'))
        self.assertEqual(thesis_criteria.normalize(late, RESEARCHED)['thesis_criteria_status'], 'catalyst_timing_inconsistent')
        soon = raw(catalyst_event=dict(date='2027-02-25', timing='upcoming', description='Q4 report'))
        self.assertEqual(thesis_criteria.normalize(soon, RESEARCHED)['event_date'], '2027-02-25')

    def test_normalized_fields_complete_a_watchdog_baseline(self):
        candidate = dict(thesis_criteria.normalize(raw(), RESEARCHED), thesis='Guide raise', catalyst='Deal',
                         candidate_id='c1', dossier_hash='d1')
        self.assertEqual(baseline_from_candidate(candidate)['status'], 'complete')


class IntakeTests(unittest.TestCase):
    def candidate(self, **changes):
        return dict(dict(symbol='ZETA', thesis='Guide raise', catalyst='Deal', researched_at=RESEARCHED,
                         thesis_criteria=raw()), **changes)

    def prepare(self, candidate):
        seen = {}
        def preflight(c, cfg, now=None):
            seen['gate'] = dict(c)
            return []
        with patch.object(alpha_radar, '_run_policy_context', return_value=None), \
                patch.object(alpha_radar, '_memory_context', return_value=None), \
                patch.object(alpha_radar, 'candidate_preflight', side_effect=preflight), \
                patch.object(alpha_radar, 'qualified', return_value=True):
            return alpha_radar.prepare_candidate(candidate, {}, verify_sources=False), seen['gate']

    def test_intake_normalizes_before_gates_and_drops_raw_object(self):
        prepared, gate = self.prepare(self.candidate())
        self.assertNotIn('thesis_criteria', prepared)
        self.assertNotIn('thesis_criteria', gate)
        self.assertEqual(prepared['thesis_criteria_status'], 'complete')
        self.assertEqual(prepared['event_date'], '2026-12-02')

    def test_invalid_criteria_never_block_intake(self):
        prepared, _ = self.prepare(self.candidate(thesis_criteria=raw(kpis=[])))
        self.assertEqual(prepared['thesis_criteria_status'], 'invalid_kpis')
        self.assertNotIn('assumptions', prepared)

    def test_model_cannot_inject_monitoring_fields_directly(self):
        forged = self.candidate(thesis_criteria=None, assumptions=[dict(id='x', metric='m', operator='>', threshold=1)],
                                event_date='2026-12-02', kpis=['k'], risks=['r'], breakers=[])
        prepared, _ = self.prepare(forged)
        for key in ('assumptions', 'breakers', 'kpis', 'risks', 'event_date'):
            self.assertNotIn(key, prepared)
        self.assertEqual(prepared['thesis_criteria_status'], 'missing')

    def test_reviewers_never_see_criteria(self):
        import autotrader
        for key in ('thesis_criteria', 'assumptions', 'breakers', 'kpis', 'risks', 'event_date', 'thesis_criteria_status'):
            self.assertNotIn(key, autotrader.REVIEW_CANDIDATE_FIELDS)

    def test_synthesis_prompt_requests_criteria_without_decline_grounds(self):
        prompt = alpha_radar.synthesis_prompt('', [], {'max_position_usd': 500})
        self.assertIn('thesis_criteria', prompt)
        self.assertIn('never decline', prompt)


class LineageEventDateTests(unittest.TestCase):
    def test_lineage_baseline_carries_event_date(self):
        source = (Path(__file__).resolve().parents[1] / 'watchdog/lineage.py').read_text()
        self.assertIn("('thesis', 'catalyst', 'event_date', 'assumptions', 'breakers', 'kpis', 'risks')", source)


class ApprovedBackfillTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        (self.root / 'private').mkdir()
        self.positions = [dict(position_id='p1', candidate_id='c1', dossier_hash='d1', symbol='ZETA')]

    def tearDown(self):
        self.directory.cleanup()

    def write(self, **changes):
        criteria = dict(thesis_criteria.normalize(raw(), RESEARCHED), thesis='Guide raise', catalyst='Deal')
        criteria.pop('thesis_criteria_status')
        row = dict(dict(position_id='p1', candidate_id='c1', dossier_hash='d1', version='backfill-v1',
                        approved=True, approved_at='2026-12-18T10:00:00Z', criteria=criteria), **changes)
        (self.root / 'private/thesis_baseline_overrides.json').write_text(json.dumps([row]))

    def test_approved_backfill_completes_the_position_baseline(self):
        self.write()
        baselines = approved_baselines(self.root, self.positions)
        self.assertEqual(baselines['p1']['status'], 'complete')
        self.assertEqual(baselines['p1']['version'], 'backfill-v1')

    def test_unapproved_or_mismatched_backfill_is_ignored(self):
        for changes in (dict(approved=False), dict(approved='yes'), dict(approved_at=None),
                        dict(dossier_hash='other'), dict(candidate_id='other'), dict(position_id='p9')):
            with self.subTest(changes=changes):
                self.write(**changes)
                self.assertEqual(approved_baselines(self.root, self.positions), {})

    def test_missing_file_means_no_overrides(self):
        self.assertEqual(approved_baselines(self.root, self.positions), {})
