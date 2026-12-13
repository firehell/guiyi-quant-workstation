"""Attribute management coverage and operative evidence gaps in the frozen 71 accounts."""

from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import _quote
from scripts.research import subing_adaptive_holding53 as replay
from scripts.research import subing_adaptive_legs66 as legs
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_receipts72 as receipts

AT, TICK = replay.AT, replay.TICK
ROOT = replay.ROOT
PLAN = '705450e7699ebc0c1b5ddf1f01a6f1f19c58822adcd483266e261ef8bd017b40'
SOURCE72 = '9fb60344e8de026f983abab810591d00502e60de24b2cfa751bfc237689d686c'
BRIDGE71 = 'b87f72b3b797c236779ee6c64c921ec76904093043c56ee3e10d1457fcbe4229'
NARROW73 = {1:'6a3f218887918625831d8dc847a4314b8e83d16511e435439f565b94b0ec702e',
            2:'8b192d6200adbd34281456a65ba8af37cc9e48bee5d71cdbeb69c3be5a53af2f'}
FAR = 'OWNER_REVIEW12_ADVERSE_CROSS_DISTANCE_UNCONFIRMED'
KEEP_EXIT = 'OWNER_REVIEW12_KEEP_SINGLE_EXIT'
B19 = 'B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21'
HANDOVER = 'S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK'
B16 = 'B16_ABOVE_EMA_SEPARATION_OR_FIRST_REDUCTION_UNPROVEN'
A20_WAIT = 'A20_LAST_LOT_WAIT_MANAGING_EMA'
A20_ORDERS = frozenset(('A20_MANAGING_REVERSE_CROSS_REDUCE_ONE', 'A20_ACTIVE_MACD_REVERSE_REDUCE_ONE',
                       'B17_MANAGING_DEATH_CROSS_REDUCE_ONE'))
S1_CARRY = frozenset((receipts.EARLIER, 'S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION'))
S1_FIRST = receipts.FIRST
S1_SECOND = 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED'
LOW60 = receipts.LOW
CLEAR_CONFIRMED = 'KNOWN_CLEAR_OWNS_SAME_CLOCK'
FAR_COVERED = 'KNOWN_REVERSE_REDUCTION_SAME_QUANTITY'
GAP = 'PATH_GAP'
NEUTRAL = 'RULE_CONFIRMED_HOLD'
PENDING = 'PENDING_WITHOUT_COMPLETE_RECEIPT'


def check(ok, why):
    if not ok:
        raise ValueError('OBLIGATIONS76_' + why)


def audit_receipts(path, orders, ledger, minutes, report):
    open_day = path.opening['trading_day']
    for receipt in (path.opening, *path.exits):
        at = AT(receipt['fill_at'])
        row = minutes[path.contract,at]
        opening = receipt['action'] == 'OPEN'
        bar, facts = row.execution.bar, row.execution.facts
        price, refusal = _quote(row, path.side, opening, report['slippage_ticks'])
        qty = receipt['quantity']
        kind = 'open' if opening else 'close_today' if open_day == receipt['trading_day'] else 'close'
        fee = facts.fees.amount(kind, price, facts.multiplier)*D(report['fee_factor'])*qty
        gross = D(0) if opening else (price-D(path.opening['price']))*facts.multiplier*qty*(1 if path.side=='LONG' else -1)
        check(refusal is None and (price, fee, gross, kind) ==
              (D(receipt['price']),D(receipt['fee']),D(receipt['gross']),receipt['fee_kind'])
              and (receipt['bar_source'],receipt['execution_source'],receipt['fee_source']) ==
              (bar.source_identity,facts.source_id,facts.fees.source_id) and bar.physical_contract == path.contract
              and row.received_at == at and row.facts_known_at < at and bar.volume >= qty, 'QUOTE_OR_TERMS')
        if not opening:
            order = orders[receipt['decision_id']]
            check((order['position_id'],order['contract'],order['action']) ==
                  (path.position,path.contract,receipt['action']) and AT(order['confirmed_at']) < at
                  and any(e['status'] in ('FILLED','PARTIAL') and AT(e['at'])==at
                          for e in ledger.orders[receipt['decision_id']]), 'EXIT_OWNER_OR_FILL_EVENT')


