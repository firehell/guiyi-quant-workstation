"""Use a strict local price recovery for a scoped A27 short hypothesis."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_upper64 as upper

PLAN = '1e279213d58d87d60147a28cb5049b6e87009c48a2a326ce630f6edb2796090d'
POLICY = 'subing_adaptive66_rank59_local_close_below_prior_upper_ema_v1'
ROOT = upper.ROOT
OUTPUT = ROOT/'output/subing-adaptive-66/quote'
MARKET64 = '760915b9d8e36ba81011d5da5ce78565447ca7f3ba5d886b0d3f9b78b5254fb9'
ANSWERS64 = '9a4e76ae56e5e14321237bc6306af29913d43e53b48be580de69f2086f36c235'
VETO = upper.VETO
adjacent, history, rank, entry = upper.adjacent, upper.history, upper.rank, upper.entry
wire = history.c.short._wire


def require(ok, why):
    if not ok:
        raise ValueError('QUOTE66_'+why)


def decide(action, reason, geometry, opening, fact):
    """Return the before/after-P17 actions only within the fixed 60A observation branch."""
    base = dict(action=action,first=reason,geometry=geometry)
    _, assessment = adjacent.explain(base,fact)
    if not assessment['changed']:
        return None, assessment['reason']
    if opening != upper.P17:
        return ('OPEN_SHORT','WAIT_OPENING_RANGE'), 'QUOTE66_P17_REQUIRED_AFTER_PRICE_RECOVERY'
    return ('OPEN_SHORT','OPEN_SHORT'), 'QUOTE66_LOCALLY_RECOVERED_BELOW_PRIOR_UPPER_EMA'


def _target(cross):
    return dict(at=entry.AT(cross['bar_end']),known=entry.AT(cross['confirmed_at']),frequency=cross['frequency'],
                side=cross['direction'],product=cross['product'],contract=cross['physical_contract'],source=cross['source'])


def apply_rules(base,cross,*,tape,scale):
    """Apply the independent short hypothesis to an existing Rank59 technical row."""
    target = _target(cross)
    at = target['at']
    require(all(base[k]==target[k] for k in ('contract','frequency','product','side','source','at')) and
            base['confirmed_at']==target['known'] and
            (scale['policy'],scale['contract'],scale['frequency'],scale['direction'],scale['bar_end'],scale['known_at'],
             scale['target_source'],scale['verdict'],scale['source']) ==
            (rank.POLICY,target['contract'],target['frequency'],target['side'],at,target['known'],target['source'],
             base['geometry'],base['scale_source']) and
            (scale['last_reference'] is None or scale['last_reference']<at) and
            (scale['verdict']=='UNPROVEN' or scale['last_reference'] is not None and scale['count']>=rank.MINIMUM),
            'BASE_BINDING')
    if base['action']!='DO_NOT_OPEN' or base['reason']!=VETO or target['side']!='SHORT' or (
            target['product'],target['frequency']) not in adjacent.SCOPE:
        return base.copy()
    fact = adjacent.evidence(tape,target)
    actions, reason = decide(base['action'],base['reason'],base['geometry'],base['range_reason'],fact)
    if not actions:
        return base.copy()
    # Tape.judge validates the price and opening prefix but receives the cross direction.
    pair = tape.pair(target['frequency'],at)
    lines = tuple(rank.view._lines(bar) for bar in pair) if pair else ()
    require(len(lines)==2 and all(line is not None for line in lines),'COMPLETED_CROSS')
    previous, current = (tuple(map(float,line)) for line in lines)
    point = cross_point(previous,*current)
    height = D(cross['height'])
    precision = rank.transfer.RESOLUTION
    require(point.cross=='DEATH' and height.is_finite() and
            D(str(point.height)).quantize(precision)==height.quantize(precision),'COMPLETED_CROSS')
    require(scale['source']==payload_hash({k:v for k,v in scale.items() if k!='source'}),'RANK59_DIGEST')
    reference = tape.judge(cross)
    require(reference['action']!='DIAGNOSTIC_ONLY' and
            base==history.w.f.apply_rules(reference,cross,scale=scale),'REBUILT_BASE')
    return dict(base,before_range=actions[0],action=actions[1],reason=reason,
                evidence=payload_hash((base['evidence'],POLICY,fact,actions)))


def _check_plan():
    raw = (ROOT/'docs/research/subing-adaptive-quote66.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')


def _same_prices(fact, frozen):
    fresh = wire(fact)
    old = frozen['prior']
    if fresh['prior'] is None:
        return old is None and fresh==frozen
    return (old is not None and all(old[k]==v for k,v in fresh['prior'].items()) and
            all(frozen[k]==v for k,v in fresh.items() if k!='prior'))


def market(prepared):
    """Build and freeze all existing continuous technical signals before reading answers."""
    execution, physical, seam = prepared
    frozen = history.d.read(upper.OUTPUT,MARKET64)
    archives = payload_hash({k:tape.identity for k,tape in physical.items()})
    require((frozen['protocol'],frozen['archives'],frozen['snapshot'],archives)==
            (upper.PLAN,upper.coverage.PHYSICAL,execution.sources,upper.coverage.PHYSICAL),'ARCHIVES')
    lookup = {row['baseline']['source']:row for row in frozen['rows']}
    rows, scales = {}, {}
    for contract, evidence in physical.items():
        tape = entry.Tape(evidence.item)
        model = rank.RankTape(tape.rows['15m'],contract=contract,frequency='15m')
        for cross in evidence.item['crossings']['15m']:
            target = _target(cross)
            at = target['at']
            fact = adjacent.evidence(tape,target)
            scale = model.evaluate(cross)
            base = history.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
            old = lookup[target['source']]
            require(at not in rows and wire(base)==old['baseline'] and _same_prices(fact,old['proof']),'MARKET_BINDING')
            clipped = upper._prefix(tape,at,target['frequency'])
            new = apply_rules(base,cross,tape=tape,scale=scale)
            require(fact==adjacent.evidence(clipped,target) and new==apply_rules(base,cross,tape=clipped,scale=scale),
                    'CROPPED_PREFIX')
            require(not base['action'].startswith('OPEN_') or new==base,'PRESERVE_EXISTING')
            if new['action']=='OPEN_SHORT' and new!=base:
                require(base['reason']==VETO and scale['verdict']=='NEAR' and base['range_reason']==upper.P17,
                        'OPEN_QUALIFICATION')
            rows[at] = dict(baseline=base,technical=new,proof=fact,pullback=old['pullback']['action'],
                            day=cross['trading_day'])
            scales[contract,'15m',at] = scale
    ordered = [rows[at] for at in sorted(rows)]
    require(len(ordered)==len(lookup)==1379 and sum(at<seam for at in rows)==573,'SCOPE')
    summary = dict(actions=Counter(r['technical']['action'] for r in ordered),
                   transitions=Counter(r['baseline']['action']+'/'+r['technical']['action'] for r in ordered),
                   versus64=Counter(r['pullback']+'/'+r['technical']['action'] for r in ordered),
                   p17=Counter(r['technical']['range_reason'] for r in ordered))
    return dict(protocol=PLAN,policy=POLICY,source64=MARKET64,archives=archives,snapshot=execution.sources,
                signal_hash=payload_hash([r['technical'] for r in ordered]),
                scale_hash=payload_hash([scales[k] for k in sorted(scales)]),summary=summary,rows=ordered)


def seal_market(output=OUTPUT):
    _check_plan()
    return entry.store(output,market(history.prepare(market_only=True)))


def _graded(rows, era, lane, previous):
    graded = dict(gained=[],lost=[])
    for row in rows:
        answer = row['answers'][era][lane]
        if answer is None:
            continue
        category = upper.decisions.a.action_class(answer)
        prior, current = row[previous],row['quote66']
        before, after = (model['category']==category for model in (prior,current))
        if before!=after:
            kind = 'gained' if after else 'lost'
            graded[kind].append(dict(key=row['key'],cases=row['cases'],old=prior['action'],new=current['action'],answer=answer))
    return graded


def _scores(rows):
    methods = ('rank59','adjacent60','pullback','quote66')
    result = {}
    for era in ('original','revised'):
        current = [dict(row,**row['answers'][era]) for row in rows]
        result[era] = {lane:dict(scores={method:upper.decisions.score(current,method,lane) for method in methods},
                                 differences={method:_graded(rows,era,lane,method) for method in methods[:-1]})
                       for lane in ('actual','equal')}
    return result


def review(market_sha, output=OUTPUT):
    _check_plan()
    read = history.d.read
    sealed = read(output,market_sha)
    frozen = read(upper.OUTPUT,ANSWERS64)
    require(sealed['protocol']==PLAN and sealed['source64']==MARKET64 and len(sealed['rows'])==1379 and
            frozen['protocol']==upper.PLAN and frozen['market']==MARKET64,'SEAL')
    source = frozen['rows']
    available = {(row['key'][0],row['key'][1],f) for row in source
                 for f in {'15m',row['key'][2],adjacent.PERIOD[row['key'][2]]}}
    catalog = rank.transfer._features_catalog(sorted(available))
    rows = []
    by_source = {r['technical']['source']:r for r in sealed['rows']}
    for row in source:
        fact = adjacent._target(row,catalog)
        require(fact==adjacent._target(row,catalog,crop=True) and _same_prices(fact,row['proof']),'CASE_PREFIX')
        before = row['rank59']
        opening = row['facts']['range_reason']
        proposed, reason = decide(before['action'],before['first'],before['geometry'],opening,fact)
        after = before.copy()
        if proposed is not None:
            after.update(before=proposed[0],action=proposed[1],first=reason,
                         category=upper.decisions.a.action_class(proposed[1]))
        if row['key'][0]=='jm' and row['key'][2]=='15m':
            known = by_source[fact['source']]
            require(wire(fact)==known['proof'] and (after['before'],after['action'])==
                    (known['technical']['before_range'],known['technical']['action']),'CASE_MARKET_PARITY')
        require(not before['action'].startswith('OPEN_') or before==after,'PRESERVE_CASE_OPEN')
        rows.append(dict(row,quote66=after,quote_branch=reason))
    require(len(rows)==35 and sum(r['answers']['original']['equal'] is not None for r in rows)==32, 'SCOPE')
    lookup = {tuple(row['key']):row for row in rows}
    witnesses = [dict(w,quote66=lookup[tuple(w['key'])]['quote66']['action']) for w in frozen['ceiling_cases']]
    require(len(witnesses)==11,'A27_WITNESSES')
    groups = dict(all=rows)
    for p,f in (('jm','15m'),('jm','30m'),('jm','60m'),('sa','30m')):
        groups[p+f] = [r for r in rows if (r['key'][0],r['key'][2])==(p,f)]
    notes = adjacent._answers()
    return entry.store(output,dict(protocol=PLAN,market=market_sha,answer64=ANSWERS64,rows=rows,ceiling=witnesses,
                                  active_notes={k:notes[k] for k in ('A25','A27','A32')},
                                  scores={name:_scores(group) for name,group in groups.items()},independent_score=None))


if __name__ == '__main__':
    pin = seal_market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)
