"""Candidate-only majority of three fixed market geometry rules."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_rank59 as rank59
from scripts.research import subing_original_gate71 as gate
from scripts.research import subing_original_noise92 as rms92
from scripts.research import subing_original_rank96 as rank96


io, local, at = rms92.io, rms92.local, rms92.at
OUTPUT = local.ROOT/'output/subing-original-98/vote'
PLAN = '9e7b24468efc646b1576ea7783a8a43783fccc41cc96503cddea88840381061e'
POLICY = 'candidate98_three_geometry_votes_v1'
GATE71 = '9b1d0257aadadb3aec05761ba17961f2caa3a1de5b4d36e8cbbb6b6c6458ac50'
INPUT92 = '8e622d37338dc07ea9643d4f3b36eac5f8898beb4bf9c7f8312fa879c630b961'
INPUT96 = '62c4f4fc38b2427a8e3f7d4df6a2246a92da4cda30d61893311616d06cd69629'
MODELS = ('rank59', 'rms92', 'rank96')
DECISIONS = ('NEAR', 'FAR', 'UNPROVEN')
INPUTS = dict(rank59=GATE71,rms92=INPUT92,rank96=INPUT96,market90=rms92.SIGNALS,cases=rms92.CASES)


def check(ok, reason):
    if not ok:
        raise ValueError('VOTE98_'+reason)


def protocol():
    raw = (local.ROOT/'docs/research/subing-original-vote98.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN, 'PLAN')


def decide(votes):
    check(votes.keys()==set(MODELS) and all(v in DECISIONS for v in votes.values()), 'VOTES')
    tally = Counter(votes.values())
    return next((v for v in DECISIONS[:2] if tally[v]>=2), 'UNPROVEN')


def _input_pair():
    rms = io.read(rms92.OUTPUT/'inputs',INPUT92)
    signed = io.read(rank96.OUTPUT/'inputs',INPUT96)
    check(all((r['archive'],r['signals'])==(rms92.CASES,rms92.SIGNALS) for r in (rms,signed))
          and (rms['protocol'],rms['policy'],signed['protocol'],signed['policy'])==
          (rms92.PLAN,rms92.POLICY,rank96.PLAN,rank96.POLICY)
          and all(len(r['market'])==2555 and len(r['cases'])==54 for r in (rms,signed)), 'INPUT_SCOPE')
    return rms,signed


class Tape:
    def __init__(self,bars,contract,frequency):
        self.bars = bars
        self.index = rms92.index(bars)
        self.median = rank59.RankTape(bars,contract=contract,frequency=frequency)
        self.signed = rank96.Prefix(bars,contract,frequency)

    def votes(self,target,old_rms,old_signed,*,truncate):
        stamp = at(target['at'])
        known = at(target['confirmed_at'])
        i = self.index[stamp]
        cross = dict(physical_contract=target['contract'],frequency=target['frequency'],
                     direction=target['side'],bar_end=stamp,confirmed_at=known,
                     source=target['source'],height=target['height'])
        check(i>0 and stamp.utcoffset() is not None and known.utcoffset() is not None
              and stamp<known and at(self.bars[i-1]['confirmed_at'])<stamp,'LOCAL_CLOCK')
        median = self.median.evaluate(cross,as_of=known)
        rms = rms92.bind(self.bars,i,target)
        signed = self.signed.bind(target,truncate=truncate)
        check(median['previous_source']==target['previous_source']
              and median['target_source']==target['source'] and median['known_at']==known
              and median['height']==D(target['height']) and _wire(rms)==old_rms
              and _wire(signed)==old_signed and at(rms['last'])<stamp
              and all(last is None or last<stamp for last in (median['last_reference'],signed['last'])),
              'CAUSAL_PARITY')
        if truncate:
            prefix = rank59.RankTape(self.bars[:i+1],contract=target['contract'],frequency=target['frequency'])
            check(prefix.evaluate(cross,as_of=known)==median,'MEDIAN_PREFIX')
        votes = dict(zip(MODELS,(x['verdict'] for x in (median,rms,signed)),strict=True))
        volume,previous = (D(self.bars[j]['volume']) for j in (i,i-1))
        check(volume>=0 and previous>=0,'VOLUME')
        for key,value in (('volume',volume),('previous_volume',previous),('close',D(self.bars[i]['close']))):
            check(key not in target or D(target[key])==value,'OHLCV')
        return dict(at=stamp,confirmed_at=known,source=target['source'],contract=target['contract'],
                    side=target['side'],height=D(target['height']),verdict=decide(votes),votes=votes,
                    day=target['day'],previous_source=target['previous_source'],volume=volume,previous_volume=previous,
                    close=D(self.bars[i]['close']),
                    scale_source=payload_hash((POLICY,median['source'],rms,signed))),median


def _market_rows(rows):
    result = {}
    for row in rows:
        stamp,known = at(row['at']),at(row['confirmed_at'])
        check(stamp.utcoffset() is not None and known.utcoffset() is not None and stamp<known
              and stamp not in result and row['source'] and row['side'] in ('LONG','SHORT')
              and row['day']<='2026-03-31' and row['verdict']==decide(row['votes']), 'MARKET_IDENTITY')
        result[stamp] = dict(row,at=stamp,confirmed_at=known,height=D(row['height']),
                             volume=D(row['volume']),previous_volume=D(row['previous_volume']),close=D(row['close']))
    check(len(result)==1379 and list(result)==sorted(result) and
          len({r['source'] for r in result.values()})==1379,'MARKET_TOTAL')
    return result


def _identity(row):
    return row['contract'],row['at']


def market(prepared=None):
    """Return all frozen-window JM15 crossings, with timezone-aware decision keys."""
    protocol()
    rms,signed = _input_pair()
    old = [r for r in rms['market'] if r['frequency']=='15m']
    newer = [r for r in signed['market'] if r['frequency']=='15m']
    dominance = {_identity(r):r for r in newer}
    ref = io.read(gate.OUTPUT/'market',GATE71)
    comparison = {_identity(r):r for r in ref['rows']}
    check(ref['protocol']==gate.PLAN and ref['median_policy']==rank59.POLICY
          and len(old)==len(newer)==len(dominance)==len(comparison)==1379
          and dominance.keys()==comparison.keys()=={_identity(r) for r in old},'JM15_INPUTS')
    if prepared is None:
        prepared = rms92.periods.chain.h.prepare(market_only=True)
    execution,parts,_ = prepared
    check(execution.sources==ref['snapshot'] and
          payload_hash({c:evidence.identity for c,evidence in parts.items()})==ref['archives'],'PHYSICAL_INPUTS')
    grouped = defaultdict(list)
    for row in old:
        grouped[row['contract']].append(row)
    output = []
    for contract,rows in grouped.items():
        reader = Tape(parts[contract].data['15m'],contract,'15m')
        for i,row in enumerate(rows):
            saved = dominance[_identity(row)]
            diff = ('decision','conditional')
            check({k:v for k,v in row.items() if k not in diff} ==
                  {k:v for k,v in saved.items() if k!='decision'} and row['intent'] is None,'PHYSICAL_TARGET')
            vote,median = reader.votes(row,row['decision'],saved['decision'],truncate=i in (0,len(rows)//2,len(rows)-1))
            baseline = comparison[_identity(row)]
            check(median['source']==baseline['scale']['source'] and vote['source']==baseline['source']
                  and vote['confirmed_at']==at(baseline['known']) and vote['day']==baseline['day']
                  and execution.rank1_by_day[date.fromisoformat(vote['day'])]==contract,'RANK59_PARITY')
            output.append(dict(vote,gap=row['gap'],range_reason=row['range_reason']))
    return _market_rows(sorted(output,key=lambda r:r['at']))


def seal_market(prepared=None):
    rows = market(prepared)
    return io.store(OUTPUT/'market',dict(protocol=PLAN,policy=POLICY,inputs=INPUTS,rows=list(rows.values()))).stem


def load_market(pin):
    report = io.read(OUTPUT/'market',pin)
    check((report['protocol'],report['policy'],report['inputs'])==(PLAN,POLICY,INPUTS),'MARKET_SEAL')
    return _market_rows(report['rows'])


def cases():
    rms,signed = _input_pair()
    base = io.read(local.OUTPUT/'market',rms92.CASES)
    keys = [tuple(r['key']) for r in base['rows']]
    other = [{tuple(r['key']):r for r in report['cases']} for report in (rms,signed)]
    check(base['protocol']==local.PLAN and base['features']==local.FEATURES74
          and len(keys)==len(set(keys))==54 and all(k[3]<='2026-03-31' for k in keys)
          and all(d.keys()==set(keys) for d in other),'CASES')
    catalog = rank59.transfer._features_catalog(keys)
    tape, rows = {}, []
    for frozen,key in zip(base['rows'],keys,strict=True):
        _,contract,f,day,stamp,side = key
        pin = frozen['market']
        identity = pin,contract,f
        if identity not in tape:
            bars, = (b for sha,b in catalog[key[:3]] if sha==pin)
            tape[identity] = Tape(bars,contract,f)
        ref = frozen['decision']
        target = dict(at=stamp,contract=contract,frequency=f,day=day,side=side,height=ref['height'],
                      source=frozen['source'],previous_source=ref['previous_source'],confirmed_at=ref['known_at'])
        vote,median = tape[identity].votes(target,other[0][key]['decision'],other[1][key]['decision'],truncate=True)
        check(median['source']==frozen['rank59_source'] and median['ratio']==frozen['rank59_ratio']
              and median['verdict']==frozen['rank59'],'CASE_MEDIAN')
        rows.append(dict(vote,key=key,market=pin))
    return rows


def seal_cases():
    protocol()
    return io.store(OUTPUT/'cases',dict(protocol=PLAN,policy=POLICY,inputs=INPUTS,rows=cases())).stem


def _score(rows):
    result = {}
    for model in ('vote',*MODELS):
        states = Counter((r['human'],r['verdict'] if model=='vote' else r['votes'][model]) for r in rows)
        result[model] = dict(n=len(rows),correct=sum(n for (human,vote),n in states.items() if human==vote),
                             errors=sum(n for (human,vote),n in states.items() if human!=vote and vote!='UNPROVEN'),
                             unproven=sum(n for (_,vote),n in states.items() if vote=='UNPROVEN'),
                             matrix=[(*k,n) for k,n in sorted(states.items())])
    return result


def _quantity(r):
    v,p = D(r['volume']),D(r['previous_volume'])
    return 'SHRINK' if v<p else 'EXPAND' if v>p else 'EQUAL'


def review(market_pin,cases_pin):
    market_rows = load_market(market_pin)
    frozen = io.read(OUTPUT/'cases',cases_pin)
    check((frozen['protocol'],frozen['policy'],frozen['inputs'])==(PLAN,POLICY,INPUTS),'CASE_SEAL')
    bank = io.read(io.bounds57.OUTPUT,io.ANSWER57)
    labels = {tuple(r['key']):r for r in bank['cases']}
    check(bank['protocol']==io.bounds57.PLAN and len(labels)==len(frozen['rows'])==54 and
          labels.keys()=={tuple(r['key']) for r in frozen['rows']},'ANSWER_SCOPE')
    rows = []
    for row in frozen['rows']:
        label = labels[tuple(row['key'])]
        check(row['verdict']==decide(row['votes']) and label['human'] in DECISIONS[:2],'LABEL')
        rows.append(dict(row,human=label['human'],case_ids=label['case_ids'],rank59=row['votes']['rank59'],
                         decision=dict(reason=POLICY),volume_class=_quantity(row)))
    jm = [r for r in rows if (r['key'][0],r['key'][2])==('jm','15m')]
    actions = local._actions(rows)
    for row in actions['rows']:
        row['vote'] = row.pop('local')
    for cohort in actions['reports'].values():
        for era in cohort.values():
            for bucket in era.values():
                bucket['counts']['vote'] = bucket['counts'].pop('local')
    ready = [r for r in market_rows.values() if r['gap']=='D3']
    check(len(ready)==518,'P17_ELIGIBLE_SCOPE')
    return io.store(OUTPUT,dict(protocol=PLAN,policy=POLICY,market=market_pin,cases=cases_pin,
                                labels=io.ANSWER57,rows=rows,stats={'all':_score(rows),'jm15':_score(jm)},
                                volume={k:_score([r for r in rows if r['volume_class']==k])
                                        for k in ('SHRINK','EQUAL','EXPAND')},
                                market_counts=[(*k,n) for k,n in sorted(Counter(
                                    (r['side'],r['gap'],r['verdict']) for r in market_rows.values()).items())],
                                entry_changes=[(*k,n) for k,n in sorted(Counter(
                                    (r['side'],r['votes']['rank59'],r['verdict']) for r in ready
                                    if (r['votes']['rank59']=='NEAR')!=(r['verdict']=='NEAR')).items())],
                                actions=actions,independent_score=None)).stem


if __name__=='__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market-only',action='store_true')
    parser.add_argument('--market-pin')
    args = parser.parse_args()
    pin = args.market_pin or seal_market()
    print(pin,flush=True)
    if not args.market_only:
        cases_pin = seal_cases()
        print(cases_pin,flush=True)
        print(review(pin,cases_pin),flush=True)
