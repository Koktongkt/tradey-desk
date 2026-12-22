#!/usr/bin/env python3
"""Minimal MCP client for Alpaca's official stdio server.

Only this process receives Alpaca credentials. It emits broker data/order
responses as JSON. It never calls a decision model.
"""
from __future__ import annotations
import asyncio,json,math,re,sys,time
from datetime import datetime,timezone,timedelta
from typing import Any
from zoneinfo import ZoneInfo
import entry_eligibility
from fastmcp import Client
from broker_credentials import configured_alpaca_env
from broker_normalization import ENTRY_QUOTE_FEED, average_volume, delayed_quote_request, entry_quote, find_mapping_with_keys, latest_trade_request, symbol_mapping, tool_arguments
from market_calendar import regular_close
from market_data import consolidated_daily_bars

def text_result(result:Any)->Any:
    parts=[]
    for c in getattr(result,"content",[]):
        if hasattr(c,"text"): parts.append(c.text)
    raw="\n".join(parts)
    try:return json.loads(raw)
    except Exception:return {"text":raw}

def unwrap(x:Any)->Any:
    if isinstance(x,dict):
        if "_alpaca_mcp_security" in x:
            if set(x)!={"_alpaca_mcp_security","data"} or not isinstance(x["_alpaca_mcp_security"],dict):
                raise RuntimeError("broker_security_envelope_unverified")
            # Transport metadata is untrusted; only data contains broker truth.
            payload=x["data"]
            while isinstance(payload,dict) and len(payload)==1:
                key=next(iter(payload))
                if key not in ("data","result","orders","positions","assets","bars","quotes"):break
                payload=payload[key]
            if not isinstance(payload,(dict,list)):
                raise RuntimeError("broker_security_envelope_unverified")
            return payload
        for k in ("data","result","orders","positions","assets","bars","quotes"):
            if k in x and len(x)==1:return x[k]
    return x

class Alpaca:
    def __init__(self,s:Client,tools:dict[str,dict[str,Any]]):self.s=s;self.tools=tools
    async def call(self,name:str,values:dict[str,Any]|None=None)->Any:
        if name not in self.tools:raise RuntimeError(f"missing tool {name}")
        props=self.tools[name].get("properties",{}); vals=values or {}; args=tool_arguments(props,vals)
        raw=text_result(await self.s.call_tool(name,args))
        normalized=unwrap(raw)
        if name=="get_all_positions" and isinstance(raw,dict) and "_alpaca_mcp_security" in raw:
            # Unknown envelope payloads must not fall through listish to [].
            if not isinstance(normalized,list) or any(not isinstance(row,dict) for row in normalized):
                raise RuntimeError("managed_positions_unverified")
        return normalized

def first_dict(x:Any)->dict[str,Any]:
    if isinstance(x,dict):return x
    if isinstance(x,list) and x and isinstance(x[0],dict):return x[0]
    return {}

def normalize_readback(raw:Any)->dict[str,Any]:
    return find_mapping_with_keys(raw,{"status"}) or first_dict(raw)

async def readback_order(a:Alpaca,ref:str)->dict[str,Any]:
    raw=await a.call("get_order_by_client_id",{"client_order_id":ref})
    return normalize_readback(raw)

async def readback_orders(a:Alpaca,refs:list[str])->list[dict[str,Any]]:
    raw_orders=await asyncio.gather(*(
        a.call("get_order_by_client_id",{"client_order_id":ref}) for ref in refs
    ))
    return [normalize_readback(raw) for raw in raw_orders]

def listish(x:Any)->list[Any]:
    if isinstance(x,list):return x
    if isinstance(x,dict):
        for k in ("data","orders","positions","bars"):
            if isinstance(x.get(k),list):return x[k]
            if isinstance(x.get(k),dict):
                vals=list(x[k].values());return vals[0] if vals and isinstance(vals[0],list) else vals
    return []

def symbol_bars(x:Any,symbol:str)->list[dict[str,Any]]:
    if isinstance(x,dict):
        if symbol in x and isinstance(x[symbol],list):return [b for b in x[symbol] if isinstance(b,dict)]
        for v in x.values():
            found=symbol_bars(v,symbol)
            if found:return found
    return []

def finite_number(value:Any,*,positive:bool=False)->float|None:
    try:number=float(value)
    except (TypeError,ValueError,OverflowError):return None
    if not math.isfinite(number) or (positive and number<=0):return None
    return number

