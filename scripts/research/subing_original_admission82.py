"""Read-only, identity-bound entry evidence for the existing Original research tape."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_actions54 as old_march
from scripts.research import subing_adaptive_cases81 as cases
from scripts.research import subing_original_alignment75 as align
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_gate71 as gate

PLAN = '7d6033438347546164d61d06291294c6f186fb76b14c6b789be8efaaf0acef54'
OUTPUT = chain.ROOT/'output/subing-original-82/admission'
ORIGINAL71 = '0d78c0fc613e788b31abd4d5158d922b0f628f09de0b69abd8d22464c85bcbd3'
RANK71 = cases.RANK71
REVIEW75 = 'eb82fd762ac541aff4a741488afcf75adc86894648841da7bca30fc482314ec0'
REVIEW81 = '81e1422bf397fd955db599e482e0310f23a82c5129c4c9a2926a9869680ae506'
MARCH54 = '55df8aca1140c76534563f68015d8d153d9eba1caf68a4ee7273554e71b034e4'
MARCH = old_march.MARCH
AT = cases.AT
OPEN = cases.OPEN
P17 = cases.P17
OCCUPIED = 'SAME_CLOCK_CHANGE_OR_OCCUPIED'
P7 = 'P7_PRODUCT_NET_LOSS_STREAK'


def require(ok, reason):
    if not ok:
        raise ValueError('ADMISSION82_' + reason)


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-original-admission82.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')


def identity(row):
    return row['contract'], row['side'], AT(row['at'])


def lookup(report):
    rows = {identity(row): row for row in report['rows']}
    require(len(rows) == len(report['rows']), 'UNIQUE_SIGNAL')
    return rows


def _market(prepared):
    execution, physical, _ = prepared
    strict = chain.read(chain.OUTPUT/'signals', ORIGINAL71)
    rank59 = chain.read(chain.OUTPUT/'signals', RANK71)
    source = chain.read(gate.OUTPUT/'market', cases.old.MARKET)
    require((strict['protocol'], strict['arm'], strict['original'], strict['scale']) ==
            (chain.PLAN, chain.STRICT, chain.original.SEALED, None)
            and (rank59['protocol'], rank59['arm'], rank59['original'], rank59['geometry'], rank59['scale']) ==
            (chain.PLAN, chain.PROBE, chain.original.SEALED, chain.h.rank.POLICY, source['scale'])
            and source['snapshot'] == execution.sources and source['archives'] ==
            payload_hash({k: part.identity for k, part in physical.items()}), 'MARKET_IDENTITY')
    old_original, old_rank, old_market = map(lookup, (strict, rank59, source))
    rows, events, scales = {}, {}, {}
    for contract, part in physical.items():
        tape = gate.e.Tape(part.item)
        model = gate.h.rank.RankTape(tape.rows['15m'], contract=contract, frequency='15m')
        for cross in part.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            key = contract, cross['direction'], at
            facts, adjacent, opening, upper = event = gate.inputs(tape, cross)
            prefix = gate.cropped(tape, cross)
            require(event == gate.inputs(prefix, cross), 'PREFIX')
            m = facts.market
            original = chain.original.original(tape, at)
            scale = model.evaluate(cross)
            gate.verify_scale(model, cross, scale)
            rank = chain.h.w.f.apply_rules(tape.judge(cross), cross, scale=scale)
            chain.bind_gate(original, rank, cross['trading_day'])
            raw_original = dict({k:v for k,v in original.items() if k != 'equal_volume_check'}, frequency='15m')
            frozen = old_market[key]
            require(key not in rows and at not in events and m.bar_end == at and
                    _wire(raw_original) == old_original[key] and _wire(rank) == old_rank[key]
                    and (m.source, str(m.trading_day), _wire(m.confirmed_at), _wire(opening.first_exit_at),
                         _wire(m.height),_wire(m.volume), _wire(m.previous_volume)) ==
                    tuple(frozen[k] for k in ('source','day','known','range_exit','height','volume','previous_volume'))
                    and _wire(upper) == frozen['upper'] and opening.reason == frozen['range_reason']
                    and execution.rank1_by_day[m.trading_day] == contract and str(m.trading_day) <= '2026-03-31',
                    'SEALED_POINT')
            result = gate.compare(facts, adjacent, opening, scale)
            require(gate.compare(*gate.inputs(prefix, cross)[:3], scale) == result
                    and _wire(result) == frozen['lanes']['actual'], 'STRICT_ACTION')
            rows[key] = dict(at=at, confirmed_at=m.confirmed_at, product=m.product, contract=contract, frequency=m.frequency,
                             trading_day=m.trading_day, side=facts.side, source=m.source, previous_source=m.previous_source,
                             previous_at=m.previous_end, previous_confirmed_at=m.previous_confirmed_at,
                             local_close=m.close, ema=cross['ema'], slope=m.slope,
                             volume=m.volume, previous_volume=m.previous_volume, height=m.height, higher=upper,
                             range_reason=opening.reason, range_exit=opening.first_exit_at,
                             original=raw_original, rank59=rank, scale=scale)
            events[at] = event
            scales[contract, '15m', at] = scale
    require(rows.keys() == old_original.keys() == old_rank.keys() == old_market.keys() and len(rows)==1379
            and payload_hash([scales[k] for k in sorted(scales)]) == rank59['scale'], 'FULL_TAPE')
    ordered = sorted(rows.values(), key=lambda r: r['at'])
    require(Counter(r['original']['action'] for r in ordered) == {'DO_NOT_OPEN':726,'WAIT_EVIDENCE':653}
            and sum(r['rank59']['action'] in OPEN for r in ordered) == 341, 'ACTION_COUNTS')
    return dict(protocol=PLAN, original=ORIGINAL71, rank=RANK71, scale=rank59['scale'], source=cases.old.MARKET,
                archives=source['archives'], snapshot=execution.sources, rows=ordered), events


def market(prepared):
    return _market(prepared)[0]


def strict_upper(row):
    """A supplemental two-slope observation, separate from Original's A16/A27."""
    upper = row['higher']
    if not {'30m','60m'} <= upper.keys():
        return 'MISSING'
    sign = 1 if row['side']=='LONG' else -1
    values = [D(upper[f]['slope'])*sign for f in ('30m','60m')]
    if all(x>0 for x in values):
        return 'BOTH_WITH'
    if all(x<0 for x in values):
        return 'BOTH_AGAINST'
    return 'MIXED_OR_FLAT'


