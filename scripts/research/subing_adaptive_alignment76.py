"""Apply a symmetric strict-upper slope filter to already admitted Rank59 entries."""
from collections import Counter
from hashlib import sha256

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_directions72 as paired
from scripts.research import subing_original_gate71 as gate

chain, e, AT = paired.chain, gate.e, gate.h.rank.transfer._at
PLAN = '1c3964d1aea6a92a4a091bd5f93d9c0f31c4ba9287a2a360923d36d043597b0c'
POLICY = 'subing_adaptive76_rank59_strict_30m_60m_slopes_v1'
ARM = 'candidate_alignment76'
REASON = 'ALIGNMENT76_STRICT_30M_60M_EMA_SLOPES_REQUIRED'
RANK = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
OUTPUT = chain.ROOT/'output/subing-adaptive-76/alignment'
UPPER = ('30m','60m')
ALLOWED_DELTA = frozenset(('action','before_range','reason'))


def require(ok, reason):
    if not ok:
        raise ValueError('ALIGNMENT76_'+reason)


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-adaptive-alignment76.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')


def upper_alignment(at, side, witnesses):
    """Make strict, same-tape proof requirements explicit before using a slope."""
    require(side in ('LONG','SHORT'),'SIDE')
    sign = 1 if side=='LONG' else -1
    result = {}
    for frequency in UPPER:
        proof = witnesses.get(frequency)
        if (not proof or not proof.get('source') or not proof.get('previous') or proof.get('slope') is None
                or not proof.get('end') or not proof.get('known')
                or not AT(proof['end'])<=AT(proof['known'])<AT(at)):
            result[frequency] = 'UNPROVEN'
            continue
        slope = gate.D(proof['slope'])
        result[frequency] = ('UNPROVEN' if not slope.is_finite() else 'FLAT' if slope==0 else
                             'WITH_TRADE' if slope*sign>0 else 'AGAINST_TRADE')
    return result


def observe_filtered(row, status):
    """Keep all Rank59 evidence and change only an already admitted action."""
    require(set(status)==set(UPPER),'UPPER_SCOPE')
    if not row['action'].startswith('OPEN_') or all(x=='WITH_TRADE' for x in status.values()):
        return row
    require(row['before_range']==row['action']=='OPEN_'+row['side'] and
            row['geometry']=='NEAR' and row['range_reason']=='P17_RANGE_EXIT_CONFIRMED','RANK59_ADMISSION')
    return dict(row,action='OBSERVE',before_range='OBSERVE',reason=REASON)


def scan(prepared, output=OUTPUT):
    """Rebuild the paired candidate while preserving the complete Rank59 scale identity."""
    check_plan()
    ex,physical,_ = prepared
    baseline,scale_hash,rank_pin = chain.signals(prepared,chain.PROBE)
    require(rank_pin==RANK,'RANK59_SOURCE')
    rows,market = {},{}
    for contract,part in physical.items():
        tape = e.Tape(part.item)
        for cross in part.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            rank = baseline[at]
            facts,adjacent,opening,proof = gate.inputs(tape,cross)
            require((facts,adjacent,opening,proof)==gate.inputs(gate.cropped(tape,cross),cross),
                    'MARKET_PREFIX')
            require(at not in rows and rank['source']==facts.market.source and rank['contract']==contract
                    and list(rank['higher'])==[(freq,point['end'],point['slope'],point['close_minus_average'])
                                               for freq,point in proof.items()], 'BASELINE_PHYSICAL')
            status = upper_alignment(at,rank['side'],proof)
            candidate = observe_filtered(rank,status)
            delta = {k for k in rank if candidate[k]!=rank[k]}
            require(not delta or delta==ALLOWED_DELTA,'RESTRICTED_CHANGE')
            paired.pick(rank,candidate,())
            chain.bind_gate(chain.original.original(tape,at),candidate,cross['trading_day'])
            rows[at] = candidate
            market[at] = dict(at=at,known_at=facts.market.confirmed_at,contract=contract,side=rank['side'],
                              source=rank['source'],upper=proof,status=status,original=rank['action'],
                              action=candidate['action'],reason=candidate['reason'],
                              range_reason=rank['range_reason'],scale_source=rank['scale_source'])
    require(rows.keys()==baseline.keys() and len(rows)==1379, 'COVERAGE')
    ordered = {at:rows[at] for at in baseline}
    signal_id = e.store(output/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                          geometry=POLICY,scale=scale_hash,rows=list(ordered.values()))).stem
    market_id = e.store(output/'market',dict(protocol=PLAN,original=chain.original.SEALED,baseline=rank_pin,
                          signals=signal_id,scale=scale_hash,snapshot=ex.sources,rows=[market[t] for t in ordered])).stem
    return (ordered,scale_hash,signal_id),market_id


