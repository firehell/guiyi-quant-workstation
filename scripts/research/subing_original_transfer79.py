"""Receipt-matched interpretation checks for the first break after P9 handover."""

from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import _known_bounds, _quote
from scripts.research import subing_original_obligations76 as proof
from scripts.research import subing_original_reductions77 as roots

AT, TICK, ROOT = proof.AT, proof.TICK, proof.ROOT
PLAN = 'deaa0a4d954ac36b104df6d7bc174b9171c3cfaeee426ea36b6dc557efb9541d'
MARKS = '438f9953479b20872f23e6914fce2226943d523a44673d25b85bb6e41124eb6b'
P3 = '79a506c6cd63d5fb3071cb5463f636f9cdb236a0a5d6930719af82b0ca8054c4'
B14 = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
NARROW = ROOT/'output/subing-adaptive-73/restart'


def require(ok, detail):
    if not ok:
        raise ValueError('TRANSFER79_' + detail)


def answers():
    directory = ROOT/'output/subing-original-owner-review'
    p3_raw = (directory/'owner-review-03.json').read_bytes()
    b14_raw = (directory/f'{B14}.txt').read_bytes()
    require(sha256(p3_raw).hexdigest()==P3 and sha256(b14_raw).hexdigest()==B14,'OWNER_SOURCE')
    p3 = json.loads(p3_raw)['answers']['P3']
    b14, = [line.removeprefix('[B14] ') for line in b14_raw.decode().splitlines() if line.startswith('[B14] ')]
    require(p3['status']=='APPROVED' and '四分之一向下取整' in p3['response'] and '1、2、3 手只记录' in p3['response']
            and '直接继续减1手' in b14 and '交给30或者60后' in b14 and '重新开始计数' in b14,'OWNER_SCOPE')
    return dict(p3=P3,b14=B14,unproven='新主管第一次破位是否属于P3普通首减，或另有独立减仓手数')