def named_mapping(value:Any,names:tuple[str,...])->dict[str,Any]:
    if isinstance(value,dict):
        for name in names:
            if isinstance(value.get(name),dict):return value[name]
        for nested in value.values():
            found=named_mapping(nested,names)
            if found:return found
    elif isinstance(value,list):
        for nested in value:
            found=named_mapping(nested,names)
            if found:return found
    return {}

def snapshot_symbol(value:Any,symbol:str)->dict[str,Any]:
    if isinstance(value,dict):
        for key,nested in value.items():
            if str(key).upper()==symbol.upper() and isinstance(nested,dict):return nested
        for nested in value.values():
            found=snapshot_symbol(nested,symbol)
            if found:return found
    elif isinstance(value,list):
        for nested in value:
            found=snapshot_symbol(nested,symbol)
            if found:return found
    return {}

def safe_holding(row:Any)->dict[str,float|str|None]|None:
    if not isinstance(row,dict):return None
    symbol=str(row.get("symbol") or "").upper()
    if not re.fullmatch(r"[A-Z]{1,6}",symbol) or str(row.get("side") or "long").lower()!="long":return None
    source={
        "quantity":row.get("qty"),"average_entry_price":row.get("avg_entry_price"),
        "current_price":row.get("current_price"),"market_value":row.get("market_value"),
        "cost_basis":row.get("cost_basis"),"unrealized_pl_usd":row.get("unrealized_pl"),
        "unrealized_return_pct":row.get("unrealized_plpc"),
        "day_pl_usd":row.get("unrealized_intraday_pl"),"day_return_pct":row.get("change_today"),
    }
    values={key:finite_number(value,positive=key in {"quantity","average_entry_price","current_price","market_value","cost_basis"}) for key,value in source.items()}
    if any(values[key] is None for key in ("quantity","average_entry_price","current_price","market_value","cost_basis")):return None
    for key in ("unrealized_return_pct","day_return_pct"):
        if values[key] is not None:values[key]=round(values[key]*100,4)
    return {"symbol":symbol,**values}

def earnings_state(event_at:Any,calendar:Any,now:datetime|None=None)->tuple[str,int|None]:
    """Classify a sourced earnings date/time and count broker-calendar sessions."""
    try:
        raw=str(event_at)
        current=now or datetime.now(timezone.utc)
        ny=ZoneInfo("America/New_York")
        current_date=current.astimezone(ny).date()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}",raw):
            event_date=datetime.fromisoformat(raw).date()
            if event_date<current_date:return "reported",None
        else:
            event=datetime.fromisoformat(raw.replace("Z","+00:00"))
            if event.tzinfo is None:raise ValueError
            if event<=current:return "reported",None
            event_date=event.astimezone(ny).date()
        if event_date==current_date:return "upcoming",0
        rows=listish(calendar)
        session_dates=set()
        for row in rows:
            if not isinstance(row,dict):raise ValueError
            raw=row.get("date") or row.get("session")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(raw)):raise ValueError
            session_dates.add(datetime.fromisoformat(str(raw)).date())
        if not session_dates:return "unknown",None
        if event_date>max(session_dates):return "outside_window",None
        return "upcoming",sum(current_date<d<=event_date for d in session_dates)
    except Exception:
        return "unknown",None

NY=ZoneInfo("America/New_York")
# Historical SIP bars are only licensed once 15 minutes old; ask for a safe margin.
SIP_DELAY=timedelta(minutes=20)

def provider_error(x:Any)->bool:
    if isinstance(x,dict):
        if x.get("error") not in (None,"",False,{}):return True
        return any(provider_error(v) for v in x.values())
    if isinstance(x,list):return any(provider_error(v) for v in x)
    return False

def _bar_time(bar:dict[str,Any])->datetime|None:
    try:return datetime.fromisoformat(str(bar.get("t") or bar.get("timestamp")).replace("Z","+00:00"))
    except ValueError:return None

def completed_daily_bars(raw:Any,symbol:str,now:datetime)->list[tuple[str,float]]:
    """(NY session date, close) for completed sessions only, ascending."""
    today=now.astimezone(NY)
    session_done=today.hour*60+today.minute>=16*60+20
    out={}
    for bar in symbol_bars(raw,symbol):
        stamp=_bar_time(bar);close=finite_number(bar.get("c") if bar.get("c") is not None else bar.get("close"),positive=True)
        if stamp is None or close is None:continue
        day=stamp.date() if stamp.tzinfo is None else stamp.astimezone(NY).date()
        if day>today.date() or (day==today.date() and not session_done):continue
        out[day.isoformat()]=close
    return sorted(out.items())

