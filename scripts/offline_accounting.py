"""Independent exact accounting for supplied hypothetical fills; no execution.

FIFO is an accounting convention, not a fill model. Source reservations and
same-timestamp cross-basket ordering cannot be recovered from terminal fills.
"""
from collections import defaultdict, deque
from fractions import Fraction
from offline_evidence import time_ns


def exact(value):
    if isinstance(value,bool):raise ValueError('Boolean amount is ambiguous')
    try:return Fraction(str(value))
    except (ValueError,ZeroDivisionError) as exc:raise ValueError('Finite exact amount required') from exc


def instant(value):
    return Fraction(time_ns(value),10**9) if isinstance(value,str) and 'T' in value else exact(value)


def reconcile(trades, allocations, transfers=()):
    """FIFO attribution and funding envelope, independent of simulator counters.

    The cash-envelope pessimistic minimum orders every debit before each credit
    within a timestamp. The optimistic minimum reverses them. These are loose
    bounds, not inferred event order or proof of reserved-cash availability.
    """
    transfers=list(transfers)
    initial={k:exact(v) for k,v in allocations.items()}
    if any(v<0 for v in initial.values()):raise ValueError('Negative initial allocation')
    rows=[];bytrade={};seen=set();sequences=[]
    for trade in trades:
        tid=trade['id'];bucket=trade['bucket']
        if tid in seen or bucket not in initial:raise ValueError('Unique trades and declared sleeves required')
        seen.add(tid);lots=defaultdict(deque);cost=credit=fees=realized=Fraction(0);previous=None
        for f in trade['fills']:
            at=instant(f['at']);q=f['quantity'];p=exact(f['price']);fee=exact(f['fee'])
            if type(q) is not int or q<=0 or not 0<=p<=1 or fee<0 or f['side'] not in ('yes','no'):raise ValueError('Invalid fill scalar')
            if previous is not None and at<previous:raise ValueError('Trade fills out of timestamp order')
            previous=at;key=(f['ticker'],f['side']);amount=p*q
            if f['action']=='buy':
                debit=amount+fee;cost+=debit;lots[key].append([q,debit]);delta=-debit
            elif f['action']=='sell':
                if sum(l[0] for l in lots[key])<q:raise ValueError('Unowned sale in supplied fills')
                remaining=q;basis=Fraction(0)
                while remaining:
                    lot=lots[key][0];take=min(remaining,lot[0]);part=lot[1]*take/lot[0]
                    basis+=part;lot[0]-=take;lot[1]-=part;remaining-=take
                    if not lot[0]:lots[key].popleft()
                delta=amount-fee;credit+=delta;realized+=delta-basis
            else:raise ValueError('Buy/sell action required')
            seq=f.get('sequence')
            if seq is not None and (type(seq) is not int or seq<0):raise ValueError('Nonnegative global fill sequence required')
            sequences.append(seq);rows.append((at,bucket,delta,seq));fees+=fee
        basis=sum((l[1] for queue in lots.values() for l in queue),Fraction(0))
        inventory=sum(l[0] for queue in lots.values() for l in queue)
        if credit-cost!=realized-basis:raise ValueError('FIFO identity failed')
        bytrade[tid]={'buy_outlay':cost,'net_sale_credit':credit,'fees':fees,'cash_delta':credit-cost,
             'fifo_realized_pnl':realized,'remaining_cost_basis':basis,'inventory_contracts':inventory,
             'fill_state_unknown':trade.get('fill_state')=='unknown'}
    fill_sequence_complete=bool(rows) and all(v is not None for v in sequences)
    known=[v for v in sequences if v is not None]
    if len(set(known))!=len(known):raise ValueError('Duplicate global fill sequence')
    if fill_sequence_complete:
        ordered=sorted(rows,key=lambda r:r[3])
        if any(a[0]>b[0] for a,b in zip(ordered,ordered[1:])):raise ValueError('Sequence contradicts timestamps')
    for transfer in transfers:
        amounts={k:exact(v) for k,v in transfer['transfers'].items()}
        if set(amounts)!=set(initial) or sum(amounts.values())!=0:raise ValueError('Conserving all-sleeve transfer required')
        rows.extend((instant(transfer['at']),k,v,None) for k,v in amounts.items() if v)
    cash=dict(initial);pess=dict(initial);optim=dict(initial);ambiguous=[]
    groups=defaultdict(list)
    for at,bucket,delta,seq in rows:groups[(at,bucket)].append((delta,seq))
    for (at,bucket),values in sorted(groups.items()):
        negatives=sum((v for v,_ in values if v<0),Fraction(0));positive=sum((v for v,_ in values if v>0),Fraction(0))
        pess[bucket]=min(pess[bucket],cash[bucket]+negatives)
        optim[bucket]=min(optim[bucket],cash[bucket],cash[bucket]+negatives+positive)
        if negatives and positive and any(seq is None for _,seq in values):ambiguous.append({'at':at,'bucket':bucket,'debits':-negatives,'credits':positive})
        cash[bucket]+=negatives+positive
    sequence_min=None
    if fill_sequence_complete and not transfers:
        sequence_cash=dict(initial);sequence_min=dict(initial)
        for at,bucket,delta,seq in sorted(rows,key=lambda r:(r[0],r[3])):
            sequence_cash[bucket]+=delta;sequence_min[bucket]=min(sequence_min[bucket],sequence_cash[bucket])
    unknown=any(t['fill_state_unknown'] for t in bytrade.values())
    inventory=sum(t['inventory_contracts'] for t in bytrade.values())
    return {'accounting_convention':'Exact rational FIFO attribution of supplied estimated fills; no mark or execution verification',
      'trades':bytrade,'cash_by_bucket':cash,'fifo_realized_pnl':sum((t['fifo_realized_pnl'] for t in bytrade.values()),Fraction(0)),
      'remaining_cost_basis':sum((t['remaining_cost_basis'] for t in bytrade.values()),Fraction(0)),
      'cash_delta':sum(cash.values())-sum(initial.values()),'inventory_contracts':inventory,
      'point_pnl':sum(cash.values())-sum(initial.values()) if not inventory and not unknown else None,
      'funding':{'pessimistic_min_cash':pess,'optimistic_min_cash':optim,'sequence_min_cash':sequence_min,
         'ambiguous_same_time_groups':ambiguous,'reservation_path_verified':False,
         'limit':'Terminal fills do not identify historical reservations or manager information sets; tie envelopes ignore intra-group dependencies.'}}


def audit_snapshot(allocations,cash,trades):
    """Verify current encumbrance and conservative retained-cost exposure only."""
    trades=list(trades);r=reconcile(trades,allocations)
    if {k:exact(v) for k,v in cash.items()}!=r['cash_by_bucket']:raise ValueError('Snapshot cash differs from fill cash')
    reserved={k:Fraction(0) for k in allocations};exposure=dict(reserved);events=defaultdict(Fraction)
    for t in trades:
        reserve=exact(t['reserved']);a=r['trades'][t['id']]
        if reserve<0 or a['buy_outlay']>2000:raise ValueError('Reservation or trade limit violated')
        amount=reserve+(a['buy_outlay'] if a['inventory_contracts'] else 0)
        reserved[t['bucket']]+=reserve;exposure[t['bucket']]+=amount;events[t['event']]+=amount
    if any(exact(cash[k])<reserved[k] or exposure[k]>6000 for k in reserved) or any(v>4000 for v in events.values()):raise ValueError('Cash encumbrance or exposure violation')
    return {**r,'reservations_by_bucket':reserved,'exposure_by_bucket':exposure,'exposure_by_event':dict(events),
         'free_cash_by_bucket':{k:exact(cash[k])-reserved[k] for k in reserved}}
