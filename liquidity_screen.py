"""Pre-research volume and price screen, read from one daily whole-market table.

A Massive grouped-daily request covers every stock for one session, so research
never spends per-lead calls that would compete with the autotrader's own volume
gate. This only saves research time: a missing, stale or damaged table lets every
lead through, and the autotrader's fresh check stays the authority.
"""
from __future__ import annotations
import datetime as dt
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

import market_calendar
import position_caps
from research_budget import ResearchDeadlineExceeded, active_deadline

NY=ZoneInfo('America/New_York')
WINDOW_DAYS=60       # Calendar range of market_data.consolidated_daily_bars.
FEWEST_BARS=39       # That request's limit=40 is loose: 39-42+ bars come back.
MIN_SESSIONS=35      # Tolerate a few unpublished sessions, never a thin average.
MIN_SYMBOLS=5000     # A real US session lists well over this many tickers.
SPLIT_RATIO=0.85     # A larger one-day fall may be a split (5:4 up) that rescales volume.
ASK,KEEP=8,5         # Leads requested while screening; leads researched.
SETTLE=dt.timedelta(minutes=15)
VERSION=1


def completed_session(now:dt.datetime)->dt.date:
    """Latest session whose close (plus settle time) has passed."""
    local=now.astimezone(NY);day=local.date();close=market_calendar.regular_close(day)
    if close is None or local<dt.datetime.combine(day,close,NY)+SETTLE:day-=dt.timedelta(days=1)
    while not market_calendar.is_trading_day(day):day-=dt.timedelta(days=1)
    return day


def expected_sessions(latest:dt.date)->list[dt.date]:
    """Newest first: the range the autotrader will average on the next trading day."""
    use_day=latest+dt.timedelta(days=1)
    while not market_calendar.is_trading_day(use_day):use_day+=dt.timedelta(days=1)
    span=(latest-(use_day-dt.timedelta(days=WINDOW_DAYS))).days
    days=(latest-dt.timedelta(days=n) for n in range(span+1))
    return [day for day in days if market_calendar.is_trading_day(day)]


def _write(path:Path,value)->None:
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd,temporary=tempfile.mkstemp(dir=path.parent,suffix='.tmp')  # 0600, unique per writer
    try:
        with os.fdopen(fd,'w') as handle:json.dump(value,handle,separators=(',',':'),allow_nan=False)
        os.replace(temporary,path)
    except BaseException:
        os.unlink(temporary);raise


def _finite(value)->bool:
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)


def _read_session(path:Path)->dict|None:
    """A saved session, or None (and removed, so it is fetched again) if damaged."""
    try:
        rows=json.loads(path.read_text())
        if len(rows)>=MIN_SYMBOLS and all(_finite(c) and c>0 and _finite(v) and v>=0 for c,v in rows.values()):return rows
    except FileNotFoundError:return None
    except (ValueError,TypeError,AttributeError):pass
    path.unlink(missing_ok=True);return None


def _build(newest_first:list[dict])->dict:
    """Best-case average volume and last close per ticker.

    The autotrader may average any of the newest 39+ sessions, so the largest of
    those averages is kept: a lead is dropped only if every such window fails.
    Volume before a sharp fall is scaled up as if the fall were a forward split,
    because saved sessions keep their pre-split share counts.
    """
    total={};count={};last={};later={};scale={};best={}
    for index,rows in enumerate(newest_first,1):
        for symbol,(close,volume) in rows.items():
            if symbol not in later:last[symbol]=close;scale[symbol]=1.0
            elif later[symbol]<=close*SPLIT_RATIO:scale[symbol]*=close/later[symbol]
            later[symbol]=close
            total[symbol]=total.get(symbol,0.0)+volume*scale[symbol];count[symbol]=count.get(symbol,0)+1
        if index>=min(FEWEST_BARS,len(newest_first)):
            for symbol in total:best[symbol]=max(best.get(symbol,0.0),total[symbol]/count[symbol])
    return {symbol:[best[symbol],last[symbol]] for symbol in best}


