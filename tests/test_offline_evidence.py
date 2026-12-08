import copy
import random
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from offline_evidence import EvidenceError,time_ns,retry_delay,validate_trade_pages

START='2026-11-06T15:00:00.000000001Z';END='2026-11-06T15:00:00.999999999Z'
def trade(id='p',at='2026-11-06T15:00:00.500000000Z'):
    return {'trade_id':id,'ticker':'X','created_time':at,'yes_price_dollars':'.4','no_price_dollars':'.6','count_fp':'10','taker_side':'no'}
def page(rows,cursor=None,request=None,status=200):return {'status':status,'request_cursor':request,'body':{'trades':rows,'cursor':cursor}}

class EvidenceTests(unittest.TestCase):
    def test_nanosecond_boundaries_and_timezone_alignment(self):
        a=trade('a',START);b=trade('b','2026-11-06T15:00:00.000000002Z');c=trade('c',END)
        r=validate_trade_pages([page([a,b,c])],'X',START,END)
        self.assertEqual([p['trade_id'] for p in r['trades']],['b','c'])
        self.assertEqual(time_ns('2026-11-06T10:00:00.000000002-05:00'),time_ns(b['created_time']))
        for at in ['2026-11-06T15:00:00','2026-11-06T15:00:00.1234567891Z']:
            with self.assertRaises(EvidenceError):time_ns(at)

    def test_same_second_pagination_and_conflict(self):
        rows=[page([trade('a')],'x'),page([trade('a'),trade('b')],request='x')]
        r=validate_trade_pages(rows,'X',START,END)
        self.assertEqual(len(r['trades']),2);self.assertEqual(r['duplicate_records'],1)
        bad=copy.deepcopy(rows);bad[1]['body']['trades'][0]['count_fp']='11'
        with self.assertRaises(EvidenceError):validate_trade_pages(bad,'X',START,END)

    def test_repeated_cursor_missing_terminal_wrong_ticker_and_denial(self):
        for rows in [[page([trade()],'x')],[page([trade()],'x'),page([],cursor='x',request='x')],[page([{**trade(),'ticker':'Y'}])],[page([],status=429)]]:
            with self.assertRaises(EvidenceError):validate_trade_pages(rows,'X',START,END)
        self.assertEqual(retry_delay(429,0),1);self.assertEqual(retry_delay(429,2),4)
        self.assertIsNone(retry_delay(429,3))
        for status in [200,400,401,403,404]:self.assertIsNone(retry_delay(status,0))

    def test_unknown_and_zero_trade_states_are_distinct(self):
        self.assertEqual(validate_trade_pages([page([])],'X',START,END)['trades'],[])
        with self.assertRaises(EvidenceError):validate_trade_pages([],'X',START,END)
        with self.assertRaises(EvidenceError):validate_trade_pages([page([],status=503)],'X',START,END)

    def test_numeric_invalid_and_block_filter(self):
        for field,value in [('count_fp','nan'),('count_fp','-1'),('yes_price_dollars','1.1')]:
            with self.assertRaises(EvidenceError):validate_trade_pages([page([{**trade(),field:value}])],'X',START,END)
        r=validate_trade_pages([page([{**trade(),'is_block_trade':True}])],'X',START,END)
        self.assertEqual(r['block_records_excluded'],1);self.assertEqual(r['trades'],[])

    def test_epoch_arithmetic_and_malformed_terminal_cursor(self):
        self.assertEqual(time_ns('1970-01-01T00:00:00Z'),0)
        self.assertEqual(time_ns('1969-12-31T23:59:59.999999999Z'),-1)
        for cursor in [False,0,[],{}]:
            with self.assertRaises(EvidenceError):validate_trade_pages([page([],cursor=cursor)],'X',START,END)

    def test_identical_best_prices_do_not_identify_executable_depth(self):
        from engine import quote,execution
        thin={'yes':[[.5,1]],'no':[[.4,1]]}
        deep={'yes':[[.5,1000]],'no':[[.4,1000]]}
        self.assertEqual(quote(thin,'yes','sell')[0],quote(deep,'yes','sell')[0])
        thin_fill=sum(q for p,q in execution(thin,'yes','sell',10,participation=.05))
        deep_fill=sum(q for p,q in execution(deep,'yes','sell',10,participation=.05))
        self.assertEqual((thin_fill,deep_fill),(0,10))
        # Same public price can support no modeled sale or a full modeled sale;
        # neither is an observed execution without size and queue evidence.

    def test_identical_bar_extrema_allow_opposite_trigger_order(self):
        first_high=[.4,.7,.2,.5];first_low=[.4,.2,.7,.5]
        ohlc=lambda path:(path[0],max(path),min(path),path[-1])
        trigger=lambda path:next(('upper' if p>=.6 else 'lower' for p in path if p>=.6 or p<=.3),None)
        self.assertEqual(ohlc(first_high),ohlc(first_low))
        self.assertEqual((trigger(first_high),trigger(first_low)),('upper','lower'))
        # Trigger ordering is already unidentified. This does not assume either
        # threshold was executable or that any paper order actually filled.

    def test_seeded_page_rechunking_is_invariant(self):
        raw=[trade(str(i),'2026-11-06T15:00:00.'+str(i+1).zfill(9)+'Z') for i in range(50)]
        expected=None
        for seed in range(40):
            rng=random.Random(seed);rows=copy.deepcopy(raw);rng.shuffle(rows)
            chunks=[]
            while rows:
                n=rng.randint(1,9);chunks.append(rows[:n]);rows=rows[n:]
            pages=[page(chunk,cursor=str(i+1) if i<len(chunks)-1 else None,request=str(i) if i else None) for i,chunk in enumerate(chunks)]
            got=validate_trade_pages(pages,'X','2026-11-06T15:00:00Z',END)
            keys=[(p['trade_id'],p['at_ns']) for p in got['trades']]
            if expected is None:expected=keys
            self.assertEqual(keys,expected)

    def test_invalid_timezone_minutes_are_not_silently_normalized(self):
        for at in ['2026-01-01T00:00:00+00:60','2026-01-01T00:00:00-23:60','2026-01-01T00:00:00+24:00']:
            with self.assertRaises(ValueError):time_ns(at)

if __name__=='__main__':unittest.main()
