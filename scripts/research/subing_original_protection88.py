"""Receipt and minute-prefix audit of LONG 60m previous-low gaps in batch 87."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.aggregation import bucket_window_for_bar
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant.subing_original_holding27 import first_complete_upper
from scripts.research import subing_original_integrated87 as integrated
from scripts.research import subing_original_transfer79 as transfer

ROOT, AT, TICK = transfer.ROOT, transfer.AT, transfer.TICK
OUTPUT = ROOT/'output/subing-original-88/protection'
PLAN = 'a23fde27d1768a0451bc59bea2735411f6d3d1852124db29c74a398b1bc0846a'
LOW = transfer.proof.LOW60
ANCHOR = ('JM2501','LONG',AT('2024-09-26T06:00:00+00:00'))
CONCENTRATION = '8f6c336d428b842b53c3507ed5a32351cc885905b8b041071d56cb0ce37a30a1'
B19 = '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612'
COURSE = Path('/Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/rules/c007_r04.md')
COURSE_SHA = '05d7eb27cd8d92b29696a40a23b15dc2ab005e862ebd41bd33951ac2b9425125'
ONE = timedelta(minutes=1)


def require(ok, detail):
    if not ok:
        raise ValueError('PROTECTION88_' + detail)


@dataclass(frozen=True, slots=True)
class LowReview:
    reason: str
    original_action: str | None = None
    original_quantity: int | None = None
    conditional_ordinary_p3: int | None = None


def assess_low(*, close, previous_low, ema, quantity, ordinal, pending_actions=()):
    """Classify an authenticated LONG 60m prefix, without materializing a new order."""
    require(all(isinstance(x, D) and x.is_finite() and x > 0 for x in (close, previous_low, ema))
            and type(quantity) is int and quantity > 0 and type(ordinal) is int and ordinal >= 0
            and set(pending_actions) <= {'REDUCE','CLEAR'}, 'LOW_INPUT')
    if 'CLEAR' in pending_actions:
        return LowReview('EXISTING_CLEAR_PRIORITY')
    if close < ema:
        return LowReview('B19_STRICT_EMA', 'CLEAR', quantity)
    if pending_actions:
        return LowReview('PRESERVE_PENDING_REDUCTION')
    if close >= previous_low:
        return LowReview('NO_STRICT_PREVIOUS_LOW_BREAK')
    require(ordinal > 0,'LOW_ORDINAL')
    if ordinal == 1:
        return LowReview('60M_FIRST_PREVIOUS_LOW_SIZE_UNPROVEN',
                         conditional_ordinary_p3=quantity//4 if close > ema else None)
    return LowReview('60M_LATER_PREVIOUS_LOW_ACTION_UNPROVEN')


def sources():
    answer = transfer.answers()
    review = transfer.proof.ROOT/'output/subing-original-owner-review'
    clock = 'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba'
    raw_clock = (review/(clock+'.txt')).read_bytes()
    raw_ema = (review/(B19+'.txt')).read_bytes()
    raw_course = COURSE.read_bytes()
    require(all(sha256(raw).hexdigest()==pin for raw,pin in
                ((raw_clock,clock),(raw_ema,B19),(raw_course,COURSE_SHA))), 'RULE_DIGEST')
    require({'[P9] 等当前管理周期收盘确认','[T5] 第六根后交接，只看之后首根完整上级线'} <=
            set(raw_clock.decode().splitlines()) and '[B19] 统一严格按收盘跌破执行，原个案保留' in raw_ema.decode()
            and '收盘价低于上1K线的最低点' in raw_course.decode()
            and '根据你的持仓量和资金承受能力' in raw_course.decode(), 'RULE_TEXT')
    return answer | dict(p8_p9_t5=clock,b19=B19,c007_r04=COURSE_SHA)


def raw_bucket(market, bar):
    """Recompute the exchange bucket, including a shorter session tail, from raw minutes."""
    window, = (s for s in market.days[bar.contract,bar.trading_day] if s.start < bar.end <= s.end)
    span = bucket_window_for_bar(window,bar.frequency,bar.end)
    width = (span.end-span.start)//ONE
    require(span.end==bar.end and width>0 and window.known_at<=bar.known_at,'SESSION_CLOCK')
    rows = [market.minutes[bar.contract,span.start+i*ONE] for i in range(1,width+1)]
    candles = [r.execution.bar for r in rows]
    require(all(r.received_at == c.bar_end <= bar.end and c.observation_eligible and c.trading_day==bar.trading_day
                and c.physical_contract==bar.contract for r,c in zip(rows,candles,strict=True))
            and (candles[-1].close,min(x.low for x in candles),max(x.high for x in candles))==
            (bar.close,bar.low,bar.high),'RAW_MINUTE_BUCKET')
    return dict(start=span.start,end=span.end,minutes=width,session=window.source_identity,
                first_source=candles[0].source_identity,last_source=candles[-1].source_identity)


def handover_prefix(path, ledger, market, rows, orders, since):
    signed, = (s for s in ledger.approvals[path.position] if AT(s['approval']['known_at'])==since)
    approval, observed = signed['approval'],signed['target']
    cut = since-TICK
    require((approval['from_frequency'],approval['to_frequency'])==('30m','60m') and
            AT(observed['confirmed_at'])<cut and observed['frequency']=='60m', 'P9_RECORD')
    upper = market.factors[path.contract].upper('30m',cut,'LONG')
    proof = ledger.closes[path.contract,cut]
    require(transfer.proof._wire(asdict(upper))==observed and upper.supports_holding and proof['frequency']=='30m'
            and AT(proof['confirmed_at'])==since,'P9_UPPER')
    since30 = ledger.period(path,cut).active_since
    old_rows = [r for r in rows if r['frequency']=='30m' and since30<AT(r['at'])<=cut and r['status']!='TIME_CLEAR'][-6:]
    require(len(old_rows)==6 and AT(old_rows[-1]['at'])==cut,'T2_SIX_WITNESSES')
    previous_end = None
    for r in old_rows:
        stamp = AT(r['at'])
        old_period = ledger.period(path,stamp)
        p,c,gross,*_ = market.proof(r,ledger.closes[path.contract,stamp],ledger,path)
        require(old_period.active_since==since30 and c.close>=p.low and
                (previous_end is None or p.end==previous_end) and
                not transfer.proof.usable(orders,ledger.orders,stamp,c.known_at),'T2_GUARDED_LOW')
        previous_end = c.end
    require(gross>0,'P9_RESEARCH_POSITIVE_GROSS')
    first = next(r for r in rows if AT(r['at'])>since and r['frequency']=='60m' and r['status']!='TIME_CLEAR')
    at = AT(first['at'])
    first_bar = market.factors[path.contract].pair('60m',at)[1]
    windows = market.days[path.contract,first_bar.trading_day]
    first_period = ledger.period(path,at)
    endpoints = market.factors[path.contract].ends['60m']
    require(first_period.active_since==since and p9._eligible_endpoint(first_period,windows,at) and
            not any(p9._eligible_endpoint(first_period,market.days[path.contract,bar.trading_day],bar.end)
                    for end in endpoints if since<end<at
                    for _,bar in (market.factors[path.contract].pair('60m',end),)), 'T5_FIRST_OBSERVED')
    bucket = first_complete_upper('60m',sixth_end=cut,confirmed_at=since,sessions=market.sessions[path.contract])
    if bucket is not None:
        require(at==bucket.end,'T5_FIRST_BUCKET_PARITY')
    source_session, = (s for s in windows if s.start<at<=s.end)
    require(source_session.known_at<=first_bar.known_at,'T5_SESSION_OBSERVED')
    return dict(signed=signed,old_period_since=since30,six=[r['at'] for r in old_rows],
                gross_at_handover=gross,first=raw_bucket(market,first_bar),
                session_known_at=source_session.known_at,
                schedule_at_handover='PROVEN' if bucket else 'NEXT_SCHEDULE_NOT_YET_KNOWN')


def audit_path(path, ledger, market, rows, orders):
    flagged = [r for r in rows if LOW in r['reasons']]
    if not flagged:
        return []
    require(path.side=='LONG' and all(r['frequency']=='60m' for r in flagged),'FLAG_SCOPE')
    flagged_at = {AT(r['at']) for r in flagged}
    last_flagged = max(flagged_at)
    first_wait = next((r for r in rows if r['status']=='WAIT_EVIDENCE' and not r.get('handover')),None)
    scope, prefix, breaks, output = None, [], [], []
    for row in rows:
        at = AT(row['at'])
        if at>last_flagged:
            break
        if row['frequency']!='60m' or row['status']=='TIME_CLEAR':
            continue
        qty = path.quantity(at)
        predecessor, bar, gross, cross, _, period = market.proof(row | dict(quantity=row.get('quantity',qty)),
                                                                ledger.closes[path.contract,at],ledger,path)
        if period.active_since!=scope:
            scope, prefix, breaks = period.active_since, [], []
        require(not prefix or prefix[-1]['at']==predecessor.end,'CONTIGUOUS_MANAGER_PREFIX')
        broken = bar.close < predecessor.low
        previous_break = breaks[-1] if breaks else None
        if broken:
            breaks.append(at)
        prefix.append(dict(at=at,known=bar.known_at,source=bar.source,previous=predecessor.end,
                           close=bar.close,previous_low=predecessor.low,ema=bar.ema,broken=broken))
        if at not in flagged_at:
            continue
        live = transfer.proof.usable(orders,ledger.orders,at,bar.known_at)
        settled = tuple(f for f in path.exits if f['action']=='REDUCE' and AT(f['fill_at'])<bar.known_at)
        result = assess_low(close=bar.close,previous_low=predecessor.low,ema=bar.ema,quantity=qty,
                            ordinal=len(breaks),pending_actions=tuple(o['action'] for o in live))
        require(broken and row['status']=='WAIT_EVIDENCE' and result.reason!='B19_STRICT_EMA', 'LOW_OR_PRIORITY')
        output.append(dict(anchor=(path.contract,path.side,path.signal_at),position=path.position,at=at,
                           known=bar.known_at,basis_since=scope,first_of_reason=not any(x['basis_since']==scope for x in output),
                           first_overall_wait=first_wait,ordinal=len(breaks),prior_break=previous_break,qty=qty,gross=gross,
                           close=bar.close,ema=bar.ema,previous_low=predecessor.low,cross=cross,
                           raw_current=raw_bucket(market,bar),raw_predecessor=raw_bucket(market,predecessor),
                           source=bar.source,previous_source=predecessor.source,prefix=tuple(prefix),
                           receipted_reductions=settled,live_orders=live,disposition=asdict(result),
                           handover=handover_prefix(path,ledger,market,rows,orders,scope)
                           if period.handover_evidence_id else None))
    require(len(output)==len(flagged),'ALL_FLAGGED')
    return output


def focal_exits(path, ledger, market, rows, orders):
    technical = {AT(r['at']):r for r in rows if r['status']!='TIME_CLEAR'}
    result = []
    for order in orders:
        known = AT(order['confirmed_at'])
        at = known-TICK
        row = technical[at]
        prior, mark, _, cross, _, _ = market.proof(row,ledger.closes[path.contract,at],ledger,path)
        matched = [f for f in path.exits if f['decision_id']==order['intent_id']]
        require(mark.known_at==known and sum(f['quantity'] for f in matched)==order['quantity'] and
                all(known<AT(f['fill_at']) for f in matched),'FOCAL_EXIT_RECEIPTS')
        if order['action']=='REDUCE':
            require(cross=='DEATH' and order['quantity']==1 and mark.close>=mark.ema and
                    'A20_ACTIVE_MACD_REVERSE_REDUCE_ONE' in order['reasons'],'FOCAL_A20')
        else:
            require(mark.close<mark.ema and order['quantity']==path.quantity(at) and
                    transfer.proof.B19 in order['reasons'],'FOCAL_B19')
        result.append(dict(order=order,receipts=matched,frequency=mark.frequency,cross=cross,
                           close=mark.close,ema=mark.ema,previous_low=prior.low))
    return result


def old_winner():
    root = ROOT/'output/subing-adaptive-59'
    proof = integrated.read(root/'concentration/rank59',CONCENTRATION)
    parent = integrated.read(root/'account/accounts',proof['parent'])
    old = transfer.proof.replay.Ledger(parent)
    winners = [p for p in old.rounds.values() if (p.contract,p.side,AT(p.signal_at))==ANCHOR]
    path, = winners
    return proof['parent'],path


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-protection88.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(raw).hexdigest()==PLAN,'PROTOCOL')
    owner = sources()
    ex, factors, _ = prepared
    market = transfer.proof.replay.Market(ex,factors)
    raw_minutes = {(m.execution.bar.physical_contract,m.received_at):m for m in ex.minutes}
    old_id, old = old_winner()
    output = {}
    for ticks in (1,2):
        pin = integrated.PINS[ticks]
        account,ledger,orders,paths,_ = transfer.read_book(integrated.OUTPUT/'accounts',pin)
        require(account['slippage_ticks']==ticks and account['protocol']==integrated.PLAN,'87_ID')
        opening = {r['request_id']:r for r in account['attempts'] if r['status']=='QUEUED'}
        by_position = defaultdict(list)
        for row in account['management']:
            if row['status']!='TIME_CLEAR':
                by_position[ledger.closes[row['contract'],AT(row['at'])]['position_id']].append(row)
        orders_by_id = {o['intent_id']:o for group in orders.values() for o in group}
        rows = [row for p in paths.values() for row in audit_path(p,ledger,market,by_position[p.position],orders[p.position])]
        for row in rows:
            stop = D(opening[row['position']]['stop'])
            require(row['close']>stop,'P9_STOP_NOT_REACHED')
            row['p9_marked_stop'] = stop
        firsts = [r for r in rows if r['first_of_reason']]
        for p in paths.values():
            if any(r['position']==p.position for r in firsts):
                transfer.proof.audit_receipts(p,orders_by_id,ledger,raw_minutes,account)
        attempt, = (x for x in account['attempts'] if x['contract']==ANCHOR[0] and AT(x['at'])==ANCHOR[2])
        focal = dict(attempt=attempt,events=ledger.orders[attempt['request_id']])
        if path := paths.get(ANCHOR):
            focal['rows'] = [r for r in rows if r['position']==path.position]
            fills = (path.opening,*path.exits)
            require(tuple(map(transfer.fill_facts,fills))==tuple(map(transfer.fill_facts,(old.opening,*old.exits))),
                    '59_WINNER_FILL_PARITY')
            focal.update(net=path.closed['net'], fills=fills,
                         exit_chain=focal_exits(path,ledger,market,by_position[path.position],orders[path.position]))
            first = focal['rows'][0]
            next_minute = min(max(first['at'],s.start)+ONE for s in market.sessions[path.contract]
                              if s.known_at<=first['known'] and s.end>first['at'])
            later = market.minutes[path.contract,next_minute]
            require(AT(path.exits[0]['fill_at'])>later.received_at>first['known'], 'CONDITIONAL_FIRST_MINUTE')
            focal['conditional_one_lot'] = transfer.physical_quote(later,'LONG',ticks,1)
        else:
            require(not any(r['decision_id']==attempt['request_id'] for r in account['fills']), 'ABSENT_OPEN')
            row = market.minutes[ANCHOR[0],ANCHOR[2]+ONE]
            focal['opening_price'], focal['opening_quote_status'] = transfer.proof._quote(row, 'LONG', True, ticks)
            focal['opening_minute_range'] = (row.execution.bar.low,row.execution.bar.high)
        output[ticks] = dict(account=pin, rows=rows, firsts=firsts,
                            first_reasons=Counter(r['disposition']['reason'] for r in firsts),
                            first_is_round_first=sum(r['first_overall_wait']['at']==r['at'].isoformat() for r in firsts),
                            focal=focal)
    return dict(protocol=PLAN,sources=owner,old59=old_id,results=output)


if __name__=='__main__':
    print(integrated.store(OUTPUT,report(integrated.chain.h.prepare(market_only=True))))
