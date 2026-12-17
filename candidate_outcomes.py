#!/usr/bin/env python3
"""Read-only candidate measurement versus SPY; never changes risk or orders."""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,subprocess
from pathlib import Path
from typing import Any
from broker_process import bridge_command, broker_executable, run_bridge
from durable_jsonl import append_jsonl, read_jsonl
ROOT=Path(__file__).resolve().parent
H=(1,3,5,10)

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
        if a.fixture: data=json.loads(Path(a.fixture).read_text())
        else:
            candidates=read_jsonl(ROOT/"candidates.jsonl"); trades=read_jsonl(ROOT/"trade_journal.jsonl")
            buys=[t for t in trades if t.get("status")=="filled" and t.get("action")=="BUY"]
            traded_ids={str(t["candidate_id"]) for t in buys if t.get("candidate_id")}
            for c in candidates:
                c.setdefault("candidate_id",hashlib.sha256(f"{c.get('symbol')}|{c.get('researched_at')}".encode()).hexdigest()[:20])
                c["traded"]=str(c["candidate_id"]) in traded_ids or _bought_soon_after(c,buys)
            p=run_bridge(bridge_command(ROOT,"outcomes",executable=broker_executable()),input=json.dumps({"candidates":candidates}),timeout=240,cwd=ROOT,run=subprocess.run)
            if p.returncode: raise RuntimeError
            data=json.loads(p.stdout)
        for row in data: append(measure(row))
        return 0
    except Exception:
        print("SYSTEM_FAILURE candidate_outcomes"); return 4
if __name__=="__main__":raise SystemExit(main())
