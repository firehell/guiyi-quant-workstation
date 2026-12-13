"""Offline JM candidate. Compare votes and reconcile every actual simulated entry by identity."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_pair96 as pair
from scripts.research import subing_original_replay92 as rms

latest,ref = pair.replay,pair.ref
base,chain,quarter = latest.base,latest.chain,latest.quarter
OUTPUT = chain.ROOT/'output/subing-original-98/replay'
PLAN = 'f4aa3a08d66e0faa0b7ea62523d8d51025ab46962501c0bb7b78ac48ffccceca'
ARM = 'candidate_two_votes98'
VERSION = 'subing_candidate98_vote_accounts_v1'
GEOMETRY = 'subing_candidate98_rank59_rms92_signed96_two_of_three_v1'
METHODS = ('rank59','rms92','rank96')
DIRS = dict(rank59=ref,rms92=rms,rank96=latest)


def check(ok,why):
    if not ok:
        raise ValueError('REPLAY98_'+why)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-original-replay98.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    ref.protocol()
    latest.rank.protocol()


class Replay(base.Replay):
    runs = ((ARM,1),(ARM,2))
    directory = OUTPUT
    protocol = PLAN
    version = VERSION
    probes = {ARM:GEOMETRY}


def market_archive(method,pin):
    data = method.io.read(method.OUTPUT/'inputs',pin)
    check((data['protocol'],data['policy'],data['signals'])==
          (method.PLAN,method.POLICY,rms.noise.SIGNALS),'ARCHIVE')
    rows = [r for r in data['market'] if r['frequency']=='15m']
    index = {ref.at(r['at']):r for r in rows}
    check(len(rows)==len(index)==1379,'DUPLICATE')
    return index


def bind(strict,first,second,third):
    """Independent reconstruction from the earlier market receipts, without any book."""
    stamp,known = strict['at'],strict['confirmed_at']
    check(stamp<known and first['bar_end']==stamp and first['known_at']==known
          and first['target_source']==strict['source'] and first['contract']==strict['contract']
          and first['direction']==strict['side'] and first['frequency']=='15m'
          and first['height']==D(strict['height']),'RANK')
    for row in (second,third):
        check(all(strict[k]==row[k] for k in ('source','contract','side','day','range_reason','gap'))
              and ref.at(row['at'])==stamp and ref.at(row['confirmed_at'])==known
              and D(row['height'])==D(strict['height'])==D(row['decision']['height']),'SAMPLE')
    tails = [first['last_reference'],*(ref.at(x['decision']['last']) if x['decision']['last'] else None
                                       for x in (second,third))]
    check(all(t is None or t<stamp for t in tails),'FUTURE')
    votes = dict(rank59=first['verdict'],rms92=second['decision']['verdict'],rank96=third['decision']['verdict'])
    check(set(votes.values())<={'NEAR','FAR','UNPROVEN'},'VOTES')
    check(all(v=='UNPROVEN' or t is not None for v,t in zip(votes.values(),tails,strict=True)),'MISSING')
    winners = [v for v in ('NEAR','FAR') if list(votes.values()).count(v)>=2]
    verdict = winners[0] if winners else 'UNPROVEN'
    proof = dict(at=stamp,confirmed_at=known,contract=strict['contract'],side=strict['side'],
                 source=strict['source'],height=D(strict['height']),votes=votes,verdict=verdict)
    # At least one median or rank witness is necessary. Its own count must meet the
    # original minimum; pooling bars from different methods would be incorrect.
    witness = first if verdict==first['verdict'] else third['decision']
    scale = dict(target_source=proof['source'],known_at=known,
                 source=ref.digest((GEOMETRY,proof,first['source'],second['decision'],third['decision'])),
                 count=witness['count'],last_reference=max((t for t in tails if t is not None),default=None),
                 verdict=verdict,reason='TWO_VOTES_98_'+verdict)
    return proof,scale


def reconstruct(q):
    protocol()
    strict,_,_ = base.signal_inputs(q,chain.STRICT)
    second = market_archive(rms.noise,rms.INPUT)
    third = market_archive(latest.rank,latest.INPUT)
    rows,proof = {},{}
    for contract,part in q[1].items():
        tape = chain.base.entry.Tape(part.item)
        estimator = chain.h.rank.RankTape(tape.rows['15m'],contract=contract,frequency='15m')
        for cross in part.item['crossings']['15m']:
            stamp = ref.at(cross['bar_end'])
            check(stamp not in rows,'REPEATED')
            original = strict[stamp]
            first = estimator.evaluate(cross)
            proof[stamp],scale = bind(original,first,second[stamp],third[stamp])
            row = chain.h.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
            chain.bind_gate(original,row,original['day'])
            check(row['action'].startswith('OPEN_')==
                  (original['gap']=='D3' and scale['verdict']=='NEAR'),'ADMISSION')
            rows[stamp] = row
    check(rows.keys()==strict.keys()==second.keys()==third.keys(),'SCOPE')
    return dict(sorted(rows.items())),dict(sorted(proof.items()))


MARKET = 'ece81cea73051eeac98af4354ff0686ec5bd0bdae96dfabcf19d0cc9fd589c30'


def inputs(q):
    rows,proof = reconstruct(q)
    check(ref.digest(list(proof.values()))==MARKET,'VOTE_DRIFT')
    scale = ref.digest([r['scale_source'] for r in rows.values()])
    signal_id = ref.store(OUTPUT/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                          geometry=GEOMETRY,scale=scale,rows=list(rows.values()))).stem
    return (rows,scale,signal_id),proof


def build(q,t,bundle):
    return build_candidate(Replay,ARM,q,t,bundle)


def build_candidate(cls,arm,q,t,bundle):
    """Share the frozen account path across separately identified geometry experiments."""
    run = cls(q,arm,t,bundle)
    run.mode = cls.version
    run.policy = ':'.join((cls.version,cls.protocol,quarter.POLICY,ref.prior.VERSION,ref.prior.PLAN,run.policy))
    ref.manager.install(run,candidate=arm)
    quarter.install(run,candidate=arm)
    report = chain.h.c.audited_report(run.drive())
    report.update(protocol=cls.protocol,proof=run.proof,management_policy=quarter.POLICY,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=t,
                  dif_overrides=run.dif_overrides,quarter_reviews=run.quarter_reviews)
    return ref.store(cls.directory/'accounts',report).stem


PINS = {1:'292d804f2e7c9b2cb2f7ca9a6bf3a7dd6e5e509826777e7b9882e2866c71b237',
        2:'3d9beda83fad9d37a3a95d7539f948deb9bac402f3040524ba3df62c8336403f'}
VOTES = 'f9a9beb3fb692df4b16131108bdc526106201d44145c182c996aa17630305da6'
SIGNALS = 'f2e4c8bd5eeaf5da1ac0991f70927c460a9bd7456a19894f5cf293d44d855e90'


def confirm(proof,independent):
    check(proof.keys()==independent.keys() and all(
        all(r[k]==independent[stamp][k] for k in r) for stamp,r in proof.items()),'INDEPENDENT_VOTES')


def compare(old,new):
    """Split the full-account difference without assigning hypothetical returns to rejected entries."""
    rows = []
    for k in sorted(old.keys()|new.keys(),key=lambda k:(k[2],k[:2])):
        group = 'SHARED' if k in old and k in new else 'REMOVED' if k in old else 'ADDED'
        a,b = old.get(k),new.get(k)
        if group=='SHARED' and a==b:
            continue
        rows.append(dict(identity=k,group=group,baseline=a,vote=b,delta=(b or D(0))-(a or D(0))))
    totals = {}
    for name in ('SHARED','REMOVED','ADDED'):
        subset = [r for r in rows if r['group']==name]
        totals[name] = dict(n=len(subset),net_delta=sum((r['delta'] for r in subset),D(0)))
    check(sum(r['net_delta'] for r in totals.values())==
          sum(x for x in new.values() if x is not None)-sum(x for x in old.values() if x is not None),'BRIDGE')
    return dict(baseline=len(old),vote=len(new),common=len(old.keys() & new.keys()),
                differing=totals,records=rows)


def check_inputs(book,votes,method,baseline,t,*,version=VERSION):
    check(book['mode']==(DIRS[method].VERSION if method in DIRS else version)
          and book['slippage_ticks']==t and D(book['fee_factor'])==1 and not book['withheld']
          and all(book[k]==baseline[k] for k in ('costs','terms','factors','discipline','management_policy','window'))
          and [(d['at'],d['day'],d['settlement']) for d in book['daily']]==
              [(d['at'],d['day'],d['settlement']) for d in baseline['daily']]
          and [(d['at'],d['previous'],d['current']) for d in book['switches']]==
              [(d['at'],d['previous'],d['current']) for d in baseline['switches']],'ACCOUNT')
    for r,a,b in zip(book['signal_decisions'],votes.values(),baseline['signal_decisions'],strict=True):
        decision = a['votes'][method] if method in DIRS else a['verdict']
        check(r['geometry']==decision and r['source']==a['source'] and ref.at(r['at'])==a['at']
              and ref.at(r['confirmed_at'])==a['confirmed_at'] and
              all(r[k]==b[k] for k in ('contract','side','source','at','confirmed_at','higher','range_reason',
                                       'range_exit','aligned','volume_ratio')),'UNCHANGED_FACTS')
    check(book['signals']==ref.digest(book['signal_decisions']),'TIMELINE')
    openings = (r for r in book['signal_decisions'] if r['action'].startswith('OPEN_'))
    for r,apply,review in zip(openings,book['attempts'],book['preflight'],strict=True):
        check(r['geometry']=='NEAR' and r['range_reason']==base.discipline.P17 and
              r['action']=='OPEN_'+r['side'] and all(r[k]==apply[k]==review[k] for k in ('contract','at','side'))
              and r['confirmed_at']==apply['known_at']==review['known_at']
              and r['evidence']==apply['evidence'],'APPLICATION')


def audit(q,bundle,votes):
    from scripts.research import subing_original_vote98 as independent
    confirm(votes,independent.load_market(VOTES))
    check(bundle[2]==SIGNALS,'PROOF')
    ids = {name:module.PINS for name,module in DIRS.items()} | {'vote':PINS}
    books = {(name,t):ref.read((DIRS[name].OUTPUT if name in DIRS else OUTPUT)/'accounts',pin)
             for name,pins in ids.items() for t,pin in pins.items()}
    check(len({b['run_id'] for b in books.values()})==len(books)==8,'RUN_ALIAS')
    terms = latest.concentration._market(books.values())
    market = chain.grid.retry.Market(q[0])
    panels,summary,receipts = {},{},{}
    for (name,t),book in books.items():
        old = books['rank59',t]
        check_inputs(book,votes,name,old,t)
        check(book['signal_decisions']==books[name,1]['signal_decisions'],'COST_AFFECTED_SIGNAL')
        rounds,measures = latest.concentration._account(book,terms)
        panels[name,t] = pair.panel(book,rounds)
        net = D(book['settled_net'])
        by_quarter = latest.blocks.changes(book['daily'],net)
        summary.setdefault(name,{})[t] = dict(run=book['run_id'],requests=len(book['attempts']),
            outcomes=Counter(a['status'] for a in book['attempts']),rounds=len(rounds),net=net,
            ending=book['ending_lots'],pending=book['pending_orders'],quarterly=by_quarter,
            positive_quarters=sum(v>0 for v in by_quarter),ex_best=net-max([D(0),*(r.net for r in rounds)]),
            floating=sum((r.floating for r in rounds),D(0)),**measures)
        if name=='vote':
            check(book['protocol']==PLAN and book['arm']==ARM and book['proof']==SIGNALS
                  and book['scale']==bundle[1] and book['signal_decisions']==ref.wire(list(bundle[0].values())),
                  'DELIVERY')
            validation = base.continuous(q,market,chain.PROBE,t,old,book)
            validation['account'] = PINS[t]
            receipts[t] = validation
    changes = {name:{t:compare(panels[name,t],panels['vote',t]) for t in PINS} for name in METHODS}
    return ref.store(OUTPUT,dict(protocol=PLAN,rule=GEOMETRY,version=VERSION,votes=VOTES,market=MARKET,
                     signal=SIGNALS,accounts=ids,summary=summary,verification=receipts,changes=changes))


def study(*,rerun=False):
    q = chain.h.prepare(market_only=True)
    bundle,votes = inputs(q)
    if rerun:
        for t,pin in PINS.items():
            check(build(q,t,bundle)==pin,'RERUN')
    return audit(q,bundle,votes)


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(rerun=parser.parse_args().rerun))
