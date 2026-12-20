"""Receipt-bound short reverse-cross audit without changing the Original book."""
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal as D
from hashlib import sha256
import json

from guiyi_quant.subing_original_entry27 import management_reverse_action
from scripts.research import subing_original_protection88 as physical_proof
from scripts.research import subing_original_replay91 as paired
from scripts.research import subing_original_holding93 as prior

transfer, second, replay = prior.transfer, prior.second, prior.replay
AT, TICK, ROOT = prior.AT, prior.TICK, prior.ROOT
OUTPUT = ROOT/'output/subing-original-95/counter'
PLAN = '3056c786e75de6bd161bf2f7775e9737319af209759ecc5082bb9f92d7d92c6e'
BASE = '298a0b43c01dd5ed2f646e184c7a055585cc0403fae558759133a13611cff66b'
B7 = '29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b'
B19 = '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612'
A20 = second.short.s3.A20
WAIT = second.short.s3.PENDING_A20
FIRST = second.short.s1.SHORT_FIRST
ROOT_REASONS = {
    'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED',
    'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED',
    'S1_FIRST_REDUCTION_NOT_SETTLED',
    'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED',
    'S1_PREVIOUS_HIGH_PREFIX_UNPROVEN',
}


def require(condition, reason):
    if not condition:
        raise ValueError('COUNTER95_'+reason)


@dataclass(frozen=True, slots=True)
class Reverse:
    reason: str
    action: str | None = None
    quantity: int | None = None
    standalone_a20_lots: int | None = None


def assess_reverse(*, quantity, active_frequency, completed_frequency, cross, close, ema,
                   existing=None, unresolved_before=False, unresolved_same=False):
    """Classify from established close and account facts. Standalone size is not authorization."""
    require(type(quantity) is int and quantity>0 and active_frequency in ('15m','30m','60m')
            and completed_frequency in ('15m','30m','60m') and cross in (None,'GOLDEN','DEATH')
            and existing in (None,'REDUCE','CLEAR') and isinstance(close,D) and close.is_finite() and close>0
            and (ema is None or isinstance(ema,D) and ema.is_finite() and ema>0)
            and type(unresolved_before) is type(unresolved_same) is bool, 'SCOPE')
    if active_frequency!=completed_frequency:
        return Reverse('NON_MANAGING_CLOCK')
    if existing=='CLEAR':
        return Reverse('KEEP_EXISTING_CLEAR')
    if ema is not None and close>ema:
        return Reverse('S1_STRICT_MANAGING_EMA','CLEAR',quantity)
    if existing=='REDUCE':
        return Reverse('KEEP_EXISTING_REDUCTION')
    action = management_reverse_action(quantity=quantity, position_side='SHORT',
        active_frequency=active_frequency, completed_frequency=completed_frequency,
        cross_side='LONG' if cross=='GOLDEN' else 'SHORT' if cross=='DEATH' else None)
    if action=='NO_REVERSE_ACTION':
        return Reverse('NO_MANAGING_GOLDEN_CROSS')
    if ema is None:
        return Reverse('EMA_PRIORITY_UNPROVEN')
    if action=='WAIT_MANAGEMENT_EMA':
        return Reverse('A20_LAST_LOT_WAITS_EMA')
    if unresolved_same:
        return Reverse('SAME_CLOSE_B7_PRIORITY_UNRESOLVED',standalone_a20_lots=1)
    if unresolved_before:
        return Reverse('EARLIER_PROTECTION_UNRESOLVED',standalone_a20_lots=1)
    return Reverse(A20,'REDUCE',1,1)


