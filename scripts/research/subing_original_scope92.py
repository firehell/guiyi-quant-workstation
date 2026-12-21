"""Read-only evidence scope and veto attribution for Original A25–A27."""

from collections import Counter
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_entry28 as core
from guiyi_quant import subing_original_entry29 as adjacent_rule
from guiyi_quant.subing_original_risk31 import RangeDecision, qualify_entry
from scripts.research import subing_original_opening86 as opening
from scripts.research import subing_original_review12 as review12
from scripts.research import subing_original_review13 as review13
from scripts.research import subing_original_transfer91 as transfer


periods, distance = transfer.periods, transfer.distance
ROOT = transfer.ROOT
AT = transfer.periods.AT
PLAN = '83387ab9e3e61e0ebab0e9c21d03f2c567ca4b979144df30587d4568d2209671'
POLICY = 'subing_original92_a27_evidence_scope_v1'
A25 = '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40'
A26_A27 = '3f53064864941dcd7dc88d809b499c65aa7eae281413d36ff09e58a19513f4ad'
OPENING86 = '02cfd9a05a7fa84021240b13997ad6fca82797d67250ec32d3325017f3065d76'
TRANSFER91 = 'c16b5082566e48bf38c8b966952ecb1af4910e31db6ed955f2dba82a4c1d8006'
ABOVE = 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
DIRECT = 'A25_CONFIRMED_JM60_DAILY_PRICE'
JM = 'A27_JM_ADJACENT_CONFIRMED_HARD_STOP_INFERRED'
OTHER = 'A27_CROSS_PRODUCT_HARD_STOP_UNPROVEN'
OUTSIDE = 'OUTSIDE_A27_ADJACENT_SCOPE'
CURRENT, JM_CONTEXT, A25_ONLY = 'CURRENT','JM_CONTEXT','A25_ONLY'
POLICIES = (CURRENT,JM_CONTEXT,A25_ONLY)
MODES = (distance.LIVE,distance.DAY)


def require(ok, reason):
    if not ok:
        raise ValueError('SCOPE92_'+reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-original-scope92.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest()==PLAN,'PLAN')


def original_context():
    """Read the approved question text and answer transcripts without opening embedded blind images."""
    records = {}
    for pin, source, wanted in ((A25,review12,('A25',)), (A26_A27,review13,('A26','A27'))):
        path = 'output/subing-original-owner-review/'+pin+'.txt'
        lines = transfer.audit90.checked(path,pin).decode().splitlines()
        require('历史校准' in lines[0],'APPROVAL_SCOPE')
        questions = {code:(title,detail,options) for code,title,detail,options in source.RULES}
        for key in wanted:
            prefix = f'[{key}] '
            answer, = (line.removeprefix(prefix) for line in lines if line.startswith(prefix))
            title, detail, options = questions[key]
            records[key] = dict(title=title,prompt=detail,choices=options,answer=answer,source=pin)
    require(all(term in records['A25']['prompt'] for term in ('U01 焦煤 60 分钟','前一日价格'))
            and '价格在均线上我就不应该开空' in records['A25']['answer']
            and '15 和 30 分钟同刻都满足开多' in records['A26']['prompt']
            and '默认按照大周期来' in records['A26']['answer']
            and '这个日线限制也适用于 5、15、30 分钟开空吗' in records['A27']['prompt']
            and '15分钟可以看30分钟，30看60，60看日线' in records['A27']['answer'],'SOURCE_WORDING')
    return records


def scope(product, frequency, side):
    """Identify the strongest evidenced scope for a prior-upper rejection."""
    if side!='SHORT' or frequency not in adjacent_rule.ADJACENT_SHORT:
        return OUTSIDE
    if product=='jm':
        return DIRECT if frequency=='60m' else JM
    return OTHER


def scope_finding(facts, adjacent, *, as_of):
    m = facts.market
    require(as_of.utcoffset() is not None and m.confirmed_at.utcoffset() is not None
            and m.bar_end.utcoffset() is not None and m.bar_end<m.confirmed_at<=as_of, 'SCOPE_CLOCK')
    status = scope(m.product,m.frequency,facts.side)
    gate = adjacent_rule.review_adjacent_short(facts,adjacent)
    level = m.product in core._CONTRACTS and core._completed(m,as_of) and facts.basis=='EMA21'
    if not level:
        return dict(scope=status, market_gate='COMPLETED_LOCAL_FACTS_REQUIRED', upper_frequency=gate.frequency,
                    confirmed_rejection=False, price_minus_ema=None, slope=None, intent=None)
    strict = (gate.status==ABOVE and status==DIRECT)
    slope = adjacent.average.slope if gate.close_minus_average is not None else None
    return dict(scope=status,market_gate=gate.status,upper_frequency=gate.frequency,confirmed_rejection=strict,
                price_minus_ema=gate.close_minus_average,slope=slope,intent=None)


