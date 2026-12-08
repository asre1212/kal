"""Pure offline validation for anonymous official market-data evidence; no network.

Raw HTTP pages remain private. Passing these checks establishes response-chain
provenance, not exchange completeness, queue priority or executable depth.
"""
import calendar
import re
from datetime import datetime
from decimal import Decimal


class EvidenceError(ValueError):
    pass


def time_ns(value):
    match=re.fullmatch(r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)',value)
    if not match:raise EvidenceError('Explicit timezone and at most nanosecond precision required')
    base,fraction,zone=match.groups()
    if zone!='Z' and (int(zone[1:3])>23 or int(zone[4:6])>59):raise EvidenceError('Invalid timezone offset range')
    dt=datetime.fromisoformat(base+zone.replace('Z','+00:00'))
    return calendar.timegm(dt.utctimetuple())*1000000000+int((fraction or '').ljust(9,'0'))


def retry_delay(status,attempt):
    """Bounded fixture-tested retry plan; never authenticate after a denial."""
    if not isinstance(attempt,int) or attempt<0:raise EvidenceError('Invalid retry index')
    if status in (429,500,502,503,504) and attempt<3:return min(8,2**attempt)
    return None


def _decimal(value,low=0,high=None):
    try:n=Decimal(str(value))
    except Exception as exc:raise EvidenceError('Malformed numeric evidence') from exc
    if not n.is_finite() or n<low or high is not None and n>high:raise EvidenceError('Invalid numeric range')
    return n


def validate_trade_pages(pages,ticker,after,until):
    start,end=time_ns(after),time_ns(until)
    if end<start:raise EvidenceError('Reversed exact interval')
    cursor=None;seen=set();records={};complete=False;duplicates=0;blocks=0;outside=0
    for index,page in enumerate(pages):
        if complete or page.get('request_cursor')!=cursor:raise EvidenceError('Broken cursor chain')
        if page.get('status')!=200:raise EvidenceError('Failed HTTP page is unknown history, not no trades')
        body=page['body']
        if not isinstance(body.get('trades'),list) or 'cursor' not in body:raise EvidenceError('Missing page schema')
        for raw in body['trades']:
            if raw.get('ticker')!=ticker:raise EvidenceError('Wrong ticker in response')
            if not raw.get('trade_id'):raise EvidenceError('Missing trade ID')
            at=time_ns(raw['created_time'])
            yes=_decimal(raw['yes_price_dollars'],0,1);no=_decimal(raw['no_price_dollars'],0,1)
            count=_decimal(raw['count_fp'])
            if abs(yes+no-1)>Decimal('.000001'):raise EvidenceError('Non-complementary binary prices')
            aggressor=raw.get('taker_outcome_side') or raw.get('taker_side')
            if aggressor not in ('yes','no'):raise EvidenceError('Unknown aggressor')
            block=raw.get('is_block_trade',False)
            if not isinstance(block,bool):raise EvidenceError('Ambiguous block flag')
            row={'trade_id':raw['trade_id'],'ticker':ticker,'created_time':raw['created_time'],
                 'at_ns':at,'yes_price_dollars':str(yes),'no_price_dollars':str(no),
                 'count_fp':str(count),'taker_side':aggressor,'is_block_trade':block}
            key=row['trade_id'];fingerprint=(at,yes,no,count,aggressor,block)
            if key in records:
                if records[key][0]!=fingerprint:raise EvidenceError('Conflicting duplicate trade ID')
                duplicates+=1
            else:records[key]=(fingerprint,row,index)
        cursor=body['cursor']
        if cursor is not None and not isinstance(cursor,str):raise EvidenceError('Cursor must be text or null')
        if cursor:
            if not isinstance(cursor,str) or cursor in seen:raise EvidenceError('Repeated/invalid next cursor')
            seen.add(cursor)
        else:complete=True
    if not complete:raise EvidenceError('Terminal empty cursor missing; history unresolved')
    selected=[]
    for fingerprint,row,index in records.values():
        if row['is_block_trade']:blocks+=1;continue
        if not start<row['at_ns']<=end:outside+=1;continue
        selected.append({**row,'source_page_index':index})
    selected.sort(key=lambda p:(p['at_ns'],p['trade_id']))
    return {'response_chain_complete':True,'pages':len(pages),'duplicate_records':duplicates,
            'block_records_excluded':blocks,'outside_exact_interval_excluded':outside,
            'exact_after':after,'exact_until':until,'trades':selected,
            'limits':'Anonymous response chain and exact-window filter only; trades are not our fills or historical depth.'}
