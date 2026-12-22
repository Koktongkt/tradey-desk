import contextlib
import datetime as dt
import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import liquidity_screen as screen
import market_data
from test_discovery_selection import NOW

NY=ZoneInfo('America/New_York')
CFG={'liquidity_screen_enabled':True,'min_average_volume':400000,'min_price_usd':1,'max_position_usd':750,'max_single_share_usd':1250}
MORNING=dt.datetime(2026,12,22,10,0,tzinfo=NY)  # Tuesday; Monday 12-21 is the last completed session
FILLER={f'Z{chr(65+i//676%26)}{chr(65+i//26%26)}{chr(65+i%26)}':[10.0,1_000_000] for i in range(screen.MIN_SYMBOLS)}


def market(**rows):return {**FILLER,'SPY':[600.0,70_000_000],**rows}


def lead(symbol):return {'symbol':symbol,'catalyst':'c','event_date':'2026-12-21','urls':['https://a.example/x']}


class RefreshTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.dir=Path(tmp.name)/'private'/'liquidity_screen'

    def build(self,rows=None,now=MORNING,by_day=None,**kw):
        calls=[]
        def fetch(day):
            calls.append(day);return (by_day or {}).get(day,market(**(rows or {})))
        kw.setdefault('max_requests',60)
        return screen.refresh(self.dir,now=now,fetch=fetch,**kw),calls

    def test_window_is_the_autotrader_lookup_range_on_the_next_trading_day(self):
        # consolidated_daily_bars asks for [today-60d, today]; Tuesday 12-22 reaches back to 10-23.
        sessions=screen.expected_sessions(dt.date(2026,12,21))
        self.assertEqual((sessions[0],sessions[-1],len(sessions)),(dt.date(2026,12,21),dt.date(2026,10,23),41));self.assertNotIn(dt.date(2026,11,26),sessions)
        # A Friday table is used on Monday, so its range starts 60 days before Monday.
        self.assertEqual(screen.expected_sessions(dt.date(2026,12,18))[-1],dt.date(2026,10,22))

    def test_average_is_the_mean_over_the_window(self):
        sessions=screen.expected_sessions(dt.date(2026,12,21))[:40]
        by_day={d:market(ABC=[20.0,600_000 if i%2 else 200_000]) for i,d in enumerate(sessions)}
        self.build(by_day=by_day)
        table,reason=screen.load_table(self.dir,now=MORNING)
        self.assertEqual(reason,'ready');self.assertEqual(table['rows']['ABC'],[400000.0,20.0]);self.assertEqual(table['session'],'2026-12-21')

    def test_daily_refresh_only_requests_the_new_session(self):
        self.build();result,calls=self.build(now=MORNING+dt.timedelta(days=1),max_requests=4)
        self.assertEqual(calls,[dt.date(2026,12,22)]);self.assertEqual(result['status'],'ready')
        again,calls=self.build(now=MORNING+dt.timedelta(days=1));self.assertEqual(calls,[]);self.assertEqual(again['status'],'ready')
        self.assertEqual(len(list((self.dir/'sessions').glob('*.json'))),len(screen.expected_sessions(dt.date(2026,12,22))))

    def test_table_built_from_fewer_sessions_is_rebuilt_once_files_are_complete(self):
        self.build();path=self.dir/'table.json';row=json.loads(path.read_text());path.write_text(json.dumps({**row,'sessions':36}))
        result,calls=self.build();self.assertEqual((calls,result['status']),([],'ready'));self.assertEqual(json.loads(path.read_text())['sessions'],41)

    def test_average_is_the_best_case_over_every_window_the_provider_may_return(self):
        # Massive treats limit=40 loosely (39-42+ bars seen live), so a lead is only
        # dropped when no plausible window clears the limit.
        sessions=screen.expected_sessions(dt.date(2026,12,21))  # 41, newest first
        old_low={d:market(ABC=[20.0,100_000 if d==sessions[-1] else 405_000]) for d in sessions}
        self.build(by_day=old_low);table,_=screen.load_table(self.dir,now=MORNING)
        self.assertAlmostEqual(table['rows']['ABC'][0],405_000)
        self.assertEqual(screen.apply([lead('ABC')],table,CFG)[1]['dropped'],[])

    def test_older_heavy_volume_still_counts(self):
        sessions=screen.expected_sessions(dt.date(2026,12,21))
        self.build(by_day={d:market(ABC=[20.0,4_100_000 if d==sessions[-1] else 0]) for d in sessions})
        self.assertAlmostEqual(screen.load_table(self.dir,now=MORNING)[0]['rows']['ABC'][0],100_000)

    def test_corrupt_session_file_is_refetched(self):
        for body in ('{bad','','[]','{"ABC":[1]}','{"ABC":[NaN,1]}'):
            with self.subTest(body=body):
                self.build();path=self.dir/'sessions'/'2026-12-10.json';path.write_text(body);(self.dir/'table.json').unlink()
                self.build();result,calls=self.build()
                self.assertEqual(result['status'],'ready');self.assertEqual(json.loads(path.read_text())['SPY'],[600.0,70_000_000])
                self.assertEqual(json.loads((self.dir/'table.json').read_text())['sessions'],41)

    def test_concurrent_writers_never_leave_a_damaged_file(self):
        path=self.dir/'sessions'/'x.json';rows=market();errors=[]
        def write():
            try:
                for _ in range(5):screen._write(path,rows)
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=write) for _ in range(4)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(errors,[]);self.assertEqual(len(json.loads(path.read_text())),len(rows));self.assertEqual([p.name for p in path.parent.iterdir()],['x.json'])

    def test_request_cap_and_newest_first(self):
        result,calls=self.build(max_requests=4)
        self.assertEqual(calls,[dt.date(2026,12,21),dt.date(2026,12,18),dt.date(2026,12,17),dt.date(2026,12,16)])
        self.assertEqual(result['status'],'incomplete');self.assertEqual(screen.load_table(self.dir,now=MORNING),(None,'table_missing'))

    def test_unpublished_newest_session_leaves_old_table_that_reads_stale(self):
        self.build();later=MORNING+dt.timedelta(days=1)
        result,_=self.build(now=later,by_day={dt.date(2026,12,22):None})
        self.assertEqual(result['status'],'incomplete');self.assertEqual(screen.load_table(self.dir,now=later),(None,'table_stale'))

    def test_fetch_error_keeps_sessions_already_saved(self):
        def fetch(day):
            if day<dt.date(2026,12,17):raise OSError('HTTP 429')
            return market()
        with self.assertRaises(OSError):screen.refresh(self.dir,now=MORNING,fetch=fetch,max_requests=60)
        self.assertEqual(len(list((self.dir/'sessions').glob('*.json'))),3)

    def split_average(self,after,before_volume,after_volume):
        sessions=sorted(screen.expected_sessions(dt.date(2026,12,21)))
        shutil.rmtree(self.dir,ignore_errors=True)
        self.build(by_day={d:market(SPL=[100.0,before_volume] if i<38 else [after,after_volume]) for i,d in enumerate(sessions)})
        return screen.load_table(self.dir,now=MORNING)[0]['rows']['SPL'][0]

    def test_forward_split_rescales_older_volume_like_the_adjusted_lookup(self):
        for name,factor,after in (('2:1',2,50.0),('4:3',4/3,75.0),('5:4',5/4,80.0)):
            with self.subTest(split=name):self.assertAlmostEqual(self.split_average(after,440_000/factor,440_000),440_000,places=3)
        self.assertGreater(self.split_average(70.7,440_000/1.5,440_000),400_000)  # 3:2 with a 6% rise

    def test_thin_stock_that_simply_crashed_is_still_low_volume(self):
        self.assertLess(self.split_average(50.0,27_000,60_000),400_000)

    def test_completed_session_waits_for_the_close_and_honours_early_closes(self):
        f=screen.completed_session
        self.assertEqual(f(dt.datetime(2026,12,21,16,14,tzinfo=NY)),dt.date(2026,12,18))
        self.assertEqual(f(dt.datetime(2026,12,21,16,15,tzinfo=NY)),dt.date(2026,12,21))
        self.assertEqual(f(dt.datetime(2026,12,24,13,15,tzinfo=NY)),dt.date(2026,12,24))
        self.assertEqual(f(dt.datetime(2026,12,27,12,0,tzinfo=NY)),dt.date(2026,12,24))

    def test_files_are_owner_only(self):
        self.build();self.assertEqual(stat.S_IMODE((self.dir/'table.json').stat().st_mode),0o600);self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode),0o700)

    def test_damaged_or_thin_tables_are_unusable(self):
        self.build();path=self.dir/'table.json';good=json.loads(path.read_text())
        thin={**good,'rows':{'SPY':[7e7,600.0]}}
        for body in ('{bad','[]',json.dumps({**good,'version':99}),json.dumps(thin),json.dumps({**good,'rows':[]})):
            with self.subTest(body=body[:20]):
                path.write_text(body);self.assertEqual(screen.load_table(self.dir,now=MORNING),(None,'table_invalid'))

    def test_cli_failure_is_silent_and_successful(self):
        from research_budget import ResearchDeadlineExceeded  # a BaseException
        for error in (RuntimeError('secret detail'),ResearchDeadlineExceeded('secret detail')):
            out=io.StringIO()
            with self.subTest(error=type(error).__name__),patch.object(screen,'refresh',side_effect=error),contextlib.redirect_stdout(out),contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(screen.main(['refresh']),0)
            self.assertEqual(out.getvalue().strip(),'liquidity_screen refresh unavailable');self.assertNotIn('secret',err.getvalue())


