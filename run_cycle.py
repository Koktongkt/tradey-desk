#!/usr/bin/env python3
"""Timezone-aware silent cron entry point."""
from __future__ import annotations
import argparse,datetime as dt,json,os,re,stat,subprocess,sys,time
from pathlib import Path
from zoneinfo import ZoneInfo
from durable_jsonl import append_jsonl, DurableAppendError
import market_calendar
ROOT=Path(__file__).resolve().parent
NY=ZoneInfo("America/New_York")
AUDIT_PATH=ROOT/"decision_audit.jsonl"

ORDER_EVENT_RE=re.compile(
    r"ORDER (?P<status>placing|new|accepted|pending_new|partially_filled|held|filled) "
    r"(?P<action>BUY|SELL) (?P<quantity>[1-9]\d*) (?P<symbol>[A-Z]{1,6}) "
    r"LIMIT (?P<limit>\d+\.\d{2}) STOP (?P<stop>\d+\.\d{2}) "
    r"TARGET (?P<target>\d+\.\d{2})(?: AVG (?P<average>\d+\.\d{2}))? PAPER"
)
FAILURE_EVENT_RE=re.compile(
    r"(?:BLOCKER|AUTH_FAILURE|SYSTEM_FAILURE) "
    r"[a-z][a-z0-9_]*(?:(?:[:,])[a-z][a-z0-9_]*)*"
)
TRADE_EVENT_RE=re.compile(
    r"TRADE (?P<action>BUY|SELL) (?P<quantity>[1-9]\d*(?:\.\d+)?) "
    r"(?P<symbol>[A-Z]{1,6}) @ (?P<price>\d+(?:\.\d+)?)"
)
DECISION_EVENT_RE=re.compile(
    r"DECISION (?:(?P<event>candidate_qualified|reused_fresh_candidate) "
    r"(?P<symbol>[A-Z]{1,6})|skipped (?P<reason>outside_window|already_completed|"
    r"already_reviewed|near_term_earnings|no_fresh_setup|no_valid_discovery_candidate|no_new_eligible_opportunity))"
)
ALLOWED_FAILURE_TOKENS=frozenset({
    "exit_stage",
    "dashboard_build_failed","dashboard_deploy_failed","dashboard_timeout",
    "dashboard_build_timeout","dashboard_deploy_timeout","dashboard_deploy_auth",
    "dashboard_deploy_config","dashboard_deploy_build","dashboard_deploy_network",
    "dashboard_deploy_rate_limit","dashboard_deploy_service","dashboard_cli_missing",
    "account_cap_exceeded","active_broker_order","alpha_radar","asset_name_unknown",
    "asset_not_fractionable","audit_persistence_failure","autonomy_disabled",
    "broker_baseline_invalid","broker_baseline_missing","broker_mcp_failure",
    "broker_mcp_unavailable","broker_response_validation","broker_reconciliation_invalid","broker_review",
    "broker_tradability_unverified","candidate_failed_qualification","candidate_outcomes",
    "consolidated_volume_unavailable","consensus_hold","daily_order_limit",
    "dry_run_no_execution","earnings_blackout","earnings_timestamp_unverified",
    "earnings_unknown","evidence_insufficient","fractional_shares_disabled",
    "fund_or_etn_forbidden","horizon_session_mismatch","incomplete_trade_plan",
    "insufficient_buying_power","insufficient_cash","instrument_not_cash_equity",
    "invalid_horizon","invalid_quantity_or_price","invalid_stop_or_target","invalid_symbol",
    "kill_switch_active","leveraged_or_inverse_etf_forbidden","limit_order_required",
    "limit_price_too_far_from_quote","liquidity_failed","live_dry_run_no_execution",
    "low_confidence","malformed_or_low_confidence","malformed_review",
    "managed_baseline_overlap","managed_closed_without_fill","managed_evidence_invalid",
    "managed_exit_ambiguous","managed_exit_reconciliation","managed_exit_reconciliation_ambiguous",
    "managed_exit_reconciliation_invalid","managed_exit_reconciliation_missing",
    "managed_journal_invalid","managed_journal_negative","managed_open_order_unlinked",
    "managed_open_orders_ambiguous","managed_open_orders_unverified",
    "managed_open_order_inconsistent","managed_order_ownership_ambiguous",
    "managed_pending_entry_invalid","managed_pending_entry_not_unfilled",
    "managed_pending_entry_missing","managed_pending_entry_inconsistent",
    "managed_partial_exit_unsupported","managed_position_reconciliation_failed",
    "managed_position_untracked","managed_positions_unverified","managed_protection_inconsistent",
    "managed_protection_missing","managed_protection_missing_or_oversized",
    "managed_protection_not_persistent","managed_reconciliation","managed_state_invalid",
    "model_disagreement","near_term_earnings","earnings_spending_state","earnings_spending_persistence","no_candidate","non_paper_mode_forbidden",
    "otc_forbidden","pending_order_reconciliation","planned_risk_exceeded",
    "planned_risk_policy_missing","policy_constraints_unmet","position_size_exceeded",
    "positions_unknown","preexisting_position_conflict","price_below_minimum",
    "proposal_hash_mismatch","quote_feed_unavailable","quote_timestamp_unknown",
    "registry_conflict","registry_row_invalid","registry_verification_invalid",
    "registry_verification_unavailable","research_candidate_mismatch",
    "research_catalyst_stale","research_earnings_blackout",
    "research_earnings_timestamp_unverified","research_evidence_insufficient",
    "research_focused_retrieval_timeout","research_focused_retrieval_unavailable",
    "research_enrichment_timeout","research_market_data_unavailable","research_parse_failure","research_persistence_failure",
    'opportunity_policy_state_unavailable',
    "research_policy_constraints_unmet","research_rescue_unavailable",
    "research_scout_parse_failure","research_scout_schema_rejected","research_scout_timeout",
    "research_scout_unavailable","research_source_freshness_insufficient",
    "research_source_retrieval_failed","research_source_verification_failed",
    "research_synthesis_timeout","research_synthesis_unavailable","reviewer_unavailable",
    "reviewer_veto","scheduled_task","shadow_calibration","short_sale_forbidden",
    "sizing_state_unavailable","spread_too_wide","stale_or_unverified_research","stale_quote",
    "price_moved_since_delayed_quote","delayed_quote_before_open",
    "technical_bars_unavailable","trading_calendar_unavailable","unknown_buying_power",
    "unknown_cash","unknown_spread","unsupported_action","unsupported_technical_setup",
    "weak_reward_to_risk","whole_share_unaffordable",
    "pending_entry_policy_invalid","pending_entry_limit","same_symbol_pending_entry","pending_qualification_required",
    "pending_position_size_exceeded","pending_planned_risk_exceeded","funding_semantics_unverified",
    "funding_state_invalid","managed_repair_required","entry_state_busy","entry_state_invalid",
    "entry_calendar_unavailable","entry_calendar_invalid","entry_placement_outside_session",
    "entry_expiry_invalid","entry_cancel_capability_unverified",
    # Deterministic autotrader entry-policy blockers (exhaustive sweep of
    # BLOCKER emitters in autotrader.py and the entry-policy modules):
    # entry decisions, bounded-evidence failures, state/index validation and
    # reopening-commit surfaces. Skip/block classifications only — never
    # success labels and never market-condition retry-allowlist entries.
    "position_already_held","unchanged_opportunity","current_attempt_unauthorized",
    "opportunity_candidate_baseline_mismatch","unknown_history_unreconciled",
    "unlisted_blocker_reason","entry_deadline_passed",
    "dossier_binding_missing","historical_binding_missing","event_binding_missing",
    "opportunity_identity_unknown","opportunity_identity_conflict","policy_not_activated",
    "opportunity_policy_not_activated","reopening_claim_unverified","reopening_claim_pending",
    "current_attempt_not_authorized","entry_evidence_unverified","entry_evidence_invalid",
    "entry_evidence_stale","entry_evidence_overlong","entry_evidence_future",
    "positions_unverified","entry_symbol_invalid","opportunity_policy_version_unsupported",
    "opportunity_policy_root_mismatch","opportunity_policy_state_changed",
    "opportunity_policy_state_regressed","reopening_commit",
    "invalid_manifest_source_reference","manifest_source_sequence_out_of_range",
    "manifest_source_digest_mismatch","invalid_unresolved_record",
    "invalid_unresolved_issuer_scope","unresolved_scope_binding_mismatch",
    "unresolved_scope_source_mismatch","unresolved_scope_conflict","unresolved_scope_erasure",
    "canonical_encoding_failed","manifest_object_required","aware_utc_clock_required",
    "unsupported_manifest_version","invalid_manifest_records","invalid_manifest_resolution",
    "manifest_hidden_reset","invalid_manifest_alias","manifest_unknown_event",
    "invalid_manifest_condition","invalid_manifest_record","unsupported_manifest_record_type",
    "invalid_manifest_record_envelope","manifest_activation_version_required",
    "activation_incomplete_history","activation_version_regression","activation_append_failed",
    "policy_append_failed","manifest_validation_failed","explicit_approved_digest_required",
    "approval_digest_mismatch","explicit_apply_flag_required","event_not_spent",
    "claim_store_unavailable","claim_seal_invalid","claim_append_failed",
    "observation_seal_invalid","observation_evidence_missing","observation_lineage_mismatch",
    "evidence_append_failed","grant_append_failed","claim_dossier_mismatch",
    "claim_lineage_mismatch","claim_not_durable","claim_prior_allowance_mismatch",
    "prior_allowance_mismatch","no_durable_claim","invalid_reopening_approval","unknown_event",
    "condition_already_consumed","condition_event_mismatch","condition_not_approved",
    "condition_not_satisfied","condition_unsupported","dossier_hash_required",
    "artifact_not_valid_json","artifact_unreadable","canonical_artifact_digest_mismatch",
    "raw_artifact_digest_mismatch",
})