def diagnostics(facts, adjacent, calendar_gate, library, mode):
    """Compare absence of an extended rejection while preserving independent A25 and P17."""
    m = facts.market
    finding = scope_finding(facts,adjacent,as_of=m.confirmed_at)
    require(mode in MODES,'DIAGNOSTIC_MODE')
    selected = distance.selection(facts,library,mode)
    existing = distance.calibrated(facts,adjacent,calendar_gate,selected,mode)
    current = dict(action=existing['action'],before_range=existing['before_range'],
                   reason=existing['reason'],geometry=existing['geometry'])
    result = {policy:dict(current) for policy in POLICIES}
    if existing['reason']!=ABOVE or finding['scope'] in (DIRECT,OUTSIDE):
        return result
    screen = adjacent_rule._entry_jm15_short if (m.product,m.frequency)==('jm','15m') else core.evaluate_entry
    independent = screen(facts,tuple(label.anchor for label in selected),as_of=m.confirmed_at,
                         before_target_day=False, hypothetical_volume=None)
    require(independent.geometry==existing['geometry'] and independent.intent is None,'A24_UNCHANGED')
    without = dict(action=qualify_entry(independent.action,calendar_gate),before_range=independent.action,
                   reason=independent.reason,geometry=independent.geometry)
    for policy in ((JM_CONTEXT,A25_ONLY) if finding['scope']==OTHER else (A25_ONLY,)):
        result[policy] = without
    return result


def relation(market, adjacent, upper_row):
    if adjacent is None or adjacent.average.close_minus_average is None:
        return None
    bar = adjacent.average.bar
    require(AT(upper_row['bar_end'])==bar.bar_end and AT(upper_row['confirmed_at'])==bar.confirmed_at
            and bar.confirmed_at<market.bar_end and upper_row['source']==bar.source_identity,'UPPER_BINDING')
    ema = D(upper_row['ema'])
    return dict(upper_at=bar.bar_end,upper_known=bar.confirmed_at,upper_close=D(upper_row['close']),upper_ema=ema,
                prior_price_delta=adjacent.average.close_minus_average,slope=adjacent.average.slope,
                current_price_delta=market.close-ema,upper_frequency=bar.frequency)


def _classify(facts, adjacent, calendar, library, level):
    proof = scope_finding(facts,adjacent,as_of=facts.market.confirmed_at)
    return dict(evidence=proof,prices=level,opening=calendar.reason,range_exit=calendar.first_exit_at,
                diagnosis={mode:diagnostics(facts,adjacent,calendar,library,mode) for mode in MODES})


def market(library):
    saved = periods.chain.read(periods.OUTPUT/'signals',transfer.MARKET90)
    require(len(saved['rows'])==2555 and saved['summary']['library']==periods.adm.LIBRARY,'MARKET90')
    q = periods.chain.h.prepare(market_only=True)
    require(payload_hash({key:part.identity for key,part in q[1].items()})==periods.adm.SCOPE.PHYSICAL,'TAPE_HASH')
    windows = periods.adm._calendar(q[0])
    tapes = {contract:periods.adm.TAPE(part.item) for contract,part in q[1].items()}
    crosses = {(k, f, AT(c['bar_end'])):c for k,part in q[1].items() for f in ('15m','30m','60m')
               for c in part.item['crossings'][f]}
    votes, details, max_residual = Counter(), [], D(0)
    for row in saved['rows']:
        f,k,at = row['frequency'],row['contract'],AT(row['at'])
        if row['side']!='SHORT' or f not in adjacent_rule.ADJACENT_SHORT:
            continue
        upper = row['upper'].get(adjacent_rule.ADJACENT_SHORT[f])
        if upper is not None:
            price, slope = D(upper['close_minus_average']),D(upper['slope'])
            require(AT(upper['known'])<at,'MARKET_UPPER_CLOCK')
            votes[((price>0)-(price<0),(slope>0)-(slope<0))] += 1
            max_residual = max(max_residual,abs(price-10*slope))
        if row['reason']!=ABOVE:
            continue
        x,tape = crosses[k,f,at],tapes[k]
        facts,adjacent,local_range,witness = periods.gate.inputs(tape,x)
        require((facts.market.source,facts.market.confirmed_at,_wire(witness))==
                (row['source'],AT(row['confirmed_at']),row['upper']),'MARKET_ROW_IDENTITY')
        sessions = windows[k,facts.market.trading_day]
        strict = periods.shared.discipline.strict_opening(tape,x,sessions)
        require(strict==local_range and strict.reason==row['range_reason'],'MARKET_P17')
        _, prior = tape.pair(adjacent.average.bar.frequency,at,earlier=True)
        record = _classify(facts,adjacent,strict,library,relation(facts.market,adjacent,prior))
        require(record['diagnosis'][distance.LIVE][CURRENT]['action']==row['action'],'MARKET_BASE_ACTION')
        details.append(dict(contract=k,frequency=f,at=at,source=row['source'],**record))
    require(Counter(r['frequency'] for r in details)=={'15m':187,'30m':78,'60m':47},'MARKET_VETO_COUNT')
    return dict(
        same_upper_sign=[(a,b,n) for (a,b),n in sorted(votes.items())],max_ema_residual=max_residual,
        veto=details,
        by_frequency={f:aggregate([r for r in details if r['frequency']==f]) for f in ('15m','30m','60m')},
    )