def usable(orders, events, at, known):
    """Existing or same-clock orders, with at most the quantity still outstanding."""
    return [order for order in orders if AT(order['confirmed_at']) <= known and not any(
                event['status'] in replay.ORDER_TERMINAL and AT(event['at']) <= at
                for event in events[order['intent_id']])]


def settled_order(order, path, *, at=None, outstanding=None):
    ident = order['intent_id']
    matching = [r for r in path.exits if r['decision_id']==ident and (at is None or AT(r['fill_at'])>at)]
    amount = order['quantity'] if outstanding is None else outstanding
    return dict(order=ident,known_at=AT(order['confirmed_at']),action=order['action'],order_reasons=tuple(order['reasons']),
                expected=amount,own_receipts=[r['fill_id'] for r in matching],
                fill_times=[AT(r['fill_at']) for r in matching],
                filled=sum(r['quantity'] for r in matching),settled=sum(r['quantity'] for r in matching)==amount)


def classify(row, *, side, quantity, previous, mark, cross, owns, root72=None, handover=None):
    """A later clearance never enters the classification of the current root."""
    reason = set(row['reasons'])
    adverse = cross == ('DEATH' if side=='LONG' else 'GOLDEN')
    strict = mark.close < mark.ema if side=='LONG' else mark.close > mark.ema
    if strict:
        check(any(x['action']=='CLEAR' and x['expected']==quantity for x in owns), 'STRICT_EMA_HAS_CLEAR')
    if B19 in reason:
        check(strict and any(x['action']=='CLEAR' and x['expected']==quantity for x in owns), 'B19_CLEAR_CLOCK')
    if FAR in reason or A20_WAIT in reason or KEEP_EXIT in reason:
        check(adverse, 'ADVERSE_DIRECTION')
    if handover == 'TRANSFERRED':
        return NEUTRAL, handover, None
    if not (row['status']=='WAIT_EVIDENCE' or FAR in reason or KEEP_EXIT in reason):
        return None, 'OBSERVED_ACTION_OR_HOLD', None
    if handover in ('P9_NONPOSITIVE_FLOATING','NONPOSITIVE_FLOATING','UPPER_UNSUPPORTIVE'):
        return NEUTRAL, handover, None
    if handover:
        return GAP, handover, None
    if row['status']!='WAIT_EVIDENCE' and KEEP_EXIT in reason and FAR not in reason:
        check(bool(owns),'KNOWN_PRIORITY_HAS_ORDER')
        return NEUTRAL, 'ORDINARY_REVERSE_KEEPS_EXISTING_EXIT', None
    stronger = next((x for x in owns if x['action']=='CLEAR' and x['expected']==quantity), None)
    if stronger is not None:
        return (CLEAR_CONFIRMED if stronger['settled'] else PENDING), 'CLEAR_PRIOR_OR_SAME_ROOT', stronger
    if A20_WAIT in reason:
        check(quantity==1, 'A20_LAST_LOT_QUANTITY')
        reason -= {A20_WAIT,FAR,'CONTINUE_ACTIVE_BASIS','KEEP_HOLDING_BASIS'}
        if not reason:
            return NEUTRAL, 'A20_LAST_LOT_WAIT_STRICT_EMA', None
    if (side=='SHORT' and quantity==1 and root72 is not None and root72['keep_one_receipt']
            and reason and reason <= (S1_CARRY | {S1_FIRST,'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED'})):
        return NEUTRAL, 'S1_EXPLICIT_KEEP_ONE_RECEIPTED', None
    if (reason and reason <= {FAR,*A20_ORDERS}) or KEEP_EXIT in reason:
        same = next((x for x in owns if x['action']=='REDUCE' and x['expected']==1),None)
        if quantity>1 and same is not None and not reason.intersection({B16,LOW60,S1_FIRST,S1_SECOND} | S1_CARRY):
            return (FAR_COVERED if same['settled'] else PENDING), 'A20_ONE_REVERSE_EXIT', same
    if B16 in reason:
        check(side=='LONG' and mark.close < previous.low and not strict, 'B16_PREVIOUS_LOW')
        return GAP, B16, None
    if LOW60 in reason:
        check(side=='LONG' and row['frequency']=='60m' and mark.close<previous.low and not strict, 'LOW60_FACTS')
        return GAP, LOW60, None
    if S1_FIRST in reason or S1_SECOND in reason:
        check(side=='SHORT' and mark.close>previous.high and not strict, 'S1_HIGH_FACTS')
    if root72 and reason.intersection(S1_CARRY | {S1_FIRST,S1_SECOND,'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED',
                         'S1_FIRST_REDUCTION_NOT_SETTLED'}):
        if root72['category']=='RECEIPTED_FINAL_LOT_EMA_ONLY' and not root72['keep_one_receipt']:
            return GAP, 'LAST_LOT_FROM_OTHER_REDUCTIONS_S1_SCOPE_UNPROVEN', None
        return GAP, root72['category'], None
    unresolved = sorted(reason-{FAR,'CONTINUE_ACTIVE_BASIS','KEEP_HOLDING_BASIS'})
    return GAP, unresolved[0] if unresolved else 'ADVERSE_CROSS_SCOPE_UNPROVEN', None


