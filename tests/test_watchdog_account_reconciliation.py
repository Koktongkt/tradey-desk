"""Whole-account reconciliation evidence for an inception sleeve that IS the account.

When the $10,000 sleeve is the entire paper account (one pre-inception funding
journal, no preexisting holdings), two independent broker endpoints must agree
exactly: account cash equals the funding plus every activity, and per-symbol
replayed fills equal broker positions. Only then may accounting treat the
activity sweep as complete history, book untickered fees at sleeve level, and
accept sub-cent order-average rounding. Any disagreement keeps the gaps.
"""
import unittest
from copy import deepcopy
from decimal import Decimal as D

from watchdog import accounting
from watchdog.lineage import build_lineage
from watchdog.types import OperationalSnapshot
from test_watchdog_accounting import END, START, fixture, rounded_fixture

GAPS = ('executions_coverage_unknown', 'fees_coverage_unknown', 'distribution_coverage_unknown',
        'corporate_actions_coverage_unknown')


def prov(row):
    row['provenance'] = {k: 'get_account_activities.' + k for k in row}
    return row


def funding(amount=D(10000), created='2026-10-01T19:00:00+00:00', ident='fund'):
    return prov(dict(id=ident, activity_type='JNLC', date=created[:10], net_amount=amount, created_at=created))


def fee(amount=D('-0.01'), day='2026-10-05', ident='fee1'):
    return prov(dict(id=ident, activity_type='FEE', date=day, net_amount=amount, created_at=day + 'T23:00:00+00:00'))


def dividend(symbol='AAA', amount=D('1.00'), day='2026-10-04', ident='div1'):
    return prov(dict(id=ident, activity_type='DIV', symbol=symbol, date=day, net_amount=amount,
                     created_at=day + 'T18:00:00+00:00'))


def baseline() -> dict:
    result = accounting.inception_baseline(dict(captured_at=START, broker_mode='paper', preexisting_symbols=[]))
    assert result is not None
    return result


def whole_account(cash=D('9910')):
    """fixture(): buy 2@100, sell 1@110, hold 1 AAA marked 105 -> cash 9910."""
    lineage, broker, _ = fixture()
    broker.activities.append(funding())
    broker.account['cash'] = cash
    return lineage, broker


class WholeAccountCoverageTests(unittest.TestCase):
    def test_exact_reconciliation_completes_strategy_accounting(self):
        lineage, broker = whole_account()
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['coverage']['status'], 'complete')
        self.assertEqual(result['marked_equity'], D('10015'))
        self.assertEqual(result['realized_pnl'], D(10))

    def test_one_cent_cash_mismatch_keeps_history_unknown(self):
        lineage, broker = whole_account(cash=D('9910.01'))
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        for gap in GAPS:
            self.assertIn(gap, result['reasons'])
        self.assertIsNone(result['marked_equity'])

    def test_extra_funding_is_not_a_whole_account_sleeve(self):
        lineage, broker = whole_account(cash=D('10410'))
        broker.activities.append(funding(D(500), '2026-10-03T12:00:00+00:00', 'fund2'))
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('executions_coverage_unknown', result['reasons'])

    def test_funding_after_inception_is_not_proof(self):
        lineage, broker = whole_account()
        broker.activities[-1] = funding(created='2026-10-02T12:00:00+00:00')
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('executions_coverage_unknown', result['reasons'])

    def test_unreplayed_broker_holding_keeps_history_unknown(self):
        lineage, broker = whole_account()
        broker.positions.append(dict(symbol='LEG', qty=D(1), current_price=D(5), market_value=D(5),
                                     provenance=deepcopy(broker.positions[0]['provenance'])))
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('executions_coverage_unknown', result['reasons'])

    def test_corporate_action_activity_keeps_history_unknown(self):
        lineage, broker = whole_account()
        broker.activities.append(prov(dict(id='split', activity_type='SPLIT', symbol='AAA', date='2026-10-04',
                                           qty=D(0), created_at='2026-10-04T12:00:00+00:00')))
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('corporate_actions_coverage_unknown', result['reasons'])

    def test_incomplete_activity_sweep_is_not_proof(self):
        lineage, broker = whole_account()
        broker.coverage['activities'] = 'unknown'
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('executions_coverage_unknown', result['reasons'])

    def test_prospective_or_missing_baseline_never_reconciles(self):
        lineage, broker = whole_account()
        result = accounting.account_strategy(lineage, broker, {}, [])
        self.assertIn('baseline_invalid', result['reasons'])
        self.assertIn('executions_coverage_unknown', result['reasons'])

    def test_supplied_inventory_is_not_overridden(self):
        lineage, broker = whole_account(cash=D('9910.01'))
        supplied = dict(baseline(), coverage={k: dict(start=START, end=END, provenance='verified_history_inventory')
                                              for k in ('executions', 'fees', 'distribution', 'corporate_actions')})
        result = accounting.account_strategy(lineage, broker, supplied, [])
        for gap in GAPS:
            self.assertNotIn(gap, result['reasons'])


