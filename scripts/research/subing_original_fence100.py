"""Candidate-only causal upper fence on absolute MACD crossing distance."""
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from statistics import median

from scripts.research import subing_original_misses99 as history
from scripts.research import subing_original_replay98 as prior

vote, rank, io = history.vote, history.rank59, history.io
ref, base, chain = prior.ref, prior.base, prior.chain
OUTPUT = chain.ROOT/'output/subing-original-100/fence'
PLAN = 'aa572edb954c08b437b6f6fd38dd2eda1ad139e13ac4355930519392ceb9a5a8'
POLICY = 'subing_candidate100_physical_cross_tukey_upper_v1'
ARM = 'candidate_fence100'
VERSION = 'subing_candidate100_fence_account_v1'


def check(ok, code):
    if not ok:
        raise ValueError('FENCE100_'+code)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-original-fence100.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN, 'PLAN')
    vote.protocol()
    prior.protocol()


class Replay(base.Replay):
    runs = ((ARM,1),(ARM,2))
    directory = OUTPUT
    protocol = PLAN
    version = VERSION
    probes = {ARM:POLICY}


def fence(height, values):
    xs = sorted(abs(F(v)) for v in values)
    n = len(xs)//2
    if len(xs)<rank.MINIMUM:
        return dict(verdict='UNPROVEN',reason='INSUFFICIENT_HISTORY')
    lower, upper = median(xs[:n]), median(xs[-n:])
    bound = upper + F(3,2)*(upper-lower)
    outcome = 'UNPROVEN' if upper==lower else 'NEAR' if abs(F(height))<=bound else 'FAR'
    return dict(verdict=outcome,reason='FENCE100_'+outcome,q1=str(lower),q3=str(upper),limit=str(bound))


def decide(tape, cross):
    control = tape.evaluate(cross)
    stamp = control['bar_end']
    check(control['previous_source'] and stamp < control['known_at'], 'CLOCK_OR_SOURCE')
    vote.gate.verify_scale(tape, ref.wire(cross), control)
    part, event = tape.targets[stamp]
    refs = [r['height'] for r in tape.crosses[part] if r['at']<stamp]
    proof = dict(fence(event['height'],refs), at=stamp,known_at=event['known_at'],target_source=event['source'],
                 previous_source=event['previous_source'],count=len(refs),last_reference=control['last_reference'],
                 height=event['height'],rank59=control['verdict'],baseline=control['source'])
    return dict(proof,source=ref.digest((POLICY,proof)))


def seal_cases():
    protocol()
    frozen = io.read(vote.OUTPUT/'cases',history.CASES98)
    keys = [tuple(r['key']) for r in frozen['rows']]
    check(frozen['protocol']==vote.PLAN and len(set(keys))==len(keys)==54
          and all(key[3]<='2026-03-31' for key in keys),'CASES')
    catalog = rank.transfer._features_catalog(keys)
    cache, rows = {}, []
    for row,key in zip(frozen['rows'],keys,strict=True):
        _,contract,f,day,stamp,side = key
        identity = row['market'],contract,f
        if identity not in cache:
            bars, = (b for pin,b in catalog[key[:3]] if pin==row['market'])
            cache[identity] = bars,rank.RankTape(bars,contract=contract,frequency=f)
        bars,tape = cache[identity]
        cross = dict(physical_contract=contract,frequency=f,direction=side,bar_end=stamp,
                     confirmed_at=row['confirmed_at'],height=row['height'],source=row['source'])
        scale = decide(tape,cross)
        clip = [b for b in bars if ref.at(b['bar_end'])<=ref.at(stamp)]
        check(scale==decide(rank.RankTape(clip,contract=contract,frequency=f),cross)
              and scale['rank59']==row['votes']['rank59'] and scale['previous_source']==row['previous_source']
              and str(clip[-1]['trading_day'])==day, 'CASE_PREFIX')
        rows.append(dict(key=key,source=row['source'],market=row['market'],decision=scale,
                         rank59=scale['rank59'],verdict=scale['verdict']))
    return ref.store(OUTPUT/'cases',dict(protocol=PLAN,inputs=history.CASES98,rows=rows)).stem