class ScreenTests(unittest.TestCase):
    TABLE={'session':'2026-12-21','rows':{'EDGE':[400000.0,20.0],'THIN':[399999.0,20.0],'CENT':[9e6,0.99],'RICH':[9e6,1250.01],'ONE':[9e6,1250.0]}}

    def test_same_limits_as_the_autotrader(self):
        kept,audit=screen.apply([lead(s) for s in ('THIN','EDGE','CENT','RICH','ONE','GONE')],self.TABLE,CFG)
        self.assertEqual([c['symbol'] for c in kept],['EDGE','ONE'])
        self.assertEqual({d['symbol']:d['reason'] for d in audit['dropped']},{'THIN':'low_volume','CENT':'price_below_minimum','RICH':'price_above_cap','GONE':'no_market_data'})
        self.assertEqual(audit['dropped'][0],{'symbol':'THIN','reason':'low_volume','average_volume':399999.0,'price':20.0})

    def test_order_is_kept_and_limited_to_five(self):
        table={'session':'x','rows':{s:[1e6,10.0] for s in 'ABCDEFG'}}
        kept,audit=screen.apply([lead(s) for s in 'GFEDCBA'],table,CFG)
        self.assertEqual([c['symbol'] for c in kept],list('GFEDC'));self.assertEqual(audit['over_limit'],['B','A'])