def direct_answers():
    past = chain.read(cases.old.OUTPUT, cases.CASES79)
    contrasted = chain.read(cases.OUTPUT, REVIEW81)
    march = chain.read(old_march.OUTPUT, MARCH54)
    require(past['protocol']==cases.old.PLAN and contrasted['protocol']==cases.PLAN
            and contrasted['cases79']==cases.CASES79 and march['protocol']==old_march.PLAN, 'ANSWERED_SOURCES')
    prior = {tuple(r['key']):r for r in past['rows'] if r['key'][0]=='jm' and r['key'][2]=='15m'}
    verify = {tuple(r['key']):r for r in contrasted['rows'] if r['scope']}
    require(prior.keys()==verify.keys() and len(prior)==14, 'ANSWERED_SCOPE')
    answers = {}
    for key, row in prior.items():
        check = verify[key]
        item, = (l for l in row['lanes'] if l['group']=='actual')
        observed, = (l for l in check['lanes'] if l['group']=='actual')
        require((row['source'], row['names'], row['human_geometry'], row['range_reason']) ==
                (check['source'], check['names'], check['human_geometry'], check['range_reason'])
                and all(item[k]==observed[k] for k in ('original','revised','quantity')), 'DIRECT_PARITY')
        answers[key[1],key[-1],AT(key[4])] = dict(names=row['names'], source=row['source'], known=row['known'],
            near_far=row['human_geometry'], volume=item['quantity'], original=item['original'], revised=item['revised'],
            rank59=observed['actions']['rank59'], provenance=row['answer_sources']['actual'])
    example, = (r for r in march['cases'] if tuple(r['key'])==MARCH)
    recorded = answers[MARCH[1],MARCH[-1],AT(MARCH[4])]
    require(example['target_source']==recorded['source'] and example['known_at']==recorded['known']
            and D(example['volume'])==D(recorded['volume'])==54934
            and (recorded['names'],recorded['original'],recorded['near_far'])==(['MAR02'],'OPEN_LONG','NEAR')
            and all(x['attempt'] is None and x['fill'] is None for costs in example['account'].values()
                    for x in costs.values()), 'MARCH_FIXED_CASE')
    return answers


