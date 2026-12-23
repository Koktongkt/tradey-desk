"""Autotrader end-of-session activity: pure summary, persistence and wording."""
import copy
import tempfile
import unittest
from pathlib import Path

from watchdog import activity
from watchdog.reports import daily_notification, public_summary
from watchdog.store import commit_observation, read_latest_report
from watchdog.types import OperationalSnapshot, RunObservation

FULL = dict(date='2026-12-22', open_at='2026-12-22T09:30:00-05:00', close_at='2026-12-22T16:00:00-05:00')
EARLY = dict(date='2026-12-24', open_at='2026-12-24T09:30:00-05:00', close_at='2026-12-24T13:00:00-05:00')


def run(at, decision='blocked', reason='stale_or_unverified_research', **extra):
    return dict(timestamp=at, mode='autotrader', stage='execution', decision=decision, reason=reason, **extra)


def rejected(at, symbol, reason):
    return dict(timestamp=at, status='rejected', action='BUY', symbol=symbol, reason=reason)


def order(at, status, ref='tradey-1', symbol='ABC', action='BUY', quantity=10):
    return dict(timestamp=at, status=status, action=action, symbol=symbol, quantity=quantity,
                client_order_id=ref, parent_client_order_id=ref)


def fill(at, action, symbol, quantity, exit_reason=None):
    return dict(timestamp=at, status='filled', action=action, symbol=symbol, quantity=quantity, exit_reason=exit_reason)


def snapshot(audit=(), orders=(), trades=(), complete=True):
    return OperationalSnapshot({'decision_audit.jsonl': list(audit), 'order_ledger.jsonl': list(orders),
                                'trade_journal.jsonl': list(trades)}, frozenset(),
                               '2026-12-22T21:15:00+00:00', complete, [])


def text(snap, session=FULL):
    return '\n'.join(activity.render(activity.summarize(snap, session)))


FULL_DAY = [run(f'2026-12-22T{hour}:{minute}:05Z') for hour in range(14, 21) for minute in (18, 38, 58)
            if (hour, minute) != (14, 18)]