class SleeveAdjustmentTests(unittest.TestCase):
    def test_untickered_fee_is_a_sleeve_cost_when_reconciled(self):
        lineage, broker = whole_account(cash=D('9909.99'))
        broker.activities.append(fee())
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['costs'], D('0.01'))
        self.assertEqual(result['marked_equity'], D('10014.99'))

    def test_untickered_fee_stays_unallocated_without_reconciliation(self):
        lineage, broker = whole_account(cash=D('9909.98'))
        broker.activities.append(fee())
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('adjustment_allocation_unknown', result['reasons'])

    def test_dividend_goes_to_the_unique_holding_position(self):
        lineage, broker = whole_account(cash=D('9911'))
        broker.activities.append(dividend())
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['distributions'], D('1.00'))
        self.assertEqual(result['marked_equity'], D('10016'))

    def test_dividend_before_any_holding_is_not_allocated(self):
        lineage, broker = whole_account(cash=D('9911'))
        broker.activities.append(dividend(day='2026-10-02'))
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('adjustment_allocation_unknown', result['reasons'])

    def test_dividend_for_ambiguous_symbol_is_not_allocated(self):
        lineage, broker = whole_account(cash=D('9911'))
        other = deepcopy(lineage.positions[0])
        other.update(position_id='idea2', fills=[], remaining_quantity=D(0), fill_observations=[])
        lineage.positions.append(other)
        broker.activities.append(dividend())
        result = accounting.account_strategy(lineage, broker, baseline(), [])
        self.assertIn('adjustment_allocation_unknown', result['reasons'])


class CentToleranceTests(unittest.TestCase):
    def reconciled_rounded(self, cash=D('9808')):
        """rounded_fixture(): buys 1@100 + 2@101, sell 1@110 -> cash 9808, hold 2."""
        lineage, broker, supplied = rounded_fixture()
        supplied.pop('average_price_precision')
        broker.activities.append(funding())
        broker.account['cash'] = cash
        return lineage, broker, dict(baseline(), average_price_precision={})

    def test_sub_cent_average_rounding_accepted_when_reconciled(self):
        lineage, broker, base = self.reconciled_rounded()
        result = accounting.account_strategy(lineage, broker, base, [])
        self.assertNotIn('execution_precision_unknown', result['reasons'])
        self.assertNotIn('execution_totals_discrepancy', result['reasons'])
        self.assertEqual(result['coverage']['status'], 'complete')

    def test_sub_cent_rounding_stays_unknown_without_reconciliation(self):
        lineage, broker, base = self.reconciled_rounded(cash=D('9808.01'))
        result = accounting.account_strategy(lineage, broker, base, [])
        self.assertIn('execution_precision_unknown', result['reasons'])

    def test_cent_or_larger_gap_is_never_tolerated(self):
        lineage, broker, base = self.reconciled_rounded()
        broker.orders[0]['filled_avg_price'] = D('100.67')
        for position in lineage.positions:
            for observation in position['fill_observations']:
                if observation['broker_order_id'] == 'entry':
                    observation['cumulative_notional'] = D('302.01')
        result = accounting.account_strategy(lineage, broker, base, [])
        self.assertIn('execution_precision_unknown', result['reasons'])
        self.assertNotEqual(result['coverage']['status'], 'complete')


class LegacyJournalLineageTests(unittest.TestCase):
    def snapshot(self, journal):
        _, broker, _ = rounded_fixture()
        op = OperationalSnapshot({'candidates.jsonl': [dict(candidate_id='idea', dossier_hash='dossier', symbol='AAA')],
              'private/reviews.jsonl': [dict(dossier_hash='dossier', proposal_hash='proposal', evidence_id='evidence')],
              'private/order_intents.jsonl': [dict(client_order_id='parent', plan=dict(action='BUY', symbol='AAA', proposal_hash='proposal', stop='90'))],
              'trade_journal.jsonl': journal}, frozenset(), END, True, [])
        return build_lineage(op, broker)

    def legacy(self, **overrides):
        return dict(dict(timestamp='2026-10-03T15:00:05Z', symbol='AAA', action='BUY', status='filled', quantity=3.0), **overrides)

    def test_tokenless_entry_row_matching_one_position_is_attributed(self):
        lineage = self.snapshot([self.legacy()])
        self.assertEqual(lineage.coverage['unattributed_journal_rows'], 0)
        self.assertEqual(lineage.coverage['status'], 'complete')

    def test_tokenless_row_with_wrong_quantity_stays_unattributed(self):
        self.assertEqual(self.snapshot([self.legacy(quantity=2.0)]).coverage['unattributed_journal_rows'], 1)

    def test_tokenless_row_before_last_buy_fill_stays_unattributed(self):
        self.assertEqual(self.snapshot([self.legacy(timestamp='2026-10-03T14:59:00Z')]).coverage['unattributed_journal_rows'], 1)

    def test_tokenless_row_on_another_session_date_stays_unattributed(self):
        self.assertEqual(self.snapshot([self.legacy(timestamp='2026-10-05T15:00:05Z')]).coverage['unattributed_journal_rows'], 1)

    def test_tokenless_row_for_unknown_symbol_stays_unattributed(self):
        self.assertEqual(self.snapshot([self.legacy(symbol='ZZZ')]).coverage['unattributed_journal_rows'], 1)

    def test_two_tokenless_rows_cannot_claim_one_position(self):
        self.assertEqual(self.snapshot([self.legacy(), self.legacy(timestamp='2026-10-03T15:01:00Z')]).coverage['unattributed_journal_rows'], 2)

    def test_tokenless_sell_row_is_not_matched_as_an_entry(self):
        self.assertEqual(self.snapshot([self.legacy(action='SELL')]).coverage['unattributed_journal_rows'], 1)