class GroupedDailyTests(unittest.TestCase):
    DAY=dt.date(2026,12,21);STAMP=int(dt.datetime(2026,12,21,16,tzinfo=NY).timestamp()*1000)

    def fetch(self,payload):
        with patch.object(market_data,'_massive_json',return_value=payload) as call:
            return market_data.grouped_daily_closes(self.DAY),call

    def test_projects_close_and_volume_and_drops_bad_rows(self):
        rows,call=self.fetch({'status':'OK','results':[{'T':'ABC','c':10,'v':5.5,'t':self.STAMP},{'T':'NAN','c':float('nan'),'v':1,'t':self.STAMP},{'T':'OLD','c':1,'v':1,'t':self.STAMP-86400000*3},{'T':'NOV','c':1,'t':self.STAMP},'x']})
        self.assertEqual(rows,{'ABC':[10.0,5.5]});self.assertIn('/2026-12-21?adjusted=true',call.call_args.args[0])

    def test_unpublished_session_is_none(self):
        for payload in ({'status':'OK','results':[]},{'status':'OK'},{'status':'ERROR','results':[{'T':'ABC','c':1,'v':1,'t':self.STAMP}]},None):
            with self.subTest(payload=payload):self.assertIsNone(self.fetch(payload)[0])


class DiscoveryTests(unittest.TestCase):
    def collection(self,n=9):
        return {'version':1,'coverage_complete':True,'lanes':[{'lane':'issuer_ir','status':'ok','records':[
            {'id':f'r{i}','url':f'https://issuer{i}.example/releases/results-2026','title':'Company reports results','description':'October 21 results','source_role':'unverified','legal_solicitation':False} for i in range(n)]}]}

    def proposal(self,symbols):
        return json.dumps({'candidates':[{'result_id':f'r{i}','symbol':s,'event_date':'2026-10-21','catalyst':'Reported results','support':'October 21 results','event_status':'announced'} for i,s in enumerate(symbols)],'exclusions':[]})

    def discover(self,symbols,*,cfg=CFG,table=None,reason='ready'):
        import discovery_pipeline as m
        prompts=[]
        def runner(*a,**kw):prompts.append(kw['input'].decode());return subprocess.CompletedProcess([],0,self.proposal(symbols),'')
        with tempfile.TemporaryDirectory() as d,patch.object(m,'run_collection',return_value=self.collection()),patch.object(screen,'load_table',return_value=(table,reason)) as load:
            root=Path(d)
            found,audit=m.discover(cfg,now=NOW,deadline=time.monotonic()+165,history_path=root/'private/history.json',artifact_dir=root/'private/runs',command_factory=lambda:['fake'],selector_runner=runner,liquidity_dir=root/'private/liquidity_screen')
            saved=json.loads(next((root/'private/runs').glob('*.json')).read_text())
        return [c['symbol'] for c in found],audit,prompts[0],saved,load

    TABLE={'session':'2026-10-20','rows':{**{s:[1e6,10.0] for s in ('A','B','C','D','E','F')},'THIN':[1000.0,10.0],'TINY':[2000.0,10.0]}}

    def test_drops_illiquid_leads_and_refills_from_the_extra_three(self):
        found,audit,prompt,saved,_=self.discover(['THIN','A','B','TINY','C','D','E','F'],table=self.TABLE)
        self.assertEqual(found,['A','B','C','D','E']);self.assertIn('zero to eight distinct companies',prompt)
        self.assertEqual(audit['parsed_candidate_count'],5);self.assertEqual(audit['reason'],'discovery_candidates_ready')
        row=saved['audit']['liquidity_screen'];self.assertEqual(row['status'],'applied');self.assertEqual([d['symbol'] for d in row['dropped']],['THIN','TINY']);self.assertEqual(row['over_limit'],['F'])

    def test_all_dropped_is_a_healthy_no_setup(self):
        found,audit,*_=self.discover(['THIN','TINY'],table=self.TABLE)
        self.assertEqual(found,[]);self.assertEqual(audit['reason'],'no_discovered_candidate');self.assertEqual(audit['parsed_candidate_count'],0)

    def test_missing_table_behaves_exactly_as_before(self):
        found,audit,prompt,*_=self.discover(['THIN','A','B','C','D','E'],table=None,reason='table_stale')
        self.assertEqual(found,['THIN','A','B','C','D']);self.assertIn('zero to five distinct companies',prompt)
        self.assertEqual(audit['liquidity_screen'],{'status':'unavailable','reason':'table_stale'})

    def test_switch_off_never_reads_the_table(self):
        found,audit,prompt,_,load=self.discover(['THIN','A'],cfg={**CFG,'liquidity_screen_enabled':False},table=self.TABLE)
        self.assertEqual(found,['THIN','A']);self.assertIn('zero to five',prompt);self.assertNotIn('liquidity_screen',audit);load.assert_not_called()

    def test_damaged_row_passes_every_lead_through_and_still_saves_the_run(self):
        nan,inf=float('nan'),float('inf')
        for row in ([nan,nan],[1e6,nan],[1e6,inf],[nan,10.0],[1e6,-1.0],[1e6,True],[1e6],[None,10.0],'xy',5,{}):
            with self.subTest(row=row):
                table={**self.TABLE,'rows':{**self.TABLE['rows'],'A':row}}
                found,audit,_,saved,_=self.discover(['THIN','A','B','C','D','E'],table=table)
                self.assertEqual(found,['THIN','A','B','C','D']);self.assertEqual(saved['audit']['liquidity_screen'],{'status':'unavailable','reason':'screen_error'})