EXIT_LINE_RE=re.compile(
    r"(?:EXIT_SUBMITTED (?P<trigger>time_stop|earnings_protection) (?P<symbol>[A-Z]{1,6}) "
    r"(?P<quantity>[1-9]\d*) @ (?P<limit>\d+\.\d{2})"
    r"|EXIT_DEFERRED (?P<deferred>[a-z_]{1,64}) (?P<dsymbol>[A-Z]{1,6})"
    r"|ALERT (?P<alert>[a-z_]{1,64})(?: (?P<asymbol>[A-Z]{1,6}))?)"
)


def parse_exit_lines(text:str)->list[re.Match[str]]|None:
    body=text[:-1] if text.endswith("\n") else text
    if not body or "\r" in body:return None
    events=[EXIT_LINE_RE.fullmatch(line) for line in body.split("\n")]
    return None if any(event is None for event in events) else events  # type: ignore[return-value]


def exit_audit_fields(events:list[re.Match[str]])->dict[str,str]:
    for kind,decision,symbol,reason in (("trigger","exit_submitted","symbol","trigger"),
                                        ("deferred","exit_deferred","dsymbol","deferred"),
                                        ("alert","exit_alert","asymbol","alert")):
        found=[e for e in events if e.group(kind)]
        if found:
            fields={"decision":decision,"reason":found[0].group(reason)}
            if found[0].group(symbol):fields["symbol"]=found[0].group(symbol)
            return fields
    return {}