async def daily_closes(a:Alpaca,symbol:str,start:str,now:datetime,adjustment:str|None=None)->list[tuple[str,float]]:
    args={"symbol":symbol,"timeframe":"1Day","start":start,"end":(now-SIP_DELAY).isoformat(),"limit":10000}
    if adjustment:args["adjustment"]=adjustment
    raw=await a.call("get_stock_bars",args)
    if provider_error(raw):raise RuntimeError("market_data_unavailable")
    return completed_daily_bars(raw,symbol,now)

async def bars_by_symbol(a:Alpaca,symbols:list[str],args:dict[str,Any],size:int)->dict[str,list[dict[str,Any]]]:
    """Bars for many symbols in few calls: one call per symbol exceeds the feed's rate limit.

    A symbol missing from a failed, truncated or incomplete batch is read again
    alone; the feed leaves out one of two tickers it maps to the same company.
    A symbol whose own read fails is left out.
    """
    gate=asyncio.Semaphore(4)
    async def read(batch:list[str])->dict[str,list[dict[str,Any]]]:
        found:dict[str,list[dict[str,Any]]]={}
        try:
            async with gate:raw=await a.call("get_stock_bars",{**args,"symbol":",".join(batch),"limit":10000})
            if not provider_error(raw) and not raw.get("next_page_token"):found={s:symbol_bars(raw,s) for s in batch}
        except Exception:pass
        if len(batch)>1:
            for part in await asyncio.gather(*(read([s]) for s in batch if not found.get(s))):found.update(part)
        return found
    parts=await asyncio.gather(*(read(symbols[i:i+size]) for i in range(0,len(symbols),size)))
    return {s:rows for part in parts for s,rows in part.items()}

async def entry_prices(a:Alpaca,wanted:list[tuple[str,datetime]],now:datetime)->dict[tuple[str,datetime],tuple[float,float]]:
    """(stock, SPY) at the first consolidated 5-minute open at or after each time, same session."""
    out={};sessions:dict[Any,list[tuple[str,datetime]]]={}
    for symbol,at in wanted:sessions.setdefault(at.astimezone(NY).date(),[]).append((symbol,at))
    for day,items in sessions.items():
        close=regular_close(day);start=min(at for _,at in items)
        end=min(datetime.combine(day,close,NY)-timedelta(minutes=1),now-SIP_DELAY) if close else start
        if end<=start:continue
        raw=await bars_by_symbol(a,["SPY",*sorted({s for s,_ in items}-{"SPY"})],{"timeframe":"5Min","adjustment":"split",
            "start":start.astimezone(timezone.utc).isoformat(),"end":end.astimezone(timezone.utc).isoformat()},15)
        def first(symbol:str,at:datetime)->tuple[datetime,float]|None:
            points=((_bar_time(b),finite_number(b.get("o") if b.get("o") is not None else b.get("open"),positive=True)) for b in raw.get(symbol,[]))
            return min(((t,p) for t,p in points if t is not None and t.tzinfo and p is not None and t>=at),default=None)
        for symbol,at in items:
            stock=first(symbol,at);spy=first("SPY",stock[0]) if stock else None
            if spy:out[symbol,at]=(stock[1],spy[1])
    return out

