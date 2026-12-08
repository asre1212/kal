"""Exact conditional terminal-payoff and missing-outcome bounds, offline only.

Bounds require the supplied inventory/cash/fee assumptions. They cannot establish
executable liquidation, authentic outcomes, a funded strategy or real executions.
"""
import collections
import re
from fractions import Fraction as F
from offline_accounting import exact
from offline_evidence import time_ns


def _count(value):
    if type(value) is not int or value<0:raise ValueError('Nonnegative integer contracts required')
    return value


def terminal_bounds(cash,positions,as_of,future_fee_cap,source_complete=False,funding_verified=False,settlement_complete=False,initial_capital=100000):
    if type(initial_capital) is not int or initial_capital!=100000:raise ValueError('Preserve fixed hypothetical capital')
    if any(type(v) is not bool for v in (source_complete,funding_verified,settlement_complete)):raise ValueError('Explicit verification flags required')
    asof=time_ns(as_of);cash=None if cash is None else exact(cash);cap=None if future_fee_cap is None else exact(future_fee_cap)
    if cap is not None and cap<0:raise ValueError('Nonnegative supplied future fee cap required')
    markets=collections.defaultdict(lambda:{'yes':0,'no':0,'values':set()});seen=set();future=0
    for p in positions:
        if not p.get('position_id') or p['position_id'] in seen or not p.get('market_id'):raise ValueError('Unique position and market identities required')
        seen.add(p['position_id']);m=markets[p['market_id']];m['yes']+=_count(p['yes_quantity']);m['no']+=_count(p['no_quantity'])
        o=p.get('outcome')
        if o is None:continue
        if o.get('market_id')!=p['market_id'] or o.get('status') not in ('settled','finalized') or not o.get('source_ref') or not re.fullmatch('[0-9a-f]{64}',o.get('source_sha256','')):raise ValueError('Time-bound supplied final outcome reference required')
        event,available=time_ns(o['event_at']),time_ns(o['available_at']);u=o.get('clock_uncertainty_ns',0)
        if type(u) is not int or u<0 or available<event:raise ValueError('Invalid outcome availability clock')
        value=exact(o['yes_payout'])
        if not 0<=value<=1:raise ValueError('Binary/scalar payout must lie in [0,1]')
        if available+u>asof:future+=1;continue
        m['values'].add(value)
    gross_low=gross_high=F(0);unknown=[];rows=[]
    for key,m in sorted(markets.items()):
        if len(m['values'])>1:raise ValueError('Conflicting available final outcomes')
        if m['values']:
            value=next(iter(m['values']));lo=hi=m['yes']*value+m['no']*(1-value)
        else:
            lo,hi=F(min(m['yes'],m['no'])),F(max(m['yes'],m['no']))
            if m['yes'] or m['no']:unknown.append(key)
        gross_low+=lo;gross_high+=hi;rows.append({'market_id':key,'gross_payoff_bounds':[lo,hi]})
    conditional=[None if cash is None or cap is None else cash+gross_low-cap,None if cash is None else cash+gross_high]
    portfolio=conditional if source_complete and funding_verified else None
    settled=settlement_complete and not unknown and not any(m['yes'] or m['no'] for m in markets.values())
    point=portfolio[0] if portfolio is not None and settled and portfolio[0] is not None and portfolio[0]==portfolio[1] else None
    return {'scope':'Conditional terminal payoff from supplied recorded positions, cash and nonnegative future fee assumptions',
      'as_of':as_of,'market_components':rows,'unknown_outcome_markets':unknown,'future_or_clock_uncertain_outcomes_ignored':future,
      'conditional_book_value_bounds':conditional,'portfolio_terminal_bounds':portfolio,'point_terminal_pnl':None if point is None else point-initial_capital,
      'point_capital_roi':None if point is None else (point-initial_capital)/initial_capital,'cash_only_conditions_satisfied':settled and point is not None,
      'limitations':['Same-market YES/NO payouts are complementary; different markets are not assumed mutually exclusive or independent.',
        'Unavailable outcomes remain unknown. A hedged payoff equality does not establish realized cash before verified settlement.',
        'Source/funding/settlement flags and hashes are supplied claims, not authenticated facts. Bounds do not price a deadline sale or certify liquidity.']}


def cohort_bounds(rows):
    """Finite-population net-outcome bounds; unknown endpoints stay unbounded.

    Each supplied interval is a hard assumption, not inferred from observed wins.
    No capital/exposure or execution path can be reconstructed from these rows.
    """
    rows=list(rows);seen=set();low=high=F(0);missing=0
    for row in rows:
        key=row['source_id']
        if not isinstance(key,str) or not key:raise ValueError('Nonempty source identity required')
        if key in seen:raise ValueError('Duplicate cohort source')
        seen.add(key)
        if row.get('net_pnl') is not None:a=b=exact(row['net_pnl'])
        else:
            missing+=1;bounds=row.get('hard_net_bounds',[None,None])
            if not isinstance(bounds,(tuple,list)) or len(bounds)!=2:raise ValueError('Explicit pair of hard bounds required')
            a=None if bounds[0] is None else exact(bounds[0]);b=None if bounds[1] is None else exact(bounds[1])
            if a is not None and b is not None and a>b:raise ValueError('Reversed hard outcome bounds')
        low=None if low is None or a is None else low+a;high=None if high is None or b is None else high+b
    n=len(rows)
    return {'rows':n,'missing_outcomes':missing,'net_sum_bounds':[low,high],
      'mean_net_bounds':[None if low is None or not n else low/n,None if high is None or not n else high/n],
      'capital_roi':None,'execution_or_funding_verified':False,'population_source_ids':sorted(seen),
      'basis':'Supplied cohort only; all missing rows retained. No independence assumption, bootstrap imputation or inferred ROI. Missing hard limits leave the corresponding endpoint unknown.'}


def liquidation_envelope(known_cash_delta,unpriced_contracts,future_fee_cap):
    """Gross-price range 0..1 minus bounded future fees; no executable-sale claim."""
    cash=exact(known_cash_delta);q=_count(unpriced_contracts);cap=None if future_fee_cap is None else exact(future_fee_cap)
    if cap is not None and cap<0:raise ValueError('Nonnegative future fee cap required')
    return {'conditional_net_bounds':[None if cap is None else cash-cap,cash+q],'capital_roi':None,
       'basis':'Recorded cash plus unspecified gross liquidation prices in [0,1], with supplied future fee ceiling. No depth/queue/execution verification.'}