def inputs(q):
    protocol()
    strict,_,_ = base.signal_inputs(q,chain.STRICT)
    records = vote.load_market(history.MARKET98)
    rows, proofs = {}, {}
    for contract,part in q[1].items():
        tape = chain.base.entry.Tape(part.item)
        estimator = rank.RankTape(tape.rows['15m'],contract=contract,frequency='15m')
        for cross in part.item['crossings']['15m']:
            stamp = ref.at(cross['bar_end'])
            original, old = strict[stamp], records[stamp]
            scale = decide(estimator,cross)
            check(stamp not in rows and scale['target_source']==old['source']==original['source']
                  and scale['height']==old['height'] and scale['rank59']==old['votes']['rank59']
                  and scale['known_at']==old['confirmed_at'] and contract==old['contract'], 'CONTROL')
            row = chain.h.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
            chain.bind_gate(original,row,original['day'])
            check(row['action'].startswith('OPEN_')==(original['gap']=='D3' and scale['verdict']=='NEAR'),'GATE')
            rows[stamp] = row
            proofs[stamp] = scale
    check(len(rows)==1379 and strict.keys()==rows.keys()==records.keys(), 'MARKET_SCOPE')
    rows = dict(sorted(rows.items()))
    market = ref.store(OUTPUT/'market',dict(protocol=PLAN,control=history.MARKET98,
                      rows=[proofs[s] for s in rows])).stem
    scale = ref.digest([r['scale_source'] for r in rows.values()])
    pin = ref.store(OUTPUT/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                    geometry=POLICY,scale=scale,rows=list(rows.values()))).stem
    return (rows,scale,pin),market


CASES = 'bdc6c7bafedf17ab13647e06e9aacfbacd891f06e49b8267117c355513a7ffca'
SIGNALS = '9f8a2fd876c63ae33eb60831ab770d9d5e791bd0c75cfd06279fc52b9170b310'
MARKET = '54b451222b418d5eb25a05f8f9c3f8c3bd4ee9213e9cf30eb51d157bb9bb0a7f'


def score(rows, field):
    counts = Counter((r['human'],r[field]) for r in rows)
    recalls = {}
    for side in ('NEAR','FAR'):
        total = sum(n for (actual,_),n in counts.items() if actual==side)
        recalls[side] = F(counts[side,side], total) if total else None
    return dict(n=len(rows), correct=sum(n for (a,b),n in counts.items() if a==b),
                unproven=sum(n for (_,b),n in counts.items() if b=='UNPROVEN'),
                recall={k:str(v) if v is not None else None for k,v in recalls.items()},
                balanced=str(sum(recalls.values())/2) if None not in recalls.values() else None,
                matrix=[(*k,n) for k,n in sorted(counts.items())])


def review():
    protocol()
    frozen = ref.read(OUTPUT/'cases',CASES)
    market = ref.read(OUTPUT/'market',MARKET)
    signals = ref.read(OUTPUT/'signals',SIGNALS)
    check(all(d['protocol']==PLAN for d in (frozen,market,signals)) and frozen['inputs']==history.CASES98
          and market['control']==history.MARKET98 and signals['arm']==ARM and signals['geometry']==POLICY,
          'SEALS')
    for r,s in zip(market['rows'],signals['rows'],strict=True):
        check((r['source'],r['target_source'],r['at'],r['verdict'])==
              (s['scale_source'],s['source'],s['at'],s['geometry']), 'SIGNAL_BINDING')
    bank = io.read(io.bounds57.OUTPUT,io.ANSWER57)
    labels = {tuple(r['key']):r for r in bank['cases']}
    check(bank['protocol']==io.bounds57.PLAN and len(labels)==len(frozen['rows'])==54
          and labels.keys()=={tuple(r['key']) for r in frozen['rows']},'ANSWER_SCOPE')
    rows = []
    for r in frozen['rows']:
        label = labels[tuple(r['key'])]
        check(label['human'] in ('NEAR','FAR'),'ANSWER')
        rows.append(dict(r,case_ids=label['case_ids'],human=label['human'],all_near='NEAR'))
    jm = [r for r in rows if (r['key'][0],r['key'][2])==('jm','15m')]
    scores = {group:{method:score(sample,method) for method in ('verdict','rank59','all_near')}
              for group,sample in (('all',rows),('jm15',jm))}
    actions = vote.local._actions(rows)
    for r in actions['rows']:
        r['fence'] = r.pop('local')
    for cohort in actions['reports'].values():
        for era in cohort.values():
            for bucket in era.values():
                bucket['counts']['fence'] = bucket['counts'].pop('local')
    return ref.store(OUTPUT/'review', dict(protocol=PLAN,cases=CASES,market=MARKET,signals=SIGNALS,
                     labels=io.ANSWER57,rows=rows,scores=scores,actions=actions,independent_score=None)).stem


