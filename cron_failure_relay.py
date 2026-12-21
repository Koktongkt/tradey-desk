"""Scheduled-job failure relay for Tradey cron entrypoints.

Hermes (since 364f658) replaces the stdout of any no-agent script job that exits
non-zero with fixed generic copy ("did not finish successfully. No model was
invoked"), so Tradey's typed BLOCKER/SYSTEM_FAILURE line never reaches the user.

This wrapper runs the real entrypoint unchanged, passes its stdout through
verbatim (success deliveries and the Hermes run record are unaffected) and
preserves its exit code (failure status, streaks and audits are unaffected).
On a non-zero exit it sends ONE sanitized line via Hermes' supported
``hermes send`` CLI. The Hermes jobs carry ``failure_deliver: local`` so the
generic notice is not sent twice.

Only a strict typed event line, or one of a few fixed watchdog sentences, is
ever forwarded. Anything else is withheld and replaced with
``SYSTEM_FAILURE unrecognized_output``; the raw text stays in the local run
record (``hermes cron runs <job_id>``). A strict ``DETAIL`` second line from
run_cycle (reason codes / crash class+frame / timeout) may be rendered too.

Pushes are tiered by ``alert_policy``: safety gates working as designed are
not pushed, transient research hiccups push only when they persist, and
everything else (including unknown codes) pushes with a plain-English
explanation. Exit codes and run records are never changed by tiering.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Callable, TextIO

import alert_policy

DESK_ROOT = Path(__file__).resolve().parent
DEFAULT_AUDIT_PATH = DESK_ROOT / "decision_audit.jsonl"

# key -> (Hermes job id, alert label)
JOBS: dict[str, tuple[str, str]] = {
    "premarket": ("e0461bb82620", "Tradey premarket scan"),
    "radar": ("6c847cc3fb50", "Tradey Alpha Radar"),
    "autotrader": ("f6c60b34cd5c", "Tradey autotrader"),
    "postclose": ("192a50c944f4", "Tradey post-close review"),
    "dashboard_mcp": ("c95f73d0422f", "Tradey dashboard deploy"),
    "reconcile": ("7e5a16664f77", "Tradey reconciliation"),
    "url_safety": ("8793a5b0d36f", "Tradey URL-safety check"),
    "reviewer_preflight": ("9a7afefdaa2c", "Tradey reviewer preflight"),
    "gate_patterns": ("b65abea51a90", "Tradey weekly gate check"),
    "watchdog_mechanical": ("0e253ac0f988", "Tradey watchdog (mechanical)"),
    "watchdog_daily": ("3682feeaa974", "Tradey watchdog (daily)"),
}
# Comma-separated `hermes send` targets. Phone push first; Telegram kept during the
# side-by-side cutover and removed once push delivery is proven.
DEFAULT_TARGET = "push,telegram:242847883"
MAX_LINE = 300
_TOKEN = r"[a-z][a-z0-9_]{0,63}"
EVENT_RE = re.compile(rf"(BLOCKER|AUTH_FAILURE|SYSTEM_FAILURE) {_TOKEN}(?:[:, ]{_TOKEN}){{0,15}}")
KINDS = {"BLOCKER": "blocked by a safety rule", "SYSTEM_FAILURE": "system failure",
         "AUTH_FAILURE": "authentication failure"}
WATCHDOG_LINES = frozenset({
    "Watchdog mechanical interrupted/deadline exceeded; observation and delivery unverified.",
    "Watchdog daily interrupted/deadline exceeded; observation and delivery unverified.",
    "Watchdog scheduled action rejected.",
    "Watchdog request rejected; no verified observation.",
    "Notification policy activation rejected; no policy change committed.",
    "Current position protection could not be checked; human review is needed.",
})
UNRECOGNIZED = "SYSTEM_FAILURE unrecognized_output (raw output withheld)"
MISCONFIGURED = "SYSTEM_FAILURE failure_relay_misconfigured"


def _credential_like(token: str) -> bool:
    """Typed reason codes are snake_case words; reject key/hash-shaped tokens."""
    return bool(re.search(r"\d{4,}", token)) or (len(token) >= 20 and "_" not in token)


def failure_line(stdout: str, key: str | None = None) -> str | None:
    first = next((line.strip() for line in stdout.splitlines() if line.strip()), "")
    if not first or len(first) > MAX_LINE:
        return None
    if key and key.startswith("watchdog_") and first in WATCHDOG_LINES:
        return first
    if not EVENT_RE.fullmatch(first):
        return None
    tokens = re.split(r"[:, ]", first.split(" ", 1)[1])
    return None if any(_credential_like(token) for token in tokens) else first


def _audit_rows(path: Path) -> list[dict]:
    """Decision-audit rows for streak counting (bounded tail; malformed lines skipped)."""
    import json
    rows = []
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - 256_000))
        data = handle.read().decode("utf-8", "replace").splitlines()
    for raw in data[1:] if size > 256_000 else data:
        try:
            value = json.loads(raw)
        except ValueError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _newest_candidate() -> dict | None:
    rows = _audit_rows(DESK_ROOT / "candidates.jsonl")
    return rows[-1] if rows else None


def _drought_alert(key: str, returncode: int, line: str | None) -> tuple[str, str] | None:
    """Escalate silent stale research once per ET day when research has dried up.

    ``stale_or_unverified_research`` is a working gate run to run, but if no new
    candidate has appeared for >= 2 trading sessions the radar may be paused or
    silently broken. Any error here keeps the gate suppression (no exception).
    """
    if key != "autotrader" or "stale_or_unverified_research" not in alert_policy.tokens(line):
        return None
    try:
        now = _now()
        sessions = alert_policy.research_drought_sessions(_newest_candidate(), now)
        if not sessions:
            return None
        today = now.astimezone(alert_policy.ET).date().isoformat()
        marker = DESK_ROOT / "state" / "research_drought_alert.date"
        if marker.exists() and marker.read_text().strip() == today:
            return None
        marker.parent.mkdir(exist_ok=True)
        marker.write_text(today)
    except Exception:
        return None
    job_id, label = JOBS[key]
    return (f"⚠️ {label}: no fresh research for {sessions} sessions (exit {returncode})",
            f"No new research candidate has been produced for {sessions} trading sessions, "
            "so the autotrader has had nothing it is allowed to trade.\n"
            f"Next: Check that the Alpha Radar job is enabled and running (hermes cron runs {JOBS['radar'][0]}).\n"
            f"Code: {line}\nDetails: hermes cron runs {job_id}")


def compose(key: str, returncode: int, stdout: str, *, audit_path: Path | None = None,
            run_started: "dt.datetime | None" = None) -> tuple[str, str] | tuple[None, str]:
    """(subject, body) to push, or (None, reason) when tiering suppresses the push.

    Any error while reading the audit ledger fails safe to pushing.
    """
    job_id, label = JOBS[key]
    line = failure_line(stdout, key)
    tier = alert_policy.classify(line, key)
    detail = alert_policy.parse_detail(stdout) if line else None
    streak = None
    intermittent = False
    if tier == "gate":
        return _drought_alert(key, returncode, line) or (None, "gate_working")
    if tier == "transient":
        try:
            rows = _audit_rows(audit_path or DEFAULT_AUDIT_PATH)
            streak = alert_policy.transient_streak(rows, key, run_started or _now())
            intermittent = streak is not None and alert_policy.intermittent_should_alert(rows, key)
        except Exception:
            streak = None
        if streak is None:
            tier = "action"  # cannot prove persistence: fail safe and push
        elif not (alert_policy.transient_should_alert(streak.count, key) or intermittent):
            return None, f"transient streak={streak.count}"
        elif alert_policy.transient_should_alert(streak.count, key):
            intermittent = False  # the streak message is the more specific one
    return alert_policy.render(label, job_id, returncode, line, tier, detail, streak, intermittent=intermittent)


def _hermes_bin() -> str:
    return (os.environ.get("TRADEY_HERMES_BIN") or shutil.which("hermes")
            or str(Path.home() / ".local/bin/hermes"))


def send(target: str, subject: str, body: str, *, runner: Callable = subprocess.run,
         hermes: str | None = None) -> bool:
    cmd = [hermes or _hermes_bin(), "send", "-q", "-t", target, "-s", subject, body]
    try:
        result = runner(cmd, timeout=45, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def targets(spec: str) -> list[str]:
    """Split a comma-separated target list, trimming blanks and duplicates (order kept)."""
    seen: list[str] = []
    for item in spec.split(","):
        item = item.strip()
        if item and item not in seen:
            seen.append(item)
    return seen


def _deliver(spec: str, subject: str, body: str, sender: Callable[[str, str, str], bool],
             stderr: TextIO) -> None:
    """Send to every target; one failed target never stops the others or changes the exit code."""
    for target in targets(spec):
        if not sender(target, subject, body):
            platform = target.split(":", 1)[0]  # never echo chat ids
            stderr.write(f"failure_relay: delivery_failed {platform}\n")
            stderr.flush()


def run(argv: list[str], *, sender: Callable[[str, str, str], bool] = send,
        stdout: TextIO = sys.stdout, stderr: TextIO = sys.stderr, target: str | None = None,
        audit_path: Path | None = None) -> int:
    target = target or os.environ.get("TRADEY_FAILURE_TARGET") or DEFAULT_TARGET
    if len(argv) < 2 or argv[0] not in JOBS:
        stdout.write(MISCONFIGURED + "\n")
        stdout.flush()
        _deliver(target, "⚠️ Tradey cron: relay misconfigured", MISCONFIGURED, sender, stderr)
        return 2
    key, entry, *rest = argv
    run_started = dt.datetime.now(dt.timezone.utc)
    proc = subprocess.Popen([sys.executable, entry, *rest], stdout=subprocess.PIPE, text=True)

    def forward(signum, _frame):
        if proc.poll() is None:
            proc.send_signal(signum)

    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    try:
        output, _ = proc.communicate()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    stdout.write(output or "")
    stdout.flush()
    returncode = proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
    if returncode != 0:
        try:
            subject, body = compose(key, returncode, output or "", audit_path=audit_path,
                                    run_started=run_started)
        except Exception:
            # Tiering/rendering must never swallow an alert.
            subject, body = (f"⚠️ {JOBS[key][1]}: action needed (exit {returncode})",
                             f"Code: {UNRECOGNIZED}\nDetails: hermes cron runs {JOBS[key][0]}")
        if subject is None:
            stderr.write(f"failure_relay: suppressed {body}\n")
            stderr.flush()
        else:
            _deliver(target, subject, body, sender, stderr)
    return returncode


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
