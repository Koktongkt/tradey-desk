"""SEC-backed thesis sources for every listed ticker (user-approved standard).

- SEC coverage resolves any ticker's CIK from SEC's machine-published
  company_tickers.json (hand profiles remain overrides).
- Earnings coverage is proven by the latest SEC results filing (8-K Item 2.02)
  with its exact acceptance timestamp; the next report date is not required.
- Issuer RSS is supplemental: used where a profile exists, never required.
"""
import json
import sys
import time
import unittest
from unittest import mock

from watchdog import source_worker
from test_watchdog_thesis import MonitorTests

NOW = '2026-12-18T21:15:00Z'
TICKERS = json.dumps({'0': {'cik_str': 1851003, 'ticker': 'ZETA', 'title': 'Zeta Global'},
                      '1': {'cik_str': 1067983, 'ticker': 'BRK-B', 'title': 'Berkshire Hathaway'}})
ZETA_ROWS = [('0001851003-26-000050', '8-K', '2026-12-02T21:05:00.000Z', '1.01,7.01,9.01'),
             ('0001851003-26-000040', '10-Q', '2026-11-10T20:00:00.000Z', ''),
             ('0001851003-26-000039', '8-K', '2026-11-09T21:05:17.000Z', '2.02,9.01')]
ZETA_LISTING = 'https://data.sec.gov/submissions/CIK0001851003.json'


def submissions(ticker, rows):
    return json.dumps({'tickers': [ticker], 'filings': {'recent': {
        'accessionNumber': [r[0] for r in rows], 'form': [r[1] for r in rows],
        'acceptanceDateTime': [r[2] for r in rows], 'primaryDocument': ['doc.htm'] * len(rows),
        'reportDate': ['2026-09-30'] * len(rows), 'items': [r[3] for r in rows]}}})


def router(rows=ZETA_ROWS, brk_rows=None):
    def fetch(url, hosts):
        if url == 'https://www.sec.gov/files/company_tickers.json':
            assert hosts == {'www.sec.gov'}
            return TICKERS
        if url == ZETA_LISTING:
            return submissions('ZETA', rows)
        if url == 'https://data.sec.gov/submissions/CIK0001067983.json':
            return submissions('BRK-B', brk_rows or [('0001067983-26-000001', '10-Q', '2026-11-03T12:00:00Z', '')])
        raise AssertionError('unexpected fetch ' + url)
    return fetch


def discover(symbol='ZETA', since='2026-11-01T00:00:00Z', **kwargs):
    with mock.patch('watchdog.source_worker.fetch', side_effect=router(**kwargs)) as fetch:
        result = source_worker.discover(dict(symbol=symbol, now=NOW, source_priority=['sec', 'issuer', 'earnings'],
                                             since={s: since for s in ('sec', 'issuer', 'earnings')}))
    return result['sources'], fetch


class SecSourceWorkerTests(unittest.TestCase):
    def test_unprofiled_symbol_gets_sec_and_earnings_coverage(self):
        sources, _ = discover()
        self.assertEqual(sources['sec']['status'], 'complete')
        self.assertEqual(sources['sec']['coverage_url'], ZETA_LISTING)
        # Results filings belong to the earnings source, never listed twice.
        self.assertEqual(sources['sec']['urls'], [ZETA_LISTING + '#0001851003-26-000050', ZETA_LISTING + '#0001851003-26-000040'])
        self.assertEqual(sources['earnings']['status'], 'complete')
        self.assertEqual(sources['earnings']['urls'], [ZETA_LISTING + '#0001851003-26-000039'])
        self.assertEqual(sources['earnings']['previous_report_at'], '2026-11-09T21:05:17+00:00')
        self.assertEqual(sources['earnings']['next_report_status'], 'not_required')
        self.assertEqual(sources['issuer'], dict(status='gap', reason='source_profile_missing'))

    def test_earnings_complete_with_no_new_results_filing_since_cutoff(self):
        sources, _ = discover(since='2026-12-01T00:00:00Z')
        self.assertEqual(sources['earnings']['status'], 'complete')
        self.assertEqual(sources['earnings']['urls'], [])
        self.assertEqual(sources['earnings']['previous_report_at'], '2026-11-09T21:05:17+00:00')

    def test_no_results_filing_is_an_earnings_gap(self):
        sources, _ = discover(rows=[r for r in ZETA_ROWS if '2.02' not in r[3]])
        self.assertEqual(sources['earnings'], dict(status='gap', reason='earnings_report_filing_missing'))
        self.assertEqual(sources['sec']['status'], 'complete')

    def test_future_results_filing_is_rejected(self):
        future = [('0001851003-26-000099', '8-K', '2026-12-19T21:05:00Z', '2.02')] + ZETA_ROWS
        sources, _ = discover(rows=future)
        self.assertEqual(sources['earnings'], dict(status='gap', reason='source_future_timestamp'))

    def test_class_share_symbol_uses_sec_dash_form(self):
        sources, _ = discover(symbol='BRK.B')
        self.assertEqual(sources['sec']['status'], 'complete')
        self.assertEqual(sources['sec']['coverage_url'], 'https://data.sec.gov/submissions/CIK0001067983.json')

    def test_malformed_symbol_fails_without_network(self):
        for symbol in ('UNKNOWN', 'zeta', 'AB$', '', 'TOOLONG.XYZ'):
            with self.subTest(symbol=symbol):
                sources, fetch = discover(symbol=symbol)
                fetch.assert_not_called()
                self.assertTrue(all(row == dict(status='gap', reason='source_profile_missing') for row in sources.values()))

    def test_symbol_absent_from_sec_list_is_a_profile_gap(self):
        sources, _ = discover(symbol='ZZZZ')
        self.assertEqual(sources['sec'], dict(status='gap', reason='source_profile_missing'))
        self.assertEqual(sources['earnings'], dict(status='gap', reason='source_profile_missing'))

    def test_earnings_receipt_is_previous_report_with_exact_acceptance(self):
        url = ZETA_LISTING + '#0001851003-26-000039'
        with mock.patch('watchdog.source_worker.fetch', side_effect=router()):
            receipt = source_worker.retrieve(dict(symbol='ZETA', source='earnings', url=url, now=NOW))['receipt']
        self.assertEqual(receipt['kind'], 'previous_earnings')
        self.assertEqual(receipt['source'], 'earnings')
        self.assertEqual(receipt['url'], url)
        self.assertEqual(receipt['fingerprint'], 'sec:0001851003-26-000039')
        self.assertEqual(receipt['event_at'], '2026-11-09T21:05:17+00:00')
        self.assertIn('Item 2.02', receipt['fact'])

    def test_results_filing_is_not_retrievable_as_sec_source(self):
        with mock.patch('watchdog.source_worker.fetch', side_effect=router()), self.assertRaises(ValueError):
            source_worker.retrieve(dict(symbol='ZETA', source='sec', url=ZETA_LISTING + '#0001851003-26-000039', now=NOW))