def support(market_rows, events):
    archive = chain.read(align.OUTPUT, REVIEW75)
    require(archive['protocol']==align.PLAN and archive['market']==cases.old.MARKET, 'REVIEW75_IDENTITY')
    old = lookup(archive)
    library = align.anchors(events)
    anchors = {item.anchor.identity:item for item in library}
    direct = direct_answers()
    output = {}
    for row in market_rows:
        key = identity(row)
        point = old[key]
        event = events[row['at']]
        base = dict(action=row['original']['action'], before=row['original']['action'], reason=row['original']['reason'],
                    geometry='UNPROVEN')
        rebuilt = align.analyze(event, library, base)
        require(_wire(rebuilt)=={k:point[k] for k in ('review','other','fragile')} and point['source']==row['source']
                and ('median' in point['admissions']) == (row['rank59']['action'] in OPEN), 'REPLAY75')
        upper = strict_upper(row)
        review = rebuilt['review']['action']=='OPEN_'+row['side']
        cross_month = rebuilt['other']['action']=='OPEN_'+row['side']
        fragile = rebuilt['fragile']
        match = direct.get(key)
        observed = row['rank59']['action']
        if match is not None:
            require(match['source']==row['source'] and AT(match['known'])==row['confirmed_at']
                    and match['rank59']==observed and D(match['volume'])==row['volume'], 'HUMAN_PHYSICAL_BINDING')
            match = dict(match, **{f'{era}_exact':cases.old.explicitly_matches(observed,[match[era]])
                                  for era in ('original','revised')})
        grade = ('DIRECT_MATCH' if match['revised_exact'] else 'DIRECT_CONFLICT') if match is not None else (
            'NEAR_AND_UPPER' if review and upper=='BOTH_WITH' else 'NEAR_ONLY' if review else
            'UPPER_ONLY' if upper=='BOTH_WITH' else 'NO_SUPPORT')
        witnesses = {}
        for name in set(rebuilt['review']['near']+rebuilt['review']['far']+
                        rebuilt['other']['near']+rebuilt['other']['far']):
            datum = anchors[name]
            sample = datum.anchor.market
            require(sample.confirmed_at < row['at'] < datum.known_by, 'REVIEW_ORDER')
            witnesses[name] = dict(contract=sample.contract, source=sample.source, trading_day=sample.trading_day,
                                   confirmed_at=sample.confirmed_at, answered_at=datum.known_by)
        output[key] = dict(grade=grade, upper=upper, research_review=rebuilt, witnesses=witnesses,
                           has_near_support=review, across_month=cross_month, survives_one_removal=review and not fragile,
                           historical_label_available=False, direct=match)
    require(output.keys()==old.keys() and direct.keys()<=output.keys(), 'REVIEW_JOIN')
    return output