class ActivityTests(unittest.TestCase):
    def test_quiet_day_reports_reviews_and_grouped_reasons(self):
        out = text(snapshot(
            [run('2026-12-22T14:18:00Z', 'skipped', 'outside_window'),
             run('2026-12-22T14:58:39Z', reason='model_disagreement'),
             run('2026-12-22T15:38:40Z', reason='consensus_hold'),
             run('2026-12-22T15:58:11Z', 'skipped', 'already_reviewed'),
             run('2026-12-22T16:38:10Z'), run('2026-12-22T16:58:10Z'),
             run('2026-12-22T17:38:19Z', reason='whole_share_unaffordable')],
            [rejected('2026-12-22T14:58:38Z', 'TT', 'model_disagreement'),
             rejected('2026-12-22T15:38:39Z', 'EFOR', 'consensus_hold')]))
        self.assertIn('Autotrader: no trades recorded', out)
        self.assertIn('Bought: none · Sold: none · Waiting to fill: none', out)
        self.assertIn('Reviewed and declined: 2', out)
        self.assertIn('• Reviewers disagreed: TT', out)
        self.assertIn('• Reviewers chose to hold off: EFOR', out)
        self.assertIn('Other runs: 4', out)
        self.assertIn('• No fresh, verified idea: 2', out)
        self.assertIn('• Idea already reviewed: 1', out)
        self.assertIn("• One share didn't fit the size or risk limits: 1", out)

    def test_missing_runs_are_stated_and_pre_open_skip_is_not_a_run(self):
        out = text(snapshot([run('2026-12-22T14:18:00Z', 'skipped', 'outside_window'), run('2026-12-22T14:38:00Z')]))
        self.assertIn('Runs: 1 of 20 recorded — 19 missing', out)

    def test_early_close_expects_eleven_runs(self):
        audit = [run(f'2026-12-24T{hour}:{minute}:05Z') for hour, minute in
                 [(14, 38), (14, 58)] + [(h, m) for h in (15, 16) for m in (18, 38, 58)] + [(17, 18), (17, 38)]]
        self.assertIn('Runs: 10 of 11 recorded — 1 missing', text(snapshot(audit), EARLY))

    def test_no_recorded_runs_is_not_reported_as_a_quiet_day(self):
        out = text(snapshot())
        self.assertIn('Runs: 0 of 20 recorded — 20 missing', out)
        self.assertNotIn('no trades', out)
        self.assertIn('Autotrader: no runs recorded', out)

    def test_only_confirmed_fills_count_and_other_sessions_are_excluded(self):
        out = text(snapshot(
            [run('2026-12-22T14:38:00Z', 'order_placed', None, symbol='ABC')],
            [order('2026-12-22T14:38:00Z', 'placed')],
            [fill('2026-12-21T20:38:44.482155889Z', 'SELL', 'ZETA', 11.0, 'time_stop')]))
        self.assertIn('Bought: none · Sold: none', out)
        self.assertIn('Waiting to fill: ABC (buy, 10 shares)', out)
        self.assertNotIn('ZETA', out)

    def test_fills_show_quantity_and_exit_reason(self):
        out = text(snapshot(
            [run('2026-12-22T14:38:00Z', 'trade_filled', None, symbol='ABC')],
            [order('2026-12-22T14:38:00Z', 'placed'), order('2026-12-22T14:39:00Z', 'filled')],
            [dict(fill('2026-12-22T14:39:00Z', 'BUY', 'ABC', 10.0), client_order_id='tradey-1'),
             fill('2026-12-22T20:38:44.482155889Z', 'SELL', 'ZETA', 11.0, 'time_stop'),
             fill('2026-12-22T19:00:00Z', 'SELL', 'ONE', 1.0, 'protective_stop')]))
        self.assertIn('Autotrader: 1 bought, 2 sold', out)
        self.assertIn('Bought: ABC, 10 shares', out)
        self.assertIn('ZETA, 11 shares, planned holding period ended', out)
        self.assertIn('ONE, 1 share, stop-loss reached', out)
        self.assertIn('Waiting to fill: none', out)

    def test_submitted_exit_waits_until_its_sale_is_confirmed(self):
        audit = [run('2026-12-22T20:38:43Z', 'exit_submitted', 'time_stop', symbol='ZETA')]
        self.assertIn('Waiting to fill: ZETA (sell)', text(snapshot(audit)))
        done = snapshot(audit, trades=[fill('2026-12-22T20:38:44Z', 'SELL', 'ZETA', 11, 'time_stop')])
        self.assertIn('Waiting to fill: none', text(done))

    def test_older_order_still_open_is_waiting_but_terminal_one_is_not(self):
        out = text(snapshot([run('2026-12-22T14:38:00Z')],
                            [order('2026-12-21T19:00:00Z', 'new', 'a', 'OPEN'),
                             order('2026-12-21T19:00:00Z', 'new', 'b', 'GONE'),
                             order('2026-12-22T14:00:00Z', 'rejected', 'b', 'GONE')]))
        self.assertIn('Waiting to fill: OPEN (buy, 10 shares)', out)
        self.assertNotIn('GONE', out)

    def test_failures_and_delayed_exits_are_called_out(self):
        out = text(snapshot([run('2026-12-22T14:38:00Z', 'system_failure', 'exit_stage'),
                             run('2026-12-22T14:58:00Z', 'auth_failure', 'broker_mcp_unavailable'),
                             run('2026-12-22T15:18:00Z', 'exit_deferred', 'exit_quote_unusable', symbol='ZETA')]))
        self.assertIn('• Failed runs: 2', out)
        self.assertIn('• Planned sale delayed: ZETA', out)

    def test_repeated_symbol_shows_the_run_count_so_totals_add_up(self):
        audit = [run(f'2026-12-22T15:{i}:00Z', reason='consensus_hold') for i in (18, 38)]
        out = text(snapshot(audit, [rejected('2026-12-22T15:18:00Z', 'VST', 'consensus_hold')] * 2))
        self.assertIn('Reviewed and declined: 2', out)
        self.assertIn('• Reviewers chose to hold off: VST (2 runs)', out)

    def test_reviewer_outage_is_not_a_decline(self):
        out = text(snapshot([run('2026-12-22T14:38:00Z', reason='reviewer_unavailable')],
                            [rejected('2026-12-22T14:38:00Z', 'ABC', 'reviewer_unavailable')]))
        self.assertIn('Reviewed and declined: none', out)
        self.assertIn('• AI reviewer unavailable: 1', out)

    def test_unknown_reason_is_grouped_and_never_echoed(self):
        out = text(snapshot([run('2026-12-22T14:38:00Z', reason='SECRET https://x.test')]))
        self.assertIn('• Other safety check: 1', out)
        self.assertNotIn('SECRET', out)

    def test_incomplete_or_malformed_records_are_unavailable_not_quiet(self):
        bad = [snapshot([run('2026-12-22T14:38:00Z')], complete=False), snapshot([run('not-a-time')]),
               snapshot(trades=[fill('2026-12-22T14:39:00Z', 'BUY', 'SECRET VALUE', 10)]),
               snapshot(trades=[fill('2026-12-22T14:39:00Z', 'BUY', 'ABC', 'nan')])]
        for snap in bad:
            self.assertEqual('Autotrader activity unavailable — saved records could not be verified.', text(snap))
        self.assertIn('unavailable', text(snapshot([run('2026-12-22T14:38:00Z')]), None))

    def test_expected_runs_follow_the_versioned_schedule(self):
        from watchdog.cli import CHECKOUT
        self.assertEqual((CHECKOUT / 'cron/autotrader.schedule').read_text().strip(), activity.AUTOTRADER_CRON)

    def test_fill_missing_from_the_trade_journal_is_unavailable_not_no_trades(self):
        snap = snapshot([run('2026-12-22T14:38:00Z')], [order('2026-12-22T14:39:00Z', 'filled')])
        self.assertIn('unavailable', text(snap))
        row = fill('2026-12-22T14:39:00Z', 'BUY', 'ABC', 10)
        del row['status']
        self.assertIn('unavailable', text(snapshot([run('2026-12-22T14:38:00Z')], trades=[row])))

    def test_each_filled_order_needs_its_own_journal_entry(self):
        audit = [run('2026-12-22T14:38:00Z')]
        orders = [order('2026-12-22T14:39:00Z', 'filled', ref) for ref in ('a', 'b')]
        one = dict(fill('2026-12-22T14:39:00Z', 'BUY', 'ABC', 10), client_order_id='a')
        self.assertIn('unavailable', text(snapshot(audit, orders, [one])))
        self.assertIn('Bought: ABC, 20 shares', text(snapshot(audit, orders, [one, dict(one, client_order_id='b')])))

    def test_audited_buy_fill_without_any_record_is_unavailable(self):
        audit = [run('2026-12-22T14:38:00Z', 'trade_filled', None, action='BUY', symbol='ABC')]
        self.assertIn('unavailable', text(snapshot(audit)))

    def test_open_order_without_an_identity_is_unavailable(self):
        row = order('2026-12-22T14:38:00Z', 'placed')
        del row['client_order_id']
        self.assertIn('unavailable', text(snapshot([run('2026-12-22T14:38:00Z')], [row])))

    def test_unrelated_sale_minutes_before_does_not_hide_a_submitted_exit(self):
        audit = [run('2026-12-22T20:38:43Z', 'exit_submitted', 'time_stop', symbol='ABC')]
        stop = fill('2026-12-22T20:35:00Z', 'SELL', 'ABC', 5, 'protective_stop')
        self.assertIn('Waiting to fill: ABC (sell)', text(snapshot(audit, trades=[stop])))

    def test_missing_runs_soften_the_no_trades_headline(self):
        self.assertIn('Autotrader: no trades recorded', text(snapshot([run('2026-12-22T14:38:00Z')])))
        self.assertIn('Autotrader: no trades today', text(snapshot(FULL_DAY)))

    def test_journaled_fill_is_not_also_waiting_but_a_partial_fill_is(self):
        placed = [order('2026-12-22T14:38:00Z', 'placed')]
        def bought(quantity):
            return [dict(fill('2026-12-22T14:39:00Z', 'BUY', 'ABC', quantity), client_order_id='tradey-1')]
        self.assertIn('Waiting to fill: none', text(snapshot(FULL_DAY, placed, bought(10))))
        self.assertIn('Waiting to fill: ABC (buy, 10 shares)', text(snapshot(FULL_DAY, placed, bought(4))))

    def test_retry_in_one_slot_cannot_hide_a_missed_slot(self):
        out = text(snapshot([run('2026-12-22T14:38:10Z'), run('2026-12-22T14:39:30Z')]))
        self.assertIn('Runs: 1 of 20 recorded — 19 missing (plus 1 extra run)', out)
        self.assertIn('Other runs: 2', out)

    def test_earlier_sale_does_not_hide_a_later_unconfirmed_exit(self):
        audit = [run('2026-12-22T20:38:43Z', 'exit_submitted', 'time_stop', symbol='ABC')]
        early = fill('2026-12-22T15:00:00Z', 'SELL', 'ABC', 5, 'take_profit')
        self.assertIn('Waiting to fill: ABC (sell)', text(snapshot(audit, trades=[early])))
        just_before = fill('2026-12-22T20:38:40Z', 'SELL', 'ABC', 5, 'time_stop')
        self.assertIn('Waiting to fill: none', text(snapshot(audit, trades=[early, just_before])))

    def test_order_without_broker_confirmation_is_labelled(self):
        for status in ('submission_started', 'submission_unknown'):
            out = text(snapshot([run('2026-12-22T14:38:00Z')], [order('2026-12-22T14:38:00Z', status)]))
            self.assertIn('Waiting to fill: ABC (buy, 10 shares, not confirmed by broker)', out)

    def test_every_counted_run_appears_exactly_once(self):
        decisions = [('blocked', 'model_disagreement'), ('blocked', 'liquidity_failed,spread_too_wide'),
                     ('order_placed', None), ('exit_submitted', 'time_stop'), ('completed', None), ('failed', None)]
        value = activity.summarize(snapshot([run(f'2026-12-22T15:{i:02}:00Z', d, r, symbol='ABC')
                                             for i, (d, r) in enumerate(decisions)]), FULL)
        self.assertEqual(6, value['runs'])
        self.assertEqual(6, sum(row['count'] for row in value['declined'] + value['other']))