def refresh(directory:Path,*,now:dt.datetime,fetch,max_requests:int=4,pause:float=0.0)->dict:
    """Fetch missing sessions (newest first), then rebuild the table atomically."""
    latest=completed_session(now);window=expected_sessions(latest);store=directory/'sessions'
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    paths={day:store/f'{day.isoformat()}.json' for day in window}
    missing=[day for day in window if not paths[day].exists()]
    table,_=load_table(directory,now=now)
    if not missing and table and table.get('sessions')==len(window):return {'status':'ready','session':latest.isoformat(),'fetched':0}
    fetched=0
    for index,day in enumerate(missing[:max_requests]):
        if index and pause:time.sleep(pause)
        rows=fetch(day)
        if rows and len(rows)>=MIN_SYMBOLS:_write(paths[day],rows);fetched+=1
    saved={day:rows for day in window if (rows:=_read_session(paths[day])) is not None}
    have=list(saved)
    result={'status':'incomplete','session':latest.isoformat(),'fetched':fetched,'sessions':len(have)}
    if latest not in have or len(have)<MIN_SESSIONS:return result
    rows=_build([saved[day] for day in have])
    _write(directory/'table.json',{'version':VERSION,'session':latest.isoformat(),'sessions':len(have),'rows':rows})
    keep=set(paths.values())
    for path in store.glob('*.json'):
        if path not in keep:path.unlink(missing_ok=True)
    return {**result,'status':'ready'}


def load_table(directory:Path,*,now:dt.datetime)->tuple[dict|None,str]:
    """Return the table only when it covers the last completed session."""
    try:table=json.loads((directory/'table.json').read_text())
    except FileNotFoundError:return None,'table_missing'
    except (OSError,ValueError):return None,'table_invalid'
    if not isinstance(table,dict) or table.get('version')!=VERSION or not isinstance(table.get('rows'),dict) or len(table['rows'])<MIN_SYMBOLS:return None,'table_invalid'
    if table.get('session')!=completed_session(now).isoformat():return None,'table_stale'
    return table,'ready'


def _reason(row,cfg:dict)->str|None:
    if row is None:return 'no_market_data'
    average,price=row
    if not (_finite(price) and price>0 and _finite(average) and average>=0):raise ValueError('damaged table row')
    if price<cfg['min_price_usd']:return 'price_below_minimum'
    if price>position_caps.max_share_price(cfg):return 'price_above_cap'
    if average<cfg['min_average_volume']:return 'low_volume'
    return None


def apply(leads:list[dict],table:dict,cfg:dict)->tuple[list[dict],dict]:
    """Drop leads the autotrader would refuse; keep the best remaining in order."""
    kept=[];dropped=[]
    for lead in leads:
        row=table['rows'].get(lead['symbol']);reason=_reason(row,cfg)
        if reason is None:kept.append(lead);continue
        average,price=row or (None,None)
        dropped.append({'symbol':lead['symbol'],'reason':reason,'average_volume':average,'price':price})
    return kept[:KEEP],{'status':'applied','session':table['session'],'dropped':dropped,'over_limit':[c['symbol'] for c in kept[KEEP:]]}


def main(argv:list[str]|None=None)->int:
    """Best effort by design: a failed refresh must never fail a trading cycle."""
    args=sys.argv[1:] if argv is None else argv
    backfill='--backfill' in args
    try:
        import market_data
        directory=Path(__file__).resolve().parent/'private'/'liquidity_screen'
        # Massive allows about five requests a minute; backfill paces itself.
        with active_deadline(time.monotonic()+(1800 if backfill else 90)):
            result=refresh(directory,now=dt.datetime.now(dt.timezone.utc),fetch=market_data.grouped_daily_closes,
                max_requests=WINDOW_DAYS if backfill else 4,pause=13.0 if backfill else 0.0)
        print(f"liquidity_screen refresh {result['status']} session={result['session']} fetched={result['fetched']}")
    except (Exception,ResearchDeadlineExceeded) as error:  # the deadline is a BaseException
        print('liquidity_screen refresh unavailable')
        print(type(error).__name__,file=sys.stderr)
    return 0


if __name__=='__main__':raise SystemExit(main())
