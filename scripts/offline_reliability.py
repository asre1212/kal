"""Deterministic offline diagnostics; never imports collector or mutates the ledger.

python scripts/offline_reliability.py --root . > /tmp/reliability.json
All P/L is hypothetical. Dated diagnostics are NOT an untouched holdout.
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal,ROUND_FLOOR,ROUND_CEILING
from fractions import Fraction
from offline_accounting import reconcile,exact,audit_snapshot
from offline_bounds import liquidation_envelope
from offline_evidence import time_ns
from offline_lineage import seal_report,parse_json
from engine import fee, money, execution

BOUNDARIES = ('2026-11-14T00:00:00Z', '2026-11-20T00:00:00Z')


def segment(at):
    d = datetime.fromisoformat(at.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('Timezone required')
    return sum(time_ns(at) >= time_ns(b) for b in BOUNDARIES)


def partition(trades):
    first = {}
    for t in trades:
        first[t['event']] = min(first.get(t['event'], 2), segment(t['created_at']))
    groups = [[], [], []]
    purged = []
    for t in trades:
        s = segment(t['created_at'])
        (groups[s] if first[t['event']] == s else purged).append(t)
    return groups, purged


def rounded(value):
    value=exact(value)
    return money(Decimal(value.numerator)/Decimal(value.denominator))


def outward(value,upper=False):
    value=exact(value);number=Decimal(value.numerator)/Decimal(value.denominator)
    return float(number.quantize(Decimal('.0001'),rounding=ROUND_CEILING if upper else ROUND_FLOOR))


def totals(trades, capital=100000):
    """Reconstruct cash from fills, not stored P/L; do not exclude partial entries."""
    trades=list(trades)
    if type(capital) is not int or capital!=100000:raise ValueError('Fixed hypothetical starting capital required')
    audit=reconcile(trades,{t['bucket']:0 for t in trades})
    if audit['inventory_contracts'] or any(t.get('fill_state')=='unknown' for t in trades):raise ValueError('Terminal point P/L requires flat, known recorded fills')
    net = fees = cost = proceeds = Fraction(0)
    byevent = collections.defaultdict(Fraction)
    bydate = collections.defaultdict(Fraction)
    settled = collections.defaultdict(Fraction)
    pnl_rows = []
    for t in trades:
        buys = audit['trades'][t['id']]['buy_outlay']
        sells = audit['trades'][t['id']]['net_sale_credit']
        p = sells - buys
        if t['status'] not in ('closed', 'cancelled'):
            raise ValueError('Terminal cash P/L requires closed/cancelled baskets; open marks are not cash')
        cost += buys; proceeds += sells; net += p
        fees += audit['trades'][t['id']]['fees']
        if buys:
            byevent[t['event']] += p
            bydate[datetime.fromisoformat(t['created_at'].replace('Z','+00:00')).astimezone(timezone.utc).date().isoformat()] += p
            settled['with_official_settlement_fill' if any(f['mode'] == 'settlement' for f in t['fills']) else 'without_settlement_fill'] += p
            pnl_rows.append(p)
    event_pnl = dict(sorted(byevent.items()))
    exclusions = {k: rounded(net - v) for k, v in event_pnl.items()}
    return {'submitted': len(trades), 'funded': len(pnl_rows), 'event_count': len(event_pnl),
            'entry_outlay': rounded(cost), 'net_pnl': rounded(net), 'capital_roi': float(net / capital),
            'return_on_outlay': float(net / cost) if cost else None, 'fees': rounded(fees),
            'before_fees': rounded(net + fees), 'double_fees_net': rounded(net - fees),
            'extra_cent_presettlement_sell_net': rounded(net - sum(Fraction(1,100) * f['quantity'] for t in trades for f in t['fills'] if f['action'] == 'sell' and f['mode'] != 'settlement')),
            'settlement_fill_groups_net': {k: rounded(v) for k, v in sorted(settled.items())},
            'worst_basket_pnl': rounded(min(pnl_rows)) if pnl_rows else None,
            'worst_event_pnl': rounded(min(byevent.values())) if byevent else None,
            'event_pnl': {k: rounded(v) for k, v in event_pnl.items()},
            'entry_date_pnl': {k: rounded(v) for k, v in sorted(bydate.items())},
            'leave_one_entry_date_out_net': {k: rounded(net-v) for k,v in sorted(bydate.items())},
            'leave_one_event_out_net': exclusions,
            'leave_one_event_out_range': [min(exclusions.values()), max(exclusions.values())] if exclusions else None,
            'stress_note': 'Fee doubling and extra cent are accounting haircuts with original fills fixed, not liquidity replays.'}


def coverage(windows, ticker, start, end):
    """Union of complete (start,end] evidence windows must cover entire requested interval."""
    start,end=exact(start),exact(end)
    if end<start:raise ValueError('Reversed coverage interval')
    intervals=[(exact(lo),exact(hi)) for lo,hi in windows.get(ticker,[])]
    if any(hi<lo for lo,hi in intervals):raise ValueError('Reversed evidence window')
    if end==start:return True
    cursor = start
    for lo, hi in sorted(intervals):
        if hi <= cursor:
            continue
        if lo > cursor:
            return False
        cursor = hi
        if cursor >= end:
            return True
    return end <= start


def query_provenance(observations, collection_history=()):
    """Bind each run to its unique persisted process(now) inside collection bounds.

    Source process() passes this same now to prints_since; archived successful
    lists establish the query interval by collector contract, not raw HTTP proof.
    Never use a nearest timestamp or ambiguous match as an exact bound.
    """
    result = []
    used = set()
    for o in observations:
        start = o.get('collection_started_at')
        if start and time_ns(start)>time_ns(o['at']):raise ValueError('Collection start follows archive time')
        matches = [h for h in collection_history if start and time_ns(start) <= time_ns(h['at']) <= time_ns(o['at'])]
        exact = len(matches) == 1 and time_ns(matches[0]['at']) not in used
        upper = matches[0]['at'] if exact else start
        if exact:
            used.add(time_ns(upper))
        result.append({'archive_at':o['at'], 'query_upper':upper,
                       'kind':'persisted_process_now' if exact else 'collection_start_lower_bound' if start else 'unknown',
                       'matching_process_rows':len(matches)})
    return result


def archive(observations, collection_history=()):
    """Conservative upper bound: collection start precedes history GET completion.

    Use an exact unique process-time mapping when available, otherwise collection
    start remains a conservative bound. Do not use archive at as a complete-to bound: it follows the history query.
    Missing collection-start time cannot establish an upper coverage boundary.
    """
    prints = {}; windows = collections.defaultdict(list)
    provenance = query_provenance(observations, collection_history)
    for o, prov in zip(observations, provenance):
        for h in o.get('trade_prints', []):
            if h.get('prints') is None:
                continue
            if prov['query_upper'] and time_ns(prov['query_upper']) > time_ns(h['after']):
                windows[h['ticker']].append((Fraction(time_ns(h['after']),10**9),Fraction(time_ns(prov['query_upper']),10**9)))
            for p in h['prints']:
                if not isinstance(p.get('trade_id'),str) or not p['trade_id'] or p.get('ticker',h['ticker'])!=h['ticker']:raise ValueError('Invalid print identity')
                if prov['kind']=='persisted_process_now' and not time_ns(h['after']) < time_ns(p['created_time']) <= time_ns(prov['query_upper']):
                    raise ValueError('Print outside mapped exact query interval')
                _print_values(p)
                k = (h['ticker'], p['trade_id'])
                if k in prints and prints[k] != p:
                    raise ValueError('Conflicting duplicate print: ' + str(k))
                prints[k] = p
    return prints, windows


def _print_values(p):
    count=exact(p['count_fp']);yes=exact(p['yes_price_dollars']);no=exact(p['no_price_dollars'])
    side=p.get('taker_side') or p.get('taker_outcome_side');block=p.get('is_block_trade',False)
    if count<0 or not 0<=yes<=1 or not 0<=no<=1 or abs(yes+no-1)>Fraction(1,10**6) or side not in ('yes','no') or type(block) is not bool:raise ValueError('Invalid print scalar/side/block flag')
    return time_ns(p['created_time']),count,{'yes':yes,'no':no},side,block


def replay_orders(orders, prints, windows, model='touch', participation=.05):
    """Conditional entry sensitivity; exact clock/volume, unknown queues and gaps.

    Optional integer after_ns/until_ns preserve source precision. Numeric seconds
    remain supported for synthetic callers. Display seconds/credit are approximate;
    eligibility, participation allocation and integer filled counts are exact.
    """
    if model not in ('touch','strict','none'):raise ValueError('Unknown model')
    participation=exact(participation)
    if not 0<=participation<=1:raise ValueError('Invalid participation')
    rows={};times={}
    for o in orders:
        if (o['id'] in rows or type(o['quantity']) is not int or o['quantity']<0 or o['side'] not in ('yes','no') or not 0<=exact(o['limit'])<=1):raise ValueError('Invalid/duplicate order')
        if any(k in o and type(o[k]) is not int for k in ('after_ns','until_ns')):raise ValueError('Integer source clock required')
        start=Fraction(o['after_ns'],10**9) if 'after_ns' in o else exact(o['after'])
        end=Fraction(o['until_ns'],10**9) if 'until_ns' in o else exact(o['until'])
        if end<start:raise ValueError('Reversed order interval')
        complete=coverage(windows,o['ticker'],start,end);times[o['id']]=(start,end)
        rows[o['id']]={**o,'after':float(start),'until':float(end),'complete_history':complete,'estimated_filled':0 if complete else None,'credit':Fraction(0)}
    events=sorted(((key,p,_print_values(p)) for key,p in prints.items()),key=lambda row:(row[2][0],row[0][0],row[0][1]))
    for (ticker,_),p,(at_ns,count,prices,aggressor,block) in events:
        if p.get('ticker',ticker)!=ticker:raise ValueError('Wrong print ticker')
        if block or model=='none':continue
        at=Fraction(at_ns,10**9);available=count*participation
        for oid in sorted(rows):
            o=rows[oid];start,end=times[oid]
            if not o['complete_history'] or o['ticker']!=ticker or not start<at<end or aggressor==o['side']:continue
            price=prices[o['side']];limit=exact(o['limit'])
            if not (price<limit if model=='strict' else price<=limit):continue
            need=max(0,o['quantity']-o['estimated_filled']-o['credit']);alloc=min(available,need)
            available-=alloc;o['credit']+=alloc
            n=min(o['quantity']-o['estimated_filled'],o['credit'].numerator//o['credit'].denominator)
            o['estimated_filled']+=n;o['credit']-=n
    return [{**o,'credit':float(o['credit'])} for o in rows.values()]


def cutoff_ns(state,trade):
    hold=exact(state['config']['horizons'][trade['horizon']]['max_hold_hours'])*3600*10**9
    if hold<0 or hold.denominator!=1:raise ValueError('Nonnegative nanosecond holding duration required')
    return min(time_ns(trade['opened_at'])+int(hold),min(time_ns(l['close_time']) for l in trade['legs'])-1800*10**9,time_ns(state['trial_end']))


def deadline_bounds(state, trade, observations):
    """Conditional accounting bounds using recorded fills up to original cutoff.

    These are binary liquidation-value bounds on recorded inventory, NOT executable
    strategy P/L, a confidence interval, or a funded portfolio backtest. Later buys
    are counted separately. No previous/next/stale book is carried to the deadline.
    """
    stop_ns=cutoff_ns(state,trade)
    stop=stop_ns/1000000000
    inventory = collections.defaultdict(int)
    cash = Fraction(0); late_buys = 0; recorded_settlement = 0
    for f in sorted(trade['fills'], key=lambda f: time_ns(f['at'])):
        if time_ns(f['at']) > stop_ns:
            late_buys += f['quantity'] if f['action'] == 'buy' else 0
            continue
        key = (f['ticker'], f['side'])
        if f['action'] == 'buy':
            inventory[key] += f['quantity']; cash -= exact(f['price']) * f['quantity'] + exact(f['fee'])
        else:
            inventory[key] -= f['quantity']; cash += exact(f['price']) * f['quantity'] - exact(f['fee'])
            if inventory[key] < 0:
                raise ValueError('Unowned sale')
            recorded_settlement += f['quantity'] if f['mode'] == 'settlement' else 0
    exact_observations = [o for o in observations if time_ns(o['at']) == stop_ns]
    if len(exact_observations) > 1:
        raise ValueError('Ambiguous duplicate deadline observation')
    books = exact_observations[0]['books'] if exact_observations else {}
    known = Fraction(0); unknown = 0; future_fee_cap=Fraction(0); hypothetical_book_contracts = 0
    for leg in trade['legs']:
        q = inventory[(leg['ticker'], leg['side'])]
        if q < 0:
            raise ValueError('Negative inventory')
        if not q:
            continue
        book = books.get(leg['ticker'])
        fills = execution(book, leg['side'], 'sell', q, participation=state['config']['participation']) if book else []
        known += sum((exact(p)*n-exact(fee(p,n,'taker',leg.get('fee_multiplier',1))) for p,n in fills),Fraction(0))
        n = sum(n for _,n in fills)
        hypothetical_book_contracts += n; unknown += q-n
        future_fee_cap+=(q-n)*exact(fee(.5,1,'taker',leg.get('fee_multiplier',1)))
    return {'id': trade['id'], 'cutoff_epoch': stop,'cutoff_ns':stop_ns, 'exact_book_observed': bool(exact_observations),
            'hypothetical_book_priced_contracts': hypothetical_book_contracts,
            'unpriced_contracts': unknown, 'later_recorded_buy_contracts': late_buys,
            'recorded_settlement_contracts_by_cutoff': recorded_settlement,
            'unpriced_future_exit_fee_cap':outward(future_fee_cap,True),
            'conditional_lower_pnl': outward(liquidation_envelope(cash+known,unknown,future_fee_cap)['conditional_net_bounds'][0]), 'conditional_upper_pnl': outward(cash+known+unknown,True),
            'point_pnl': rounded(cash+known) if not unknown else None}


def report(root):
    code_names=['offline_reliability.py','offline_accounting.py','offline_evidence.py','offline_bounds.py','offline_lineage.py','engine.py']
    code_hashes={name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in code_names}
    data = root/'data'; paths = [data/'state.json', data/'config.json'] + sorted((data/'observations').glob('*.jsonl'))
    raw={p:p.read_bytes() for p in paths}
    hashes = {p.relative_to(root).as_posix(): hashlib.sha256(raw[p]).hexdigest() for p in paths}
    state = parse_json(raw[data/'state.json'])
    parse_json(raw[data/'config.json'])
    observations = [parse_json(line) for p in paths[2:] for line in raw[p].splitlines()]
    trades = state['trades']
    if state['config']['initial_capital']!=100000 or state['config']['reserve']!=10000 or state['config']['max_trade_cost']!=2000:raise ValueError('Fixed source capital/reserve/trade cap required')
    alloc={k:exact(v['initial'])+exact(v.get('net_transfers',0)) for k,v in state['buckets'].items()}
    if sum(alloc.values())!=90000:raise ValueError('Fixed source sleeve allocation required')
    source_audit=audit_snapshot(alloc,{k:v['cash'] for k,v in state['buckets'].items()},[{**t,'reserved':t.get('reserved',0)} for t in trades])
    start=state.get('started_at') or min([t['created_at'] for t in trades]+[state['updated_at']],key=time_ns)
    end=max([state['updated_at']]+[o['at'] for o in observations],key=time_ns)
    for t in trades:
        if not time_ns(start)<=time_ns(t['created_at'])<=time_ns(end) or any(not time_ns(t['created_at'])<=time_ns(f['at'])<=time_ns(end) for f in t['fills']):raise ValueError('Recorded source event lies outside its declared archive/creation clock')
    groups, purged = partition(trades)
    prints, windows = archive(observations, state.get('collection_history', []))
    orders = []
    recorded_maker_contracts = 0
    for t in trades:
        if t['mode'] != 'maker':
            continue
        recorded_maker_contracts += sum(f['quantity'] for f in t['fills'] if f['action']=='buy')
        for i, l in enumerate(t['legs']):
            orders.append({'id': t['id']+':'+str(i), 'ticker': l['ticker'], 'side': l['side'],
                           'quantity':t['quantity'],'limit':l['limit'],'after':time_ns(t['created_at'])/10**9,
                           'until':min(time_ns(t['entry_deadline']),cutoff_ns(state,t))/10**9,
                           'after_ns':time_ns(t['created_at']),'until_ns':min(time_ns(t['entry_deadline']),cutoff_ns(state,t))})
    scenarios = {}
    for model in ('touch', 'strict', 'none'):
        rr = replay_orders(orders, prints, windows, model, state['config']['participation'])
        scenarios[model] = {'orders':len(rr), 'unknown_history_orders':sum(not r['complete_history'] for r in rr),
                            'estimated_contracts_complete_orders': sum(r['estimated_filled'] or 0 for r in rr), 'rows':rr}
    bounds = [deadline_bounds(state,t,observations) for t in trades if source_audit['trades'][t['id']]['buy_outlay']>0]
    result = {'schema':'offline-reliability-v3', 'snapshot':state['updated_at'], 'input_sha256':hashes,
              'baseline':totals(trades,state['config']['initial_capital']),
              'population_source_ids':sorted(t['id'] for t in trades),
              'analysis_period':{'start':start,'end':end},
              'sampled_max_drawdown':state['summary']['max_drawdown'],
              'horizons':{h:totals([t for t in trades if t['horizon']==h]) for h in state['config']['horizons']},
              'dated_diagnostics':{'label':'Published historical outcomes; NOT an untouched holdout. No tuning or promotion.',
                 'boundaries_utc':BOUNDARIES, 'purged_later_repeated_event_ids':[t['id'] for t in purged],
                 'segments':{n:totals(g) for n,g in zip(('discovery','validation','retrospective_evaluation'),groups)}},
              'query_provenance':query_provenance(observations,state.get('collection_history', [])),
              'maker_entry_sensitivity':{'label':'Conditional entry-order estimates only; not strategy profits or confirmed executions. No-fill scenario is plausible, not a guaranteed loss floor.',
                                        'recorded_maker_buy_contracts':recorded_maker_contracts,'scenarios':scenarios},
              'deadline_inventory_bounds':{'label':'Recorded-fill conditional liquidation bounds; missing quotes unpriced. Not executable strategy returns or portfolio equity.',
                 'unpriced_baskets':sum(r['unpriced_contracts']>0 for r in bounds),'rows':bounds},
              'limitations':['Original opportunity selection and archived books are selected, not a complete unbiased historical universe.',
                 'Books have collection-level timestamps, not per-book exchange sequence/time; exact snapshot pricing still has latency/fill uncertainty.',
                 'Printed trades do not verify taker liquidity, maker queues, intraperiod stops or deadline exits.',
                 'History coverage uses unique persisted process times, with conservative collection-start fallback; archived lists are not raw paginated HTTP evidence. Missing coverage is unknown, never no trading.',
                 'Event identifiers and entry dates are diagnostic clusters, not proof of independence.',
                 'No continuous portfolio path is reconstructed for alternative entries; sampled baseline drawdown understates unobserved risk.',
                 'No pristine test period, promotion, new entries, order integration or live execution.']}
    result['code_sha256']=code_hashes
    if any(hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest()!=code_hashes[name] for name in code_names):raise ValueError('Code changed during analysis')
    if paths!=[data/'state.json',data/'config.json']+sorted((data/'observations').glob('*.jsonl')):raise ValueError('Input file manifest changed during analysis')
    if any(hashlib.sha256(p.read_bytes()).hexdigest()!=hashes[p.relative_to(root).as_posix()] for p in paths):
        raise ValueError('Input changed during analysis')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--envelope',action='store_true',help='Emit an internally bound retrospective report envelope')
    args = parser.parse_args()
    result=report(args.root)
    if args.envelope:
        context={'input_sha256':result['input_sha256'],'scope':'retrospective_paper','initial_capital':100000,'source_ids':result['population_source_ids'],'period_start':result['analysis_period']['start'],'period_end':result['analysis_period']['end']}
        result=seal_report('baseline','baseline',json.dumps(result,sort_keys=True,allow_nan=False).encode(),context,result['code_sha256'])
    print(json.dumps(result,indent=2,sort_keys=True,allow_nan=False))

if __name__ == '__main__':
    main()
