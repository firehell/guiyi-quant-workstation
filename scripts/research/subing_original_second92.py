"""Audit Original short second-break evidence and the two frozen 91 arms."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_replay91 as replay
from scripts.research import subing_original_short90 as short

AT, TICK, ROOT = short.AT, short.TICK, short.ROOT
OUTPUT = ROOT/'output/subing-original-92/second'
PLAN = '93503390d555d2c3b5acb9260acbef1bc04f7152f1366d6f0cc45f86e72c7620'
DUTIES = '5b24234caeb1360f5a82c33b13906313f6d506c9b2ec0bf79d7ac13aa34906cf'
DUTIES_PLAN = 'e11145100aae62d7759d1f8835c2b15d853335e9f6cd022224e07c5035c70e02'
UNRESOLVED = 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED'
KNOWN = {short.s1.SHORT_SECOND,short.s3.S3,short.s5.S5_SECOND}
transfer = short.transfer


def require(ok, reason):
    if not ok:
        raise ValueError('SECOND92_' + reason)


@dataclass(frozen=True, slots=True)
class Finding:
    reason: str
    action: str | None = None
    quantity: int | None = None


def assess_second(*, frequency, opened, remaining, close, previous_high, ema, adjacent, pullback,
                  first_receipted, covering_action=None, earlier_reduction_pending=False):
    """Classify a proven second strict break; unresolved branches create no action."""
    require(frequency in ('15m','30m','60m') and type(opened) is int and type(remaining) is int and
            0<remaining<=opened and all(isinstance(x,D) and x.is_finite() and x>0 for x in (close,previous_high,ema)) and
            not (adjacent and pullback) and covering_action in (None,'CLEAR','REDUCE'), 'SCOPE')
    if covering_action=='CLEAR':
        return Finding('KEEP_EXISTING_CLEAR')
    if close>ema:
        return Finding('B19_STRICT_EMA','CLEAR',remaining)
    if covering_action=='REDUCE' or earlier_reduction_pending:
        return Finding('KEEP_EXISTING_REDUCTION')
    if close<=previous_high:
        return Finding('NO_STRICT_PREVIOUS_HIGH_BREAK')
    if not first_receipted:
        return Finding('SAME_BASIS_S1_FIRST_RECEIPT_UNPROVEN')
    if (opened,remaining)!=(4,3):
        return Finding('S1_SECOND_ACTUAL_SIZE_UNPROVEN')
    if pullback:
        return Finding(short.s1.SHORT_SECOND,'REDUCE',2)
    if adjacent and frequency in ('30m','60m'):
        return Finding(short.s3.S3 if frequency=='60m' else short.s5.S5_SECOND,'REDUCE',1)
    return Finding('15M_ADJACENT_SECOND_ACTION_UNPROVEN' if adjacent else 'GAP_WITHOUT_PRICE_PULLBACK_UNPROVEN')


def anchor_key(anchor):
    return anchor[0],anchor[1],AT(anchor[2])


def subjects(t):
    scope = replay.read(ROOT/'output/subing-original-90/duties', DUTIES)
    part = scope['one' if t==1 else 'two']
    require(scope['protocol']==DUTIES_PLAN and part['account']==replay.prior.PINS[t],'DUTIES_SCOPE')
    result = {anchor_key(p['anchor']):p['first'] for p in part['paths'] if p['first'] and p['first']['reason']==UNRESOLVED}
    require(len(result)=={1:7,2:3}[t] and all(p['freq']=='15m' and p['quantity']==3 for p in result.values()), 'DUTIES_FIRST_COUNT')
    return result


def management_index(book, ledger):
    result = defaultdict(list)
    for row in book['management']:
        if row['status']!='TIME_CLEAR':
            at = AT(row['at'])
            result[ledger.closes[row['contract'],at]['position_id']].append(row)
    return result


def witnessed_prefix(path, ledger, market, rows):
    groups = defaultdict(list)
    for row in rows:
        at = AT(row['at'])
        qty = path.quantity(at)
        previous,current,_,cross,_,period = market.proof(row | dict(quantity=qty),ledger.closes[path.contract,at],ledger,path)
        seq = groups[period.active_since]
        require(not seq or seq[-1][2].end==previous.end,'ADJACENT_MANAGEMENT_PREFIX')
        seq.append((row,previous,current,cross))
    return groups


def audit_path(path, ledger, market, rows, orders, *, physical_roots=False):
    result = []
    for basis, span in witnessed_prefix(path,ledger,market,rows).items():
        breaks = [i for i,(_,previous,bar,_) in enumerate(span) if bar.close>previous.high]
        if len(breaks)<2:
            continue
        i,j = breaks[:2]
        _,old_high,first,_ = span[i]
        row,prior,second,cross = span[j]
        interposed = []
        for _,p,b,_ in span[i+1:j]:
            require(p.known_at<b.end<b.known_at<second.known_at and b.close<=p.high,'INTERPOSED_GUARD')
            interposed.append(dict(at=b.end,known=b.known_at,source=b.source,close=b.close,
                                   prior_close=p.close,previous_high=p.high,pullback=b.close<p.close))
        adjacent = prior.end==first.end
        require(adjacent==(not interposed) and first.known_at<second.end and prior.known_at<second.end,'SECOND_CLOCK')
        first_commands = [o for o in orders if AT(o['confirmed_at'])==first.known_at and short.s1.SHORT_FIRST in o['reasons']]
        prior_command = first_commands[0] if first_commands else None
        require(len(first_commands)<=1,'FIRST_COMMAND')
        fills = [f for f in path.exits if prior_command and f['decision_id']==prior_command['intent_id'] and
                 AT(f['fill_at'])<second.known_at]
        first_receipted = bool(prior_command and prior_command['quantity']==1 and sum(f['quantity'] for f in fills)==1 and
                              all(first.known_at<AT(f['fill_at'])<=second.end for f in fills))
        qty = path.quantity(second.end)
        live = transfer.proof.usable(orders,ledger.orders,second.end,second.known_at)
        born = [o for o in live if AT(o['confirmed_at'])==second.known_at and set(o['reasons']) & KNOWN]
        covered = [o for o in live if o not in born]
        covering = 'CLEAR' if any(o['action']=='CLEAR' for o in covered) else 'REDUCE' if covered else None
        judgment = assess_second(frequency=second.frequency,opened=path.opening['quantity'],remaining=qty,
                                 close=second.close,previous_high=prior.high,ema=second.ema,adjacent=adjacent,
                                 pullback=any(r['pullback'] for r in interposed),first_receipted=first_receipted,
                                 covering_action=covering)
        same_scope = len(born)==1 and judgment.reason in born[0]['reasons'] and judgment.quantity==born[0]['quantity']
        if judgment.reason in KNOWN:
            require(same_scope,'KNOWN_SECOND_COMMAND')
        elif born:
            require(covering is not None,'UNCLASSIFIED_SECOND_COMMAND')
        second_fills = [f for f in path.exits if any(f['decision_id']==o['intent_id'] for o in born)]
        control = dict(anchor=(path.contract,path.side,path.signal_at),frequency=second.frequency,basis=basis,
                       at=second.end,known=second.known_at,source=second.source,reasons=row['reasons'],
                       close=second.close,ema=second.ema,previous_high=prior.high,cross=cross,
                       opened=path.opening['quantity'],remaining=qty,adjacent=adjacent,between=interposed,
                       first=dict(at=first.end,known=first.known_at,close=first.close,previous_high=old_high.high,
                                  source=first.source,order=prior_command,receipts=fills),
                       same_basis_first_receipted=first_receipted,result=asdict(judgment),orders=born,actual=second_fills,
                       covered=covered)
        if physical_roots or judgment.reason in KNOWN:
            control['minute_witnesses'] = dict(first=short.minutes.raw_bucket(market,first),
                                               second=short.minutes.raw_bucket(market,second),
                                               previous=short.minutes.raw_bucket(market,prior))
        result.append(control)
    return result


def verify_arms(t, old, cases, market):
    source_book,_,_,source_paths,_ = old
    result = {}
    for arm in replay.ARMS:
        pin = replay.PINS[t,arm]
        frozen = transfer.read_book(replay.OUTPUT/'accounts',pin)
        book,ledger,orders,paths,_ = frozen
        replay.validate_book(source_book,book,t,arm)
        by_position = management_index(book,ledger)
        rows = []
        for k,case in cases.items():
            known = case['known']
            path = paths.get(k)
            if path is None:
                rows.append(dict(anchor=k,disposition='POSITION_ABSENT'))
                continue
            drift = transfer.first_difference(transfer.state_prefix(old,source_paths[k],known),
                                              transfer.state_prefix(frozen,path,known))
            if drift:
                rows.append(dict(anchor=k,disposition='POSITION_PREFIX_CHANGED',earliest=drift))
                continue
            found = [r for r in audit_path(path,ledger,market,by_position[path.position],orders[path.position])
                     if r['known']==known]
            root, = found
            require(root['source']==case['source'] and root['result']==case['result'] and
                    UNRESOLVED in root['reasons'] and root['remaining']==case['remaining'], '91_SAME_FIRST_GAP')
            rows.append(dict(anchor=k,disposition='SAME_FIRST_GAP',at=root['at'],confirmed=root['known'],
                             source=root['source'],quantity=root['remaining']))
        review_paths = []
        for review in book['short_reviews']:
            path = ledger.rounds[review['position_id']]
            basis, first = AT(review['basis_since']), AT(review['at'])
            actual = by_position[path.position]
            owned = orders[path.position]
            sequence = witnessed_prefix(path,ledger,market,actual)[basis]
            breaks = [current.end for _,p,current,_ in sequence if current.close>p.high]
            require(breaks and breaks[0]==first,'91_GENUINE_FIRST_HIGH')
            second = next((r for r in audit_path(path,ledger,market,actual,owned) if r['basis']==basis),None)
            require((len(breaks)>1)==bool(second),'91_SECOND_PRESENCE')
            if second:
                require(second['first']['at']==first and second['first']['order'] is None and
                        not second['same_basis_first_receipted'] and
                        not any(set(o['reasons']) & {short.s3.S3,short.s5.S5_SECOND} for o in second['orders']),
                        '91_DOES_NOT_CREATE_S3_S5_RECEIPT')
            review_paths.append(dict(anchor=(path.contract,path.side,path.signal_at),frequency=review['frequency'],
                                     basis=basis,first=first,requested=review['requested'],second=second))
        require(len(review_paths)=={1:8,2:9}[t],'91_REVIEW_COUNT')
        result[arm] = dict(pin=pin,rows=rows,counts=Counter(r['disposition'] for r in rows),
                           treated_firsts=review_paths)
    return result


def account(prepared,t):
    ex,factors,_ = prepared
    market = transfer.proof.replay.Market(ex,factors)
    old = transfer.read_book(replay.prior.OUTPUT/'accounts',replay.prior.PINS[t])
    book,ledger,orders,paths,_ = old
    require(book['slippage_ticks']==t and book['protocol']==replay.prior.PLAN, '89_SCOPE')
    wanted = subjects(t)
    full, cases = [], {}
    by_position = management_index(book,ledger)
    for k,path in paths.items():
        if path.side!='SHORT':
            continue
        audit = audit_path(path,ledger,market,by_position[path.position],orders[path.position],physical_roots=k in wanted)
        full.extend(audit)
        if k in wanted:
            point = wanted[k]
            matched, = [r for r in audit if r['known']==AT(point['known'])]
            require(matched['source']==point['source'] and matched['remaining']==point['quantity'] and
                    UNRESOLVED in matched['reasons'], 'FIRST_GAP_BINDING')
            cases[k] = matched
    require(cases.keys()==wanted.keys(),'ALL_DUTIES_ROOTS')
    raw_minutes = {(m.execution.bar.physical_contract,m.received_at):m for m in ex.minutes}
    ordered = {o['intent_id']:o for group in orders.values() for o in group}
    for k in cases.keys() | {anchor_key(r['anchor']) for r in full if r['result']['reason'] in KNOWN}:
        transfer.proof.audit_receipts(paths[k],ordered,ledger,raw_minutes,book)
    return dict(pin=replay.prior.PINS[t],cases=list(cases.values()),controls=[r for r in full if r['result']['reason'] in KNOWN],
                observed_seconds=Counter(r['result']['reason'] for r in full),arms=verify_arms(t,old,cases,market))


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-second92.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(raw).hexdigest()==PLAN,'PLAN')
    return dict(protocol=PLAN,source=DUTIES,owner=short.sources(),results={t:account(prepared,t) for t in (1,2)})


if __name__=='__main__':
    print(replay.store(OUTPUT,report(replay.chain.h.prepare(market_only=True))))
