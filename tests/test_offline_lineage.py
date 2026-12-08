"""Synthetic closed-manifest and report-consistency failures."""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from offline_lineage import seal_report,verify_chain,validate_envelope
H='0'*64;CODE={'offline_reliability.py':H}


def context():return dict(input_sha256={'data/state.json':H},scope='retrospective_paper',initial_capital=100000,source_ids=['SYNTH'],period_start='2027-01-01T00:00:00Z',period_end='2027-01-02T00:00:00Z')
def base(net='-.7'):return dict(input_sha256={'data/state.json':H},baseline=dict(submitted=1,funded=1,net_pnl=net,fees='.3',entry_outlay=4))
def raw(value):return json.dumps(value,sort_keys=True).encode()
def roots():
    a=seal_report('baseline','baseline',raw(base()),context(),CODE)
    m=seal_report('model','model',raw(base()),context(),CODE,{'baseline':a})
    r=dict(input_sha256={'data/state.json':H,'model_report':m['raw_sha256']},rows=[dict(source_submissions=1,net_pnl={'value':'-.7'},total_fees={'value':'.3'},total_entry_outlay={'value':4})])
    z=seal_report('risk','risk',raw(r),context(),CODE,{'model':m,'baseline':a})
    return a,m,z


class LineageTests(unittest.TestCase):
    def test_round_trip_valid_chain_and_claim_limit(self):
        reports=roots();r=verify_chain(json.loads(json.dumps(reports)))
        self.assertEqual(r['reports'],3);self.assertFalse(r['promotion_allowed']);self.assertFalse(r['authenticates_data_rights'])
        self.assertEqual(r['shared_baseline_facts']['net_pnl'],'-0.7000')

    def test_mutated_payload_and_stale_parent_fail(self):
        a,m,z=roots();changed=copy.deepcopy(a);changed['payload']['baseline']['net_pnl']=100
        with self.assertRaises(ValueError):validate_envelope(changed)
        altered=seal_report('model','model',raw(base('1')),context(),CODE,{'baseline':a})
        with self.assertRaises(ValueError):verify_chain([a,altered,z])
        with self.assertRaises(ValueError):verify_chain([a,z])

    def test_resigned_inconsistent_fact_still_fails(self):
        a,m,z=roots();changed=seal_report('other','baseline',raw(base('1')),context(),CODE)
        with self.assertRaises(ValueError):verify_chain([a,m,z,changed])

    def test_full_manifest_population_period_scope_and_capital_are_not_intersections(self):
        a,m,z=roots()
        for key,value in [('period_end','2027-01-03T00:00:00Z'),('scope','prospective_assertion')]:
            c=context();c[key]=value;other=seal_report('other','baseline',raw(base()),c,CODE)
            with self.assertRaises(ValueError):verify_chain([a,other])
        c=context();c['source_ids']=['SYNTH','DROPPED']
        with self.assertRaises(ValueError):seal_report('other','baseline',raw(base()),c,CODE)
        c=context();c['input_sha256']={}
        with self.assertRaises(ValueError):seal_report('other','baseline',raw(base()),c,CODE)
        c=context();c['initial_capital']=100001
        with self.assertRaises(ValueError):seal_report('other','baseline',raw(base()),c,CODE)

    def test_risk_parent_requires_exact_raw_bytes_not_just_json_values(self):
        a,m,z=roots();other=seal_report('model','model',json.dumps(base(),indent=4).encode(),context(),CODE,{'baseline':a})
        with self.assertRaises(ValueError):verify_chain([a,other,z])
        payload=copy.deepcopy(z['payload']);payload['input_sha256']['model_report']='1'*64
        with self.assertRaises(ValueError):seal_report('risk','risk',raw(payload),context(),CODE,{'model':m})

    def test_exact_raw_reports_are_optional_explicit_and_cannot_be_substituted(self):
        reports=roots();blobs={e['artifact_id']:raw(e['payload']) for e in reports}
        self.assertTrue(verify_chain(reports,blobs)['raw_report_bytes_verified'])
        self.assertFalse(verify_chain(reports)['raw_report_bytes_verified'])
        blobs['baseline']+=b' '
        with self.assertRaises(ValueError):verify_chain(reports,blobs)

    def test_own_payload_period_population_and_missing_anchor_fail(self):
        p=base();p['analysis_period']={'start':context()['period_start'],'end':'2027-01-03T00:00:00Z'}
        with self.assertRaises(ValueError):seal_report('b','baseline',raw(p),context(),CODE)
        p=base();p['population_source_ids']=['OTHER']
        with self.assertRaises(ValueError):seal_report('b','baseline',raw(p),context(),CODE)
        with self.assertRaises(ValueError):seal_report('m','model',raw(base()),context(),CODE)
        with self.assertRaises(ValueError):verify_chain([])

    def test_rehashed_metadata_still_must_match_its_payload_semantics(self):
        p=base();p['analysis_period']={'start':context()['period_start'],'end':context()['period_end']};p['population_source_ids']=['SYNTH']
        for change in ['period','scope']:
            e=seal_report('b','baseline',raw(p),context(),CODE)
            if change=='period':e['context']['period_ns'][1]+=1
            else:e['context']['scope']='synthetic_only'
            body={k:v for k,v in e.items() if k!='digest'}
            e['digest']=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            with self.assertRaises(ValueError):validate_envelope(e)

    def test_duplicate_json_keys_nonfinite_and_private_manifest_paths_fail(self):
        for data in [b'{"x":1,"x":2}',b'{"x":NaN}']:
            with self.assertRaises(ValueError):seal_report('synthetic','synthetic',data,{**context(),'scope':'synthetic_only'},CODE)
        for path in ['/private/note','../note','a/../note']:
            with self.assertRaises(ValueError):seal_report('a','baseline',raw(base()),context(),{path:H})

    def test_synthetic_scope_cannot_become_retrospective_or_prospective_evidence(self):
        c=context();c['scope']='synthetic_only';r=seal_report('toy','synthetic',raw({'scope':'synthetic_only'}),c,CODE)
        self.assertFalse(verify_chain([r])['profit_evidence'])
        with self.assertRaises(ValueError):seal_report('toy','synthetic',raw({'scope':'synthetic_only'}),context(),CODE)
        with self.assertRaises(ValueError):verify_chain([roots()[0],r])

if __name__=='__main__':unittest.main()
