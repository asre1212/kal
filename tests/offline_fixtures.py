"""Independently generated paper-data fixture; no source/provider records."""
import json
from datetime import datetime,timedelta,timezone

def synthetic_repository(root):
    """Generate every data byte; no original or acquired record is copied."""
    start=datetime(2026,1,1,tzinfo=timezone.utc)
    stamp=lambda seconds:(start+timedelta(seconds=seconds)).isoformat().replace('+00:00','Z')
    horizons={'day':{'max_hold_hours':2},'month':{'max_hold_hours':72},'long':{'max_hold_hours':168}}
    buckets={h+'_'+m:{'initial':15000,'cash':15000} for h in horizons for m in ['maker','taker']}
    cfg={'initial_capital':100000,'reserve':10000,'max_trade_cost':2000,'participation':.05,'max_bucket_exposure':6000,'max_event_exposure':4000,'horizons':horizons,'paused_buckets':list(buckets)}
    leg={'ticker':'SYNTH-ONE','side':'yes','limit':.4,'bought':10,'sold':10,'fee_multiplier':1,'maker_enabled':False,'close_time':stamp(10000)}
    trade={'id':'SYNTH-TRADE','event':'SYNTH-EVENT','horizon':'day','bucket':'day_taker','mode':'taker','status':'closed','quantity':10,'created_at':stamp(0),'opened_at':stamp(0),'entry_deadline':stamp(3600),'closed_at':stamp(10),'legs':[leg],
      'cost':4.168,'proceeds':5.832,'fees':.336,'pnl':1.664,
      'fills':[{'at':stamp(0),'ticker':'SYNTH-ONE','side':'yes','action':'buy','price':.4,'quantity':10,'fee':.168,'mode':'taker'},
               {'at':stamp(10),'ticker':'SYNTH-ONE','side':'yes','action':'sell','price':.6,'quantity':10,'fee':.168,'mode':'taker'}]}
    buckets['day_taker']['cash']=15001.664
    state={'updated_at':stamp(7200),'trial_end':stamp(30*86400),'config':cfg,'buckets':buckets,'trades':[trade],'equity_history':[{'at':stamp(0),'equity':100000},{'at':stamp(7200),'equity':100001.664}],'summary':{'max_drawdown':0},'changes':[],'collection_history':[]}
    obs=[]
    for seconds,bid,opposite in [(0,.39,.6),(10,.6,.39),(7200,.3,.69)]:
        obs.append({'at':stamp(seconds),'collection_started_at':stamp(seconds),'books':{'SYNTH-ONE':{'yes':[[bid,20000]],'no':[[opposite,20000]]}},'markets':[{'ticker':'SYNTH-ONE','status':'active','result':''}],'trade_prints':[]})
    (root/'data/observations').mkdir(parents=True)
    (root/'data/config.json').write_text(json.dumps(cfg))
    (root/'data/state.json').write_text(json.dumps(state))
    (root/'data/observations/synthetic.jsonl').write_text('\n'.join(json.dumps(o) for o in obs)+'\n')


CLI_GUARD='''import os,runpy,sys
from pathlib import Path
script=Path(sys.argv[1]);args=sys.argv[2:]
def guard(event,args):
 if event.startswith('socket.') or event=='subprocess.Popen':raise RuntimeError('Network/process side effect forbidden')
 if event=='open':
  mode=args[1] if len(args)>1 else None;flags=args[2] if len(args)>2 else 0
  if isinstance(mode,str) and any(c in mode for c in 'wax+'):raise RuntimeError('Write forbidden')
  if isinstance(flags,int) and flags&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):raise RuntimeError('Write forbidden')
 if event in ('os.remove','os.rename','os.mkdir','os.rmdir','os.truncate','os.chmod','os.link','os.symlink'):raise RuntimeError('Filesystem mutation forbidden')
sys.addaudithook(guard);sys.argv=[str(script)]+args;sys.path.insert(0,str(script.parent))
runpy.run_path(str(script),run_name='__main__')
'''