def source_rules():
    docs = (ROOT/'docs/research/subing-original-counter95.md').read_bytes()
    require(sha256(docs.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    directory = ROOT/'output/subing-original-owner-review'
    b7_raw = (directory/'owner-review-01.json').read_bytes()
    b7 = json.loads(b7_raw)['answers']['B7']
    require(sha256(b7_raw).hexdigest()==B7 and b7['status']=='APPROVED' and
            '按较强的一项执行' in b7['response'],'B7')
    a20 = second.short.s3.OWNER_SHA
    raw = (directory/f'{a20}.txt').read_bytes()
    require(sha256(raw).hexdigest()==a20 and '当前的主力持仓周期出现交叉就减1'.encode() in raw
            and '最后1手'.encode() in raw,'A20')
    authors = {B19:('统一严格按收盘跌破执行',),prior.b17.OWNER_SHA:('只要持仓多头',),
               '3f53064864941dcd7dc88d809b499c65aa7eae281413d36ff09e58a19513f4ad':(
                   '[S8] 算背离，减 1 手','[S9] 算背离，减 1 手')}
    for pin,quotes in authors.items():
        raw = (directory/f'{pin}.txt').read_bytes()
        require(sha256(raw).hexdigest()==pin and all(q in raw.decode() for q in quotes),'OWNER_REPLY')
    return dict(a20=a20,b7=B7,b19=B19,other=tuple(authors),**second.short.sources())


def current_position(path,orders,ledger,known):
    filled = [f for f in path.exits if AT(f['fill_at'])<known]
    for order in orders:
        if AT(order['confirmed_at'])>known or any(
                ev['status'] in transfer.proof.replay.ORDER_TERMINAL and AT(ev['at'])<=known
                for ev in ledger.orders[order['intent_id']]):
            continue
        received = sum(f['quantity'] for f in filled if f['decision_id']==order['intent_id'])
        require(0<=received<order['quantity'],'PENDING_QUANTITY')
        yield order | dict(outstanding=order['quantity']-received)


def fact(found, earlier_highs):
    row,previous,bar,_ = found
    return dict(at=bar.end,known=bar.known_at,frequency=bar.frequency,close=bar.close,
                previous_high=previous.high,ema=bar.ema,source=bar.source,previous=previous.source,
                ordinal=len(earlier_highs),reasons=row['reasons'])


def tested_interpretations(*, opened, quantity, only_one_prior_break, old_s1_only, no_other_protection):
    """Compare the two registered 91 interpretations, without treating them as exhaustive."""
    if (opened,quantity)!=(4,3) or not (only_one_prior_break and old_s1_only and no_other_protection):
        return None
    return {'zero':dict(remaining=3,a20_lots=1),'one':dict(remaining=2,a20_lots=1)}


def audit_account(prepared,ticks,wanted):
    ex,physical,_ = prepared
    market = transfer.proof.replay.Market(ex,physical)
    execution_market = replay.chain.grid.retry.Market(ex)
    pin = replay.PINS[replay.chain.PROBE,ticks]
    loaded = transfer.read_book(replay.OUTPUT/'accounts',pin)
    book,ledger,orders,paths,_ = loaded
    require(book['protocol']==replay.PLAN and book['terms']==ex.sources['snapshot']
            and book['management_policy']==prior.previous.POLICY and book['slippage_ticks']==ticks,'ACCOUNT')
    rows = second.management_index(book,ledger)
    minute_source = {(x.execution.bar.physical_contract,x.received_at):x for x in ex.minutes}
    all_orders = {o['intent_id']:o for group in orders.values() for o in group}
    cases,controls = {},Counter()
    for anchor,path in paths.items():
        if path.side!='SHORT':
            continue
        path_orders = orders[path.position]
        spans = second.witnessed_prefix(path,ledger,market,rows[path.position])
        audited = False
        handovers = None
        for basis,span in spans.items():
            high_marks = []
            root = root_bar = None
            preceding_deferred = []
            second_witness = None
            for item in span:
                row,previous,bar,cross = item
                reasons = set(row['reasons'])
                broke = bar.close>previous.high
                if broke:
                    high_marks.append(bar.end)
                clock = (path.contract,path.side,anchor[2],bar.end)
                if root is None and (reasons & ROOT_REASONS or reasons & transfer.proof.S1_CARRY):
                    root = fact(item,high_marks)
                    root_bar = bar
                if cross!='GOLDEN':
                    require(clock not in wanted,'SOURCE_NOT_GOLDEN')
                    continue
                live = list(current_position(path,path_orders,ledger,bar.known_at))
                require(len(live)<=1,'DUPLICATE_LIVE_EXIT')
                current = live[0] if live else None
                external = current and (AT(current['confirmed_at'])<bar.known_at or A20 not in current['reasons'])
                qty = path.quantity(bar.end)
                verdict = assess_reverse(quantity=qty,active_frequency=bar.frequency,completed_frequency=bar.frequency,
                    cross=cross,close=bar.close,ema=bar.ema,existing=current['action'] if external else None,
                    unresolved_before=bool(root and root['at']<bar.end),
                    unresolved_same=broke and bool(root))
                if WAIT not in reasons:
                    require(clock not in wanted,'PIN_GAP_MISSING')
                    if current and not external:
                        require(verdict.action=='REDUCE' and (current['quantity'],current['outstanding'])==(1,1),
                                'INDEPENDENT_A20')
                        if not audited:
                            transfer.proof.audit_receipts(path,all_orders,ledger,minute_source,book)
                            audited = True
                        settled = [f for f in path.exits if f['decision_id']==current['intent_id']]
                        controls['A20_WITH_LATER_RECEIPT' if settled else 'A20_WITHOUT_RECEIPT'] += 1
                    controls[verdict.reason] += 1
                    continue
                require(clock in wanted and root and not live and qty>1 and bar.close<=bar.ema and
                        root['at']<bar.end and root['close']>root['previous_high'] and
                        wanted[clock]['quantity']==qty and wanted[clock]['frequency']==bar.frequency and
                        wanted[clock]['reasons']==row['reasons'],'REVERSE_EVIDENCE')
                if not audited:
                    transfer.proof.audit_receipts(path,all_orders,ledger,minute_source,book)
                    audited = True
                if handovers is None:
                    handovers = {AT(w['command']['approval']['known_at']):w
                                 for w in prior.t5_prefix(path,ledger,market,rows[path.position])}
                handover = handovers.get(basis)
                require((bar.frequency=='15m')==(handover is None) and
                        (handover is None or handover['first'] is not None and handover['first']<=bar.end),
                        'P9_ACTIVE_RECEIPT')
                if second_witness is None:
                    second_witness = {w['basis']:w for w in second.audit_path(path,ledger,market,rows[path.position],path_orders)}
                second_record = second_witness.get(basis)
                if second_record and second_record['known']>bar.known_at:
                    second_record = None
                if second_record:
                    second_record = {k:second_record[k] for k in ('at','known','result','same_basis_first_receipted',
                                                                 'remaining','adjacent','between','first')}
                prior_fills = [f | dict(order_reasons=all_orders[f['decision_id']]['reasons'])
                               for f in path.exits if AT(f['fill_at'])<bar.known_at]
                interpretation = tested_interpretations(opened=path.opening['quantity'],quantity=qty,
                    only_one_prior_break=len(high_marks)==1 and not broke and not preceding_deferred,
                    old_s1_only=len(prior_fills)==1 and FIRST in prior_fills[0]['order_reasons'] and
                    AT(prior_fills[0]['fill_at'])<basis and basis>path.entered,
                    no_other_protection=set(root['reasons'])=={'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED'})
                quote_at = execution_market.candidate_after(path.contract,bar.known_at)
                cases[clock] = fact(item,high_marks) | dict(anchor=anchor,basis=basis,quantity=qty,
                    root=root,prior_receipts=prior_fills,second=second_record,prior_a20=tuple(preceding_deferred),handover=handover,
                    result=asdict(verdict),interpretations=interpretation,
                    next_quote=transfer.physical_quote(minute_source[path.contract,quote_at],'SHORT',ticks,1) if quote_at else None,
                    physical=dict(current=physical_proof.raw_bucket(market,bar),
                                  previous=physical_proof.raw_bucket(market,previous),
                                  root=physical_proof.raw_bucket(market,root_bar)),
                    subsequent=transfer.first_original_order(loaded,path,bar.known_at))
                preceding_deferred.append(bar.end)
    require(cases.keys()==wanted.keys(),'SOURCE_TOTAL')
    return dict(account=pin,controls=controls,rows=list(cases.values()),
                reasons=Counter(x['result']['reason'] for x in cases.values()))


def compare_paired(prepared,ticks,rows):
    execution,factors,_ = prepared
    market = transfer.proof.replay.Market(execution,factors)
    minute_source = {(x.execution.bar.physical_contract,x.received_at):x for x in execution.minutes}
    review = []
    for arm in paired.ARMS:
        pin = paired.PINS[ticks,arm]
        book,ledger,orders,paths,_ = transfer.read_book(paired.OUTPUT/'accounts',pin)
        require(book['protocol']==paired.PLAN and book['short_arm']==arm and book['terms']==execution.sources['snapshot']
                and book['slippage_ticks']==ticks,'PAIRED_ACCOUNT')
        technical = second.management_index(book,ledger)
        all_orders = {o['intent_id']:o for group in orders.values() for o in group}
        for case in rows:
            path = paths.get(case['anchor'])
            at,known = case['at'],case['known']
            if path is None or not path.quantity(at):
                review.append(dict(arm=arm,anchor=case['anchor'],at=at,status='PAIRED_POSITION_ABSENT'))
                continue
            row = next((r for r in technical[path.position] if AT(r['at'])==at),None)
            if row is None or row['frequency']!=case['frequency']:
                review.append(dict(arm=arm,anchor=case['anchor'],at=at,status='PAIRED_MANAGING_CLOCK_CHANGED',
                                   current_frequency=ledger.period(path,at).active_frequency,row=row))
                continue
            qty = path.quantity(at)
            _,physical,_,cross,_,period = market.proof(row | dict(quantity=qty),ledger.closes[path.contract,at],ledger,path)
            require(physical.source==case['source'] and physical.known_at==known and cross=='GOLDEN','PAIRED_CLOSE')
            live = tuple(current_position(path,orders[path.position],ledger,known))
            matching = [o for o in live if A20 in o['reasons'] and AT(o['confirmed_at'])==known]
            require(len(matching)<=1,'PAIRED_DUPLICATE_A20')
            receipts = [f for f in path.exits if matching and f['decision_id']==matching[0]['intent_id']]
            if matching:
                require(matching[0]['quantity']==1 and
                        sum(f['quantity'] for f in receipts)<=1,'PAIRED_A20_QUANTITY')
                transfer.proof.audit_receipts(path,all_orders,ledger,minute_source,book)
            review.append(dict(arm=arm,anchor=case['anchor'],at=at,frequency=physical.frequency,quantity=qty,
                               same_basis=period.active_since==case['basis'],status=row['status'],
                               reasons=row['reasons'],orders=live,a20=bool(matching),receipts=receipts))
    return review


def report(prepared):
    sources = source_rules()
    frozen = replay.read(prior.OUTPUT,BASE)
    require(frozen['protocol']==prior.PLAN,'SOURCE93')
    result = {}
    for ticks,count in ((1,30),(2,22)):
        r = frozen['results'][str(ticks)]
        wanted = {(a['anchor'][0],'SHORT',AT(a['anchor'][2]),AT(a['at'])):a for a in r['unresolved_short']}
        require(r['account']==replay.PINS[replay.chain.PROBE,ticks] and len(wanted)==count==len(r['unresolved_short']),
                'SOURCE_SCOPE')
        result[ticks] = audit_account(prepared,ticks,wanted)
        result[ticks]['paired'] = compare_paired(prepared,ticks,[x for x in result[ticks]['rows'] if x['interpretations']])
    return dict(protocol=PLAN,source=BASE,owner=sources,results=result)


if __name__=='__main__':
    print(replay.store(OUTPUT,report(replay.chain.h.prepare(market_only=True))))
