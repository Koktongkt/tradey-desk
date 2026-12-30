import json
import subprocess
import unittest
from runtime_paths import hermes_cli
from unittest.mock import patch

import market_data


class _PayloadResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def _daily_payload():
    return {
        "status": "OK",
        "results": [
            {"o": 103, "h": 104, "l": 102, "c": 103.5, "v": 50, "t": 1788264000000},
            {"o": 102, "h": 103, "l": 101, "c": 102.5, "v": 100, "t": 1788177600000},
            {"o": 101, "h": 102, "l": 100, "c": 101.5, "v": 300, "t": 1788091200000},
        ],
    }


def _grouped_payload():
    return {
        "status": "OK",
        "results": [
            {"T": "SPY", "c": 770.19, "t": 1788552000000},
            {"T": "SNOW", "c": 337.18, "t": 1788552000000},
        ],
    }


class MarketDataTests(unittest.TestCase):
    def test_massive_json_reads_authenticated_response_and_closes_on_decode_failure(self):
        helper = getattr(market_data, "_massive_json", None)
        self.assertTrue(callable(helper), "missing authenticated HTTP seam")
        from unittest.mock import MagicMock
        for raw, expected in ((b'{"ok":1}', {"ok": 1}), (b'bad', None)):
            with self.subTest(raw=raw), patch("market_data.configured_massive_key", return_value="secret"), patch(
                "market_data.urllib.request.urlopen", return_value=MagicMock()
            ) as open_url, patch("market_data.read_http_response", return_value=raw):
                response = open_url.return_value
                if expected is None:
                    with self.assertRaises(json.JSONDecodeError):
                        helper("https://fixture.example/")
                else:
                    self.assertEqual(helper("https://fixture.example/"), expected)
                self.assertEqual(open_url.call_args.args[0].headers["Authorization"], "Bearer secret")
                response.__exit__.assert_called_once()
        error = OSError('ordinary transport failure')
        with patch('market_data.configured_massive_key', return_value='secret'), patch(
            'market_data.urllib.request.urlopen', side_effect=error
        ), patch('market_data.raise_if_expired_timeout') as classify:
            with self.assertRaises(OSError) as caught:
                helper('https://fixture.example/')
            self.assertIs(caught.exception, error)
            classify.assert_called_once_with(error)

    def test_configured_massive_key_uses_unmasked_hermes_config(self):
        configured = {"MASSIVE_API_KEY": "actual-key"}
        completed = subprocess.CompletedProcess([], 0, json.dumps(configured), "")
        with patch("market_data.subprocess.run", return_value=completed) as run:
            result = market_data.configured_massive_key()

        self.assertEqual(result, "actual-key")
        self.assertEqual(
            run.call_args.args[0],
            [
                hermes_cli(),
                "config",
                "get",
                "--raw",
                "--json",
                "mcp_servers.massive.env",
            ],
        )
        self.assertEqual(
            run.call_args.kwargs,
            {"capture_output": True, "text": True, "timeout": 30},
        )

    def test_synchronized_completed_close_prices_use_one_grouped_response(self):
        with patch("market_data.configured_massive_key", return_value="secret"), patch(
            "market_data.urllib.request.urlopen", return_value=_PayloadResponse(_grouped_payload())
        ) as open_url:
            value = market_data.synchronized_completed_close_prices(
                "SNOW", now_ms=1788609600000
            )

        self.assertEqual(value, {
            "price": 337.18,
            "spy_price": 770.19,
            "market_prices_at": "2026-09-04T20:00:00Z",
            "market_price_feed": "massive_consolidated_completed_daily",
        })
        self.assertEqual(open_url.call_count, 1)
        request = open_url.call_args.args[0]
        self.assertIn("/v2/aggs/grouped/locale/us/market/stocks/2026-09-04", request.full_url)
        self.assertEqual(request.headers["Authorization"], "Bearer secret")
        self.assertNotIn("secret", request.full_url)

    def test_synchronized_prices_use_a_strictly_prior_session_after_close(self):
        prior_session = _PayloadResponse({"status":"OK","results":[
            {"T":"SPY","c":769.1,"t":1788465600000},
            {"T":"SNOW","c":330.2,"t":1788465600000},
        ]})
        with patch("market_data.configured_massive_key", return_value="secret"), patch(
            "market_data.urllib.request.urlopen", return_value=prior_session
        ) as open_url:
            value = market_data.synchronized_completed_close_prices(
                "SNOW", now_ms=1788552000000
            )

        self.assertEqual(open_url.call_count, 1)
        self.assertIn("/2026-09-03", open_url.call_args.args[0].full_url)
        self.assertEqual(value["market_prices_at"], "2026-09-03T20:00:00Z")
        self.assertEqual(value["price"], 330.2)
        self.assertEqual(value["spy_price"], 769.1)

    def test_synchronized_prices_reject_invalid_grouped_responses(self):
        cases = (
            ("wrong_session_date", "OK", 1788465600000),
            ("non_ok_payload_status", "ERROR", 1788552000000),
        )
        for label, status, timestamp in cases:
            with self.subTest(case=label):
                invalid = _PayloadResponse({"status": status, "results": [
                    {"T": "SPY", "c": 999.0, "t": timestamp},
                    {"T": "SNOW", "c": 999.0, "t": timestamp},
                ]})
                prior_session = _PayloadResponse({"status": "OK", "results": [
                    {"T": "SPY", "c": 769.1, "t": 1788465600000},
                    {"T": "SNOW", "c": 330.2, "t": 1788465600000},
                ]})
                with patch("market_data.configured_massive_key", return_value="secret"), patch(
                    "market_data.urllib.request.urlopen", side_effect=[invalid, prior_session]
                ) as open_url:
                    value = market_data.synchronized_completed_close_prices(
                        "SNOW", now_ms=1788609600000
                    )
                self.assertEqual(open_url.call_count, 2)
                self.assertEqual(value["price"], 330.2)
                self.assertEqual(value["spy_price"], 769.1)
                self.assertEqual(value["market_prices_at"], "2026-09-03T20:00:00Z")

    def test_massive_volume_uses_header_and_completed_sessions(self):
        with patch("market_data.configured_massive_key", return_value="secret"), patch(
            "market_data.urllib.request.urlopen", return_value=_PayloadResponse(_daily_payload())
        ) as open_url:
            value = market_data.consolidated_average_volume(
                "AAPL", now_ms=1788267600000
            )
        self.assertEqual(value, 200.0)
        request = open_url.call_args.args[0]
        self.assertEqual(request.headers["Authorization"], "Bearer secret")
        self.assertNotIn("secret", request.full_url)
        self.assertIn("adjusted=true", request.full_url)

    def test_massive_volume_rejects_invalid_symbols_before_network(self):
        with patch("market_data.urllib.request.urlopen") as open_url:
            with self.assertRaises(ValueError):
                market_data.consolidated_average_volume("AAPL/../SPY")
        open_url.assert_not_called()

    def test_massive_daily_bars_are_completed_normalized_and_chronological(self):
        with patch("market_data.configured_massive_key", return_value="secret"), patch(
            "market_data.urllib.request.urlopen", return_value=_PayloadResponse(_daily_payload())
        ):
            bars = market_data.consolidated_daily_bars("AAPL", now_ms=1788267600000)
        self.assertEqual(bars, [
            {"open": 101.0, "high": 102.0, "low": 100.0, "close": 101.5, "volume": 300.0, "timestamp": 1788091200000},
            {"open": 102.0, "high": 103.0, "low": 101.0, "close": 102.5, "volume": 100.0, "timestamp": 1788177600000},
        ])

    def test_unfinished_session_stamped_the_evening_before_is_not_complete(self):
        # Massive's per-ticker bars are stamped 21:00 New York the evening before since 2026-12-07.
        ny = market_data.ZoneInfo("America/New_York")
        at = lambda *parts: int(market_data.dt.datetime(*parts, tzinfo=ny).timestamp() * 1000)
        row = lambda stamp, close: {"o": close, "h": close, "l": close, "c": close, "v": close, "t": stamp}
        payload = {"status": "DELAYED", "results": [
            row(at(2026, 12, 28, 21), 3), row(at(2026, 12, 27, 21), 2), row(at(2026, 12, 4), 1)]}
        with patch("market_data._massive_json", return_value=payload):
            during = market_data.consolidated_daily_bars("SPY", now_ms=at(2026, 12, 29, 11))
            after = market_data.consolidated_daily_bars("SPY", now_ms=at(2026, 12, 29, 16, 20))
            volume = market_data.consolidated_average_volume("SPY", now_ms=at(2026, 12, 29, 11))
        self.assertEqual([bar["close"] for bar in during], [1.0, 2.0])
        self.assertEqual([bar["close"] for bar in after], [1.0, 2.0, 3.0])
        self.assertEqual(volume, 1.5)


if __name__ == "__main__":
    unittest.main()
