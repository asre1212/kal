"""Internal consistency of offline report artifacts; no authentication or network.

Hashes bind supplied content and lineage. They do not establish data rights,
fill execution, source completeness, genuine test isolation or economic profit.
"""
import copy
import hashlib
import json
import math
import re
from decimal import Decimal
from fractions import Fraction
from offline_evidence import time_ns


def _json_value(value):
    if isinstance(value,Decimal) and not value.is_finite():raise ValueError('Finite exact JSON value required')
    if isinstance(value,(Decimal,Fraction)):return str(value)
    raise TypeError('JSON values only')


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False,default=_json_value).encode()


def _sha(value):return hashlib.sha256(_canonical(value)).hexdigest()


def _hashes(manifest):
    if not isinstance(manifest,dict):raise ValueError('Explicit closed manifest required')
    for key,value in manifest.items():
        if not isinstance(key,str) or not key or key.startswith('/') or '\\' in key or '..' in key.split('/') or not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value):raise ValueError('Logical relative source names and SHA-256 references required')


def _context(context):
    c=copy.deepcopy(context);_hashes(c['input_sha256'])
    if c['scope'] not in ('retrospective_paper','synthetic_only','prospective_assertion'):raise ValueError('Explicit evidence scope required')
    if type(c['initial_capital']) is not int or c['initial_capital']!=100000:raise ValueError('Fixed paper capital required')
    ids=c['source_ids']
    if not isinstance(ids,list) or any(not isinstance(x,str) or not x for x in ids) or len(set(ids))!=len(ids):raise ValueError('Full unique source population required')
    c['source_ids']=sorted(ids)
    start,end=time_ns(c.pop('period_start')),time_ns(c.pop('period_end'))
    if end<start:raise ValueError('Invalid lineage period')
    c['period_ns']=[start,end];return c


def parse_json(raw):
    def finite_float(value):
        number=float(value)
        if not math.isfinite(number) or number==0 and Decimal(value)!=0:raise ValueError('Unrepresentable JSON numeric value')
        return number
    def pairs(values):
        out={}
        for k,v in values:
            if k in out:raise ValueError('Duplicate report JSON field')
            out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs,parse_float=finite_float,parse_constant=lambda v:(_ for _ in ()).throw(ValueError('Nonfinite report JSON')))


def _facts(kind,payload):
    if kind in ('baseline','model'):
        base=payload['baseline'];facts={key:base[key] for key in ('submitted','funded','net_pnl','fees','entry_outlay')}
    elif kind=='risk':
        row=payload['rows'][0]
        facts={'submitted':row['source_submissions'],'funded':None,'net_pnl':row['net_pnl']['value'],'fees':row['total_fees']['value'],'entry_outlay':row['total_entry_outlay']['value']}
    else:return {}
    out={}
    for key,value in facts.items():
        if value is None:continue
        if key in ('submitted','funded'):
            if type(value) is not int or value<0:raise ValueError('Integer source counts required')
            out[key]=value
        else:
            amount=Decimal(str(value))
            if not amount.is_finite() or amount!=amount.quantize(Decimal('.0001')):raise ValueError('Exact recorded money quantum required for shared facts')
            out[key]=str(amount.quantize(Decimal('.0001')))
    return out


def _check_payload_context(kind,payload,c,facts):
    if kind=='synthetic':
        if c['scope']!='synthetic_only' or payload.get('scope')!='synthetic_only':raise ValueError('Constructed scope cannot become market evidence')
        return
    dataset={k:v for k,v in payload['input_sha256'].items() if k!='model_report'}
    if c['scope']=='synthetic_only' or dataset!=c['input_sha256']:raise ValueError('Report/data manifest differs from full lineage context')
    if facts.get('submitted')!=len(c['source_ids']) or any(key not in facts for key in ('submitted','net_pnl','fees','entry_outlay')) or facts.get('funded',0)>facts['submitted']:raise ValueError('Report counts/facts contradict the declared full population')
    period=payload.get('analysis_period') if kind=='baseline' else payload.get('period') if kind=='risk' else None
    if period is not None and [time_ns(period['start']),time_ns(period['end'])]!=c['period_ns']:raise ValueError('Payload period contradicts lineage context')
    if kind=='baseline' and 'population_source_ids' in payload and sorted(payload['population_source_ids'])!=c['source_ids']:raise ValueError('Payload population contradicts lineage context')