def root_map(records):
    selected = {}
    for position in records['positions']:
        roots = {AT(r['at']):r for r in position['roots']}
        for item in position['waits']:
            root_at = AT(item['root'])
            root = roots.get(root_at)
            if root is not None:
                settled = Counter()
                for fill in root['reductions']:
                    if receipts.KEEP_ONE in fill['reasons'] and AT(fill['known'])<AT(fill['at'])<root_at+TICK:
                        settled[fill['intent']] += fill['quantity']
                mapped = dict(at=root_at, category=root['category'], keep_one_receipt=2 in settled.values())
                selected[position['position'],AT(item['at'])] = mapped
                selected[position['position'],root_at] = mapped
    return selected


def read_round(path, rows, ledger, orders, market, roots):
    assigned, results, episode_states = [], [], set()
    normal_holds, redirects = 0, 0
    approval_at = {AT(row['approval']['known_at']):row for row in ledger.approvals[path.position]}
    for row in rows:
        at = AT(row['at'])
        known = at+TICK
        quantity = path.quantity(at)
        check(quantity>0, 'POSITION_AT_MANAGEMENT')
        check(row['contract']==path.contract, 'PHYSICAL_OWNER')
        on_orders = []
        for order in usable(orders, ledger.orders, at, known):
            filled_pre = sum(r['quantity'] for r in path.exits if r['decision_id']==order['intent_id'] and AT(r['fill_at'])<=at)
            outstanding = order['quantity'] - filled_pre
            check(0<outstanding<=quantity, 'PENDING_QUANTITY')
            on_orders.append(settled_order(order,path,at=at,outstanding=outstanding))
        if row['status']=='TIME_CLEAR':
            check(any(x['order_reasons']==tuple(row['reasons']) and x['action']=='CLEAR' and x['expected']==quantity
                      for x in on_orders), 'TIME_CLEAR_BOUND')
            assigned.append(dict(at=at,known_at=known,status=row['status'],quantity=quantity,frequency=row['frequency'],
                                 reasons=row['reasons'],orders=on_orders))
            continue
        close = ledger.closes[path.contract,at]
        check(close['position_id']==path.position,'MANAGEMENT_POSITION_ID')
        prior, mark, gross, cross, upper, period = market.proof(dict(row,quantity=row.get('quantity',quantity)),close,ledger,path)
        recorded = approval_at.get(known)
        handover = None
        if recorded or row.get('handover') is not None or HANDOVER in row['reasons'] or 'P9_HANDOVER_NONPOSITIVE_FLOATING' in row['reasons']:
            handover = replay.handover_reason(row,recorded,mark,upper,gross,period,market.sessions[path.contract])
            if handover=='NO_REGISTERED_NEXT_PERIOD' and gross<=0:
                handover = 'NONPOSITIVE_FLOATING'
            redirects += handover=='TRANSFERRED'
            if recorded:
                check(recorded['target']==_wire(asdict(upper)), 'SIGNED_UPPER_TARGET')
        root = roots.get((path.position,at))
        classification, reason, order = classify(row,side=path.side,quantity=quantity,previous=prior,mark=mark,
                                                cross=cross,owns=on_orders,root72=root,handover=handover)
        normal_holds += row['status']=='HOLD' and not on_orders
        evidence = dict(at=at,known_at=mark.known_at,status=row['status'],quantity=quantity,frequency=row['frequency'],
                        basis_since=period.active_since,reasons=row['reasons'],technical=classification,category=reason,
                        order=order,cross=cross,close=mark.close,high=mark.high,low=mark.low,ema=mark.ema,
                        previous_high=prior.high,previous_low=prior.low,
                        physical=mark.source,predecessor=prior.source,root72=root,upper=_wire(asdict(upper)) if upper else None,
                        handover=recorded)
        if classification:
            episode = (classification,reason,root['at'] if root else at)
            if episode not in episode_states:
                results.append(evidence)
                episode_states.add(episode)
        assigned.append(evidence)
    check(redirects==len(approval_at), 'ALL_HANDOVERS')
    ending = path.opening['quantity'] - sum(r['quantity'] for r in path.exits)
    terminal = settled_order(next(x for x in orders if x['intent_id']==path.exits[-1]['decision_id']),path) if path.closed else None
    if path.closed:
        check(ending==0 and terminal['action']=='CLEAR' and terminal['settled'], 'TERMINAL_RECEIPT')
    gaps = [x for x in results if x['technical'] in (GAP,PENDING)]
    covered = [x for x in results if x['technical'] in (CLEAR_CONFIRMED,FAR_COVERED)]
    category = ('OPEN_PATH_GAP' if gaps else 'OPEN_SCOPE_CUTOFF') if not path.closed else (
        'CLOSED_PATH_GAP' if gaps else 'CLOSED_COVERED_AT_ROOT' if covered else 'CLOSED_RULES_APPLIED')
    reduced = sum(r['action']=='REDUCE' for r in path.exits)
    return dict(anchor=(path.contract,path.side,path.signal_at),position=path.position,opened_at=path.entered,
                initial_lots=path.opening['quantity'],opening_fill=path.opening['fill_id'],ending_lots=ending,
                classification=category,closed=bool(path.closed),net=D(path.closed['net']) if path.closed else None,
                normal_holds=normal_holds,handovers=redirects,reductions=reduced,terminal=terminal,
                steps=len(assigned),known_terminal_after_gap=bool(gaps and terminal),
                first_gap=gaps[0] if gaps else None,covered=covered,episodes=results)


