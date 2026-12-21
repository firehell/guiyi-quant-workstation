"""Explain a narrowly scoped adjacent-period short veto without permitting entry."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original_entry22 import ANSWER_SHA256, CLARIFICATION_SHA256
from scripts.research import subing_adaptive_decisions59 as decisions
from scripts.research import subing_original_owner28, subing_original_owner29, subing_original_owner31

rank = decisions.rank
transfer = rank.transfer
W = rank.W
PLAN = 'a5a6a0b0f56e19efca745ebbe734223e357819e4e6c9274eda4d46699310a0eb'
POLICY = 'subing_adaptive60_adjacent_short_live_price_observe_v1'
SOURCE = 'e24a3a5996884a2007aa5dc3c76039888a79febcbff604330c67e9399986ac6c'
OUTPUT = rank.OUTPUT.parent.parent/'subing-adaptive-60/adjacent'
VETO = 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
SCOPE = {('jm','15m'): 'JM_ADJACENT', ('jm','30m'): 'JM_ADJACENT', ('sa','30m'): 'SA_TRANSFER_HYPOTHESIS'}
PERIOD = decisions.ADJACENT | {'5m': '15m'}


def _require(ok, reason):
    if not ok:
        raise ValueError('ADJACENT60_' + reason)


def _answers():
    commitments = ((ANSWER_SHA256, ('A16',)), (subing_original_owner28.RULE_SHA, ('A23','A24','A25')),
                   (subing_original_owner29.RULE_SHA, ('A26','A27')), (subing_original_owner31.RULE_SHA, ('A32',)))
    notes = {}
    folder = decisions.e.universe.ROOT / 'output/subing-original-owner-review'
    for digest, names in commitments:
        raw = (folder / (digest+'.txt')).read_bytes()
        _require(sha256(raw).hexdigest() == digest, 'ANSWER_SOURCE')
        lines = raw.decode().splitlines()
        for name in names:
            i, = (i for i, line in enumerate(lines) if line.startswith(f'[{name}] '))
            answer = lines[i].split('] ',1)[1]
            if name == 'A24':
                _require(lines[i+1] == '等待', 'A24_FLAT')
                answer += '\n' + lines[i+1]
            notes[name] = dict(answer=answer, source=digest)
    raw = (folder / (CLARIFICATION_SHA256+'.txt')).read_bytes()
    _require(sha256(raw).hexdigest() == CLARIFICATION_SHA256, 'A16_REVIEW')
    notes['A16_followup'] = dict(source=CLARIFICATION_SHA256, answer=next(line[3:] for line in raw.decode().splitlines()
                                                                      if line.startswith('4. ')))
    return notes


def evidence(tape, row):
    """Read only the target and strictly preceding adjacent completed endpoint."""
    at, known = (transfer._at(row[k]) for k in ('at','known'))
    f, side = row['frequency'], row['side']
    pair = tape.pair(f,at)
    _require(pair is not None, 'TARGET_PAIR')
    prev, now = pair
    _require(row['contract']==tape.contract and row['product']==tape.product and now['phase']=='OWNED' and
             now['source']==row['source'] and transfer._at(now['confirmed_at'])==known and
             transfer._at(prev['confirmed_at'])<at<=known and side in ('LONG','SHORT'), 'TARGET_IDENTITY')
    upper = tape.pair(PERIOD[f],at,earlier=True) if f in PERIOD and PERIOD[f] in tape.rows else None
    prior = None
    if upper is not None:
        previous, last = upper
        prior = dict(bar_end=transfer._at(last['bar_end']), known=transfer._at(last['confirmed_at']),
                     previous_known=transfer._at(previous['confirmed_at']), source=last['source'],
                     previous_source=previous['source'], frequency=PERIOD[f], product=tape.product,
                     contract=tape.contract, close=D(last['close']), ema=D(last['ema']))
    return dict(at=at, known=known, frequency=f, side=side, product=tape.product, contract=tape.contract,
                source=now['source'], previous_source=prev['source'], close=D(now['close']), ema=D(now['ema']),
                slope=D(now['ema'])-D(prev['ema']), prior=prior)


def explain(base, proof):
    """Change only a particular non-opening state when the two price clocks disagree."""
    key = proof['product'], proof['frequency']
    scope = SCOPE.get(key)
    prior = proof['prior']
    if proof['side'] != 'SHORT' or base['action'] != 'DO_NOT_OPEN' or base['first'] != VETO:
        reason = 'ORIGINAL_ACTION_OR_OTHER_GATE'
    elif key == ('jm','60m'):
        reason = 'PRESERVE_A25_JM60_DAILY_VETO'
    elif scope is None:
        reason = 'OUTSIDE_REGISTERED_ADJACENT_RESEARCH'
    elif base['geometry'] != 'NEAR':
        reason = 'NO_PROVEN_LOCAL_NEAR_CROSS'
    elif not (proof['source'] and proof['previous_source'] and proof['slope'].is_finite() and
              proof['close'].is_finite() and proof['close'] > 0 and proof['at']<=proof['known'] and
              prior and prior['source'] and prior['previous_source'] and
              (prior['product'],prior['contract'],prior['frequency'])==(proof['product'],proof['contract'],PERIOD[key[1]]) and
              prior['previous_known'] < prior['bar_end'] <= prior['known'] < proof['at'] and
              all(x.is_finite() and x > 0 for x in (prior['close'],prior['ema']))):
        reason = 'REQUIRED_MARKET_PROOF_UNAVAILABLE'
    elif proof['slope'] >= 0 or prior['close'] <= prior['ema']:
        reason = 'REQUIRED_DIRECTION_CONFLICT_UNAVAILABLE'
    elif proof['close'] >= prior['ema']:
        reason = 'CURRENT_CLOSE_NOT_STRICTLY_BELOW_PRIOR_UPPER_EMA'
    else:
        reason = 'CURRENT_CLOSE_BELOW_PRIOR_UPPER_EMA_WAIT_FOR_NEW_UPPER'
    changed = reason == 'CURRENT_CLOSE_BELOW_PRIOR_UPPER_EMA_WAIT_FOR_NEW_UPPER'
    after = dict(base, action='OBSERVE', before='OBSERVE', category='WAIT', first=reason) if changed else base.copy()
    _require(after['action'].startswith('OPEN_') == base['action'].startswith('OPEN_'), 'OPEN_PARITY')
    return after, dict(scope=scope, reason=reason, changed=changed,
                       prior_close_minus_ema=prior['close']-prior['ema'] if prior else None,
                       current_close_minus_prior_ema=proof['close']-prior['ema'] if prior else None,
                       current_close_minus_local_ema=proof['close']-proof['ema'])


def _target(record, catalog, *, crop=False):
    p,k,f,day,at,side = record['key']
    facts = record['facts']
    stamp = transfer._at(at)
    periods = {'15m', f, PERIOD[f]}
    result = {}
    for freq in periods:
        bars, = (bars for digest,bars in catalog[p,k,freq] if digest==record['market'])
        if crop:
            bars = [b for b in bars if transfer._at(b['bar_end'])<stamp or
                    (freq==f and transfer._at(b['bar_end'])==stamp)]
        result[freq] = dict(bars=bars)
    tape = decisions.e.Tape(dict(product=p, physical_contract=k, frequencies=result))
    proof = evidence(tape,dict(product=p,contract=k,frequency=f,side=side,at=at,known=facts['known'],source=facts['source']))
    _require(D(facts['local_slope'])==proof['slope'] and (not proof['prior'] or
             _wire(proof['prior']['close'])==facts['upper'][PERIOD[f]]['close'] and
             _wire(proof['prior']['ema'])==facts['upper'][PERIOD[f]]['ema'] and
             _wire(proof['prior']['known'])==facts['upper'][PERIOD[f]]['known'] and
             proof['prior']['source']==facts['upper'][PERIOD[f]]['source']), '59_TARGET_PROOF')
    return proof


def _score(rows):
    revised = [dict(row,actual=row['revised_actual'],equal=row['revised_equal']) for row in rows]
    def report(group):
        return {lane:{model:decisions.score(group,model,lane) for model in ('rank59','adjacent60')}
                for lane in ('actual','equal')}
    return dict(original=report(rows), revised=report(revised))


def _answered():
    parent = decisions.a.archive._read(f'output/subing-adaptive-59/decisions/{SOURCE}.json',SOURCE)
    _require(parent['protocol']==decisions.PLAN and len(parent['rows'])==35 and parent['independent_score'] is None, '59_INPUT')
    _,_,catalog,_,_ = decisions.inputs()
    rows = []
    for record in parent['rows']:
        proof = _target(record,catalog)
        _require(proof==_target(record,catalog,crop=True), 'CROPPED_PREFIX')
        after, gate = explain(record['rank59'],proof)
        u01 = record['cases']==['U01']
        if u01:
            _require(record['actual']==record['equal']=='OPEN_SHORT' and gate['reason']=='PRESERVE_A25_JM60_DAILY_VETO',
                     'U01_SCOPE')
        rows.append(dict(record,adjacent60=after,gate60=gate,proof60=proof,
                         revised_actual='DO_NOT_OPEN' if u01 else record['actual'],revised_equal=record['equal']))
    groups = {'all':rows,'v':[x for x in rows if x['cases'][0] in {f'V{i:02}' for i in range(1,7)}]}
    for p,f in [('jm','15m'),('jm','30m'),('jm','60m'),('sa','30m')]:
        groups[p+f] = [x for x in rows if (x['key'][0],x['key'][2])==(p,f)]
    scopes = {k:len(v) for k,v in groups.items()}
    _require(scopes=={'all':35,'v':6,'jm15m':14,'jm30m':7,'jm60m':6,'sa30m':8} and sum(bool(x['equal']) for x in rows)==32,
             'ANSWERED_SCOPE')
    return dict(rows=rows, group_sizes=scopes, scores={k:_score(v) for k,v in groups.items()}, volume=parent['volume'])


def _folds():
    sealed = decisions.a.archive._read(f'output/subing-adaptive-59/rank/{decisions.SOURCE}.json',decisions.SOURCE)
    past = {tuple(r['key']):r for r in sealed['walk']['rows']}
    seen, folds, rows = set(), {}, []
    for n,digest in W.FOLDS.items():
        fold = W.tapes.load_fold(n)
        _require(sha256(W.tapes.universe._bytes(fold)).hexdigest()==digest and fold['test_through']<=transfer.SCOPE_END, 'FOLD')
        active = []
        for segment in W.tapes.iter_fold_segments(n):
            if not segment['crossings']['15m']:
                continue
            tape = decisions.e.Tape(W.Physical(segment).item)
            for cross in segment['crossings']['15m']:
                k = transfer._key(cross['product'],cross['physical_contract'],cross['frequency'],cross['trading_day'],
                                  cross['bar_end'],cross['direction'])
                _require(k in past and k not in seen and k[3] in fold['test_days'], 'TEST_TARGET')
                seen.add(k)
                p = past[k]
                raw = tape.judge(cross)
                scale = p['rank']
                original = W.f.apply_rules(raw,cross,scale=scale)
                _require((p['rank_action'],p['entry_reason'],p['range_reason'])==
                         (original['action'],original['reason'],original['range_reason']), '59_ACTION')
                proof = evidence(tape,dict(at=original['at'],known=original['confirmed_at'],source=original['source'],
                                           product=k[0],contract=k[1],frequency=k[2],side=k[-1]))
                base = dict(action=original['action'],before=original['before_range'],geometry=original['geometry'],
                            category=decisions.a.action_class(original['action']),first=original['reason'])
                after,gate = explain(base,proof)
                active.append(dict(key=k,before=base,after=after,guide=gate,proof=proof if gate['changed'] else None))
        folds[n] = dict(source=digest,total=len(active),changed=sum(r['guide']['changed'] for r in active),
                        opens=sum(r['before']['action'].startswith('OPEN_') for r in active))
        rows.extend(active)
    _require(len(rows)==len(seen)==len(past)==806 and sum(x['opens'] for x in folds.values())==207,'FOLD_TOTALS')
    return dict(folds=folds, rows=rows, before=Counter(r['before']['action'] for r in rows),
                after=Counter(r['after']['action'] for r in rows),
                reasons=Counter(r['guide']['reason'] for r in rows))


def report():
    raw = (decisions.e.universe.ROOT/'docs/research/subing-adaptive-adjacent60.md').read_bytes()
    _require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    notes = _answers()
    return dict(protocol=PLAN,policy=POLICY,source=SOURCE,source_rank=decisions.SOURCE,notes=notes,
                scope='RESEARCH_LABEL_DIAGNOSTIC',independent_score=None,answered=_answered(),folds=_folds())


def study(output=OUTPUT):
    return decisions.e.store(output,report())


if __name__=='__main__':
    print(study())