def signals(prepared):
    return scan(prepared)[0]


def _answered(market):
    source = chain.read(gate.OUTPUT,paired.model.GATE_REVIEW)
    require(source['protocol']==gate.PLAN and source['market']==paired.model.GATE_MARKET,'GATE71_ANSWERS')
    index = {(x['contract'],x['at'],x['side']):x for x in market['rows']}
    rows = []
    for known in source['cases']:
        key = known['key']
        comparable = (key[0],key[2])==('jm','15m')
        actual = known['lanes']['actual']['median']['action']
        equal = known['lanes']['equal']['median']['action']
        require(comparable==bool(known['history60_source']) and actual==equal,'ANSWERED_SCOPE_OR_VOLUME')
        point = index[key[1],key[4],key[-1]] if comparable else None
        if point is not None:
            require(point['source']==known['source']==known['history60_source'] and point['original']==actual
                    and point['upper']==known['upper'] and point['range_reason']==known['range_reason'],
                    'ANSWERED_SIGNAL_IDENTITY')
        projected = point['action'] if point is not None else actual
        rows.append(dict(key=key,names=known['names'],comparable=comparable,original=actual,action=projected,
                          source=known['source'],proof=point,answers=known['answers'],
                          answer_sources=known['answer_sources']))
    require(len(rows)==35 and sum(x['answers']['original']['equal'] is not None for x in rows)==32
            and sum(x['comparable'] for x in rows)==14,'ANSWERED_TOTALS')
    return rows


def _scores(rows):
    groups = {'all': rows, 'jm15': [x for x in rows if x['comparable']]}
    return {name:{f'{era}/{lane}/{policy}':Counter(
                    gate.grade(x[field],x['answers'][era][lane]) for x in items if x['answers'][era][lane] is not None)
                  for era in ('original','revised') for lane in ('actual','equal')
                  for policy,field in (('rank59','original'),('alignment','action'))}
            for name,items in groups.items()}


def review(market_id,output=OUTPUT):
    market = chain.read(output/'market',market_id)
    require((market['protocol'],market['original'],market['baseline'])==(PLAN,chain.original.SEALED,RANK)
            and len(market['rows'])==1379,'MARKET')
    rows = _answered(market)
    transitions = Counter((x['side'],x['original'],x['action']) for x in market['rows'])
    openings = Counter((x['side'],x['status']['30m'],x['status']['60m']) for x in market['rows']
                       if x['original'].startswith('OPEN_'))
    changed = [x for x in market['rows'] if x['original']!=x['action']]
    a16_source,a27_source = gate.rules.RAW_A,gate.rules.v.previous.subing_original_owner29.RULE_SHA
    rules = {label:dict(source=digest, original=gate.rules._line(digest,label))
             for label,digest in (('A16',a16_source),('A27',a27_source))}
    return e.store(output,dict(protocol=PLAN,market=market_id,signals=market['signals'],scale=market['scale'],
            actions=[(*k,n) for k,n in sorted(transitions.items())],
            opening_slopes=[(*k,n) for k,n in sorted(openings.items())],changed=changed,rules=rules,
            answered=rows,scores=_scores(rows),independent_score=None))


def study(output=OUTPUT):
    _, market_id = scan(gate.h.prepare(market_only=True),output)
    return review(market_id,output)


if __name__ == '__main__':
    print(study())
