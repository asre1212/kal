import copy
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from offline_reliability import outward,archive,query_provenance, coverage, deadline_bounds, partition, replay_orders, totals
from engine import ts
from offline_evidence import time_ns
from fractions import Fraction

T='2026-11-10T00:00:00Z'
NOW=ts(T)
def order(oid='a',**kw):
    return dict({'id':oid,'ticker':'X','side':'yes','quantity':4,'limit':.4,'after':NOW,'until':NOW+10},**kw)
def printrow(at=1,price=.4,count=100,side='no'):
    return {'created_time':'2026-11-10T00:00:%02dZ'%at,'yes_price_dollars':str(price),'no_price_dollars':str(1-price),'count_fp':str(count),'taker_side':side}
def sample():
    cfg={'participation':.05,'horizons':{'day':{'max_hold_hours':2}}}
    state={'config':cfg,'trial_end':'2026-11-11T00:00:00Z'}
    trade={'id':'T','bucket':'day_taker','opened_at':T,'horizon':'day','legs':[{'ticker':'X','side':'yes','close_time':'2026-11-10T12:00:00Z'}],
           'fills':[{'at':T,'ticker':'X','side':'yes','action':'buy','price':.4,'quantity':10,'fee':.2,'mode':'taker'}]}
    return state,trade

