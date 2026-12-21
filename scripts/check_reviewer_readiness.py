"""Pre-open reviewer readiness probe (no evidence, no broker, no ledger writes).

Runs each configured reviewer through the EXACT production reviewer argv
(``autotrader._review_request``) with a fixed health-check prompt, so the
failure classes that silently disabled consensus before (Nous auth expiry,
model ID drift, unsupported CLI flags, rate limits) surface before 09:30 ET
instead of as a day of ``reviewer_unavailable`` blocks.

This proves reviewer reachability only. It is not a review, never sees a
candidate, and never changes whether the autotrader may trade: the autotrader
still fails closed on any unavailable reviewer.

``--scheduled``: silent on pass or on exchange holidays; one sanitized
``SYSTEM_FAILURE reviewer_preflight_failed ...`` line and exit 3 on failure.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
ET = ZoneInfo("America/New_York")
PROBE_PROMPT = ('Health check only. There is no evidence and no task. '
                'Reply with exactly this JSON object and nothing else: {"ok":true}')
SLOTS = (("research_reviewer", "research_model"), ("review_reviewer", "review_model"))
# Same per-attempt bound as production reviews (autotrader._review_via_hermes
# timeout=150) so a slow-but-healthy gateway start is not a false alarm.
ATTEMPT_TIMEOUT_SECONDS = 150
RETRY_DELAY_SECONDS = 30


def _ensure_path() -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


def _default_runner(cmd: list[str], prompt: str, timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def _classify(completed: subprocess.CompletedProcess[str]) -> str:
    import autotrader
    if completed.returncode != 0:
        category = autotrader._stderr_category(completed.stderr or "")
        return "nonzero_exit" if category in ("empty", "other") else category
    try:
        parsed = autotrader._extract_json(completed.stdout or "")
    except ValueError:
        return "bad_response"
    return "ok" if isinstance(parsed, dict) and parsed.get("ok") is True else "bad_response"


def probe_once(provider: str, model: str, runner) -> str:
    import autotrader
    cmd, _ = autotrader._review_request({}, provider, model)
    try:
        completed = runner(cmd, PROBE_PROMPT, ATTEMPT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return "timeout"
    except Exception:
        return "launch_error"
    return _classify(completed)


def _reviewers(cfg) -> list[tuple[str, str, str]] | None:
    rows = []
    for slot, key in SLOTS:
        spec = cfg.get(key) if isinstance(cfg, dict) else None
        provider = spec.get("provider") if isinstance(spec, dict) else None
        model = spec.get("model") if isinstance(spec, dict) else None
        if provider != "nous" or not isinstance(model, str) or not model:
            return None
        rows.append((slot, provider, model))
    return rows


def check(cfg, runner=None, sleep=time.sleep) -> dict | None:
    """Return {slot: outcome}; one retry per failing reviewer only."""
    _ensure_path()
    runner = runner or _default_runner
    reviewers = _reviewers(cfg)
    if reviewers is None:
        return None
    with ThreadPoolExecutor(max_workers=len(reviewers)) as pool:
        first = list(pool.map(lambda r: probe_once(r[1], r[2], runner), reviewers))
    outcomes = {slot: result for (slot, _, _), result in zip(reviewers, first)}
    failing = [r for r in reviewers if outcomes[r[0]] != "ok"]
    if failing:
        sleep(RETRY_DELAY_SECONDS)
        with ThreadPoolExecutor(max_workers=len(failing)) as pool:
            second = list(pool.map(lambda r: probe_once(r[1], r[2], runner), failing))
        outcomes.update({slot: result for (slot, _, _), result in zip(failing, second)})
    return outcomes


def main(argv=None, runner=None, now=None, cfg=None, sleep=time.sleep) -> int:
    argv = sys.argv[1:] if argv is None else argv
    scheduled = "--scheduled" in argv
    _ensure_path()
    import autotrader  # noqa: F401 - import once here, not first inside worker threads
    if scheduled:
        import market_calendar
        today = (now or dt.datetime.now(ET)).astimezone(ET).date()
        if not market_calendar.is_trading_day(today):
            return 0
    if cfg is None:
        try:
            cfg = json.loads((ROOT / "autonomy_config.json").read_text())
        except (OSError, ValueError):
            cfg = None
    outcomes = check(cfg, runner=runner, sleep=sleep)
    if outcomes is None:
        if scheduled:
            print("SYSTEM_FAILURE reviewer_preflight_failed config_invalid")
            return 3
        print(json.dumps({"passed": False, "reason": "config_invalid"}, sort_keys=True))
        return 1
    passed = all(value == "ok" for value in outcomes.values())
    if not scheduled:
        print(json.dumps({"passed": passed, "reviewers": outcomes}, sort_keys=True))
        return 0 if passed else 1
    if passed:
        return 0
    failed = ",".join(f"{slot}_{outcomes[slot]}" for slot, _ in SLOTS if outcomes.get(slot) != "ok")
    print(f"SYSTEM_FAILURE reviewer_preflight_failed {failed}")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