def account(execution, tape):
    market_minutes = chain.grid.retry.Market(execution)
    baseline = lookup(tape)
    qualified = {k for k,r in baseline.items() if r['rank59']['action'] in OPEN}
    output = {}
    for ticks in (1,2):
        pin = chain.PINS[chain.PROBE,ticks]
        book = chain.read(chain.OUTPUT/'accounts', pin)
        checked = chain.verify(chain.PROBE, ticks, book)
        require(checked['proof']==RANK71, 'ACCOUNT_SIGNAL_TAPE')
        attempts, events, requests = chain.grid.retry.attempts(book)
        attempts = {identity(a):a for a in attempts.values()}
        require(attempts.keys()==qualified, 'ACCOUNT_COVERAGE')
        fills = [leg for leg in book['fills'] if leg['action']=='OPEN']
        by_id = {leg['decision_id']:leg for leg in fills}
        fills = sorted(book['fills'], key=lambda leg:AT(leg['fill_at']))
        require(len(by_id)==sum(leg['action']=='OPEN' for leg in fills), 'UNIQUE_OPEN_FILL')
        cursor, positions = 0, Counter()
        states, submitted = {}, set()
        for key in sorted(qualified, key=lambda key:key[-1]):
            row, attempt = baseline[key], attempts[key]
            known = row['confirmed_at']
            require(AT(attempt['known_at'])==known and attempt['evidence']==row['rank59']['evidence'], 'ATTEMPT_CLOCK')
            while cursor<len(fills) and AT(fills[cursor]['fill_at'])<=known:
                leg = fills[cursor]
                physical = leg['contract'],leg['side']
                require(leg['action'] in ('OPEN','REDUCE','CLEAR'), 'FILL_KIND')
                positions[physical] += leg['quantity']*(1 if leg['action']=='OPEN' else -1)
                require(positions[physical]>=0, 'EXPOSURE_ACCOUNTING')
                cursor += 1
            existing = [dict(contract=k[0],side=k[1],quantity=q) for k,q in positions.items() if q]
            req = attempt.get('request_id')
            result = dict(status=attempt['status'], receipt=pin, attempt=attempt, occupied=existing, request=None,
                          terminal=None, first_executable=None, quote=None, fill=None)
            if req:
                request = requests[req]
                submitted.add(req)
                sequence = events[req]
                first = market_minutes.candidate_after(key[0], known)
                terminal, = (x for x in sequence if x['status'] in chain.timing.TERMINAL)
                fill = by_id.get(req)
                require(attempt['status']=='QUEUED' and sequence[0]['status']=='PENDING'
                        and AT(sequence[0]['at'])==known==AT(request['confirmed_at'])
                        and request['contract']==key[0] and request['side']==key[1]
                        and all(x['contract']==key[0] for x in sequence)
                        and (terminal['status']=='FILLED')==(fill is not None), 'REQUEST_IDENTITY')
                quote = None
                if terminal['status']=='CANCELLED':
                    require(first is None and terminal['reason']=='NO_LONGER_RANK1'
                            and any(s['previous']==key[0] and s['at']==terminal['at'] for s in book['switches']), 'ROLL')
                else:
                    require(first==AT(terminal['at'])>known, 'FIRST_EXECUTABLE')
                    minute = market_minutes.rows[key[0],first]
                    quote = chain.timing.friction.reduced_quote(minute,key[1],True,ticks,ticks)
                    if fill:
                        require(AT(fill['fill_at'])==first and fill['side']==key[1] and fill['contract']==key[0]
                                and quote['price']==D(fill['price']) and quote['issue'] is None
                                and quote['source']==fill['bar_source'], 'FILL_QUOTE')
                    else:
                        require(quote['issue']==terminal['reason'], 'REJECTED_QUOTE')
                result.update(status=terminal['status'] if fill else terminal['reason'], request=request,
                              terminal=terminal, first_executable=first, quote=quote, fill=fill)
            else:
                require(attempt['status'] in (OCCUPIED,P7), 'UNSUBMITTED_REASON')
            states[key] = result
        require(submitted==requests.keys() and by_id.keys()<=submitted, 'FULL_ORDER_COVERAGE')
        output[str(ticks)] = states
    return output


def study(output=OUTPUT):
    check_plan()
    prepared = gate.h.prepare(market_only=True)
    tape, events = _market(prepared)
    market_id = chain.store(output/'market', tape).stem
    review = support(tape['rows'], events)
    states = account(prepared[0], tape)
    rows = [dict(row, support=review[identity(row)],
                 execution={ticks: register.get(identity(row)) for ticks,register in states.items()})
            for row in tape['rows']]
    admits = [row for row in rows if row['rank59']['action'] in OPEN]
    supported = [row for row in admits if row['support']['has_near_support']]
    direct = [row for row in rows if row['support']['direct'] is not None]
    accounting = {ticks:Counter(result['status'] for result in register.values()) for ticks,register in states.items()}
    march = lookup(dict(rows=rows))[MARCH[1],MARCH[-1],AT(MARCH[4])]
    require(march['support']['direct']['revised_exact'] and march['support']['upper']=='BOTH_AGAINST'
            and all(v['status']==OCCUPIED and any(x['contract']=='JM2605' and x['side']=='SHORT' and x['quantity']==4
                                                for x in v['occupied']) for v in march['execution'].values()), 'MARCH_OCCUPANCY')
    summary = dict(qualified=len(admits), rank_review_overlap=len(supported),
                   review_eligible=sum(x['support']['has_near_support'] for x in rows),
                   upper_support=Counter(r['support']['grade'] for r in admits),
                   leave_one=sum(r['support']['survives_one_removal'] for r in supported),
                   across_month=sum(r['support']['across_month'] for r in supported),
                   both_robust=sum(r['support']['across_month'] and r['support']['survives_one_removal'] for r in supported),
                   direct_exact={era:sum(r['support']['direct'][era+'_exact'] for r in direct)
                                 for era in ('original','revised')}, execution=accounting)
    return chain.store(output, dict(protocol=PLAN, market=market_id, review75=REVIEW75, cases81=REVIEW81,
                                    accounts={str(t):chain.PINS[chain.PROBE,t] for t in (1,2)},
                                    march_source=MARCH54, summary=summary, rows=rows, independent_score=None))


if __name__=='__main__':
    print(study())
