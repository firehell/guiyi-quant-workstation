"""Independent A27 price recovery and prior adjacent-period slope hypothesis."""
from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_adjacent60 as adjacent
from scripts.research import subing_adaptive_box61 as coverage
from scripts.research import subing_adaptive_history60 as history

PLAN = '613a650a16023e18224acc842a48cb17bc0253d57510bea1ad660bf2cd1ce7f0'
POLICY = 'subing_adaptive64_a27_price_recovery_prev_upper_slope_v1'
ROOT = history.base.entry.universe.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-64/upper'
MODES = ('same_bar', 'pullback')
VETO = adjacent.VETO
P17 = 'P17_RANGE_EXIT_CONFIRMED'
entry, rank = history.base.entry, adjacent.rank
decisions = adjacent.decisions
VOLUME = 'aa87927137beee02e8dfacddbbf55965d51750d58a42288ef2dd2648e07a14ce'
CEILING = 'e2521d85af86b35c1514287509e30fbc3be717cc9e41342399598955a5e2392a'


def require(ok, reason):
    if not ok:
        raise ValueError('UPPER64_' + reason)


def proof(tape, target):
    """Get the adjacent-price veto witness and the previous upper slope separately."""
    output = adjacent.evidence(tape, target)
    prior = output['prior']
    if prior is None:
        return output
    freq, at = prior['frequency'], output['at']
    prev, last = tape.pair(freq, at, earlier=True)
    before = D(prev['ema'])
    require((prev['source'], last['source']) == (prior['previous_source'], prior['source']), 'UPPER_SOURCE')
    older_pair = tape.pair(freq, entry.AT(prev['bar_end']))
    earlier = None
    if older_pair:
        older, repeated = older_pair
        require(repeated == prev and older['epoch'] == prev['epoch'] == last['epoch'] and
                entry.AT(older['confirmed_at']) < entry.AT(prev['bar_end']) <= prior['previous_known'] <
                prior['bar_end'] <= prior['known'] < at, 'OLDER_CLOCK')
        earlier = dict(source=older['source'], confirmed=entry.AT(older['confirmed_at']),
                       bar_end=entry.AT(older['bar_end']), ema=D(older['ema']))
    output['prior'] = dict(prior, previous_bar_end=entry.AT(prev['bar_end']), previous_ema=before,
                           same_slope=prior['ema']-before, older=earlier,
                           pullback_slope=before-earlier['ema'] if earlier else None,
                           ema_residual=11*prior['ema']-prior['close']-10*before)
    return output


def decide(action, reason, geometry, opening, fact, *, mode='pullback'):
    """Return a proposed (before opening, final action) and the first reason."""
    require(mode in MODES and geometry in ('NEAR','FAR','UNPROVEN'), 'DECISION_DOMAIN')
    prior = fact['prior']
    if fact['side'] != 'SHORT' or action != 'DO_NOT_OPEN' or reason != VETO:
        return None, 'OTHER_RULE'
    if fact['frequency'] == '60m':
        return None, 'A25_DAILY_VETO_PRESERVED'
    if fact['frequency'] not in ('15m','30m'):
        return None, 'OUTSIDE_PERIOD'
    if (prior is None or not fact['source'] or not fact['previous_source'] or not prior['source'] or
            not prior['previous_source'] or (prior['product'],prior['contract'],prior['frequency']) !=
            (fact['product'],fact['contract'],adjacent.PERIOD[fact['frequency']]) or
            not (prior['previous_known'] < prior['bar_end'] <= prior['known'] < fact['at'] <= fact['known']) or
            not all(x.is_finite() for x in (prior['ema'],prior['close'],fact['close'],fact['slope']))):
        return None, 'ADJACENT_PROOF_UNAVAILABLE'
    if not (fact['slope'] < 0 and fact['close'] < prior['ema'] < prior['close']):
        return None, 'NO_STRICT_PRICE_RECOVERY'
    slope = prior['same_slope'] if mode == 'same_bar' else prior['pullback_slope']
    if slope is None or not slope.is_finite():
        return None, 'UPPER_SLOPE_UNAVAILABLE'
    if slope >= 0:
        return ('OBSERVE','OBSERVE'), 'UPPER64_NONNEGATIVE_UPPER_SLOPE_OBSERVE'
    if geometry == 'FAR':
        return ('DO_NOT_OPEN','DO_NOT_OPEN'), 'UPPER64_FAR_AFTER_PRICE_RECOVERY'
    if geometry == 'UNPROVEN':
        return ('WAIT_EVIDENCE','WAIT_EVIDENCE'), 'UPPER64_INDEPENDENT_GEOMETRY_REQUIRED'
    return ('OPEN_SHORT','OPEN_SHORT' if opening == P17 else 'WAIT_OPENING_RANGE'), 'UPPER64_FALLING_UPPER_AND_NEAR'