PINS = {1:'570e406cc64f9d83ed0131815eeebb4b71853e7eab4f861ba7b65482f60505c9',
        2:'27a9db4ef5d305e0c293d1b4e28c49fb6001742cd3771359dee00539cd9dba81'}


def audit(q, bundle, market_pin):
    check(market_pin==MARKET and bundle[2]==SIGNALS, 'INPUT_DRIFT')
    evidence = ref.read(OUTPUT/'market',MARKET)['rows']
    records = vote.load_market(history.MARKET98)
    for (stamp,r),e in zip(records.items(),evidence,strict=True):
        check(stamp==ref.at(e['at']) and r['source']==e['target_source'] and
              r['votes']['rank59']==e['rank59'],'MARKET_PAIR')
        r['verdict'] = e['verdict']
    books = {(name,t):ref.read(root/'accounts',pins[t]) for name,root,pins in
             (('rank59',ref.OUTPUT,ref.PINS),('fence',OUTPUT,PINS)) for t in PINS}
    check(len({r['run_id'] for r in books.values()})==4,'RUN_ID')
    terms = prior.latest.concentration._market(books.values())
    market = chain.grid.retry.Market(q[0])
    summary, panels, recovery, changes = {}, {}, {}, {}
    for (name,t),book in books.items():
        baseline = books['rank59',t]
        prior.check_inputs(book, records, name, baseline, t, version=VERSION)
        check(book['signal_decisions']==books[name,1]['signal_decisions'],'COST_CHANGED_DECISION')
        rounds, amounts = prior.latest.concentration._account(book,terms)
        net = D(book['settled_net'])
        panels[name,t] = prior.pair.panel(book,rounds)
        quarters = prior.latest.blocks.changes(book['daily'],net)
        summary.setdefault(name,{})[t] = dict(run=book['run_id'],requests=len(book['attempts']),
            outcomes=Counter(r['status'] for r in book['attempts']), rounds=len(rounds),net=net,
            ending=book['ending_lots'],pending=book['pending_orders'],quarterly=quarters,
            positive_quarters=sum(x>0 for x in quarters),ex_best=net-max([D(0),*(r.net for r in rounds)]),
            floating=sum((r.floating for r in rounds),D(0)),**amounts)
        if name=='fence':
            check(book['protocol']==PLAN and book['proof']==SIGNALS and book['arm']==ARM
                  and book['signal_decisions']==ref.wire(list(bundle[0].values())) and
                  book['scale']==bundle[1], 'ACCOUNT_SIGNAL')
            check(not panels['rank59',t].keys()-panels[name,t].keys(),'NOT_NESTED_IN_SAMPLE')
            recovery[t] = base.continuous(q,market,chain.PROBE,t,baseline,book)
            recovery[t]['account'] = PINS[t]
            delta = prior.compare(panels['rank59',t],panels[name,t])
            for item in [delta,*delta['records']]:
                item['fence'] = item.pop('vote')
            changes[t] = delta
    return ref.store(OUTPUT,dict(protocol=PLAN,policy=POLICY,accounts=dict(rank59=ref.PINS,fence=PINS),
                     signals=SIGNALS,market=MARKET,summary=summary,verification=recovery,changes=changes))


def study(*,rerun=False):
    check(seal_cases()==CASES,'CASE_DRIFT')
    q = chain.h.prepare(market_only=True)
    bundle,market_pin = inputs(q)
    check(market_pin==MARKET and bundle[2]==SIGNALS,'SIGNAL_DRIFT')
    print('review', review(), flush=True)
    if rerun:
        for t,pin in PINS.items():
            check(prior.build_candidate(Replay,ARM,q,t,bundle)==pin, 'RERUN')
    return audit(q,bundle,market_pin)


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(rerun=parser.parse_args().rerun))
