#!/usr/bin/env python3
"""Read-only candidate measurement versus SPY; never changes risk or orders.

Scores start at the first price the desk could have bought at, not the previous
close in the research file, which credits moves that came before any order."""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,math,subprocess
from pathlib import Path
from typing import Any
from broker_process import bridge_command, broker_executable, run_bridge
from durable_jsonl import append_jsonl, read_jsonl
from market_calendar import is_trading_day, regular_close
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parent
H=(1,3,5,10)
NY=ZoneInfo("America/New_York")
BASIS="buyable_v1"  # rows without it start from the previous close and are never averaged with these
RESEARCH_TO_ORDER=dt.timedelta(minutes=18); FIRST_ENTRY=dt.time(9,45); LAST_ENTRY_BEFORE_CLOSE=dt.timedelta(minutes=30)
GIVE_UP=dt.timedelta(days=60)  # 30 sessions take about 44 days

def measure(x:dict[str,Any])->dict[str,Any]:
    out=dict(x); ep=float(x["entry_price"]); sp=float(x["spy_entry"])
    for h in H:
        k=str(h)
        if k in x.get("prices",{}) and k in x.get("spy_prices",{}):
            r=(float(x["prices"][k])/ep-1)*100; sr=(float(x["spy_prices"][k])/sp-1)*100
            out[f"return_{h}s_pct"]=round(r,6); out[f"spy_return_{h}s_pct"]=round(sr,6); out[f"excess_{h}s_pct"]=round(r-sr,6)
    return out

def append(row:dict[str,Any])->None:
    append_jsonl(ROOT/"candidate_outcomes.jsonl",row)

def _when(value:Any)->dt.datetime|None:
    try:stamp=dt.datetime.fromisoformat(str(value).replace("Z","+00:00"))
    except ValueError:return None
    return stamp if stamp.tzinfo else None

def buyable_at(researched_at:Any)->dt.datetime|None:
    """First New York time an order from this research could be placed."""
    stamp=_when(researched_at)
    if stamp is None:return None
    at=stamp.astimezone(NY)+RESEARCH_TO_ORDER; day=at.date()
    if is_trading_day(day):
        opens=dt.datetime.combine(day,FIRST_ENTRY,NY)
        if at<=opens:return opens
        if at<=dt.datetime.combine(day,regular_close(day),NY)-LAST_ENTRY_BEFORE_CLOSE:return at
    day+=dt.timedelta(days=1)
    while not is_trading_day(day):day+=dt.timedelta(days=1)
    return dt.datetime.combine(day,FIRST_ENTRY,NY)

def scored(rows:list[Any])->dict[str,dict[str,Any]]:
    """Latest buyable-price score per candidate id."""
    return {str(r["candidate_id"]):r for r in rows if isinstance(r,dict) and r.get("candidate_id") and r.get("entry_basis")==BASIS}

def _usable(row:dict[str,Any]|None)->bool:
    """Whether a stored score is whole enough to build on; a damaged one is scored again."""
    return bool(row) and isinstance(row.get("prices"),dict) and all(
        isinstance(row.get(k),(int,float)) and math.isfinite(row[k]) and row[k]>0 for k in ("entry_price","spy_entry","entry_session_close"))

def one_per_entry(rows:list[dict[str,Any]])->list[dict[str,Any]]:
    """One row per symbol and entry session (the earliest idea), traded if any of its ideas was."""
    out:dict[tuple[Any,...],dict[str,Any]]={}
    for r in sorted(rows,key=lambda r:str(r.get("researched_at") or "")):
        key=(r.get("symbol"),r["entry_session"]) if r.get("entry_session") else (r.get("candidate_id"),)
        if key not in out:out[key]=dict(r)
        elif r.get("traded"):out[key]["traded"]=True
    return list(out.values())

def _bought_soon_after(candidate:dict[str,Any],buys:list[dict[str,Any]])->bool:
    """Legacy fills without a candidate id: same symbol bought within 5 days of research."""
    researched=_when(candidate.get("researched_at"))
    if researched is None:return False
    symbol=str(candidate.get("symbol","")).upper()
    for buy in buys:
        if buy.get("candidate_id") or str(buy.get("symbol","")).upper()!=symbol:continue
        filled=_when(buy.get("timestamp") or buy.get("filled_at"))
        if filled is not None and dt.timedelta(0)<=filled-researched<=dt.timedelta(days=5):return True
    return False

def main()->int:
    ap=argparse.ArgumentParser(); ap.add_argument("--fixture"); a=ap.parse_args()
    try:
        latest={}; due=set(); fresh=set()
        if a.fixture: data=json.loads(Path(a.fixture).read_text())
        else:
            candidates=read_jsonl(ROOT/"candidates.jsonl"); trades=read_jsonl(ROOT/"trade_journal.jsonl")
            buys=[t for t in trades if t.get("status")=="filled" and t.get("action")=="BUY"]
            traded_ids={str(t["candidate_id"]) for t in buys if t.get("candidate_id")}
            latest=scored(read_jsonl(ROOT/"candidate_outcomes.jsonl")); todo=[]
            for c in candidates:
                c.setdefault("candidate_id",hashlib.sha256(f"{c.get('symbol')}|{c.get('researched_at')}".encode()).hexdigest()[:20])
                c["traded"]=str(c["candidate_id"]) in traded_ids or _bought_soon_after(c,buys)
                entry_at=buyable_at(c.get("researched_at")); known=latest.get(str(c["candidate_id"])); known=known if _usable(known) else None
                now=dt.datetime.now(NY)
                if entry_at is None:continue
                if known and ("30" in known["prices"] or now-entry_at>GIVE_UP):continue  # finished, or no longer trading
                c["entry_at"]=entry_at.isoformat()
                if known:c["known_entry"]={k:known[k] for k in ("entry_price","spy_entry","entry_session_close")}
                todo.append(c)
                if dt.timedelta(days=1)<now-entry_at<=GIVE_UP:
                    due.add(str(c["candidate_id"]))
                    if not known and now-entry_at<=dt.timedelta(days=7):fresh.add(str(c["candidate_id"]))
            if not todo:return 0
            p=run_bridge(bridge_command(ROOT,"outcomes",executable=broker_executable()),input=json.dumps({"candidates":todo}),timeout=240,cwd=ROOT,run=subprocess.run)
            if p.returncode: raise RuntimeError
            data=json.loads(p.stdout)
        for row in map(measure,data):
            if row!=latest.get(str(row.get("candidate_id"))):append(row)
        missing=due-{str(row.get("candidate_id")) for row in data}
        if len(missing)>max(5,len(due)//5) or (len(fresh)>=3 and fresh<=missing):raise RuntimeError("scores_missing")  # e.g. rate limited: never a silent success
        return 0
    except Exception:
        print("SYSTEM_FAILURE candidate_outcomes"); return 4
if __name__=="__main__":raise SystemExit(main())
