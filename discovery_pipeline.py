"""Opt-in discovery composition; no operational persistence or execution authority."""
from __future__ import annotations
import datetime as dt
from pathlib import Path
from time import monotonic
from discovery_collection import make_queries
from discovery_process import run_collection
from discovery_selection import records,selector_prompt,admit_selection
from discovery_state import request_state
import liquidity_screen


class DiscoveryFailure(RuntimeError):
    def __init__(self,reason):self.reason=reason;super().__init__(reason)


def run_selector(command,*,input:bytes,deadline:float,cwd:Path):
    from discovery_process import run_process
    try:
        if command[command.index('-t')+1]!='bot_room' or command[command.index('--max-turns')+1]!='1':raise ValueError('tool-free command required')
    except (ValueError,IndexError):raise ValueError('tool-free command required')
    return run_process(command,input,deadline=deadline,cwd=cwd,max_input_bytes=65536)


def _screen(candidates,table,table_reason,cfg,audit):
    """Drop untradeable leads before research; any fault keeps the old behaviour."""
    screen={'status':'unavailable','reason':table_reason}
    if table:
        try:kept,screen=liquidity_screen.apply(candidates,table,cfg)
        except (KeyError,TypeError,ValueError):screen={'status':'unavailable','reason':'screen_error'}
        else:
            if candidates and not kept:audit['reason']='no_discovered_candidate'
            candidates=kept
    candidates=candidates[:liquidity_screen.KEEP]
    audit.update(liquidity_screen=screen,parsed_candidate_count=len(candidates),valid_url_count=len(candidates))
    return candidates


def discover(cfg:dict,*,now:dt.datetime,deadline:float,history_path:Path,artifact_dir:Path,command_factory,selector_runner=None,liquidity_dir:Path|None=None):
    if now.tzinfo is None or now.utcoffset() is None:raise ValueError('aware clock required')
    audit={'reason':'selector_unavailable','raw_candidate_count':0,'parsed_candidate_count':0,'valid_url_count':0,'stale_event_date_rejected':0}
    capture={'version':1,'as_of':now.isoformat(),'requests':[],'collection':None,'audit':audit}
    finished=False
    def finish(candidates,*,failure=False):
        nonlocal finished
        capture['audit']=audit
        if finished:return candidates,audit
        finished=True
        if monotonic()>=deadline:
            audit['artifact_status']='skipped_deadline'
            if not failure:raise DiscoveryFailure('persistence_timeout')
            return candidates,audit
        response=request_state('persist',history_path=history_path,artifact_dir=artifact_dir,now=now,
            deadline=min(deadline,monotonic()+5),candidates=candidates,capture=capture)
        if response.get('reason')=='containment_unconfirmed':raise DiscoveryFailure('state_containment_unconfirmed')
        audit['artifact_status']=response.get('artifact_status','unavailable')
        if response.get('history_status'):audit['history_status']=response['history_status']
        if monotonic()>=deadline and not failure:raise DiscoveryFailure('persistence_timeout')
        return candidates,audit
    try:
        if monotonic()>=deadline:raise DiscoveryFailure('collection_timeout')
        requests=make_queries(cfg,now=now);capture['requests']=requests
        collection=run_collection(requests,deadline=min(deadline,monotonic()+60),cwd=Path(__file__).resolve().parent)
        capture['collection']=collection
        if not isinstance(collection,dict) or collection.get('status')=='error':
            reason=collection.get('reason') if isinstance(collection,dict) else None
            raise DiscoveryFailure('collection_timeout' if reason=='timeout' else 'collection_unavailable')
        try:source=records(collection)
        except (ValueError,TypeError):raise DiscoveryFailure('collection_schema_rejected')
        collection['as_of']=now.isoformat();collection['event_cutoff']=requests[0]['event_cutoff']
        if not any(isinstance(l,dict) and l.get('status')=='ok' for l in collection['lanes']):raise DiscoveryFailure('collection_unavailable')
        if not source:
            if collection.get('coverage_complete') is not True:raise DiscoveryFailure('collection_incomplete')
            audit.update(reason='no_discovered_candidate',coverage_complete=True,row_outcomes=[],dispositions={});return finish([])
        if monotonic()>=deadline:raise DiscoveryFailure('selector_timeout')
        state=request_state('read',history_path=history_path,artifact_dir=artifact_dir,now=now,deadline=min(deadline,monotonic()+5))
        if state.get('reason')=='containment_unconfirmed':raise DiscoveryFailure('state_containment_unconfirmed')
        history=state.get('history',{'version':1,'entries':[]})
        if state.get('status')!='ok':audit['history_status']='unavailable'
        screening=cfg.get('liquidity_screen_enabled') is True and liquidity_dir is not None
        table,table_reason=liquidity_screen.load_table(liquidity_dir,now=now) if screening else (None,'off')
        limit=liquidity_screen.ASK if table else liquidity_screen.KEEP
        prompt=selector_prompt(collection,history,now=now,limit=limit)
        command=command_factory()
        if monotonic()>=deadline:raise DiscoveryFailure('selector_timeout')
        runner=selector_runner or run_selector
        result=runner(command,input=prompt.encode(),deadline=deadline,cwd=Path(__file__).resolve().parent)
        if result.returncode:raise DiscoveryFailure('selector_timeout' if result.returncode==124 else 'selector_unavailable')
        if monotonic()>=deadline:raise DiscoveryFailure('selector_timeout')
        candidates,parsed=admit_selection(result.stdout,collection,now=now,limit=limit);audit.update(parsed)
        if monotonic()>=deadline:raise DiscoveryFailure('selector_timeout')
        if not candidates and collection.get('coverage_complete') is not True:raise DiscoveryFailure('collection_incomplete')
        if screening:candidates=_screen(candidates,table,table_reason,cfg,audit)
        # Capture actual selection output privately; no text is forwarded as an
        # error. It remains untrusted, source-bound and strictly size-limited.
        capture['selector_output']=result.stdout
        return finish(candidates)
    except DiscoveryFailure as error:
        audit['reason']=error.reason
        if error.reason!='state_containment_unconfirmed':finish([],failure=True)
        raise