def seal_report(artifact_id,kind,raw,context,code_sha256,parents=None):
    if not isinstance(raw,bytes) or kind not in ('baseline','model','risk','synthetic'):raise ValueError('Typed report JSON bytes required')
    if not isinstance(artifact_id,str) or not artifact_id or not code_sha256:raise ValueError('Report identity and producer manifest required')
    c=_context(context);_hashes(code_sha256);payload=parse_json(raw)
    facts=_facts(kind,payload);_check_payload_context(kind,payload,c,facts)
    refs={}
    for role,parent in (parents or {}).items():
        validate_envelope(parent);refs[role]={'artifact_id':parent['artifact_id'],'digest':parent['digest'],'raw_sha256':parent['raw_sha256'],'kind':parent['kind']}
    if kind=='model' and (refs.get('baseline') is None or refs['baseline']['kind']!='baseline'):raise ValueError('Model lineage requires its source audit anchor')
    if kind=='risk':
        parent=refs.get('model')
        if parent is None or parent['kind']!='model' or payload['input_sha256'].get('model_report')!=parent['raw_sha256']:raise ValueError('Risk report must bind the exact model report bytes')
    envelope={'schema':'offline-lineage-v1','artifact_id':artifact_id,'kind':kind,'context':c,'code_sha256':copy.deepcopy(code_sha256),
      'raw_sha256':hashlib.sha256(raw).hexdigest(),'payload':payload,'payload_sha256':_sha(payload),'shared_baseline_facts':facts,'parents':refs,
      'authenticates_rights_or_execution':False,'promotion_allowed':False}
    envelope['digest']=_sha(envelope);return envelope


def validate_envelope(envelope):
    body={k:v for k,v in envelope.items() if k!='digest'}
    if envelope.get('schema')!='offline-lineage-v1' or envelope.get('digest')!=_sha(body) or envelope.get('payload_sha256')!=_sha(envelope['payload']):raise ValueError('Changed/stale report envelope')
    if envelope.get('authenticates_rights_or_execution') is not False or envelope.get('promotion_allowed') is not False:raise ValueError('Lineage never authorizes activity or authenticates execution')
    if envelope['shared_baseline_facts']!=_facts(envelope['kind'],envelope['payload']):raise ValueError('Facts do not derive from report payload')
    c=envelope['context'];facts=envelope['shared_baseline_facts'];kind=envelope['kind'];payload=envelope['payload']
    _hashes(envelope['code_sha256']);_hashes(c['input_sha256'])
    if kind not in ('baseline','model','risk','synthetic') or c['scope'] not in ('retrospective_paper','synthetic_only','prospective_assertion') or type(c['initial_capital']) is not int or c['initial_capital']!=100000:raise ValueError('Invalid normalized report context')
    ids=c['source_ids'];period=c['period_ns']
    if not isinstance(ids,list) or any(not isinstance(v,str) or not v for v in ids) or len(set(ids))!=len(ids) or ids!=sorted(ids) or not isinstance(period,list) or len(period)!=2 or any(type(v) is not int for v in period) or period[0]>period[1]:raise ValueError('Invalid normalized population/period')
    if not re.fullmatch('[0-9a-f]{64}',envelope['raw_sha256']):raise ValueError('Raw report hash required')
    _check_payload_context(kind,payload,c,facts)
    if kind=='model' and envelope['parents'].get('baseline',{}).get('kind')!='baseline':raise ValueError('Missing source audit anchor')
    if kind=='risk' and (envelope['parents'].get('model',{}).get('kind')!='model' or payload['input_sha256'].get('model_report')!=envelope['parents'].get('model',{}).get('raw_sha256')):raise ValueError('Model raw-parent mismatch')
    return True


def verify_chain(envelopes,raw_artifacts=None):
    envelopes=list(envelopes)
    if not envelopes:raise ValueError('At least one report artifact required')
    ids={e['artifact_id']:e for e in envelopes}
    if len(ids)!=len(envelopes):raise ValueError('Duplicate report identities')
    if raw_artifacts is not None and set(raw_artifacts)!=set(ids):raise ValueError('Complete exact raw report set required')
    context=None;facts={};pending={}
    for e in envelopes:
        validate_envelope(e)
        if raw_artifacts is not None:
            raw=raw_artifacts[e['artifact_id']]
            if not isinstance(raw,bytes) or hashlib.sha256(raw).hexdigest()!=e['raw_sha256'] or parse_json(raw)!=e['payload']:raise ValueError('Supplied raw report bytes contradict envelope')
        if context is None:context=e['context']
        elif e['context']!=context:raise ValueError('Different population/period/capital/dataset/scope across reports')
        for key,value in e['shared_baseline_facts'].items():
            if key in facts and facts[key]!=value:raise ValueError('Contradictory shared baseline fact: '+key)
            facts[key]=value
        deps=set()
        for ref in e['parents'].values():
            parent=ids.get(ref['artifact_id'])
            if parent is None or any(parent[k]!=ref[k] for k in ('digest','raw_sha256','kind')):raise ValueError('Missing/stale parent report')
            deps.add(parent['artifact_id'])
        pending[e['artifact_id']]=deps
    done=set()
    while pending:
        ready=[key for key,deps in pending.items() if deps<=done]
        if not ready:raise ValueError('Cyclic report lineage')
        for key in ready:done.add(key);del pending[key]
    return {'reports':len(envelopes),'shared_baseline_facts':facts,'internal_lineage_consistent':True,'raw_report_bytes_verified':raw_artifacts is not None,'authenticates_data_rights':False,'profit_evidence':False,'promotion_allowed':False}
