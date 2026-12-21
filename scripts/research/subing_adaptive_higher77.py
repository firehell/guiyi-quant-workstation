"""Same-clock JM15/JM60 market check. No ledger read or trade simulation."""
from bisect import bisect_right
from collections import defaultdict
from hashlib import sha256

from scripts.research import subing_adaptive_manager77 as m
from scripts.research import subing_original_gate71 as gate

AT, overlap = m.AT, m.overlap
FREQ = '60m'
PIN = '1d7f28aea8eda0f5fc2ebd43dbfa634e993684a686229aa54c0b6ae9d4b5a968'


def alignment(tape,model,raw,ends):
    at = AT(raw['bar_end'])
    m.check(raw['direction']=='SHORT' and raw['frequency']==FREQ,'SCOPE60')
    facts,adjacent,opening,witnesses = proof = gate.inputs(tape,raw)
    m.check(proof==gate.inputs(gate.cropped(tape,raw),raw),'GATE_PREFIX60')
    discipline = overlap.short30.opening(tape,raw,ends)
    scale = model.evaluate(raw,as_of=facts.market.confirmed_at)
    gate.verify_scale(model,raw,scale)
    prefix = tape.rows[FREQ][:bisect_right(tape.ends[FREQ],at)]
    truncated = gate.h.rank.RankTape(prefix,contract=tape.contract,frequency=FREQ)
    m.check(scale==truncated.evaluate(raw,as_of=facts.market.confirmed_at),'RANK_PREFIX60')
    choices = gate.lanes(facts,adjacent,opening,scale)
    actual = choices['actual']
    if actual['median']['action']=='OPEN_SHORT':
        prior = witnesses.get('1d')
        m.check(facts.market.slope<0 and prior and prior['known']<at and prior['close_minus_average']<0
                and scale['verdict']=='NEAR' and discipline['reason']==overlap.short30.P17,'SHORT60')
    return dict(choices=choices,prior=witnesses.get('1d'),slope=facts.market.slope,opening=discipline,scale=scale)


def study(prepared=None):
    m.protocol()
    if prepared is None:
        prepared = m.chain.h.prepare(market_only=True)
    _,physical,_ = prepared
    expected = overlap.scope._coverage(prepared)
    m.check(m.digest({k:p.identity for k,p in physical.items()})==overlap.scope.PHYSICAL,'PHYSICAL60')
    signals = m.bundle()[0]
    seen,rows,count = set(),[],0
    for contract,part in sorted(physical.items()):
        overlap.scope._rows(part,contract,expected)
        tape = gate.e.Tape(part.item)
        model = gate.h.rank.RankTape(tape.rows[FREQ],contract=contract,frequency=FREQ)
        owned = {AT(b['bar_end']) for b in tape.rows[FREQ] if b['phase']=='OWNED'}
        index = {f:{AT(r['bar_end']):r for r in crosses} for f,crosses in part.item['crossings'].items()}
        m.check(all(len(index[f])==len(raw) for f,raw in part.item['crossings'].items())
                and index[FREQ].keys()==(model.targets.keys() & owned),'SET60')
        count += len(index[FREQ])
        days = defaultdict(list)
        for end,day in expected[contract,'15m']:
            days[day].append(end)
        for at,left in sorted(index['15m'].items()):
            signal = signals[at]
            m.check(at not in seen and (signal['source'],signal['side'],signal['contract'])==
                    (left['source'],left['direction'],contract),'SOURCE15')
            seen.add(at)
            right = index[FREQ].get(at)
            if not right:
                continue
            _,known,day = overlap.raw_identity(left,contract,'15m',at)
            m.check(overlap.raw_identity(right,contract,FREQ,at)==(at,known,day)==
                    (at,signal['confirmed_at'],day),'CLOCK60')
            context = []
            for f in ('30m','1d'):
                event = index[f].get(at)
                if event:
                    m.check(overlap.raw_identity(event,contract,f,at)==(at,known,day),'CONTEXT60')
                    context.append((f,event['direction'],event['source']))
            evidence = None
            if left['direction']==right['direction']=='SHORT':
                evidence = alignment(tape,model,right,days[day])
            both = (signal['action']=='OPEN_SHORT' and evidence is not None and
                    evidence['choices']['actual']['median']['action']=='OPEN_SHORT')
            rows.append(dict(contract=contract,at=at,known=known,day=day,lower=left['direction'],
                             upper=right['direction'],lower_action=signal['action'],source=right['source'],
                             others=context,evidence=evidence,both_short=both))
    m.check(seen==signals.keys() and len(seen)==1379,'CENSUS60')
    plan = (m.chain.ROOT/'docs/research/subing-adaptive-manager77.md').read_bytes()
    note = plan.split('### 追加市场核对约定'.encode(),1)[1].split(b'\n### ',1)[0].strip()
    return m.store(m.OUTPUT/'higher',dict(protocol=sha256(note).hexdigest(),market=m.MARKET,
                   rule=gate.PLAN,lower=len(seen),upper=count,rows=sorted(rows,key=lambda r:r['at']))).stem


if __name__ == '__main__':
    m.check(study()==PIN,'HIGHER_EVIDENCE')
    print(PIN)
