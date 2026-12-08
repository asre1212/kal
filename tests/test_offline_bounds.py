"""Independent exhaustive/seeded missing-outcome checks; synthetic only."""
import copy
import itertools
import random
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from offline_bounds import terminal_bounds,cohort_bounds
from offline_accounting import reconcile,audit_snapshot
AT='2027-01-01T12:00:00Z';H='0'*64


def position(key,yes,no,outcome=None):return dict(position_id=key,market_id=key,yes_quantity=yes,no_quantity=no,outcome=outcome)
def outcome(key,value,at=AT):return dict(market_id=key,status='settled',source_ref='synthetic:'+key,source_sha256=H,event_at=at,available_at=at,yes_payout=value)


class BoundsTests(unittest.TestCase):
    def test_same_market_complements_and_unknown_fee_do_not_invent_roi(self):
        r=terminal_bounds(10,[position('A',3,3)],AT,0)
        self.assertEqual(r['conditional_book_value_bounds'],[13,13]);self.assertIsNone(r['portfolio_terminal_bounds']);self.assertIsNone(r['point_capital_roi'])
        r=terminal_bounds(10,[position('A',3,3)],AT,None,True,True,False)
        self.assertEqual(r['conditional_book_value_bounds'],[None,13]);self.assertIsNone(r['point_terminal_pnl'])
        r=terminal_bounds(10,[position('A',3,3)],AT,0,True,True,True)
        self.assertIsNone(r['point_capital_roi']) # Unknown settlement stays unknown despite payoff equality.

    def test_exhaustive_binary_reference_matches_market_bounds(self):
        for seed in range(80):
            rng=random.Random(seed);positions=[position(str(i),rng.randrange(8),rng.randrange(8)) for i in range(5)];cash=F(rng.randrange(100));fee=F(rng.randrange(20),100)
            values=[cash+sum(p['yes_quantity']*x+p['no_quantity']*(1-x) for p,x in zip(positions,bits)) for bits in itertools.product([0,1],repeat=5)]
            r=terminal_bounds(cash,positions,AT,fee,True,True,False)
            self.assertEqual(r['portfolio_terminal_bounds'],[min(values)-fee,max(values)]);self.assertIsNone(r['point_capital_roi'])

    def test_known_to_unknown_and_fee_deletion_only_widen_bounds(self):
        positions=[position('A',4,1,outcome('A',1)),position('B',2,0,outcome('B',0))]
        a=terminal_bounds(10,positions,AT,'.1',True,True,False)
        changed=copy.deepcopy(positions);changed[0]['outcome']=None;b=terminal_bounds(10,changed,AT,'.1',True,True,False)
        self.assertLessEqual(b['portfolio_terminal_bounds'][0],a['portfolio_terminal_bounds'][0]);self.assertGreaterEqual(b['portfolio_terminal_bounds'][1],a['portfolio_terminal_bounds'][1])
        c=terminal_bounds(10,changed,AT,None,True,True,False);self.assertIsNone(c['portfolio_terminal_bounds'][0]);self.assertEqual(c['portfolio_terminal_bounds'][1],b['portfolio_terminal_bounds'][1])
        d=terminal_bounds(None,changed,AT,None);self.assertEqual(d['conditional_book_value_bounds'],[None,None]);self.assertIsNone(d['point_capital_roi'])

    def test_future_clock_outcome_scalar_duplicate_and_conflicts(self):
        p=position('A',4,2,outcome('A','0.25'));a=terminal_bounds(10,[p],AT,0,True,True,True)
        self.assertEqual(a['conditional_book_value_bounds'],[F('12.5'),F('12.5')]);self.assertIsNone(a['point_capital_roi'])
        p['outcome']['clock_uncertainty_ns']=1;b=terminal_bounds(10,[p],AT,0,True,True,True)
        self.assertEqual(b['unknown_outcome_markets'],['A']);self.assertIsNone(b['point_capital_roi'])
        with self.assertRaises(ValueError):terminal_bounds(10,[p,p],AT,0)
        q=position('OTHER',1,0,outcome('A',0));q['market_id']='A';p['outcome']['clock_uncertainty_ns']=0
        with self.assertRaises(ValueError):terminal_bounds(10,[p,q],AT,0)

    def test_no_event_exclusivity_or_hidden_fee_floor_assumed(self):
        r=terminal_bounds(0,[position('A',1,0),position('B',1,0)],AT,None,True,True,False)
        self.assertEqual(r['portfolio_terminal_bounds'],[None,2]);self.assertIsNone(r['point_capital_roi'])
        for bad in [True,-1,1.5]:
            with self.assertRaises(ValueError):terminal_bounds(0,[position('A',bad,0)],AT,0)

    def test_cohort_keeps_missing_and_unbounded_rows_without_roi(self):
        rows=[dict(source_id='A',net_pnl=1),dict(source_id='B',net_pnl=None,hard_net_bounds=[-2,3])]
        a=cohort_bounds(rows);self.assertEqual(a['net_sum_bounds'],[-1,4]);self.assertEqual(a['mean_net_bounds'],[F(-1,2),2]);self.assertIsNone(a['capital_roi'])
        rows.append(dict(source_id='C',net_pnl=None));b=cohort_bounds(rows);self.assertEqual(b['rows'],3);self.assertEqual(b['net_sum_bounds'],[None,None])
        self.assertIsNone(cohort_bounds([])['mean_net_bounds'][0])

    def test_settlement_complete_and_fixed_funding_required_for_point_roi(self):
        r=terminal_bounds('99920.25',[],AT,0,True,True,True)
        self.assertEqual(r['point_terminal_pnl'],F('-79.75'));self.assertEqual(r['point_capital_roi'],F('-0.0007975'))
        for verified in [(False,True,True),(True,False,True),(True,True,False)]:
            self.assertIsNone(terminal_bounds('99920.25',[],AT,0,*verified)['point_capital_roi'])

    def test_exact_ledger_library_ownership_and_reservations_on_synthetic_snapshot(self):
        t=dict(id='A',event='E',bucket='b',quantity=2,reserved='.4',legs=[dict(ticker='A',side='yes',bought=1,sold=0)],fills=[dict(at=0,ticker='A',side='yes',action='buy',price='.4',quantity=1,fee=0)])
        r=audit_snapshot({'b':1},{'b':'.6'},[t]);self.assertEqual(r['free_cash_by_bucket']['b'],F('.2'));self.assertEqual(r['remaining_cost_basis'],F('.4'))
        t['fills'].append(dict(at=1,ticker='A',side='yes',action='sell',price='.5',quantity=2,fee=0))
        with self.assertRaises(ValueError):reconcile([t],{'b':1})

if __name__=='__main__':unittest.main()
