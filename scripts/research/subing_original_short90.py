"""Audit the first previous-high break of the 89 short 30m and 60m bases."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant import subing_original_holding22 as s1
from guiyi_quant import subing_original_holding27 as s3
from guiyi_quant import subing_original_holding28 as s5
from scripts.research import subing_original_handover85 as t5
from scripts.research import subing_original_protection88 as minutes
from scripts.research import subing_original_quarter89 as quarter
from scripts.research import subing_original_replay89 as replay
from scripts.research import subing_original_transfer79 as transfer

AT, TICK, ROOT = transfer.AT, transfer.TICK, transfer.ROOT
OUTPUT = ROOT/'output/subing-original-90/short'
PLAN = 'a0b2a81377af0a8efd844384c7fa98e9f33fbb0fd2ea29cf307660e7d8e2b395'
FIRST_WAIT = transfer.proof.S1_FIRST
LAST_HOLD = 'S1_RECEIPTED_LAST_LOT_WAIT_MANAGING_EMA'


def require(ok, reason):
    if not ok:
        raise ValueError('SHORT90_' + reason)


@dataclass(frozen=True, slots=True)
class FirstReview:
    reason: str
    action: str | None = None
    lots: int | None = None
    conditional_ordinary_p3: int | None = None


def assess_first(*, opened, remaining, close, previous_high, ema, ordinal, handover=True,
                 covering_action=None, protected_last_lot=False, reverse=False):
    """Use proved S1 scope only; a quantity under hypothetical P3 never creates an order."""
    require(type(opened) is int and type(remaining) is int and 0<remaining<=opened and
            type(ordinal) is int and ordinal>=0 and covering_action in (None,'CLEAR','REDUCE') and
            all(isinstance(x,D) and x.is_finite() and x>0 for x in (close,previous_high,ema)),'INPUT')
    if covering_action=='CLEAR':
        return FirstReview('EXISTING_CLEAR_PRIORITY')
    if close>ema:
        return FirstReview('B19_STRICT_EMA','CLEAR',remaining)
    if covering_action=='REDUCE':
        return FirstReview('KEEP_INDEPENDENT_REDUCTION')
    if close<=previous_high:
        return FirstReview('NO_STRICT_PREVIOUS_HIGH_BREAK')
    if not handover or ordinal!=1:
        return FirstReview('FIRST_NEW_BASIS_UNPROVEN')
    if protected_last_lot and (opened,remaining)==(4,1):
        return FirstReview(LAST_HOLD,'HOLD',0)
    if (opened,remaining)==(4,4):
        return FirstReview(s1.SHORT_FIRST,'REDUCE',1)
    reason = 'FIRST_SIZE_AND_ADVERSE_CROSS_UNPROVEN' if reverse else 'FIRST_SIZE_UNPROVEN'
    return FirstReview(reason,conditional_ordinary_p3=remaining//4 if remaining in (2,3) else None)


def sources():
    answer = transfer.answers()
    sources = {'s1_b14':s1.OWNER_SHA256,'s1_followup':s1.FOLLOWUP_SHA256,'s3_t5':s3.OWNER_SHA,'s5':s5.OWNER_SHA}
    expected = {'s1_b14':'首次收前高之上减1手','s1_followup':'1. 留一手',
                's3_t5':'[S3] 再减 1 手留 2 手','s5':'[S5] 再减 1 留 2，第三次全清'}
    for name,pin in sources.items():
        raw = (ROOT/f'output/subing-original-owner-review/{pin}.txt').read_bytes()
        require(sha256(raw).hexdigest()==pin and expected[name] in raw.decode(),'OWNER_SOURCE')
    return answer | sources


def fill_prefix(path, ledger, orders, at, active_since):
    credited = []
    for leg in path.exits:
        filled = AT(leg['fill_at'])
        if filled>at:
            continue
        order = orders[leg['decision_id']]
        known = AT(order['confirmed_at'])
        require(known<filled and leg['action']=='REDUCE' and order['position_id']==path.position,'REDUCTION_PREFIX')
        scope = ledger.period(path,known)
        credited.append(dict(leg=leg, order=order['intent_id'], known=known, reasons=order['reasons'],
                             frequency=scope.active_frequency, basis_since=scope.active_since,
                             older_basis=scope.active_since<active_since))
    require(path.opening['quantity']-sum(r['leg']['quantity'] for r in credited)==path.quantity(at),'RECEIPTED_SIZE')
    return credited


def exact_last_lot(reductions):
    first = [r for r in reductions if r['older_basis'] and s1.SHORT_FIRST in r['reasons']]
    second = [r for r in reductions if r['older_basis'] and s1.SHORT_SECOND in r['reasons']]
    return len(first)==1 and bool(second) and all(
        x['basis_since']==first[0]['basis_since'] and AT(first[0]['leg']['fill_at'])<x['known'] for x in second
    ) and len({x['order'] for x in second})==1 and first[0]['leg']['quantity']==1 and sum(
        x['leg']['quantity'] for x in second)==2


def handover(path, period, ledger, market, upper_rollouts, first, first_bar):
    signed, = [c for c in ledger.approvals[path.position] if AT(c['approval']['known_at'])==period.active_since]
    approval,target = signed['approval'],signed['target']
    handover_end = period.active_since-TICK
    scope = approval['from_frequency']
    require(s3.HIGHER[scope]==period.active_frequency==target['frequency'] and approval['target_bar_end']==target['bar_end']
            and AT(target['confirmed_at'])<handover_end and target['supports_holding'] is True,'P9_APPROVAL_SCOPE')
    tape = market.factors[path.contract]
    original = tape.upper(scope,handover_end,'SHORT')
    require(original is not None,'UPPER_LINE')
    raw = t5.upper_input(tape,market.factors[path.contract].pair(scope,handover_end)[1],original)
    original_wire = transfer.proof._wire(asdict(original))
    amended = upper_rollouts.get(approval['evidence_id'])
    if amended:
        require(amended['p9_receipt']==signed and amended['original_upper']==original_wire and
                amended['candidate_upper']==target and original.supports_holding is False and
                raw['witness']['tests']==dict(price_below_ema=True,ema_falling=True,macd_bearish=False),'CANDIDATE87_P9')
    else:
        require(target==original_wire,'ORIGINAL_P9')
    sessions = market.sessions[path.contract]
    upcoming = s3.first_complete_upper(period.active_frequency,sixth_end=handover_end,
                                       confirmed_at=period.active_since,sessions=sessions)
    require(upcoming is not None and upcoming.end==AT(first['at'])==first_bar.end,'T5_FIRST_COMPLETE')
    return dict(receipt=signed, factors=raw, candidate87=bool(amended), first_complete=asdict(upcoming),
                minutes=minutes.raw_bucket(market,first_bar))


def root_reason(reductions):
    old_s1 = any(r['older_basis'] and s1.SHORT_FIRST in r['reasons'] for r in reductions)
    current_a20 = any(not r['older_basis'] and set(r['reasons']) & transfer.proof.A20_ORDERS for r in reductions)
    other = any(s1.SHORT_FIRST not in r['reasons'] for r in reductions)
    if old_s1:
        return 'OLDER_S1_PLUS_OTHER_REDUCTION' if other else 'OLDER_S1_FIRST_RECEIPT'
    if current_a20:
        return 'CURRENT_A20_BEFORE_FIRST_HIGH'
    return 'OTHER_OR_NO_PREVIOUS_REDUCTION'


def audit_path(path, ledger, market, rows, own, upper_rollouts):
    groups = defaultdict(list)
    for row in rows:
        if row['frequency'] not in ('30m','60m'):
            continue
        at = AT(row['at'])
        close = ledger.closes[path.contract,at]
        prior,bar,gross,cross,_,period = market.proof(row | dict(quantity=path.quantity(at)),close,ledger,path)
        if period.handover_evidence_id:
            groups[period.active_since].append((row,prior,bar,gross,cross,period))
    orders = {o['intent_id']:o for o in own}
    results = []
    for span in groups.values():
        changes = [i for i,(_,prior,bar,*_) in enumerate(span) if bar.close>prior.high]
        if not changes:
            continue
        index = changes[0]
        row,prior,bar,gross,cross,period = span[index]
        known,at = bar.known_at,bar.end
        require(all(p[2].end==q[1].end for p,q in zip(span,span[1:])),'MANAGER_ADJACENCY')
        issued = transfer.proof.usable(own,ledger.orders,at,known)
        own_first = [o for o in issued if AT(o['confirmed_at'])==known and s1.SHORT_FIRST in o['reasons']]
        other = [o['action'] for o in issued if o not in own_first]
        covering = 'CLEAR' if 'CLEAR' in other else 'REDUCE' if other else None
        reductions = fill_prefix(path,ledger,orders,at,period.active_since)
        qty = path.quantity(at)
        judgment = assess_first(opened=path.opening['quantity'],remaining=qty,close=bar.close,previous_high=prior.high,
                                ema=bar.ema,ordinal=1,covering_action=covering,
                                protected_last_lot=exact_last_lot(reductions),reverse=cross=='GOLDEN')
        if own_first:
            order, = own_first
            require(judgment.action=='REDUCE' and order['quantity']==judgment.lots==1,'KNOWN_S1_QUANTITY')
        if judgment.action=='CLEAR':
            require(covering=='CLEAR','B19_OBLIGATION')
        if FIRST_WAIT in row['reasons']:
            require(judgment.reason.startswith('FIRST_SIZE') and not issued and not own_first,'UNPROVEN_FIRST')
        if LAST_HOLD in row['reasons']:
            require(judgment.reason==LAST_HOLD,'LAST_LOT_BOUNDARY')
        following = None
        if len(changes)>1:
            nxt,np,nb,_,nx,_ = span[changes[1]]
            first_receipts = [f for f in path.exits if own_first and f['decision_id']==own_first[0]['intent_id'] and
                              AT(f['fill_at'])<nb.known_at]
            second_orders = [o for o in own if AT(o['confirmed_at'])==nb.known_at and
                             set(o['reasons']) & {s3.S3,s5.S5_SECOND}]
            second_receipts = [f for f in path.exits if any(f['decision_id']==o['intent_id'] for o in second_orders)]
            if second_orders:
                second, = second_orders
                require(np.end==at and path.quantity(nb.end)==3 and nb.close<nb.ema and
                        sum(f['quantity'] for f in first_receipts)==1 and second['quantity']==1 and
                        (s3.S3 if nb.frequency=='60m' else s5.S5_SECOND) in second['reasons'] and
                        all(AT(f['fill_at'])>nb.known_at for f in second_receipts),'S3_S5_ACTUAL_SCOPE')
            following = dict(at=nb.end,known=nb.known_at,adjacent=np.end==at,frequency=nb.frequency,
                             previous_high=np.high,close=nb.close,ema=nb.ema,cross=nx,reasons=nxt['reasons'],
                             first_order=own_first[0]['intent_id'] if own_first else None,
                             first_receipts=first_receipts,same_basis_receipted_first=sum(f['quantity'] for f in first_receipts)==1,
                             known_second_orders=second_orders,known_second_finishes=second_receipts)
        first_row,_,first_bar,*_ = span[0]
        results.append(dict(anchor=(path.contract,path.side,path.signal_at),position_id=path.position,at=at,known=known,
                            frequency=bar.frequency,active_since=period.active_since,remaining=qty,close=bar.close,
                            ema=bar.ema,previous_high=prior.high,gross=gross,cross=cross,rule=asdict(judgment),
                            reductions=reductions,reduction_context=root_reason(reductions),live_orders=issued,
                            own_first=own_first,first_fills=[f for f in path.exits if any(
                            f['decision_id']==o['intent_id'] for o in own_first)],reasons=row['reasons'],
                            manager_prefix=[dict(at=b.end,prior=p.end,
                            close=b.close,previous_high=p.high,confirmed=b.known_at,source=b.source)
                            for _,p,b,*_ in span[:index+1]], previous=minutes.raw_bucket(market,prior),
                            current=minutes.raw_bucket(market,bar), handover=handover(path,period,ledger,market,
                            upper_rollouts,first_row,first_bar), following=following))
    return results


def account(prepared,ticks):
    ex,factors,_ = prepared
    book,ledger,orders,paths,_ = transfer.read_book(replay.OUTPUT/'accounts',replay.PINS[ticks])
    require(book['protocol']==replay.PLAN and book['slippage_ticks']==ticks and
            book['management_policy']==quarter.POLICY,'89_ID')
    rollouts = {r['candidate_approval']:r for r in book['dif_overrides']}
    market = transfer.proof.replay.Market(ex,factors)
    technical = defaultdict(list)
    for row in book['management']:
        if row['status']!='TIME_CLEAR':
            technical[ledger.closes[row['contract'],AT(row['at'])]['position_id']].append(row)
    full = [r for p in paths.values() if p.side=='SHORT' for r in audit_path(p,ledger,market,technical[p.position],
                                                                          orders[p.position],rollouts)]
    concerns = [r for r in full if FIRST_WAIT in r['reasons']]
    focus = {r['position_id'] for r in full}
    raw_minutes = {(m.execution.bar.physical_contract,m.received_at):m for m in ex.minutes}
    indexed_orders = {o['intent_id']:o for group in orders.values() for o in group}
    for position in focus:
        transfer.proof.audit_receipts(ledger.rounds[position],indexed_orders,ledger,raw_minutes,book)
    prior = replay.read(replay.prior.OUTPUT/'accounts',replay.prior.PINS[ticks])
    def wait_keys(body, signed):
        keys = set()
        for r in body['management']:
            if r['frequency'] in ('30m','60m') and FIRST_WAIT in r['reasons']:
                at = AT(r['at'])
                path = signed.rounds[signed.closes[r['contract'],at]['position_id']]
                keys.add((path.contract,path.side,AT(path.signal_at),r['frequency'],signed.period(path,at).active_since,at))
        return keys
    after = wait_keys(book,ledger)
    before = wait_keys(prior,transfer.proof.replay.Ledger(prior))
    require(len(concerns)==len(after), 'ALL_FIRST_WAITS')
    return dict(pin=replay.PINS[ticks],full=full,concerns=concerns,
                already_87=sorted(before&after),new_vs_87=sorted(after-before),absent_vs_87=sorted(before-after),
                classification=Counter(p['rule']['reason'] for p in full))


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-short90.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(raw).hexdigest()==PLAN, 'PLAN')
    return dict(protocol=PLAN,owner=sources(),results={t:account(prepared,t) for t in (1,2)})


if __name__=='__main__':
    print(replay.store(OUTPUT,report(replay.chain.h.prepare(market_only=True))))