class ActivityReportTests(unittest.TestCase):
    def observation(self, value):
        return RunObservation('daily:2026-12-22', '2026-12-22', 'daily', [],
                              dict(autotrader_activity=value), {}, [],
                              dict(status='incomplete', captured_at='2026-12-22T21:15:00Z'), [])

    def stored(self, value):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'test_artifacts/private/watchdog/monitoring.sqlite3'
            commit_observation(db, self.observation(value))
            return read_latest_report(db, 'daily')

    def test_activity_survives_storage_and_leads_after_positions(self):
        value = activity.summarize(snapshot([run('2026-12-22T14:38:00Z')]), FULL)
        lines = daily_notification(self.stored(value)).split('\n')
        self.assertTrue(lines[1].startswith('Open positions:'))
        self.assertEqual('Autotrader: no trades recorded', lines[3])
        self.assertIn('Runs: 1 of 20 recorded — 19 missing', lines)
        self.assertTrue(any(line.startswith('Developments:') for line in lines))

    def test_storage_drops_unapproved_fields_and_public_view_omits_activity(self):
        value = activity.summarize(snapshot([run('2026-12-22T14:38:00Z')]), FULL)
        dirty = copy.deepcopy(value)
        dirty['client_order_id'] = 'SECRET'
        dirty['other'][0]['raw'] = 'SECRET'
        report = self.stored(dirty)
        self.assertNotIn('SECRET', str(report))
        self.assertEqual(value, report['portfolio']['autotrader_activity'])
        self.assertNotIn('autotrader', str(public_summary(report)).lower())

    def test_report_without_activity_says_unavailable(self):
        self.assertIn('Autotrader activity unavailable', daily_notification(self.stored(None)))

    def test_text_failure_cannot_escape_into_the_safety_alert_transaction(self):
        from unittest.mock import patch
        value = activity.summarize(snapshot([run('2026-12-22T14:38:00Z')]), FULL)
        with patch('watchdog.activity._detail', side_effect=RuntimeError('boom')):
            self.assertIn('Autotrader activity unavailable', daily_notification(self.stored(value)))

    def test_closing_line_does_not_deny_the_trades_listed_above_it(self):
        out = daily_notification(self.stored(None))
        self.assertNotIn('no trading action taken', out)
        self.assertTrue(out.endswith('This watchdog only monitors; it never places trades.'))


if __name__ == '__main__':
    unittest.main()