def interpretations(side, frequency, lots):
    """Pure comparison, never an order decision. Preserve already determined P3 at 30m."""
    require(side in ('LONG','SHORT') and frequency in ('30m','60m') and lots in (2,3,4),'SCOPE')
    if (side,frequency)==('LONG','30m'):
        return dict(status='EXISTING_P3',ordinary_p3=lots//4,new_basis_one=None)
    if lots==4:
        require((side,frequency)==('LONG','60m'),'FULL_SIZE_SCOPE')
        return dict(status='ORDINARY_60M_TRIGGER_SCOPE_UNPROVEN',ordinary_p3=1,original_count_only=0)
    return dict(status='NEW_BASIS_FIRST_SIZE_UNPROVEN',ordinary_p3=lots//4,new_basis_one=1)


def read_book(directory, pin):
    raw = proof.replay.read(directory,pin)
    ledger = proof.replay.Ledger(raw)
    orders = defaultdict(list)
    for row in proof.legs.obligation(ledger,raw).values():
        orders[row['position_id']].append(row)
    indexed = {(p.contract,p.side,AT(p.signal_at)):p for p in ledger.rounds.values()}
    reverse = {fill['fill_id']:p for p in indexed.values() for fill in (p.opening,*p.exits)}
    require(len(indexed)==len(ledger.rounds),'ROUND_IDENTITY')
    return raw,ledger,orders,indexed,reverse


def fill_facts(fill):
    return tuple(fill[key] for key in ('fill_at','contract','side','action','quantity','price','gross','fee','fee_kind',
                                      'bar_source','execution_source','fee_source'))


def state_prefix(book,path,at):
    """Only executions and decisions visible before this candidate obligation."""
    raw,ledger,orders,_,_ = book
    seen = defaultdict(list)

    def add(at, kind, facts):
        seen[at].append((kind,facts))

    for fill in (path.opening,*path.exits):
        when = AT(fill['fill_at'])
        if when<at:
            add(when,'RECEIPT',fill_facts(fill))
    for order in orders[path.position]:
        known = AT(order['confirmed_at'])
        if known>=at:
            continue
        semantic = order['action'],order['quantity'],tuple(order['reasons'])
        add(known,'EXIT_OBLIGATION',semantic)
        for event in ledger.orders[order['intent_id']]:
            when = AT(event['at'])
            if when<at:
                add(when,'EXIT_ORDER_EVENT',(semantic,event['status'],event['reason']))
    for signed in ledger.approvals[path.position]:
        approval,target = signed['approval'],signed['target']
        known = AT(approval['known_at'])
        if known<at:
            add(known,'P9_HANDOVER',((approval['from_frequency'],approval['to_frequency'],approval['evidence_id']),target))
    for row in raw['management']:
        when = AT(row['at'])
        if row['contract']==path.contract and path.entered<=when and when+TICK<at and path.quantity(when):
            add(when+TICK,'MANAGEMENT',(row['frequency'],row['status'],tuple(row['reasons']),row.get('quantity')))
    return seen


def first_difference(left,right):
    for at in sorted(left.keys() | right.keys()):
        before,after = left.get(at,()),right.get(at,())
        if sorted(before,key=repr)!=sorted(after,key=repr):
            return dict(at=at,original=before,alternate=after)
    return None


def first_original_order(book, path, known):
    orders = [o for o in book[2][path.position] if AT(o['confirmed_at'])>=known]
    if not orders:
        return None
    earliest = min(AT(o['confirmed_at']) for o in orders)
    matches = [o for o in orders if AT(o['confirmed_at'])==earliest]
    if len(matches)>1:
        return dict(known_at=earliest,orders=matches)
    order, = matches
    related = [f for f in path.exits if f['decision_id']==order['intent_id']]
    return dict(known_at=earliest,order=order,receipts=related)


def physical_quote(row,side,ticks,quantity):
    price,reason = _quote(row,side,False,ticks)
    bar,facts = row.execution.bar,row.execution.facts
    require(row.received_at==bar.bar_end and row.facts_known_at<bar.bar_end and bar.observation_eligible and
            facts.physical_contract==bar.physical_contract and facts.trading_day==bar.trading_day,'EXECUTION_TERMS')
    veto = reason or _known_bounds(row,quantity)
    return dict(at=bar.bar_end,source=bar.source_identity,price=price,low=bar.low,high=bar.high,
                trading_day=bar.trading_day,volume=bar.volume,bounds=(row.minimum_order,row.maximum_order),
                verdict=veto or 'LEGAL_QUOTE',executable_lots=0 if veto else min(int(bar.volume),quantity))


def audit_candidate(original,alternate,witness,anchor_rows,physical,minutes,ticks):
    received, = witness['received']
    variant_path = alternate[4][received['fill_id']]
    key = variant_path.contract,variant_path.side,AT(variant_path.signal_at)
    known = AT(witness['at'])
    root = anchor_rows[key+(known,)]
    path = original[3][key]
    scope = root['scope']
    require((root['known'],root['scope']['period'],root['scope']['ordinal'],scope['lots'])==
            (witness['at'],witness['frequency'],1,witness['qty']) and root['handover'] and not root['prior_orders']
            and not root['observed']['orders'] and not scope['clear_owned'] and scope['lots'] in (2,3),
            'NO_ORIGINAL_EXIT_AT_ROOT')
    end = AT(root['at'])
    previous,current = physical[path.contract].pair(scope['period'],end)
    through_extreme = current.close>previous.high if path.side=='SHORT' else current.close<previous.low
    strict_clear = current.close>current.ema if path.side=='SHORT' else current.close<current.ema
    require(current.source==root['source'] and current.known_at==known and previous.known_at<end
            and through_extreme and not strict_clear,'ORIGINAL_TRIGGER_PHYSICAL_PREFIX')
    handover, = [r for r in original[1].approvals[path.position]
                 if (r['approval']['known_at'],r['approval']['evidence_id'])==(root['since'],root['handover'])]
    require(handover['approval']['to_frequency']==scope['period'] and
            not proof.usable(original[2][path.position],original[1].orders,end,known),'ORIGINAL_PRIORITY_STATE')
    before = path.quantity(known-TICK)
    require(before==variant_path.quantity(known-TICK)==scope['lots'] and
            (received['action'],received['quantity'],received['decision_id'])==('REDUCE',1,witness['receipt'])
            and known<AT(received['fill_at']), 'ACTUAL_PRE_QUANTITY')
    book_order, = [o for o in alternate[2][variant_path.position] if o['intent_id']==witness['receipt']]
    require(AT(book_order['confirmed_at'])==known and book_order['quantity']==1 and book_order['position_id']==variant_path.position,
            'CONDITIONAL_ORDER_IDENTITY')
    require(proof.usable(alternate[2][variant_path.position],alternate[1].orders,end,known)==[book_order],
            'ALTERNATE_SINGLE_ORDER')
    filled_at = AT(received['fill_at'])
    tape = [row for row in minutes[variant_path.contract] if known<row.received_at<=filled_at and row.active_rank1]
    order_events = alternate[1].orders[witness['receipt']]
    admission, *events = order_events
    require(admission['status']=='PENDING' and AT(admission['at'])==known and events and
            [AT(event['at']) for event in events]==[r.received_at for r in tape],'ALL_LEGAL_ATTEMPT_MINUTES')
    quotes = [physical_quote(row,variant_path.side,ticks,1) for row in tape]
    for event, quote in zip(events[:-1],quotes[:-1],strict=True):
        require(event['status']=='UNFILLED' and event['reason']==quote['verdict']!='LEGAL_QUOTE', 'REAL_RETRY_REASON')
    quote = quotes[-1]
    require(quote['verdict']=='LEGAL_QUOTE' and quote['executable_lots']==1 and
            (quote['source'],quote['price'])==(received['bar_source'],D(received['price'])) and
            events[-1]['status']=='FILLED','CANDIDATE_PHYSICAL_QUOTE')
    prefix = (state_prefix(original,path,known),state_prefix(alternate,variant_path,known))
    divergence = first_difference(*prefix)
    via = [alt_fill for alt_fill in variant_path.exits if alt_fill['fill_id'] in witness['earlier']]
    require(len(via)==len(witness['earlier']) and all(AT(f['fill_at'])<AT(root['since']) for f in via),'PRIOR_REDUCTIONS_WITNESS')
    old_proof = [f for f in path.exits if fill_facts(f) in {fill_facts(e) for e in via}]
    if divergence is None:
        require(len(via)==len(old_proof)>0,'SAME_CONDITIONAL_POSITION')
    original_next = first_original_order(original,path,known)
    return dict(anchor=key,at=known,period=scope['period'],lots=before,source=root['source'],basis_since=root['since'],
                first_gap=divergence,same_position_prefix=divergence is None,root=root,
                two_readings=interpretations(path.side,scope['period'],before),prior_real_receipts=old_proof,
                alternate_order=book_order,alternate_receipt=received,quote=quote,earlier_unfilled=quotes[:-1],
                alternate_lots_after=variant_path.quantity(filled_at),original_lots_at_alternate_receipt=path.quantity(filled_at),
                original_next=original_next,original_order_before_alternate_receipt=bool(
                    original_next and original_next['known_at']<=filled_at),
                same_clock_priority='NO_EARLIER_OR_CURRENT_ORDER_ON_ORIGINAL_ROOT')


def full_size_long(original, alternate, rows, physical, trade_minutes, ticks):
    eligible = [r for r in rows if (r['scope']['side'],r['scope']['period'],r['scope']['ordinal'],r['scope']['lots'])==
                ('LONG','60m',1,4) and r['proposed']['reason']=='B14_60M_FIRST_SIZE_UNPROVEN' and r['handover']]
    require(bool(eligible),'FULL_SIZE_60M_EXAMPLE')
    root = min(eligible,key=lambda r:AT(r['known']))
    contract,side,signal = root['anchor']
    at,known = AT(root['at']), AT(root['known'])
    key = contract,side,AT(signal)
    path = original[3][key]
    previous,current = physical[contract].pair('60m',at)
    require(current.source==root['source'] and current.known_at==known and previous.known_at<at
            and current.close<previous.low and current.close>current.ema and path.quantity(at)==4
            and not root['prior_orders'] and not root['observed']['orders'] and not root['scope']['clear_owned']
            and not any(AT(f['fill_at'])<=at for f in path.exits), 'FULL_SIZE_ACTUAL_PHYSICAL_STATE')
    next_order = first_original_order(original,path,known)
    before = next_order['known_at'] if next_order else AT(original[0]['daily'][-1]['at'])
    require(known<before,'ORIGINAL_PRIORITY')
    curve = []
    for minute in trade_minutes[contract]:
        if not known<minute.received_at<before or not minute.active_rank1:
            continue
        quote = physical_quote(minute,side,ticks,1)
        curve.append(quote)
        if quote['executable_lots']:
            break
    availability = curve[-1]['executable_lots'] if curve else 0
    narrow = alternate[3].get(key)
    narrow_next = first_original_order(alternate,narrow,known) if narrow else None
    narrow_gap = first_difference(state_prefix(original,path,known),state_prefix(alternate,narrow,known)) if narrow else None
    return dict(anchor=key,root=root,book_next=next_order,eligible_targets=len(eligible),
                comparison=interpretations(side,'60m',4),physical_quote_checks=curve,proven_quote_lots=availability,
                original_order_at_root=False,original_receipt_for_alternate=None,
                narrow_position_present=narrow is not None,narrow_prior_difference=narrow_gap,
                narrow_order_at_root=bool(narrow_next and narrow_next['known_at']==known),
                state_change_if_hypothetical_receives=4-availability if availability else None)


def report():
    text = (ROOT/'docs/research/subing-original-transfer79.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(text).hexdigest()==PLAN,'PROTOCOL')
    owner = answers()
    frozen = proof.replay.read(ROOT/'output/subing-original-77/reductions',MARKS)
    require(frozen['protocol']==roots.PLAN,'77_INPUT')
    execution,physical,_ = proof.receipts.history.prepare(market_only=True)
    minutes = defaultdict(list)
    for minute in execution.minutes:
        minutes[minute.execution.bar.physical_contract].append(minute)
    result = []
    for old in frozen['observed']:
        ticks = old['ticks']
        pin = proof.receipts.ACCOUNTS[ticks]
        require(old['account']==pin,'71_INPUT')
        original = read_book(proof.receipts.SOURCE,pin)
        proof.chain.verify(proof.chain.PROBE,ticks,original[0])
        reference = proof.replay.read(NARROW/'narrow',proof.NARROW73[ticks])
        alternate_id = reference['accounts']['narrow']['account']
        alternate = read_book(NARROW/'accounts',alternate_id)
        require(original[0]['signals']==alternate[0]['signals'] and
                original[0]['signal_decisions']==alternate[0]['signal_decisions'] and
                original[0]['terms']==alternate[0]['terms']==execution.sources['snapshot'] and
                original[0]['slippage_ticks']==alternate[0]['slippage_ticks']==ticks,'SAME_INPUT')
        anchors = {(*r['anchor'][:2],AT(r['anchor'][2]),AT(r['known'])):r for r in old['rows']}
        direct = [audit_candidate(original,alternate,witness,anchors,physical,minutes,ticks)
                  for witness in reference['receipts']['narrow']]
        total = Counter('MATCHING_LOCAL_PREFIX' if r['same_position_prefix'] else 'EARLIER_LOCAL_DIVERGENCE' for r in direct)
        result.append(dict(ticks=ticks,base=pin,narrow=alternate_id,totals=total,direct=direct,
                           full_size_60_long=full_size_long(original,alternate,old['rows'],physical,minutes,ticks)))
    return _wire(dict(protocol=PLAN,root_events=MARKS,answers=owner,accounts=result))


if __name__ == '__main__':
    result = report()
    print(json.dumps(dict(sha256=payload_hash(result),report=result),ensure_ascii=False,sort_keys=True))
