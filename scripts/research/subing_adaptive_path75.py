"""Paired JM research accounts: distinguish discarded entries from new entries."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_directions72 as previous
from scripts.research import subing_adaptive_contraction75 as wave

chain, AT = previous.chain, previous.AT
read, store, digest, wire = previous.read, previous.store, previous.digest, previous.wire
OUTPUT = chain.ROOT/'output/subing-adaptive-75/path'
PLAN = '660bb0487328cb6282dc21206b32619850d65f8b008521bbc369241eadaf73f3'
VERSION = 'subing_jm15_prior_wave_admission_v1'
ARMS = ('median', 'intersection', 'union', 'wave')
RANK = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
POLICIES = {k:digest((VERSION,PLAN,k,chain.h.rank.POLICY,wave.POLICY,wave.PLAN)) for k in ARMS[1:]}


def check(ok, why):
    if not ok:
        raise ValueError('PATH75_'+why)


def protocol():
    head, marker, _ = (chain.ROOT/'docs/research/subing-adaptive-path75.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN, 'PLAN')
    chain.check_plan()
    wave.check_plan()


def select(arm, old, new):
    """Pick a fully witnessed rule, keeping its own reason and data source."""
    previous.pick(old,new,())
    order = ('FAR','UNPROVEN','NEAR')
    left, right = (order.index(r['geometry']) for r in (old,new))
    if arm=='wave':
        return new
    if arm=='median':
        return old
    check(arm in ('intersection','union'), 'ARM')
    swap = right<left if arm=='intersection' else right>left
    return new if swap else old


def admissions(rows):
    return {t for t,x in rows.items() if x['action'].startswith('OPEN_')}


def freeze(prepared):
    protocol()
    rank,rank_scale,rank_pin = chain.signals(prepared,chain.PROBE)
    (new,new_scale,new_pin),market = wave.scan(prepared)
    check(rank_pin==RANK and list(rank)==list(new) and len(rank)==1379, 'SOURCE')
    inputs = dict(rank=rank_pin,wave=new_pin,market=market)
    old_set,new_set = admissions(rank),admissions(new)
    expected = {'intersection':old_set & new_set,'union':old_set | new_set,'wave':new_set}
    signals = {}
    for arm in ARMS[1:]:
        rows = {t:select(arm,rank[t],new[t]) for t in rank}
        check(admissions(rows)==expected[arm], 'REQUEST_SET')
        scale = new_scale if arm=='wave' else digest((arm,rank_scale,new_scale,[r['scale_source'] for r in rows.values()]))
        signals[arm] = store(OUTPUT/'signals',dict(protocol=PLAN,arm=arm,original=chain.original.SEALED,
                             geometry=POLICIES[arm],scale=scale,rows=list(rows.values()))).stem
    return store(OUTPUT/'design',dict(protocol=PLAN,inputs=inputs,signals=signals)).stem


class Replay(chain.Chain):
    runs = tuple((k,t) for k in POLICIES for t in previous.TICKS)
    probes = POLICIES
    directory = OUTPUT
    protocol = PLAN
    version = VERSION


def bundle(design,arm):
    check(arm in POLICIES and design['protocol']==PLAN and design['inputs']['rank']==RANK,'DESIGN')
    proof = design['signals'][arm]
    body = read(OUTPUT/'signals',proof)
    rows = {AT(r['at']):dict(r,at=AT(r['at']),confirmed_at=AT(r['confirmed_at'])) for r in body['rows']}
    check(len(rows)==len(body['rows'])==1379 and list(rows)==sorted(rows) and
          body['geometry']==POLICIES[arm] and body['arm']==arm and body['protocol']==PLAN,'SEAL')
    return rows,body['scale'],proof


def build(prepared,arm,ticks):
    protocol()
    run = Replay(prepared,arm,ticks,bundle(read(OUTPUT/'design',DESIGN),arm))
    body = chain.h.c.audited_report(run.drive())
    body.update(protocol=PLAN,design=DESIGN,proof=run.proof,management_policy=chain.management.POLICY,
                fee_factor=D(1),slippage_ticks=ticks)
    pin = store(OUTPUT/'accounts',body).stem
    print(arm,ticks,pin,body['settled_net'],len(body['closed']),flush=True)
    return pin


def load(arm,t,design,base=None):
    if arm=='median':
        pin = chain.PINS[chain.PROBE,t]
        book = read(chain.OUTPUT/'accounts',pin)
        chain.verify(chain.PROBE,t,book)
        check(book['proof']==RANK,'CONTROL')
        return pin,book
    pin = PINS[arm,t]
    book = read(OUTPUT/'accounts',pin)
    rows,scale,proof = bundle(design,arm)
    check(book['signals']==digest(book['signal_decisions']) and
          book['signal_decisions']==wire(list(rows.values())) and
          (book['proof'],book['scale'],book['arm'],book['protocol'],book['design'])==
          (proof,scale,arm,PLAN,DESIGN),'BIND')
    check(book['mode']=='confirmed71' and not book['withheld'] and
          all(book[k]==base[k] for k in ('window','terms','factors','management_policy','mode','lane',
               'costs','fee_factor','slippage_ticks','minute_count','switches')) and
          book['run_id']!=base['run_id'] and book['version'].startswith(VERSION+':'+PLAN+':'),'PARITY')
    return pin,book


def split(stats):
    names = dict(long='remove',short='add')
    effects = previous.effects(dict(zip(previous.SIDES,[stats[k] for k in ARMS],strict=True)))
    def renamed(v):
        return {names.get(k,k):x for k,x in v.items()}
    return {k:renamed(v) if k!='quarters' else [renamed(r) for r in v] for k,v in effects.items()}


def paired(prepared,ticks):
    protocol()
    design = read(OUTPUT/'design',DESIGN)
    market,minutes = chain.grid.retry.Market(prepared[0]),chain.pause.s57.Market(prepared[0])
    books,stats,pairs = {},{},{}
    base = None
    for arm in ARMS:
        pin,book = load(arm,ticks,design,base)
        if arm=='median':
            base = book
        result,paths = previous.audit(book,ticks,market,minutes)
        stats[arm] = dict(result,account=pin)
        books[arm] = book,paths
    for a,b in (('median','intersection'),('median','union'),('intersection','wave'),
                ('union','wave'),('median','wave')):
        pair = previous.compare(books[a],books[b],ticks,market,stats[a],stats[b])
        if (a,b)!=('median','wave'):
            impossible = 'ADDED' if b=='intersection' or a=='union' else 'REMOVED'
            check(not any(r['kind']==impossible for r in pair['rows']),'ORDER')
        pairs[a+'_'+b] = pair
    return store(OUTPUT/'paired',dict(protocol=PLAN,design=DESIGN,ticks=ticks,accounts=stats,
                                       changes=split(stats),pairs=pairs)).stem


DESIGN = 'e70623d98177805ee80eeebecc603bb2ce0eb6f16e6dd1d381550435282eecbc'
REVIEW = '1d34c7d7a5284eea70513724694767480fe419ee20e7c9fb07b5719c3c0c7a79'


def scores():
    """All answers stay outside the replay. Missing labels are never counted as waits."""
    source = read(wave.OUTPUT,REVIEW)
    check(source['market']==read(OUTPUT/'design',DESIGN)['inputs']['market'],'SCORE_MARKET')
    labels = source['actions']['rows']
    totals = {}
    for arm in ARMS:
        stats = {}
        geometry = Counter()
        for case in source['geometry']['rows']:
            old = dict(side=case['side'],geometry=case['baselines']['rank59'])
            new = dict(old,geometry=case['scale']['verdict'])
            geometry[case['human']+'_'+select(arm,old,new)['geometry']] += 1
        for era in ('original','revised'):
            for lane,n in (('actual',35),('equal',32)):
                grades,confusion = Counter(),Counter()
                for case in labels:
                    truth = case['answers'][era][lane]
                    if truth is None:
                        continue
                    old = dict(side=case['key'][-1],geometry=case['rank59'],action=case['rank59_actions'][lane])
                    result = case['lanes'][lane]['contrast']
                    new = dict(old,geometry=result['geometry'],action=result['action'])
                    check(old['geometry']!=new['geometry'] or old['action']==new['action'],'ACTION')
                    action = select(arm,old,new)['action']
                    grades[wave.gate.grade(action,truth)] += 1
                    kind = ('match' if action==truth else 'false_open' if action.startswith('OPEN_') else
                            'missed_open' if truth.startswith('OPEN_') else 'different_non_open')
                    confusion[kind] += 1
                check(sum(grades.values())==n and confusion['match']==grades['EXACT'],'SCORE')
                stats[era+'/'+lane] = dict(grades=grades,counts=confusion)
        totals[arm] = dict(geometry=geometry,actions=stats)
    return totals


def cost_bridge(pressure,low,high):
    """Match fill time, action and size within one entry anchor, not obligation identity."""
    terms = {}
    for k in ('matched_price','matched_fee','residual'):
        terms[k] = sum(D(g[k]) for g in pressure['groups'].values())
    check(sum(terms.values())==D(pressure['net'])==D(high['net'])-D(low['net']),'COST')
    check(D(pressure['settlement_mark'])==D(high['floating'])-D(low['floating']),'MARK')
    return terms


def summarize(prepared):
    protocol()
    check(set(PINS)==set(Replay.runs) and len(set(PINS.values()))==6,'PINS')
    reports = [read(OUTPUT/'paired',PAIRED[t]) for t in previous.TICKS]
    for t,report in zip(previous.TICKS,reports,strict=True):
        check((report['ticks'],report['design'],report['protocol'])==(t,DESIGN,PLAN),'REFERENCE')
    market = chain.grid.retry.Market(prepared[0])
    design = read(OUTPUT/'design',DESIGN)
    terms,pressure = {},{}
    bases = [load('median',t,design) for t in previous.TICKS]
    for arm in ARMS:
        books = []
        for t,doc,(pin,base) in zip(previous.TICKS,reports,bases,strict=True):
            key,book = (pin,base) if arm=='median' else load(arm,t,design,base)
            check(key==doc['accounts'][arm]['account'],'PAIRED_BOOK')
            books.append(book)
        comparison = previous.exits.attribute(*books,market)
        terms[arm] = cost_bridge(comparison,*(doc['accounts'][arm] for doc in reports))
        for k in ('matched_price','matched_fee','residual'):
            comparison[k] = terms[arm][k]
        pressure[arm] = comparison
        if arm!='median':
            pair = 'median_'+arm
            difference = D(reports[1]['pairs'][pair]['net'])-D(reports[0]['pairs'][pair]['net'])
            check(difference==D(comparison['net'])-D(pressure['median']['net']),'PAIR_COST')
    return store(OUTPUT,dict(protocol=PLAN,design=DESIGN,paired={str(k):v for k,v in PAIRED.items()},
                             pressure=pressure,review=REVIEW,scores=scores())).stem


PINS = {
    ('wave',1):'2f9e6d23d0056801bcb9c1708299c3fc487b42dee020181d3b0683580534e4cd',
    ('wave',2):'9cf73d5af8bd0a2e3270da0a54792c2a413e6901c44c55aa334a057f2a9cc0e1',
    ('intersection',1):'679b2ea6dac7a3a4a72b7f548fd1b670828c4193cec590d6e25e1a70f3944eb2',
    ('intersection',2):'49a1fcacce86d1999f29f1cfdf0e62992085879599fadfbd4a10a9866ee0e731',
    ('union',1):'dc3abd1d1b058d090abfa7751baa0720086078c4d8b2ca6ad528234c1c5d1bce',
    ('union',2):'7d8915c7ad55c3684b668b6e9110b784a4fb0c7dec1978b9a1274ef34612a105',
}
PAIRED = {1:'9db54c2d791805dda5b379bc009d8b582e19d92e63cab09faa8c2832e8c822a5',
          2:'6b7806426c1f1a5d860d208cceb2115db619e4a87e7d38c4d33f965c76da6fa8'}
FINAL = 'ad4fdb27335200e8b6010870f5551b45bcce509aea9048f44a2ca361d21b842a'


def study(*,rerun=False):
    prepared = chain.h.prepare(market_only=True)
    check(freeze(prepared)==DESIGN,'SIGNALS')
    if rerun:
        for a,t in Replay.runs:
            check(build(prepared,a,t)==PINS[a,t],'ACCOUNT')
    for t in previous.TICKS:
        check(paired(prepared,t)==PAIRED[t],'PAIR')
    key = summarize(prepared)
    check(key==FINAL,'SUMMARY')
    return key


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(rerun=parser.parse_args().rerun))