async def candidate_outcome_prices(a:Alpaca,candidates:list[Any])->list[dict[str,Any]]:
    """Closes 1/3/5/10/30 completed sessions after entry, with SPY alongside.

    A candidate with ``entry_at`` is scored from the first price at or after it,
    read once and then passed back as ``known_entry``. One without it (shadow
    calibration) supplies its own entry price and counts from ``researched_at``.
    Reads are batched. A benchmark failure or a failure of every symbol raises,
    so the nightly job reports it instead of silently publishing nothing.
    """
    now=datetime.now(timezone.utc)
    rows=[]
    for c in candidates if isinstance(candidates,list) else []:
        if not isinstance(c,dict):continue
        symbol=str(c.get("symbol","")).upper()
        try:at=datetime.fromisoformat(str(c.get("researched_at")).replace("Z","+00:00"))
        except ValueError:continue
        if not re.fullmatch(r"[A-Z]{1,6}",symbol) or at.tzinfo is None or (not c.get("entry_at") and (finite_number(c.get("spy_price"),positive=True) is None or finite_number(c.get("price"),positive=True) is None)):continue
        if c.get("entry_at"):
            at=datetime.fromisoformat(c["entry_at"])
            if at>=now-SIP_DELAY:continue  # not buyable yet, or too recent to read
        rows.append((c,symbol,at))
    if not rows:return []
    earliest=min(at for _,_,at in rows).astimezone(timezone.utc).date()
    symbols=["SPY",*sorted({s for _,s,_ in rows}-{"SPY"})]
    args={"timeframe":"1Day","start":earliest.isoformat(),"end":(now-SIP_DELAY).isoformat()}
    if any(c.get("entry_at") for c,_,_ in rows):args["adjustment"]="split"
    # Each response holds at most 10,000 bars across its symbols.
    raw=await bars_by_symbol(a,symbols,args,max(1,min(50,9000//((now.date()-earliest).days+1))))
    fetched={s:completed_daily_bars({s:bars},s,now) for s,bars in raw.items()}
    if fetched.get("SPY") is None:raise RuntimeError("outcome_benchmark_unavailable")
    if len(symbols)>1 and not any(s in fetched for s in symbols[1:]):raise RuntimeError("outcome_market_data_unavailable")
    entries=await entry_prices(a,[(s,at) for c,s,at in rows if c.get("entry_at") and not c.get("known_entry") and fetched.get(s)],now)
    out=[]
    for c,symbol,at in rows:
        closes=fetched.get(symbol)
        if not closes:continue
        extra={};price,spy_price=c.get("price"),c.get("spy_price")
        if c.get("entry_at"):
            session=at.astimezone(NY).date().isoformat();session_close=dict(closes).get(session);known=c.get("known_entry");bought=entries.get((symbol,at))
            if session_close is None or not (known or bought):continue
            price,spy_price=(known["entry_price"],known["spy_entry"]) if known else bought
            # A later split rescales every close, so the entry follows. A smaller change is a corrected close.
            if known and abs(session_close/known["entry_session_close"]-1)>.04:price*=session_close/known["entry_session_close"]
            extra={"entry_basis":"buyable_v1","entry_session":session,"entry_session_close":session_close}
        # Session h is the h-th regular close after research (same day if researched before 16:00 ET).
        local=at.astimezone(NY);first=local.date().isoformat()
        sb=[x for x in closes if x[0]>first or (x[0]==first and local.hour<16)];pb=dict(fetched["SPY"])
        prices={};spy_prices={}
        for h in (1,3,5,10,30):
            if len(sb)>=h and sb[h-1][0] in pb:prices[str(h)]=sb[h-1][1];spy_prices[str(h)]=pb[sb[h-1][0]]
        if prices:out.append({"candidate_id":c.get("candidate_id"),"symbol":symbol,"researched_at":c["researched_at"],"entry_price":round(float(price),6),"spy_entry":float(spy_price),"prices":prices,"spy_prices":spy_prices,"traded":bool(c.get("traded")),**extra})
    return out

def _history_points(raw:Any)->list[tuple[str,float]]:
    data=raw if isinstance(raw,dict) else {}
    stamps,equity=data.get("timestamp"),data.get("equity")
    if not isinstance(stamps,list) or not isinstance(equity,list) or len(stamps)!=len(equity):raise RuntimeError("portfolio_history_invalid")
    out={}
    for stamp,value in zip(stamps,equity):
        number=finite_number(value,positive=True)
        if isinstance(stamp,bool) or not isinstance(stamp,(int,float)) or number is None:continue
        out[datetime.fromtimestamp(stamp,NY).date().isoformat()]=round(number,2)
    return sorted(out.items())

async def _history_block(a:Alpaca,start:Any)->dict[str,Any]:
    """Daily broker equity plus dividend-adjusted SPY closes (total return) since start."""
    if start is None:return {}
    try:
        day=datetime.fromisoformat(str(start)).date()
        now=datetime.now(timezone.utc)
        if not now.date()-timedelta(days=3700)<=day<=now.date():raise ValueError
        raw,spy=await asyncio.gather(
            a.call("get_portfolio_history",{"start":f"{day.isoformat()}T00:00:00Z","end":now.isoformat().replace("+00:00","Z"),"timeframe":"1D"}),
            daily_closes(a,"SPY",day.isoformat(),now,adjustment="all"))
        equity=_history_points(raw)
        if not equity or not spy:raise RuntimeError("history_empty")
        return {"history":{"equity":[list(x) for x in equity],"spy":[list(x) for x in spy],"spy_adjustment":"all"}}
    except Exception as error:
        return {"history":None,"history_error":str(error) if str(error) in {"market_data_unavailable","portfolio_history_invalid","history_empty"} else "history_unavailable"}


async def complete_open_orders(a:Alpaca)->list[dict[str,Any]]:
    """Bounded complete nested read; a full page might truncate, so block.

    Do not paginate via exclusive timestamps: equal-time orders can be lost.
    Unknown/manual orders remain in this exact list for shared reconciliation.
    """
    raw=await a.call("get_orders",{"status":"open","nested":True,"limit":500})
    if isinstance(raw,dict) and set(raw)=={"orders"}:raw=raw["orders"]
    if not isinstance(raw,list) or len(raw)>=500 or any(not isinstance(row,dict) for row in raw):
        raise RuntimeError("managed_open_orders_unverified")
    return raw


async def operation(a:Alpaca,op:str,p:dict[str,Any])->Any:
    if op in {"exit_snapshot","reprice_exit","exit_readback"}:
        return await exit_operation(a,op,p)
    if op=="portfolio":
        now=datetime.now(timezone.utc)
        account,positions,spy_snapshot=await asyncio.gather(
            a.call("get_account_info"),
            a.call("get_all_positions"),
            a.call("get_stock_snapshot",{"symbol":"SPY","feed":"iex"}),
        )
        ac=next((found for key in ("equity","cash","long_market_value","short_market_value")
                 if (found:=find_mapping_with_keys(account,{key}))),{})
        balances={key:finite_number(ac.get(key)) if not isinstance(ac.get(key),bool) else None
                  for key in ("equity","cash","long_market_value","short_market_value")}
        equity=balances["equity"]
        cash=balances["cash"]
        long_value,short_value=balances["long_market_value"],balances["short_market_value"]
        # Account-wide signed net market value, never a sum of filtered public holdings.
        positions_value=finite_number(long_value+short_value) if long_value is not None and long_value>=0 and short_value is not None and short_value<=0 else None
        difference=finite_number(equity-(cash+positions_value)) if equity is not None and cash is not None and positions_value is not None else None
        if difference is not None:difference=round(difference,4)
        last_equity=finite_number(ac.get("last_equity"),positive=True)
        day_return=round((equity/last_equity-1)*100,4) if equity is not None and last_equity is not None else None
        day_pl=round(equity-last_equity,4) if equity is not None and last_equity is not None else None
        spy=snapshot_symbol(spy_snapshot,"SPY")
        daily=named_mapping(spy,("dailyBar","daily_bar"))
        previous=named_mapping(spy,("prevDailyBar","prev_daily_bar","previousDailyBar","previous_daily_bar"))
        spy_current=finite_number(daily.get("c") if daily.get("c") is not None else daily.get("close"),positive=True)
        spy_previous=finite_number(previous.get("c") if previous.get("c") is not None else previous.get("close"),positive=True)
        spy_return=round((spy_current/spy_previous-1)*100,4) if spy_current is not None and spy_previous is not None else None
        holdings=[holding for row in listish(positions) if (holding:=safe_holding(row)) is not None]
        return {
            "captured_at":now.isoformat().replace("+00:00","Z"),"feed":"alpaca_paper_iex",
            "summary":{
                "total_balance_usd":equity,"cash_usd":cash,"positions_value_usd":positions_value,
                "balance_reconciliation_difference_usd":difference,
                "day_pl_usd":day_pl,"day_return_pct":day_return,"spy_day_return_pct":spy_return,
                "day_excess_pct":round(day_return-spy_return,4) if day_return is not None and spy_return is not None else None,
            },
            "holdings":sorted(holdings,key=lambda row:str(row["symbol"])),
            **(await _history_block(a,p.get("history_start"))),
        }
    if op in {"snapshot","review"}:
        symbol=str((p.get("order") or {}).get("symbol") or p.get("symbol") or "").upper()
        if not symbol:raise RuntimeError("symbol required")
        now=datetime.now(timezone.utc)
        read_started=now
        monotonic_start=time.monotonic()
        account,positions,orders,asset,trades,delayed,technical_bars=await asyncio.gather(
            a.call("get_account_info"),
            a.call("get_all_positions"),
            complete_open_orders(a),
            a.call("get_asset",{"symbol":symbol}),
            a.call("get_stock_trades",latest_trade_request(symbol,now)),
            a.call("get_stock_latest_quote",delayed_quote_request(symbol)),
            asyncio.to_thread(consolidated_daily_bars,symbol),
        )
        calendar=[]
        event_at=p.get("earnings_event_at")
        planned_exit_at=p.get("planned_exit_at")
        # Fetch an authoritative bounded window even for a same-day exit: expiry
        # metadata needs the next actual session (holidays are never inferred).
        ny=ZoneInfo("America/New_York")
        calendar_start=now.astimezone(ny).date()
        bound=calendar_start+timedelta(days=90)
        calendar_end=calendar_start+timedelta(days=7)
        exit_date=None
        if planned_exit_at is not None:
            try:
                parsed=datetime.fromisoformat(str(planned_exit_at).replace("Z","+00:00"))
                if parsed.tzinfo is None or parsed<now:raise ValueError
                exit_date=parsed.astimezone(ny).date()
                if exit_date>bound:raise ValueError
            except (ValueError,TypeError,OverflowError) as error:
                raise RuntimeError("entry_calendar_unavailable") from error
            # Padding requests candidates only; actual sessions below prove coverage.
            calendar_end=min(bound,max(calendar_end,exit_date+timedelta(days=14)))
        # Earnings never defines required coverage: the holding period and
        # actual-session blackout proof below do. Distance may be non-exact.
        calendar=await a.call("get_calendar",{"start":calendar_start.isoformat(),"end":calendar_end.isoformat(),"date_type":"TRADING"})
        # The entry observation binds start/end wall times and the actual
        # monotonic read window around the snapshot/review reads.
        read_finished=datetime.now(timezone.utc)
        # Entry-authorization reads are strict on both transport paths:
        # malformed non-envelope position payloads never normalize to [].
        if not isinstance(positions,list) or any(not isinstance(row,dict) for row in positions):
            raise RuntimeError("managed_positions_unverified")
        entry_observation=entry_eligibility.entry_observation(
            started_at=read_started,finished_at=read_finished,
            duration_seconds=time.monotonic()-monotonic_start,
            positions=listish(positions),open_orders=listish(orders))
        # Only broker regular open/close fields can authorize entry deadlines.
        # Never substitute extended-session fields or guessed weekday hours.
        import entry_expiry
        rows=listish(calendar)
        if not isinstance(calendar,list) and not (isinstance(calendar,dict) and set(calendar)=={"data"} and isinstance(calendar["data"],list)):
            raise RuntimeError("entry_calendar_invalid")
        try:
            parsed_calendar=entry_expiry.sessions(rows)
        except (ValueError,TypeError,OverflowError,RuntimeError) as error:
            token=str(error) if str(error) in {"entry_calendar_invalid","entry_calendar_unavailable"} else "entry_calendar_invalid"
            raise RuntimeError(token) from error
        if any(not calendar_start.isoformat()<=row[0]<=calendar_end.isoformat() for row in parsed_calendar):
            raise RuntimeError("entry_calendar_invalid")
        if exit_date is not None:
            blackout=p.get("earnings_blackout_sessions",2)
            if type(blackout) is not int or not 0<=blackout<=90:
                raise RuntimeError("entry_calendar_invalid")
            # Require the entry anchor and actual post-exit sessions, not guessed
            # calendar-day padding. This also proves next-session entry expiry.
            if (parsed_calendar[0][0]!=calendar_start.isoformat()
                    or sum(row[0]>exit_date.isoformat() for row in parsed_calendar)<max(blackout,1)):
                raise RuntimeError("entry_calendar_unavailable")
        earnings_status,earnings_sessions_away=earnings_state(event_at,calendar,now)
        earnings_sessions_lower_bound=(sum(row[0]>calendar_start.isoformat() for row in parsed_calendar)
                                       if earnings_status=="outside_window" else None)
        trading_sessions=[]
        for row in listish(calendar):
            value=row.get("date") or row.get("session") if isinstance(row,dict) else row
            if value:trading_sessions.append(str(value)[:10])
        ac=find_mapping_with_keys(account,{"buying_power","cash"})
        funding={key:finite_number(ac.get(key)) if not isinstance(ac.get(key),bool) else None
                 for key in ("cash","buying_power")}
        funding={key:value if value is not None and value>=0 else None for key,value in funding.items()}
        ar=symbol_mapping(asset,symbol) or first_dict(asset)
        return {
            "captured_at":now.isoformat().replace("+00:00","Z"),
            "buying_power":funding["buying_power"],
            "cash":funding["cash"],
            # Cash changes on fill, not submission (Alpaca developer relations,
            # forum t/12745/2). Official orders docs: BP already includes holds.
            # Margin multiplier does not authorize strategy margin spending.
            "cash_semantics":"gross",
            "buying_power_semantics":"available_net",
            "positions":listish(positions),
            "open_orders":listish(orders),
            "entry_observation":entry_observation,
            "asset":{"symbol":symbol,"tradable":ar.get("tradable"),"class":ar.get("class") or ar.get("asset_class"),"exchange":ar.get("exchange"),"name":ar.get("name"),"fractionable":ar.get("fractionable"),"leveraged":ar.get("leveraged",False),"inverse":ar.get("inverse",False)} if ar else None,
            "quote":entry_quote(trades,delayed,symbol,now),
            "quote_feed":ENTRY_QUOTE_FEED,
            "average_volume":average_volume(technical_bars),
            "volume_feed":"massive_consolidated",
            "technical_bars":technical_bars,
            "technical_bars_feed":"massive_consolidated_completed_daily",
            "earnings_status":earnings_status,
            "earnings_sessions_away":earnings_sessions_away,
            "earnings_sessions_lower_bound":earnings_sessions_lower_bound,
            "trading_sessions":trading_sessions,
            "trading_calendar":[{key:row.get(key) for key in ("date","open","close")} for row in listish(calendar) if isinstance(row,dict)],
        }
    if op=="place":
        o=p["order"]
        return await a.call("place_stock_order",{"symbol":o["symbol"],"side":"buy" if o["action"]=="BUY" else "sell","type":"limit","qty":o["quantity"],"time_in_force":"gtc","limit_price":o["limit_price"],"client_order_id":p["client_order_id"],"order_class":"bracket","take_profit_limit_price":o["target"],"stop_loss_stop_price":o["stop"]})
    if op=="protect":
        return await a.call("place_stock_order",{
            "symbol":p["symbol"],"side":"sell","type":"limit","qty":p["quantity"],
            "time_in_force":"gtc","take_profit_limit_price":p["target"],
            "client_order_id":p["client_order_id"],"order_class":"oco",
            "stop_loss_stop_price":p["stop"],
        })
    if op=="reconcile_many":
        refs=p.get("client_order_ids")
        if (
            not isinstance(refs,list) or not 1<=len(refs)<=100
            or any(not isinstance(ref,str) or not ref or len(ref)>128 for ref in refs)
        ):
            raise RuntimeError("client_order_ids required")
        return {"orders":await readback_orders(a,refs)}
    if op=="reconcile":
        return await readback_order(a,p["client_order_id"])
    if op=="reconciliation_snapshot":
        refs=p.get("client_order_ids")
        if (
            not isinstance(refs,list) or not 0<=len(refs)<=500
            or any(not isinstance(ref,str) or not ref or len(ref)>128 for ref in refs)
        ):
            raise RuntimeError("client_order_ids required")
        positions,opened=await asyncio.gather(
            a.call("get_all_positions"),
            complete_open_orders(a),
        )
        orders=await readback_orders(a,refs)
        return {
            "captured_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),
            "positions":listish(positions),
            "open_orders":listish(opened),
            "orders":orders,
        }
    if op=="outcomes":
        return await candidate_outcome_prices(a,p.get("candidates",[]))
    raise RuntimeError("unknown operation")

# --- Mechanical exit operations (exit_engine only) -------------------------
EXIT_ORDER_FIELDS=("id","client_order_id","symbol","side","qty","filled_qty","filled_avg_price","status",
                   "type","order_type","limit_price","stop_price","replaces","replaced_by","order_class","position_intent")
EXIT_LIVE={"new","accepted","held","partially_filled"}

def exit_order(raw:Any)->dict[str,Any]|None:
    o=normalize_readback(raw)
    if not isinstance(o,dict) or not o.get("id") or "error" in o:return None
    return {k:(None if o.get(k) is None else str(o.get(k))) for k in EXIT_ORDER_FIELDS}

def _exit_ref(value:Any)->str:
    if not isinstance(value,str) or not value or len(value)>128 or not re.fullmatch(r"[A-Za-z0-9._:-]+",value):
        raise RuntimeError("exit_payload_invalid")
    return value

def _exit_price(value:Any)->str:
    number=finite_number(value,positive=True)
    if number is None or not re.fullmatch(r"\d+(\.\d{1,2})?",str(value)):raise RuntimeError("exit_payload_invalid")
    return str(value)

async def exit_operation(a:Alpaca,op:str,p:dict[str,Any])->Any:
    if op=="exit_snapshot":
        symbols=p.get("symbols")
        if not isinstance(symbols,list) or not 0<len(symbols)<=20 or any(not isinstance(s,str) or not re.fullmatch(r"[A-Z]{1,6}",s) for s in symbols):
            raise RuntimeError("exit_payload_invalid")
        ny=ZoneInfo("America/New_York"); today=datetime.now(timezone.utc).astimezone(ny).date()
        try:start=datetime.fromisoformat(str(p.get("calendar_start"))).date()
        except ValueError as error:raise RuntimeError("exit_payload_invalid") from error
        if not today-timedelta(days=120)<=start<=today:raise RuntimeError("exit_payload_invalid")
        now=datetime.now(timezone.utc)
        positions,orders,calendar,*market=await asyncio.gather(
            a.call("get_all_positions"),complete_open_orders(a),
            a.call("get_calendar",{"start":start.isoformat(),"end":(today+timedelta(days=14)).isoformat(),"date_type":"TRADING"}),
            *(a.call("get_stock_trades",latest_trade_request(s,now)) for s in symbols),
            *(a.call("get_stock_latest_quote",delayed_quote_request(s)) for s in symbols))
        out={s:entry_quote(trades,delayed,s,now) for s,trades,delayed in zip(symbols,market,market[len(symbols):])}
        if not isinstance(positions,list) or any(not isinstance(r,dict) for r in positions):
            raise RuntimeError("managed_positions_unverified")
        return {"captured_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),"positions":positions,
                "open_orders":orders,"quotes":out,"quote_feed":ENTRY_QUOTE_FEED,
                "calendar":[{k:row.get(k) for k in ("date","open","close")} for row in listish(calendar) if isinstance(row,dict)]}
    if op=="reprice_exit":
        order_id=_exit_ref(p.get("order_id"));ref=_exit_ref(p.get("client_order_id"))
        price=_exit_price(p.get("limit_price"));expected=_exit_price(p.get("expected_limit_price"))
        call_error=None
        try:await a.call("replace_order_by_id",{"order_id":order_id,"limit_price":price,"client_order_id":ref})
        except Exception as error:call_error=type(error).__name__
        return await _exit_classify(a,order_id,ref,expected,price,call_error)
    if op=="exit_readback":
        # Read-only resolution of an interrupted or ambiguous reprice.
        order_id=_exit_ref(p.get("order_id"));ref=_exit_ref(p.get("client_order_id"))
        return await _exit_classify(a,order_id,ref,_exit_price(p.get("expected_limit_price")),
                                    _exit_price(p.get("limit_price")),None,settled=True)
    raise RuntimeError("unknown operation")

EXIT_DONE={"filled","canceled","cancelled","expired","done_for_day","rejected"}

async def _exit_classify(a:Alpaca,order_id:str,ref:str,expected:str,limit:str,call_error:str|None,settled:bool=False)->dict[str,Any]:
    """Classify from broker state: submitted / rejected / not_replaced / ambiguous."""
    old=exit_order(await a.call("get_order_by_id",{"order_id":order_id,"nested":False}))
    try:new=exit_order(await a.call("get_order_by_client_id",{"client_order_id":ref}))
    except Exception:new=None
    if new is None and old is not None and old["status"]=="replaced" and old["replaced_by"]:
        # The broker may ignore the requested client id; follow its own link.
        try:new=exit_order(await a.call("get_order_by_id",{"order_id":old["replaced_by"],"nested":False}))
        except Exception:new=None
    result={"old":old,"replacement":new,"call_error":call_error}
    if new is not None:
        valid=(old is not None and new["replaces"]==order_id and new["symbol"]==old["symbol"] and new["side"]=="sell"
               and finite_number(new["qty"])==finite_number(old["qty"])
               and finite_number(new["limit_price"])==finite_number(limit))
        return {**result,"outcome":"submitted" if valid else "ambiguous"}
    if old is not None and not old["replaced_by"]:
        if old["status"] in EXIT_DONE:
            return {**result,"outcome":"not_replaced"}
        unchanged=old["status"] in EXIT_LIVE and finite_number(old["limit_price"])==finite_number(expected)
        if unchanged and settled:
            return {**result,"outcome":"not_replaced"}  # a later readback: no call in flight
        if unchanged and call_error:
            return {**result,"outcome":"rejected"}  # never from a clean call with lagging readback
    return {**result,"outcome":"ambiguous"}

def alpaca_mcp_config()->dict[str,Any]:
    return {"mcpServers":{"alpaca":{"command":"uvx","args":["--with","fastmcp<4","alpaca-mcp-server"],"env":configured_alpaca_env()}}}

async def main()->int:
    op=sys.argv[1]; payload=json.loads(sys.stdin.read() or "{}")
    async with Client(alpaca_mcp_config()) as s:
        listing=await s.list_tools(); tools={t.name:t.inputSchema for t in listing}
        if op=="tools":
            print(json.dumps(tools,separators=(",",":"))); return 0
        a=Alpaca(s,tools); print(json.dumps(await operation(a,op,payload),separators=(",",":")))
    return 0
if __name__=="__main__":
    try:raise SystemExit(asyncio.run(main()))
    except Exception as e:
        from broker_errors import error_envelope
        print(json.dumps(error_envelope(e)),file=sys.stderr);raise SystemExit(3)