def compare_chains(one, two):
    whole = [{tuple(row['anchor']):row for row in result['rounds']} for result in (one,two)]
    paired = [(whole[0][key],whole[1][key]) for key in sorted(whole[0].keys() & whole[1].keys())]
    return dict(shared_openings=len(paired),classes=Counter(x['classification']+'/'+y['classification'] for x,y in paired),
                single_cost=[len(group)-len(paired) for group in whole],
                same_first_gap=sum(bool(x['first_gap'] and y['first_gap'] and
                  (x['first_gap']['at'],x['first_gap']['category'])==(y['first_gap']['at'],y['first_gap']['category']))
                    for x,y in paired))


def audit(prepared, report, roots_source, bridge, narrow, ticks):
    execution, factors, _ = prepared
    identity = chain.PINS[chain.PROBE,ticks]
    chain.verify(chain.PROBE,ticks,report)
    check(report['terms']==execution.sources['snapshot'] and roots_source['account']==identity
          and not report['pending'] and report['pending_orders']==0,'SOURCE_ACCOUNTS')
    ledger = replay.Ledger(report)
    orders = legs.obligation(ledger,report)
    by_owner, by_contract = defaultdict(list), defaultdict(list)
    for order in orders.values():
        by_owner[order['position_id']].append(order)
    for row in report['management']:
        by_contract[row['contract']].append(row)
    market = replay.Market(execution,factors)
    narrow_changes = {(x['contract'],x['side'],AT(x['at'])):x for x in narrow['receipts']['narrow']}
    check(len(narrow_changes)==len(narrow['receipts']['narrow']),'NARROW_73_DISTINCT')
    wanted = {(p.contract,AT(r['fill_at'])) for p in ledger.rounds.values() for r in (p.opening,*p.exits)}
    wanted.update((row['contract'],AT(r['fill_at'])) for row in narrow_changes.values() for r in row['received'])
    quotes = {(m.execution.bar.physical_contract,m.received_at):m for m in execution.minutes
              if (m.execution.bar.physical_contract,m.received_at) in wanted}
    roots = root_map(roots_source)
    results = []
    for path in ledger.rounds.values():
        audit_receipts(path,orders,ledger,quotes,report)
        end = AT(path.closed['exit']) if path.closed else AT(report['daily'][-1]['at'])+TICK
        rows = [r for r in by_contract[path.contract] if path.entered<=AT(r['at'])<end]
        results.append(read_round(path,rows,ledger,by_owner[path.position],market,roots))
    check(sum(r['steps'] for r in results)==len(report['management']), 'ALL_MANAGER_ROWS')
    bridges = {tuple(r['anchor']):r for r in bridge['rows'] if r['group']=='MANAGEMENT_OBLIGATION_CHANGED'}
    narrow_rounds = {tuple(x['anchor']):set(x['fills']) for x in narrow['accounts']['narrow']['paths']}
    matched = []
    for item in results:
        anchor = tuple(item['anchor'])
        if anchor in bridges:
            variant = bridges[anchor]
            when = AT(variant['first_operative_obligation']['at'])
            first_gap = item['first_gap']
            check(first_gap and first_gap['known_at']<=when, 'EARLIEST_ACTUAL_COUNTERFACTUAL')
            item['cross_version_71'] = ({k:variant[k] for k in ('group','first_operative_obligation','first_fill')} |
                                       dict(at_first_gap=first_gap['known_at']==when))
        for row in item['episodes']:
            key = anchor[0],anchor[1],row['known_at']
            if key in narrow_changes:
                old = narrow_changes[key]
                check(row['technical']==GAP and row['frequency']==old['frequency'] and row['quantity']==old['qty']
                      and sum(fill['quantity'] for fill in old['received'])==1
                      and all(AT(f['fill_at'])>row['known_at'] for f in old['received']), 'NARROW_73_ACTION')
                fill, = old['received']
                minute = quotes[anchor[0],AT(fill['fill_at'])]
                price, refusal = _quote(minute, anchor[1], False, ticks)
                check(fill['fill_id'] in narrow_rounds[anchor] and fill['action']=='REDUCE' and refusal is None
                      and fill['price'] is not None and D(fill['price'])==price
                      and fill['bar_source']==minute.execution.bar.source_identity, 'NARROW_73_PHYSICAL_RECEIPT')
                matched.append(dict(anchor=anchor,known_at=row['known_at'],category=row['category'],receipt=old['received']))
    check(len(matched)==len(narrow_changes),'NARROW_73_MATCH_SET')
    clean = [r for r in results if r['closed'] and not r['first_gap']]
    return dict(ticks=ticks,account=identity,classes=Counter(r['classification'] for r in results),
                holds_reduce_clear=sum(bool(r['normal_holds'] and r['reductions']) for r in clean),
                covered_rows=Counter(r['technical'] for item in results for r in item['covered']),
                first_gap=Counter(r['first_gap']['category'] for r in results if r['first_gap']),
                cross_version_71=len(bridges),narrow_73_changed=matched,rounds=results)


def report():
    recorded = (ROOT/'docs/research/subing-original-obligations76.md').read_bytes().split('\n## 结果\n'.encode(), 1)[0]
    check(sha256(recorded).hexdigest()==PLAN, 'PROTOCOL')
    prepared = receipts.history.prepare(market_only=True)
    sources = {r['ticks']:r for r in replay.read(receipts.OUTPUT,SOURCE72)['results']}
    bridges = replay.read(chain.OUTPUT,BRIDGE71)['bridges']
    pairs = []
    for ticks, pin in receipts.ACCOUNTS.items():
        narrow = replay.read(ROOT/'output/subing-adaptive-73/restart/narrow',NARROW73[ticks])
        pairs.append(audit(prepared,replay.read(receipts.SOURCE,pin),sources[ticks],bridges[f'old{ticks}_new{ticks}'],narrow,ticks))
    return _wire(dict(protocol=PLAN,source72=SOURCE72,source71=BRIDGE71,source73=NARROW73,open_window_through='2026-03-31',
                      pair=compare_chains(*pairs),results=pairs))


if __name__ == '__main__':
    result = report()
    print(json.dumps(dict(sha256=payload_hash(result),report=result),ensure_ascii=False,sort_keys=True))