class WiringTests(unittest.TestCase):
    def run_mode(self,mode):
        import run_cycle
        commands=[]
        def execute(cmd,**kw):commands.append(Path(cmd[1]).name);return 0
        with patch('sys.argv',['run_cycle.py',mode]),patch.object(run_cycle,'scheduled_slot',return_value=True),patch.object(run_cycle,'in_window',return_value=True),patch.object(run_cycle,'completed_today',return_value=False),patch.object(run_cycle,'mark_completed'),patch.object(run_cycle,'execute',side_effect=execute),patch.object(run_cycle,'refresh_liquidity_table',side_effect=lambda:commands.append('refresh')):
            self.assertEqual(run_cycle.main(),0)
        return commands

    def test_refresh_runs_after_close_and_catches_up_before_premarket(self):
        self.assertEqual(self.run_mode('premarket'),['refresh','alpha_radar.py'])
        self.assertEqual(self.run_mode('postclose')[-1],'refresh')
        for mode in ('radar','autotrader'):self.assertNotIn('refresh',self.run_mode(mode))

    def test_refresh_child_is_silent_whatever_happens(self):
        import run_cycle
        outcomes=(subprocess.TimeoutExpired('x',1),OSError('no python'),[subprocess.CompletedProcess([],3,'SYSTEM_FAILURE x','boom')])
        for effect in outcomes:
            out=io.StringIO()
            with self.subTest(effect=str(effect)),patch.object(run_cycle,'DIAGNOSTICS_ENABLED',True),patch.object(run_cycle.subprocess,'run',side_effect=effect) as child,contextlib.redirect_stdout(out),contextlib.redirect_stderr(out):
                self.assertIsNone(run_cycle.refresh_liquidity_table())
            self.assertEqual(out.getvalue(),'');self.assertEqual(Path(child.call_args.args[0][1]).name,'liquidity_screen.py')

    def test_real_failing_child_leaves_no_output(self):
        import run_cycle
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'liquidity_screen.py').write_text("print('SYSTEM_FAILURE x');raise SystemExit(3)")
            probe=f"import sys;sys.path.insert(0,{str(Path(run_cycle.__file__).parent)!r})\nfrom pathlib import Path\nimport run_cycle as r\nr.ROOT=Path({d!r});r.DIAGNOSTICS_ENABLED=True\nr.refresh_liquidity_table()"
            done=subprocess.run([sys.executable,'-B','-c',probe],capture_output=True,text=True,timeout=60)
        self.assertEqual((done.returncode,done.stdout,done.stderr),(0,'',''))

    def test_refresh_never_starts_outside_a_real_scheduled_process(self):
        import run_cycle
        with patch.object(run_cycle.subprocess,'run') as child:run_cycle.refresh_liquidity_table()
        child.assert_not_called()

    def test_live_config_uses_one_shared_400k_limit(self):
        cfg=json.loads((Path(__file__).resolve().parents[1]/'autonomy_config.json').read_text())
        self.assertIs(cfg['liquidity_screen_enabled'],True);self.assertEqual(cfg['min_average_volume'],400000)
        rows={'session':'x','rows':{'AT':[400000.0,10.0],'UNDER':[399999.9,10.0]}}
        self.assertEqual([c['symbol'] for c in screen.apply([lead('AT'),lead('UNDER')],rows,cfg)[0]],['AT'])


if __name__=='__main__':unittest.main()