def apply_rules(base, cross, *, tape, scale, mode='pullback'):
    """Use the unchanged rank59 technical entry row and re-evaluate only A27."""
    at, known = entry.AT(cross['bar_end']), entry.AT(cross['confirmed_at'])
    require(mode in MODES and (base['contract'],base['source'],base['side'],base['at'],base['confirmed_at']) ==
            (cross['physical_contract'],cross['source'],cross['direction'],at,known) and
            (scale['policy'],scale['target_source'],scale['source'],scale['known_at'],scale['verdict']) ==
            (rank.POLICY,cross['source'],base['scale_source'],known,base['geometry']) and
            (scale['contract'],scale['frequency'],scale['direction'],scale['bar_end']) ==
            (cross['physical_contract'],cross['frequency'],cross['direction'],at) and
            (scale['last_reference'] is None or scale['last_reference'] < at) and
            (scale['verdict']=='UNPROVEN' or scale['last_reference'] is not None and scale['count']>=rank.MINIMUM),
            'BASE_BINDING')
    if base['reason'] != VETO:
        return base.copy()
    target = dict(at=at, known=known, frequency=cross['frequency'], side=cross['direction'],
                  product=cross['product'], contract=cross['physical_contract'], source=cross['source'])
    evidence = proof(tape,target)
    pair, reason = decide(base['action'],base['reason'],base['geometry'],base['range_reason'],evidence,mode=mode)
    if pair is None:
        return base.copy()
    return dict(base, before_range=pair[0], action=pair[1], reason=reason,
                evidence=payload_hash((base['evidence'], POLICY, mode, evidence)))


def _check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-upper64.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN, 'PROTOCOL')


def _prefix(tape, at, freq):
    streams = {}
    for f, ends in tape.ends.items():
        cut = bisect_right if f == freq else bisect_left
        streams[f] = dict(bars=tape.rows[f][:cut(ends,at)])
    return entry.Tape(dict(product=tape.product,physical_contract=tape.contract,frequencies=streams))


def _ruling(fact):
    prior = fact['prior']
    if prior is None:
        return 'MISSING'
    delta = prior['close'] - prior['ema']
    require(delta == 10*prior['same_slope']-prior['ema_residual'], 'EMA_RECURRENCE_IDENTITY')
    return f"{int(delta.compare(0))}/{int(prior['same_slope'].compare(0))}"


def _summary(rows):
    sides = Counter(row['baseline']['action'] for row in rows)
    outcomes = {}
    for mode in MODES:
        outcomes[mode] = dict(actions=Counter(row[mode]['action'] for row in rows),
                              transitions=Counter(row['baseline']['action']+'/'+row[mode]['action'] for row in rows),
                              causes=Counter(row[mode]['reason'] for row in rows if row[mode]!=row['baseline']))
    priors = [row['proof']['prior'] for row in rows if row['proof']['prior'] is not None]
    veto = [row['proof']['prior'] for row in rows if row['baseline']['reason']==VETO and row['proof']['prior']]
    return dict(baseline=sides, modes=outcomes, same_bar_signs=Counter(row['ema_relation'] for row in rows),
                max_ema_residual=max(abs(x['ema_residual']) for x in priors),
                veto_count=len(veto), min_veto_price_distance=min(x['close']-x['ema'] for x in veto),
                max_veto_ema_residual=max(abs(x['ema_residual']) for x in veto),
                veto_nonpositive_same_slope=sum(x['same_slope']<=0 for x in veto))