class OfflineReliabilityTests(unittest.TestCase):
    def test_missing_history_is_unknown_not_zero(self):
        r=replay_orders([order()],{('X','1'):printrow()}, {})[0]
        self.assertIsNone(r['estimated_filled']);self.assertFalse(r['complete_history'])

    def test_windows_require_contiguous_coverage(self):
        self.assertTrue(coverage({'X':[(0,2),(2,5)]},'X',0,5))
        self.assertFalse(coverage({'X':[(0,2),(2.01,5)]},'X',0,5))
        self.assertFalse(coverage({},'X',0,5))
        self.assertTrue(coverage({'X':[(3,17),(18,19)]},'X',17,17))

    def test_history_archive_does_not_invent_complete_to_archive_time(self):
        o={'at':'2026-11-10T00:00:10Z','collection_started_at':T,
           'trade_prints':[{'ticker':'X','after':'2026-11-09T23:59:00Z','prints':[{'trade_id':'1',**printrow()}]}]}
        pp,ww=archive([o]);self.assertEqual(ww['X'][0][1],NOW)
        self.assertFalse(coverage(ww,'X',NOW-60,NOW+1))
        del o['collection_started_at'];self.assertEqual(dict(archive([o])[1]),{})

    def test_print_conflicts_fail_closed_and_duplicates_deduplicate(self):
        h={'trade_id':'1',**printrow()}
        o={'at':T,'trade_prints':[{'ticker':'X','after':T,'prints':[h,h]}]}
        self.assertEqual(len(archive([o])[0]),1)
        bad=copy.deepcopy(o);bad['trade_prints'][0]['prints'][0]['count_fp']='999'
        with self.assertRaises(ValueError):archive([o,bad])

    def test_shared_budget_fractional_credit_and_modes(self):
        ww={'X':[(NOW,NOW+10)]};pp={('X','1'):printrow(count=100)}
        r=replay_orders([order('a'),order('b')],pp,ww)
        self.assertEqual([x['estimated_filled'] for x in r],[4,1])
        self.assertEqual(sum(x['estimated_filled'] for x in r),5)
        self.assertEqual(replay_orders([order()],pp,ww,'strict')[0]['estimated_filled'],0)
        self.assertEqual(replay_orders([order()],pp,ww,'none')[0]['estimated_filled'],0)
        pp={('X',str(i)):printrow(at=i+1,count=10) for i in range(2)}
        self.assertEqual(replay_orders([order()],pp,ww)[0]['estimated_filled'],1)

    def test_no_before_activation_at_cutoff_wrong_aggressor_or_block_fills(self):
        ww={'X':[(NOW,NOW+10)]}
        for p in [printrow(at=0),printrow(at=10),printrow(side='yes'),{**printrow(),'is_block_trade':True}]:
            self.assertEqual(replay_orders([order()],{('X','1'):p},ww)[0]['estimated_filled'],0)
        self.assertEqual(replay_orders([order()],{('X','1'):printrow(price=.39)},ww,'strict')[0]['estimated_filled'],4)

    def test_no_mutation_and_order_id_determinism(self):
        oo=[order('b'),order('a')];pp={('X','1'):printrow()};ww={'X':[(NOW,NOW+10)]}
        before=copy.deepcopy((oo,pp,ww))
        got=replay_orders(oo,pp,ww)
        self.assertEqual((oo,pp,ww),before)
        self.assertEqual({r['id']:r['estimated_filled'] for r in got},{'a':4,'b':1})
        with self.assertRaises(ValueError):replay_orders([order(),order()],pp,ww)

    def test_stale_and_future_books_remain_unpriced(self):
        s,t=sample();o={'at':'2026-11-10T01:59:59Z','books':{'X':{'yes':[[.5,1000]],'no':[[.4,1000]]}}}
        for at in ['2026-11-10T01:59:59Z','2026-11-10T02:00:01Z']:
            o['at']=at;r=deadline_bounds(s,t,[o])
            self.assertEqual(r['unpriced_contracts'],10);self.assertIsNone(r['point_pnl'])
            self.assertEqual([r['conditional_lower_pnl'],r['conditional_upper_pnl']],[-4.375,5.8])

    def test_exact_book_uses_depth_participation_and_exit_fees(self):
        s,t=sample();o={'at':'2026-11-10T02:00:00Z','books':{'X':{'yes':[[.5,100]],'no':[[.4,100]]}}}
        r=deadline_bounds(s,t,[o]);self.assertEqual(r['hypothetical_book_priced_contracts'],5)
        self.assertEqual(r['unpriced_contracts'],5)
        self.assertEqual(r['conditional_lower_pnl'],-1.875)
        self.assertEqual(r['conditional_upper_pnl'],3.2125)
        with self.assertRaises(ValueError):deadline_bounds(s,t,[o,o])

    def test_one_nanosecond_future_deadline_book_is_not_exact(self):
        s,t=sample();o={'at':'2026-11-10T02:00:00.000000001Z','books':{'X':{'yes':[[.5,1000]],'no':[[.4,1000]]}}}
        r=deadline_bounds(s,t,[o]);self.assertFalse(r['exact_book_observed']);self.assertIsNone(r['point_pnl'])
        self.assertEqual(r['unpriced_future_exit_fee_cap'],.175)

    def test_closed_status_does_not_invent_sale_or_allow_boolean_order_size(self):
        s,t=sample();t.update(status='closed',event='E',created_at=T)
        with self.assertRaises(ValueError):totals([t])
        with self.assertRaises(ValueError):replay_orders([order(quantity=True)],{}, {})

    def test_outward_money_rounding_never_narrows_exact_bounds(self):
        for value in ['.000049','.000051','-.000049','-.000051','1.23456','-1.23456']:
            exact=Decimal(value)
            self.assertLessEqual(Decimal(str(outward(value))),exact)
            self.assertGreaterEqual(Decimal(str(outward(value,True))),exact)

    def test_late_buys_are_separate_not_priced_from_future(self):
        s,t=sample();f=copy.deepcopy(t['fills'][0]);f['at']='2026-11-10T03:00:00Z';t['fills']=[f]
        r=deadline_bounds(s,t,[])
        self.assertEqual(r['later_recorded_buy_contracts'],10)
        self.assertEqual(r['point_pnl'],0)

    def test_settlement_uses_fill_mode_and_actual_time(self):
        s,t=sample();t.update({'status':'closed','event':'E','created_at':T,'exit_reason':'settlement'})
        sell={**t['fills'][0],'action':'sell','at':'2026-11-10T01:00:00Z','price':1,'fee':0,'mode':'settlement'}
        t['fills'].append(sell)
        self.assertEqual(deadline_bounds(s,t,[])['recorded_settlement_contracts_by_cutoff'],10)
        self.assertIn('with_official_settlement_fill',totals([t])['settlement_fill_groups_net'])
        sell['mode']='taker'
        self.assertIn('without_settlement_fill',totals([t])['settlement_fill_groups_net'])
        t['status']='open'
        with self.assertRaises(ValueError):totals([t])

    def test_event_partition_purges_later_repetitions(self):
        rows=[{'id':str(i),'event':e,'created_at':d} for i,(e,d) in enumerate([
            ('A','2026-11-10T00:00:00Z'),('A','2026-11-14T00:00:00Z'),('B','2026-11-20T00:00:00Z')])]
        g,p=partition(rows)
        self.assertEqual([[t['id'] for t in x] for x in g],[['0'],[],['2']]);self.assertEqual(p,[rows[1]])

    def test_malformed_prints_and_orders_fail_closed(self):
        ww={'X':[(NOW,NOW+10)]}
        for count in ['-10','nan','inf']:
            with self.assertRaises(ValueError):
                replay_orders([order()],{('X','1'):printrow(count=count)},ww)
        for price in ['nan','1.1','-0.1']:
            pp={('X','1'):{**printrow(),'yes_price_dollars':price}}
            with self.assertRaises(ValueError):replay_orders([order()],pp,ww)
        for kw in [{'quantity':-1},{'quantity':1.5},{'side':'invalid'},{'limit':float('nan')}]:
            with self.assertRaises(ValueError):replay_orders([order(**kw)],{},ww)

    def test_many_fractional_prints_never_exceed_shared_volume_or_order_size(self):
        ww={'X':[(NOW,NOW+10)]}
        for count in [1,3,9,10,19,100]:
            for quantity in [0,1,3,10]:
                pp={('X',str(i)):printrow(at=i+1,count=count,price=.39) for i in range(5)}
                rr=replay_orders([order('a',quantity=quantity),order('b',quantity=quantity)],pp,ww)
                filled=[r['estimated_filled'] for r in rr]
                self.assertTrue(all(0<=n<=quantity for n in filled))
                self.assertLessEqual(sum(filled),5*count*.05+1e-9)

    def test_unowned_sales_rejected_at_deadline(self):
        s,t=sample();sell={**t['fills'][0],'action':'sell','quantity':11}
        t['fills'].append(sell)
        with self.assertRaises(ValueError):deadline_bounds(s,t,[])

    def test_synthetic_cash_independent_decimal_reconstruction(self):
        def basket(event,buy_price,qty,buy_fee,sell_price,sell_fee,settlement=False):
            return {'id':event,'bucket':'day_taker','status':'closed','event':event,'created_at':T,
                'fills':[{'at':T,'ticker':event,'side':'yes','action':'buy','price':buy_price,'quantity':qty,'fee':buy_fee,'mode':'taker'},
                         {'at':'2026-11-10T00:00:01Z','ticker':event,'side':'yes','action':'sell','price':sell_price,'quantity':qty,'fee':sell_fee,'mode':'settlement' if settlement else 'taker'}]}
        trades=[basket('SYNTH-A',.4,10,.1,.5,.2),basket('SYNTH-B',.7,2,.04,0,0,True)]
        rr=totals(trades);net=Decimal(0);fees=Decimal(0)
        for t in trades:
            for f in t['fills']:
                gross=Decimal(str(f['price']))*Decimal(str(f['quantity']))
                feevalue=Decimal(str(f['fee']));fees+=feevalue
                net+=(gross if f['action']=='sell' else -gross)-feevalue
        self.assertEqual(Decimal(str(rr['net_pnl'])),net)
        self.assertEqual(net,Decimal('-.74'));self.assertEqual(fees,Decimal('.34'))
        self.assertEqual(rr['funded'],2);self.assertEqual(rr['event_count'],2)
        self.assertEqual(rr['settlement_fill_groups_net'],{'with_official_settlement_fill':-1.44,'without_settlement_fill':.7})

    def test_exact_process_clock_cannot_precede_collection_by_one_nanosecond(self):
        late='2026-11-10T00:00:00.000000001Z'
        obs=[{'at':late,'collection_started_at':late,'trade_prints':[]}]
        result=query_provenance(obs,[{'at':T}])[0]
        self.assertEqual(result['kind'],'collection_start_lower_bound')
        self.assertEqual(result['matching_process_rows'],0)
        with self.assertRaises(ValueError):query_provenance([{'at':T,'collection_started_at':late}])

    def test_nanosecond_windows_and_exact_print_boundary(self):
        late='2026-11-10T00:00:00.000000001Z'
        obs=[{'at':late,'collection_started_at':late,'trade_prints':[{'ticker':'X','after':T,'prints':[]}]}]
        _,windows=archive(obs,[{'at':late}]);end=Fraction(time_ns(late),10**9)
        self.assertEqual(windows['X'],[(NOW,end)])
        self.assertTrue(coverage(windows,'X',NOW,end))
        self.assertFalse(coverage(windows,'X',NOW,end+Fraction(1,10**9)))
        obs[0]['trade_prints'][0]['prints']=[{'trade_id':'future',**printrow(),'created_time':'2026-11-10T00:00:00.000000002Z'}]
        with self.assertRaises(ValueError):archive(obs,[{'at':late}])

    def test_timezone_alias_cannot_reuse_same_process_instant(self):
        obs=[{'at':T,'collection_started_at':T},{'at':'2026-11-09T19:00:00-05:00','collection_started_at':'2026-11-09T19:00:00-05:00'}]
        result=query_provenance(obs,[{'at':T}])
        self.assertEqual([r['kind'] for r in result],['persisted_process_now','collection_start_lower_bound'])

    def test_reversed_and_nonfinite_coverage_fail_closed(self):
        for windows,start,end in [({},10,0),({'X':[(5,4)]},0,10),({'X':[(0,float('inf'))]},0,10)]:
            with self.assertRaises(ValueError):coverage(windows,'X',start,end)
        with self.assertRaises(ValueError):replay_orders([order(after=NOW+10,until=NOW)],{}, {})

    def test_nanosecond_activation_and_deadline_are_authoritative(self):
        origin=time_ns(T);ww={'X':[(Fraction(origin,10**9),Fraction(origin+4,10**9))]}
        oo=order(after_ns=origin+1,until_ns=origin+3)
        for offset,expected in [(0,0),(1,0),(2,4),(3,0),(4,0)]:
            pp={('X','p'):{**printrow(),'created_time':'2026-11-10T00:00:00.%09dZ'%offset}}
            self.assertEqual(replay_orders([oo],pp,ww)[0]['estimated_filled'],expected)
        with self.assertRaises(ValueError):replay_orders([order(after_ns=True)],{}, {})

    def test_exact_fractional_volume_never_rounds_up_to_extra_contract(self):
        ww={'X':[(NOW,NOW+10)]}
        pp={('X','p'):printrow(count='19.999999999')}
        rr=replay_orders([order()],pp,ww)[0]
        self.assertEqual(rr['estimated_filled'],0)
        self.assertLess(rr['credit'],1)
        pp[('X','p')]=printrow(count='20');self.assertEqual(replay_orders([order()],pp,ww)[0]['estimated_filled'],1)

    def test_price_tolerance_cannot_invent_touch_or_suppress_strict_cross(self):
        ww={'X':[(NOW,NOW+10)]}
        self.assertEqual(replay_orders([order()],{('X','p'):printrow(price=.400000001)},ww)[0]['estimated_filled'],0)
        self.assertEqual(replay_orders([order()],{('X','p'):printrow(price=.399999999)},ww,'strict')[0]['estimated_filled'],4)

    def test_malformed_print_flags_prices_and_identity_fail_closed(self):
        ww={'X':[(NOW,NOW+10)]}
        for changes in [{'is_block_trade':'false'},{'no_price_dollars':'.1'},{'taker_side':'unknown'},{'ticker':'OTHER'},{'count_fp':True}]:
            with self.assertRaises(ValueError):replay_orders([order()],{('X','p'):{**printrow(),**changes}},ww)
        obs=[{'at':T,'trade_prints':[{'ticker':'X','after':T,'prints':[{'trade_id':True,**printrow()}]}]}]
        with self.assertRaises(ValueError):archive(obs)

    def test_entry_date_cohorts_use_utc_instead_of_source_offset(self):
        t={'id':'SYNTH','bucket':'day_taker','status':'closed','event':'E','created_at':'2026-11-09T19:00:00-05:00','fills':[]}
        # A funded flat synthetic basket, identical UTC instant in another zone.
        t['fills']=[{'at':T,'ticker':'X','side':'yes','action':action,'price':price,'quantity':1,'fee':0,'mode':'taker'} for action,price in [('buy',.4),('sell',.5)]]
        self.assertEqual(totals([t])['entry_date_pnl'],{'2026-11-10':.1})

if __name__=='__main__':unittest.main()