def account_ready(cash=D('9910'), equity=D('10015')):
    lineage, broker = whole_account(cash)
    broker.account['equity'] = equity
    return lineage, broker


class InceptionAccountBaselineTests(unittest.TestCase):
    def test_pre_inception_funding_is_the_opening_equity(self):
        _, broker = account_ready()
        account = accounting.inception_account_baseline(baseline(), broker)
        self.assertEqual(account['at'], baseline()['at'])
        self.assertEqual(account['equity'], '10000')
        self.assertEqual(account['included_flows'], ['fund'])
        self.assertTrue(account['version'].startswith('account-'))
        self.assertTrue(account['provenance'])

    def test_no_pre_inception_funding_yields_no_baseline(self):
        _, broker = account_ready()
        broker.activities[-1] = funding(created='2026-10-02T12:00:00+00:00')
        self.assertIsNone(accounting.inception_account_baseline(baseline(), broker))

    def test_trading_before_inception_yields_no_baseline(self):
        _, broker = account_ready()
        broker.activities[0]['transaction_time'] = '2026-10-01T15:00:00+00:00'
        self.assertIsNone(accounting.inception_account_baseline(baseline(), broker))

    def test_sweep_not_enclosing_inception_yields_no_baseline(self):
        _, broker = account_ready()
        broker.coverage['interval'] = dict(start='2026-10-01T21:00:00+00:00', end='2026-10-07T00:00:00+00:00')
        self.assertIsNone(accounting.inception_account_baseline(baseline(), broker))

    def test_missing_strategy_baseline_yields_no_baseline(self):
        _, broker = account_ready()
        self.assertIsNone(accounting.inception_account_baseline(None, broker))


class AccountOverviewTests(unittest.TestCase):
    def overview(self, broker, prior=()):
        return accounting.account_overview(broker, list(prior), accounting.inception_account_baseline(baseline(), broker))

    def test_reconciled_account_completes_with_flow_adjusted_return(self):
        _, broker = account_ready()
        result = self.overview(broker)
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['coverage']['status'], 'complete')
        self.assertEqual(result['net_external_flows'], D(0))
        self.assertEqual(result['return'], D('0.0015'))

    def test_cash_mismatch_keeps_flows_unknown(self):
        _, broker = account_ready()
        baseline_row = accounting.inception_account_baseline(baseline(), broker)
        broker.account['cash'] = D('9910.01')
        result = accounting.account_overview(broker, [], baseline_row)
        self.assertIn('account_cashflows_unknown', result['reasons'])
        self.assertIsNone(result['return'])

    def test_later_deposit_needs_a_date_basis(self):
        _, broker = account_ready(cash=D('10410'), equity=D('10515'))
        baseline_row = accounting.inception_account_baseline(baseline(), broker)
        broker.activities.append(prov(dict(id='dep', activity_type='CSD', date='2026-10-03', net_amount=D(500),
                                           created_at='2026-10-03T12:00:00+00:00')))
        result = accounting.account_overview(broker, [], baseline_row)
        self.assertIn('account_flow_date_basis_unknown', result['reasons'])

    def test_unclassified_post_inception_journal_fails_closed(self):
        _, broker = account_ready(cash=D('10410'), equity=D('10515'))
        baseline_row = accounting.inception_account_baseline(baseline(), broker)
        broker.activities.append(funding(D(500), '2026-10-03T12:00:00+00:00', 'jnl2'))
        result = accounting.account_overview(broker, [], baseline_row)
        self.assertNotEqual(result['coverage']['status'], 'complete')

    def test_without_baseline_stays_unknown(self):
        _, broker = account_ready()
        result = accounting.account_overview(broker, [])
        self.assertIn('account_baseline_unknown', result['reasons'])

    def test_prior_account_snapshots_build_the_curve(self):
        _, broker = account_ready()
        first = self.overview(broker)
        later = deepcopy(broker)
        later.captured_at = '2026-10-06T21:00:00+00:00'
        later.coverage['interval'] = dict(start='2026-09-30T00:00:00+00:00', end='2026-10-07T00:00:00+00:00')
        result = self.overview(later, [first])
        self.assertEqual(result['coverage']['valid_mark_samples'], 3)