def market(prepared):
    """Market-only continuous cross tape. This path never opens an answer or account."""
    expected = coverage._coverage(prepared)
    execution, physical, seam = prepared
    archives = payload_hash({k:tape.identity for k,tape in physical.items()})
    require(archives == coverage.PHYSICAL, 'ARCHIVES')
    rows = {}
    for contract, physical_tape in physical.items():
        coverage._rows(physical_tape,contract,expected)
        owned = {at for at, _, _ in coverage._targets(physical_tape)}
        tape = entry.Tape(physical_tape.item)
        model = rank.RankTape(tape.rows['15m'],contract=contract,frequency='15m')
        for cross in physical_tape.item['crossings']['15m']:
            ref = tape.judge(cross)
            at, known = ref['at'], ref['confirmed_at']
            require(at in owned and at not in rows, 'CROSS_SCOPE')
            scale = model.evaluate(cross)
            base = history.w.f.apply_rules(ref,cross,scale=scale)
            target = dict(at=at,known=known,product=ref['product'],contract=contract,frequency='15m',
                          side=ref['side'],source=ref['source'])
            fact = proof(tape,target)
            cut = _prefix(tape,at,'15m')
            require(fact == proof(cut,target) and ref == cut.judge(cross), 'MARKET_PREFIX')
            variants = {mode:apply_rules(base,cross,tape=tape,scale=scale,mode=mode) for mode in MODES}
            require(not base['action'].startswith('OPEN_') or all(base==v for v in variants.values()), 'BASE_OPEN')
            require(all(not v['action'].startswith('OPEN_') or v==base or
                        (v['action']=='OPEN_SHORT' and base['reason']==VETO and scale['verdict']=='NEAR' and
                         base['range_reason']==P17) for v in variants.values()), 'NEW_OPEN')
            rows[at] = dict(baseline=base, proof=fact, ema_relation=_ruling(fact), **variants)
    result = [rows[at] for at in sorted(rows)]
    require(len(result)==1379 and sum(at<seam for at in rows)==573 and
            sum(x['baseline']['action'].startswith('OPEN_') for x in result)==341, 'MARKET_SCOPE')
    return dict(protocol=PLAN, policy=POLICY, snapshot=execution.sources, archives=archives,
                signals={mode:payload_hash([r[mode] for r in result]) for mode in MODES},
                summary=_summary(result), rows=result)


def seal_market(output=OUTPUT):
    _check_plan()
    return entry.store(output, market(history.prepare(market_only=True)))


def _case(row, target, catalog):
    product,contract,freq,day,stamp,side = tuple(row['key'])
    market = target['market_sha256']
    at = entry.AT(stamp)
    periods = {freq,adjacent.PERIOD[freq],'15m'}
    if freq=='15m':
        periods.add('60m')
    bars = {f:next(rows for digest,rows in catalog[product,contract,f] if digest==market) for f in periods}
    tape = entry.Tape(dict(product=product,physical_contract=contract,
                           frequencies={f:dict(bars=rows) for f,rows in bars.items()}))
    facts = decisions.market_inputs(target,catalog,False)
    require(history.c.short._wire(facts)==row['facts'], 'FROZEN_FACTS')
    source = dict(at=at,known=facts['known'],product=product,contract=contract,frequency=freq,
                  side=side,source=facts['source'])
    fact = proof(tape,source)
    require(fact==proof(_prefix(tape,at,freq),source),'CASE_PREFIX')
    cross = dict(physical_contract=contract, frequency=freq, direction=side, bar_end=at, confirmed_at=facts['known'],
                 source=facts['source'],height=target['view']['height'])
    scale = rank.RankTape(bars[freq],contract=contract,frequency=freq).evaluate(cross)
    require(history.c.short._wire(scale)==target['view'], 'CASE_RANK')
    base = decisions.project(facts,side,scale['verdict'])
    require(base==row['rank59'], 'CASE_59')
    result = {}
    for mode in MODES:
        pair, reason = decide(base['action'],base['first'],base['geometry'],facts['range_reason'],fact,mode=mode)
        result[mode] = dict(base, before=pair[0],action=pair[1],category=decisions.a.action_class(pair[1]),
                            first=facts['range_reason'] if pair[0]!=pair[1] else reason) if pair else base.copy()
        result[mode]['trace'] = reason
    return dict(key=row['key'],cases=row['cases'],facts=facts,market=market,proof=fact,ema_relation=_ruling(fact),
                rank59=base,adjacent60=row['adjacent60'],human_geometry=row['human_geometry'],answers=row['human'],
                **result)