def aggregate(rows):
    return {mode:{policy:Counter(r['diagnosis'][mode][policy]['action'] for r in rows)
                  for policy in POLICIES} for mode in MODES}


def action_labels(case, first, revised):
    if case=='U01':
        require(first==('OPEN_SHORT','OPEN_SHORT') and revised==('DO_NOT_OPEN','DO_NOT_OPEN'),'U01_REVIEW91')
        return dict(actual_original=first[0],actual_updated=revised[0],equal_original=first[1],
                    equal_if_revised_rule=revised[1],equal_owner_revision=None)
    require(first==revised,'UNREGISTERED_ACTION_REVISION')
    return dict(actual_original=first[0],actual_updated=first[0],equal_original=first[1],
                equal_if_revised_rule=first[1],equal_owner_revision=None)


def answered(library):
    items, _, _ = transfer.inputs()
    opening86 = periods.chain.read(opening.OUTPUT,OPENING86)
    require(opening86['protocol']==opening.PLAN,'OPENING86')
    reviewed = transfer.review(items,library)
    require(payload_hash(reviewed)==TRANSFER91,'TRANSFER91')
    known = {x['case']:x for x in reviewed}
    keys, metadata = {}, {}
    for record in items:
        m = record['facts'].market
        keys[record['case']] = (m.product,m.contract,m.frequency,str(m.trading_day),m.bar_end.isoformat(),'SHORT')
        metadata[record['case']] = dict(market=record['market_sha256'])
    tapes = transfer._tape_cache(keys,metadata)
    result = []
    for item in items:
        name = item['case']
        facts = item['facts']
        m,adjacent = facts.market,item['adjacent']
        proof = opening86['cases'][name]
        require((proof['bar_source'],proof['contract'],proof['frequency'],AT(proof['known_at'])) ==
                (m.source,m.contract,m.frequency,m.confirmed_at),name+'_OPENING_BIND')
        first = AT(proof['first_exit']) if proof['first_exit'] else None
        require(first is None or first<=m.bar_end,name+'_P17_CLOCK')
        calendar = RangeDecision(proof['reason'],first_exit_at=first)
        tape = tapes[m.product,m.contract,m.frequency,item['market_sha256']]
        _, prior = tape.pair(adjacent.average.bar.frequency,m.bar_end,earlier=True)
        level = relation(m,adjacent,prior)
        record = _classify(facts,adjacent,calendar,library,level)
        live = record['diagnosis'][distance.LIVE][CURRENT]
        require((live['action'],live['reason'])==(known[name]['direction']['action'],
                  known[name]['direction']['reason']),name+'_DIRECTION91')
        labels = action_labels(name,item['original'],item['corrected'])
        result.append(dict(case=name,product=m.product,frequency=m.frequency,contract=m.contract,at=m.bar_end,
                           local_slope=m.slope,close=m.close,original_geometry=item['reviewed'],
                           labels=labels,opening_basis=proof['basis'],source=m.source,**record))
    stats = {}
    for mode in MODES:
        stats[mode] = {}
        for policy in POLICIES:
            stats[mode][policy] = {label:score_actions(result,mode,policy,label)
                                  for label in ('actual_original','actual_updated','equal_original',
                                                'equal_if_revised_rule')}
    return dict(stats=stats,rows=result,strict_above_only=aggregate([
        r for r in result if r['diagnosis'][distance.LIVE][CURRENT]['reason']==ABOVE]))


def score_actions(rows, mode, policy, label):
    actual = [(r['diagnosis'][mode][policy]['action'],r['labels'][label]) for r in rows]
    return dict(open_answers_rejected=sum(a=='DO_NOT_OPEN' and b=='OPEN_SHORT' for a,b in actual),
                observation_answers_rejected=sum(a=='DO_NOT_OPEN' and b=='OBSERVE' for a,b in actual),
                explicit_same=sum(a==b for a,b in actual),
                waits=sum(a in ('WAIT_EVIDENCE','WAIT_OPENING_RANGE') for a,b in actual),
                conditional_open=sum(a=='OPEN_SHORT' for a,b in actual))


def study():
    check_plan()
    quotes = original_context()
    library = distance.load_library(periods.adm.LIBRARY)
    return dict(protocol=PLAN,policy=POLICY,library=periods.adm.LIBRARY,market90=transfer.MARKET90,
                transfer91=TRANSFER91,opening86=OPENING86,context=quotes,
                market=market(library),answered=answered(library),intent=None)


if __name__ == '__main__':
    print(json.dumps(_wire(study()),ensure_ascii=False,sort_keys=True))