ECHO_RETRIEVE = ('import json,sys; r=json.load(sys.stdin); print(json.dumps({"receipt": dict(fingerprint="f:"+r["url"], '
                 'source=r["source"], url=r["url"], primary=True, published_at="2026-10-07T20:00:00Z", '
                 'event_at="2026-10-07T20:00:00Z", retrieved_at=r["now"], date_verified=True, fact="Filing", '
                 'metrics={}, kind="fundamental")}))')


class RequiredSourceTests(unittest.TestCase):
    setUp, adapters, positions, monitor = MonitorTests.setUp, MonitorTests.adapters, MonitorTests.positions, MonitorTests.monitor

    def discovery(self, issuer=None, earnings=None, sec_urls=(), earnings_urls=()):
        checked = '2026-10-08T00:00:00Z'
        def complete(urls):
            return dict(status='complete', checked_through=checked, coverage_url='https://data.sec.gov/list', urls=list(urls))
        return {'sources': dict(sec=complete(sec_urls), earnings=earnings or complete(earnings_urls),
                                issuer=issuer or dict(status='gap', reason='source_profile_missing'))}

    def test_required_sources_are_sec_and_earnings(self):
        self.assertEqual(self.thesis.REQUIRED_SOURCES, ('sec', 'earnings'))

    def test_issuer_gap_does_not_block_coverage(self):
        row = self.monitor(adapters=self.adapters(discovery=self.discovery()))[0]
        self.assertEqual(row['coverage_status'], 'complete')
        self.assertEqual(row['coverage']['issuer']['reason'], 'source_profile_missing')
        self.assertNotIn('source_coverage_incomplete', row['reasons'])

    def test_earnings_gap_still_blocks_coverage(self):
        gap = dict(status='gap', reason='earnings_report_filing_missing')
        row = self.monitor(adapters=self.adapters(discovery=self.discovery(earnings=gap)))[0]
        self.assertEqual(row['coverage_status'], 'coverage_incomplete')
        self.assertEqual(row['coverage']['earnings']['reason'], 'earnings_report_filing_missing')

    def test_required_sources_claim_the_url_budget_first(self):
        issuer = dict(status='complete', checked_through='2026-10-08T00:00:00Z', coverage_url='https://ir.example/list',
                      urls=['https://ir.example/1', 'https://ir.example/2', 'https://ir.example/3'])
        adapters = self.adapters(discovery=self.discovery(issuer=issuer, sec_urls=['https://data.sec.gov/list#a'],
                                                          earnings_urls=['https://data.sec.gov/list#b']),
                                 output={'classifications': [{'events': []}]})
        adapters['retrieve'] = self.thesis.JSONCommand([sys.executable, '-I', '-c', ECHO_RETRIEVE])
        row = self.monitor(adapters=adapters, deadline=time.monotonic() + 30)[0]
        self.assertEqual(row['coverage']['sec']['status'], 'complete')
        self.assertEqual(row['coverage']['earnings']['status'], 'complete')
        self.assertEqual(row['coverage']['issuer']['reason'], 'url_budget_exhausted')