def _scores(rows):
    methods = ('rank59','adjacent60',*MODES)
    return {era:{lane:{name:decisions.score([dict(r,**r['answers'][era]) for r in rows],name,lane) for name in methods}
                 for lane in ('actual','equal')} for era in ('original','revised')}


def _ceiling_cases(rows, ceiling):
    by_names = {tuple(x['cases']):x for x in rows}
    witnesses = ceiling['results']['revised']['all']['minimum_misses'][VETO]
    result = []
    for witness in witnesses:
        row = by_names[tuple(witness['names'])]
        human = row['answers']['revised']
        for lane, action in human.items():
            if action is None or decisions.a.action_class(action)==row['rank59']['category']:
                continue
            result.append(dict(cases=row['cases'],key=row['key'],lane=lane,expected=action,
                               **{mode:row[mode]['action'] for mode in ('rank59','adjacent60',*MODES)}))
    require(len(result)==sum(x['misses'] for x in witnesses)==11,'CEILING_WITNESSES')
    return result


def review(market_sha, output=OUTPUT):
    _check_plan()
    read = history.d.read
    sealed = read(output,market_sha)
    require(sealed['protocol']==PLAN and len(sealed['rows'])==1379 and sealed['archives']==coverage.PHYSICAL,'SEAL')
    frozen = read(ROOT/'output/subing-adaptive-61/volume',VOLUME)
    ceiling = read(ROOT/'output/subing-adaptive-63/ceiling',CEILING)
    parent = read(rank.OUTPUT,decisions.SOURCE)
    require(parent['protocol']==rank.PLAN and len(parent['cases'])==54 and ceiling['diagnostic_only'],'SCORE_SOURCES')
    known = {tuple(x['key']):x for x in parent['cases']}
    physical = {tuple(row['key'][:2]) for row in frozen['rows']}
    available = [(p,k,f) for p,k in sorted(physical) for f in ('15m','30m','60m','1d')]
    catalog = rank.transfer._features_catalog(available)
    rows = [_case(row,known[tuple(row['key'])],catalog) for row in frozen['rows']]
    require(len(rows)==35 and sum(r['answers']['original']['equal'] is not None for r in rows)==32,'CASES')
    live = {r['baseline']['source']:r for r in sealed['rows']}
    jm15 = [r for r in rows if r['key'][0]=='jm' and r['key'][2]=='15m']
    for row in jm15:
        found = live[row['facts']['source']]
        require(all(row[mode]['action']==found[mode]['action'] for mode in MODES) and
                history.c.short._wire(row['proof'])==found['proof'],'CASE_MARKET_PARITY')
    notes = adjacent._answers()
    require('价格在均线上我就不应该开空' in notes['A25']['answer'] and
            '看相邻上级' in notes['A27']['answer'],'OWNER_RULES')
    groups = dict(all=rows,jm15=jm15,jm30=[r for r in rows if r['key'][0]=='jm' and r['key'][2]=='30m'],
                  jm60=[r for r in rows if r['key'][0]=='jm' and r['key'][2]=='60m'],
                  sa30=[r for r in rows if r['key'][0]=='sa' and r['key'][2]=='30m'])
    return entry.store(output,dict(protocol=PLAN,market=market_sha,rank=decisions.SOURCE,
                                  answers=VOLUME,ceiling=CEILING,notes={k:notes[k] for k in ('A25','A27')},
                                  scores={key:_scores(group) for key,group in groups.items()},
                                  ceiling_cases=_ceiling_cases(rows,ceiling),rows=rows,independent_score=None))


if __name__ == '__main__':
    pin = seal_market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)