def exit_notice(event:re.Match[str])->str:
    if event.group("trigger"):
        label="time stop" if event.group("trigger")=="time_stop" else "earnings protection"
        return (f"Tradey Autotrader: Mechanical exit submitted ({label}) — SELL {event.group('quantity')} "
                f"{event.group('symbol')}: take-profit repriced to limit ${event.group('limit')}; stop remains live. "
                "This is a submission notice, not a fill confirmation.")
    if event.group("deferred"):
        return (f"Tradey Autotrader: Exit deferred: {event.group('deferred')} {event.group('dsymbol')}. "
                "No order changed; retrying at the next exit cycle.")
    symbol=f" {event.group('asymbol')}" if event.group("asymbol") else ""
    return f"Tradey Autotrader: Exit alert: {event.group('alert')}{symbol}. No order changed by this alert."


def exact_line(text:str)->str|None:
    line=text[:-1] if text.endswith("\n") else text
    parts=line.splitlines()
    return line if line and len(parts)==1 and parts[0]==line else None


def parse_order_event(text:str)->re.Match[str]|None:
    line=exact_line(text)
    match=ORDER_EVENT_RE.fullmatch(line) if line is not None else None
    if not match:return None
    status,average=match.group("status"),match.group("average")
    if (status=="filled") != (average is not None):return None
    if any(float(match.group(field))<=0 for field in ("limit","stop","target")):return None
    if average is not None and float(average)<=0:return None
    return match


def parse_order_events(text:str)->list[re.Match[str]]|None:
    body=text[:-1] if text.endswith("\n") else text
    if not body or "\r" in body:return None
    lines=body.split("\n")
    if not lines:return None
    events=[parse_order_event(line) for line in lines]
    return None if any(event is None for event in events) else events


def parse_failure_event(text:str)->str|None:
    line=exact_line(text)
    if line is None or not FAILURE_EVENT_RE.fullmatch(line):return None
    tokens=re.split(r"[:,]",line.split(maxsplit=1)[1])
    if any(token.startswith("dashboard_") for token in tokens) and len(tokens)!=1:return None
    return line if tokens and all(token in ALLOWED_FAILURE_TOKENS for token in tokens) else None

def audit_result(mode:str,stage:str,returncode:int,stdout:str,path:Path=AUDIT_PATH)->None:
    first=(stdout.splitlines() or [""])[0]
    prefix=first.split(maxsplit=1)[0] if first else ""
    decisions={"BLOCKER":"blocked","AUTH_FAILURE":"auth_failure","SYSTEM_FAILURE":"system_failure"}
    decision=decisions.get(prefix,"completed" if returncode==0 else "failed")
    row={"timestamp":dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00","Z"),"mode":mode,"stage":stage,"decision":decision}
    if prefix=="TRADE" and returncode==0:
        trade_line=exact_line(stdout)
        trade_event=TRADE_EVENT_RE.fullmatch(trade_line) if trade_line is not None else None
        if trade_event and float(trade_event.group("price"))>0:
            row["decision"]="trade_filled";row["action"]=trade_event.group("action");row["symbol"]=trade_event.group("symbol")
    if prefix=="ORDER" and returncode==0:
        order_events=parse_order_events(stdout)
        if order_events:
            order_event=order_events[0]
            row["decision"]="trade_filled" if order_event.group("status")=="filled" else "order_placed"
            row["action"]=order_event.group("action");row["symbol"]=order_event.group("symbol")
    if prefix=="DECISION" and returncode==0:
        decision_line=exact_line(stdout)
        decision_event=DECISION_EVENT_RE.fullmatch(decision_line) if decision_line is not None else None
        if decision_event:
            if decision_event.group("event"):
                row["decision"]=decision_event.group("event");row["symbol"]=decision_event.group("symbol")
            else:
                row["decision"]="skipped";row["reason"]=decision_event.group("reason")
    if prefix in {"EXIT_SUBMITTED","EXIT_DEFERRED","ALERT"} and returncode==0:
        exit_events=parse_exit_lines(stdout)
        if exit_events:row.update(exit_audit_fields(exit_events))
    if prefix in {"BLOCKER","AUTH_FAILURE","SYSTEM_FAILURE"}:
        safe_failure=parse_failure_event(stdout)
        if safe_failure:
            detail=safe_failure[len(prefix):].strip()
            tokens=re.findall(r"[A-Za-z][A-Za-z0-9_:-]{0,63}",detail)
            row["reason"]=",".join(tokens[:8]) or "unspecified"
        else:
            row["reason"]="unspecified"
    append_jsonl(path,row)

def in_window(mode:str,now:dt.datetime|None=None)->bool:
    n=(now or dt.datetime.now(NY)).astimezone(NY)
    if n.weekday()>4:return False
    t=n.time()
    windows={"premarket":(dt.time(7,0),dt.time(9,25)),"market":(dt.time(9,30),dt.time(16,0)),"postclose":(dt.time(16,10),dt.time(17,30)),"dashboard":(dt.time(9,30),dt.time(18,0))}
    lo,hi=windows[mode]
    if mode in {"premarket","market","postclose"}:
        # Exchange-calendar narrowing only (holidays, 13:00 early closes); the
        # broker calendar inside the autotrader stays the authoritative gate.
        close=market_calendar.regular_close(n.date())
        if close is None:return False
        if mode=="market" and close<hi:
            # Early close: exclusive bound so no new cycle starts at the bell.
            return lo<=t<close
    return lo<=t<=hi

CYCLE_FAILURE_DIAGNOSTICS="cycle_failure_diagnostics.jsonl"
# Enabled only when run_cycle.py is the executed program (__main__); never as an import or
# test side effect, so deterministic suites cannot write operational private state.
DIAGNOSTICS_ENABLED=False
_TOKEN_RE=re.compile(r"[a-z][a-z0-9_]{0,63}")
# Digit-free snake_case only: rejects hashes, account/key fragments and ids.
_REASON_CODE_RE=re.compile(r"[a-z]+(?:_[a-z]+)+")
_EXCEPTION_RE=re.compile(r"((?:[a-z_][a-z0-9_]*\.)*[A-Z][A-Za-z0-9]*(?:Error|Exception|Exit|Interrupt|Warning|Expired|Timeout))(?::|$)")
_FRAME_RE=re.compile(r'^\s*File "([^"]+)", line (\d{1,7}), in ([A-Za-z_<>][A-Za-z0-9_<>]{0,63})$')
_KNOWN_PREFIXES=frozenset({"BLOCKER","AUTH_FAILURE","SYSTEM_FAILURE","DECISION","ORDER","TRADE","EXIT_SUBMITTED","EXIT_DEFERRED","ALERT"})
UNLISTED_BLOCKER="BLOCKER unlisted_blocker_reason"


def _append_cycle_failure_row(root:Path,row:dict)->None:
    """Owner-only, no-follow private telemetry file; never an operational ledger."""
    root_fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try:os.mkdir("private",mode=0o700,dir_fd=root_fd)
        except FileExistsError:pass
        directory=os.open("private",os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=root_fd)
        try:
            info=os.fstat(directory)
            if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:return
            fd=os.open(CYCLE_FAILURE_DIAGNOSTICS,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=directory)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.geteuid():return
                os.fchmod(fd,0o600)
                data=(json.dumps(row,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()
                if len(data)<=2048:os.write(fd,data)
            finally:os.close(fd)
        finally:os.close(directory)
    finally:os.close(root_fd)


def _reason_code_like(token:str)->bool:
    """Only digit-free snake_case reason codes; drop key/hash/identifier-shaped tokens."""
    return len(token)<=64 and bool(_REASON_CODE_RE.fullmatch(token))


def unlisted_blocker(stdout:str)->bool:
    """A single typed BLOCKER line whose every token is a clean reason code that
    the allowlist does not (yet) know: still a deterministic safety block, so it
    is reported as a typed blocker rather than an opaque system failure."""
    line=exact_line(stdout or "")
    if line is None or not FAILURE_EVENT_RE.fullmatch(line) or not line.startswith("BLOCKER "):return False
    tokens=[t for t in re.split(r"[:,]",line.split(maxsplit=1)[1]) if t]
    return bool(tokens) and all(t in ALLOWED_FAILURE_TOKENS or _reason_code_like(t) for t in tokens) \
        and any(t not in ALLOWED_FAILURE_TOKENS for t in tokens)


def _project_frame(path_text:str)->str|None:
    try:
        path=Path(path_text).resolve()
        relative=path.relative_to(ROOT.resolve())
    except (OSError,ValueError,RuntimeError):
        return None
    name=relative.name
    return name if path.suffix==".py" and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",name) else None


def _cycle_failure_row(mode:str|None,stage:str,result:subprocess.CompletedProcess,elapsed:float,timed_out:bool)->dict:
    """Typed shape only: no raw stdout/stderr text, messages, paths or identifiers."""
    stdout=result.stdout or "";stderr=result.stderr or ""
    first=(stdout.splitlines() or [""])[0].strip()
    prefix=first.split(maxsplit=1)[0] if first else ""
    unrecognized=[]
    if prefix in {"BLOCKER","AUTH_FAILURE","SYSTEM_FAILURE"} and " " in first:
        for token in re.split(r"[:,\s]",first.split(maxsplit=1)[1]):
            if token and token not in ALLOWED_FAILURE_TOKENS and _reason_code_like(token) and len(unrecognized)<8:
                unrecognized.append(token)
    exception_type=None;last_frame=None
    lines=stderr.splitlines()
    if any(line.startswith("Traceback (most recent call last):") for line in lines):
        frame_indexes=[i for i,line in enumerate(lines) if _FRAME_RE.match(line)]
        if frame_indexes:
            # The exception line is the first unindented line after the last frame.
            following=[line for line in lines[frame_indexes[-1]+1:] if line and not line[0].isspace()]
            match=_EXCEPTION_RE.fullmatch(following[0].split(" ",1)[0]) if following else None
            exception_type=match.group(1)[:80] if match else "other"
            for i in reversed(frame_indexes):
                frame=_FRAME_RE.match(lines[i])
                name=_project_frame(frame.group(1)) if frame else None
                if frame and name:
                    last_frame={"file":name,"line":int(frame.group(2)),"function":frame.group(3)}
                    break
            else:
                last_frame={"file":"external"}
    return {"timestamp":dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00","Z"),
            "mode":mode if mode in {"premarket","radar","autotrader","postclose","dashboard"} else "unaudited",
            "stage":stage if _TOKEN_RE.fullmatch(stage or "") else "invalid",
            "returncode":result.returncode if type(result.returncode) is int else None,
            "timed_out":timed_out,"elapsed_seconds":round(max(0.0,elapsed),3),
            "stdout_lines":len(stdout.splitlines()),"stdout_prefix":prefix if prefix in _KNOWN_PREFIXES else None,
            "unrecognized_tokens":unrecognized,"stderr_lines":len(lines),
            "exception_type":exception_type,"last_frame":last_frame}


def _record_cycle_failure(mode:str|None,stage:str,result:subprocess.CompletedProcess,elapsed:float,timed_out:bool)->None:
    """Best effort: telemetry must never change the scheduler outcome."""
    if not DIAGNOSTICS_ENABLED:return
    try:_append_cycle_failure_row(ROOT,_cycle_failure_row(mode,stage,result,elapsed,timed_out))
    except Exception:pass


def _detail_line(mode:str|None,stage:str,result:subprocess.CompletedProcess,timed_out:bool,timeout_seconds:int)->str|None:
    """One strict, already-sanitized DETAIL line for the failure relay (or None).

    Built only from the typed diagnostics shape; re-validated against the
    relay's own grammar so nothing else can reach a notification.
    """
    try:
        import alert_policy
        row=_cycle_failure_row(mode,stage,result,0.0,timed_out)
        if timed_out:
            line=f"DETAIL timeout {int(timeout_seconds)}"
        elif row["unrecognized_tokens"]:
            line="DETAIL reason "+",".join(row["unrecognized_tokens"][:8])
        elif row["exception_type"]:
            frame=row["last_frame"] or {"file":"external"}
            where="external" if frame.get("file")=="external" else f"{frame['file']}:{frame['line']} {frame['function']}"
            line=f"DETAIL crash {row['exception_type']} {where}"
        else:
            return None
        return line if alert_policy.DETAIL_RE.fullmatch(line) else None
    except Exception:
        return None


def execute(cmd:list[str],timeout_seconds:int=600,attempts:int=1,audit_mode:str|None=None,audit_stage:str="cycle",audit_path:Path=AUDIT_PATH)->int:
    # The dashboard helper owns classified retries within one shared budget.
    dashboard_deployment=audit_mode=="dashboard" and audit_stage=="deployment"
    if dashboard_deployment:attempts=1
    result=None;timed_out=False;started=time.monotonic()
    for _ in range(attempts):
        timed_out=False
        try:
            if dashboard_deployment:
                from dashboard_process import run_owned
                result=run_owned(cmd,ROOT,timeout_seconds,outer=True)
                if result.returncode==124:
                    result.stdout="SYSTEM_FAILURE dashboard_timeout\n"
            else:
                result=subprocess.run(cmd,cwd=ROOT,text=True,capture_output=True,timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out=True
            result=subprocess.CompletedProcess(cmd,124,"SYSTEM_FAILURE dashboard_timeout\n" if dashboard_deployment else "","timeout")
        if result.returncode==0:
            if audit_mode:audit_result(audit_mode,audit_stage,0,result.stdout,audit_path)
            if audit_mode in {"premarket","radar"} and audit_stage=="research":
                notice_name="Premarket Research" if audit_mode=="premarket" else "Alpha Radar"
                if result.stdout.strip()=='DECISION skipped no_new_eligible_opportunity':
                    print(f'{notice_name}: No new eligible opportunity (no_new_eligible_opportunity). Research only; no order placed by this scan.')
                elif result.stdout.strip()=="DECISION skipped no_fresh_setup":
                    print(f"{notice_name}: No new qualified candidate (no_fresh_setup). Research only; no order placed by this scan.")
                elif result.stdout.strip()=="DECISION skipped no_valid_discovery_candidate":
                    print(f"{notice_name}: No new qualified candidate (none passed discovery format validation). Research only; no order placed by this scan.")
                else:
                    match=re.fullmatch(r"DECISION (candidate_qualified|reused_fresh_candidate) ([A-Z]{1,6})",result.stdout.strip())
                    if match:
                        event,symbol=match.groups()
                        label=f"Final qualified candidate: {symbol}" if event=="candidate_qualified" else f"Reusing existing fresh candidate: {symbol} (not a new qualification)"
                        print(f"{notice_name}: {label}. Research only; not a trade approval or execution.")
            elif audit_mode=="autotrader" and audit_stage=="execution":
                for exit_event in parse_exit_lines(result.stdout) or []:
                    print(exit_notice(exit_event))
                order_events=parse_order_events(result.stdout)
                for order_event in order_events or []:
                    status=order_event.group("status");action=order_event.group("action")
                    quantity=order_event.group("quantity");symbol=order_event.group("symbol")
                    limit_price=order_event.group("limit");stop=order_event.group("stop");target=order_event.group("target")
                    if status=="placing":
                        print(f"Tradey Autotrader: Placing paper bracket order to Alpaca — {action} {quantity} {symbol} at limit ${limit_price}; stop ${stop}; target ${target}. This is a placement notice, not confirmation of acceptance or fill.")
                    elif status=="filled":
                        print(f"Tradey Autotrader: Paper bracket order filled — {action} {quantity} {symbol}; average fill ${order_event.group('average')}; limit ${limit_price}; stop ${stop}; target ${target}. Broker-confirmed fill.")
                    else:
                        print(f"Tradey Autotrader: Paper bracket order accepted — {action} {quantity} {symbol} at limit ${limit_price}; stop ${stop}; target ${target}. Broker status: {status}. This confirms order acceptance, not a fill.")
            return 0
    if result:
        safe_failure=parse_failure_event(result.stdout)
        detail=None
        if not safe_failure:
            _record_cycle_failure(audit_mode,audit_stage,result,time.monotonic()-started,timed_out)
            if unlisted_blocker(result.stdout):safe_failure=UNLISTED_BLOCKER
            if DIAGNOSTICS_ENABLED:detail=_detail_line(audit_mode,audit_stage,result,timed_out,timeout_seconds)
        print(safe_failure or "SYSTEM_FAILURE scheduled_task")
        if detail:print(detail)
    if result and audit_mode:
        audit_stdout=UNLISTED_BLOCKER if safe_failure==UNLISTED_BLOCKER else result.stdout
        audit_result(audit_mode,audit_stage,result.returncode,audit_stdout,audit_path)
    return result.returncode if result else 4

def completed_today(mode:str,state:Path|None=None)->bool:
    directory=state or ROOT/"state";p=directory/f"{mode}.date";today=dt.datetime.now(NY).date().isoformat()
    return p.exists() and p.read_text().strip()==today

def mark_completed(mode:str,state:Path|None=None)->None:
    directory=state or ROOT/"state";directory.mkdir(exist_ok=True);p=directory/f"{mode}.date"
    p.write_text(dt.datetime.now(NY).date().isoformat())

def scheduled_slot(mode:str,now:dt.datetime|None=None)->bool:
    """Return whether this fire matches the NY-time producer/consumer cadence."""
    n=(now or dt.datetime.now(NY)).astimezone(NY)
    if mode=="premarket":return n.hour==9 and n.minute==0
    if mode=="radar":return 10<=n.hour<=15 and n.minute in {0,20,40}
    if mode=="autotrader":
        return 9<=n.hour<=15 and n.minute in {18,38,58}
    return True


def refresh_liquidity_table()->None:
    """Silent best effort: a stale table only turns the research screen off."""
    if not DIAGNOSTICS_ENABLED:return  # real scheduled process only
    try:subprocess.run([sys.executable,str(ROOT/"liquidity_screen.py"),"refresh"],cwd=ROOT,capture_output=True,timeout=120)
    except (OSError,subprocess.SubprocessError):pass


def refresh_review_context()->None:
    """Silent best effort: without it reviewers get the packet without context."""
    if not DIAGNOSTICS_ENABLED:return  # real scheduled process only
    try:subprocess.run([sys.executable,str(ROOT/"review_context_source.py"),"refresh"],cwd=ROOT,capture_output=True,timeout=250)
    except (OSError,subprocess.SubprocessError):pass


def main()->int:
    ap=argparse.ArgumentParser();ap.add_argument("mode",choices=["premarket","radar","autotrader","postclose","dashboard"]);a=ap.parse_args()
    if not scheduled_slot(a.mode):return 0
    window="market" if a.mode in {"radar","autotrader"} else a.mode
    if not in_window(window):audit_result(a.mode,"schedule",0,"DECISION skipped outside_window");return 0
    daily=a.mode in {"premarket","postclose"}
    if daily and completed_today(a.mode):audit_result(a.mode,"schedule",0,"DECISION skipped already_completed");return 0
    if a.mode=="premarket":refresh_liquidity_table();refresh_review_context()  # Catch up if the evening refresh missed.
    if a.mode in {"premarket","radar"}:rc=execute([sys.executable,str(ROOT/"alpha_radar.py")],timeout_seconds=990,attempts=1,audit_mode=a.mode,audit_stage="research")
    elif a.mode=="autotrader":rc=execute([sys.executable,str(ROOT/"autotrader.py")],timeout_seconds=600,attempts=1,audit_mode=a.mode,audit_stage="execution")
    elif a.mode=="postclose":
        rc=execute([sys.executable,str(ROOT/"candidate_outcomes.py")],timeout_seconds=300,attempts=2,audit_mode=a.mode,audit_stage="outcome_measurement")
        if not rc:
            execute([sys.executable,str(ROOT/"shadow_calibration.py")],timeout_seconds=300,attempts=1)
            rc=execute([sys.executable,str(ROOT/"public_dashboard.py")],timeout_seconds=120,attempts=2,audit_mode=a.mode,audit_stage="dashboard_build")
        refresh_liquidity_table();refresh_review_context()
    else:rc=execute(["bash",str(ROOT/"deploy_dashboard.sh")],timeout_seconds=300,attempts=1,audit_mode=a.mode,audit_stage="deployment")
    if daily and rc==0:mark_completed(a.mode)
    return rc
def cli()->int:
    try:
        return main()
    except DurableAppendError:
        print("SYSTEM_FAILURE audit_persistence_failure")
        return 3

if __name__=="__main__":
    DIAGNOSTICS_ENABLED=True  # real scheduled process only; never in-process callers/tests
    raise SystemExit(cli())
