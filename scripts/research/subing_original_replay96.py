"""Paired JM15 development accounts using signed, physical, preceding dominance ranks."""
from collections import Counter
from decimal import Decimal as D

from scripts.research import subing_original_rank96 as rank
from scripts.research import subing_original_quarter89 as quarter
from scripts.research import subing_original_replay89 as ref
from scripts.research import subing_original_concentration94 as concentration
from scripts.research import subing_original_blocks94 as blocks

base,chain,check = ref.base,ref.chain,rank.check
INPUT = '62c4f4fc38b2427a8e3f7d4df6a2246a92da4cda30d61893311616d06cd69629'
OUTPUT = rank.OUTPUT.parent/'replay'
ARM = 'candidate_signed96'
VERSION = 'subing_candidate96_signed_replay_v1'


class Replay(base.Replay):
    runs = ((ARM,1),(ARM,2))
    directory = OUTPUT
    protocol = rank.PLAN
    version = VERSION
    probes = {ARM:rank.POLICY}


def inputs(q):
    rank.protocol()
    ref.protocol()
    source = rank.io.read(rank.OUTPUT/'inputs',INPUT)
    check((source['protocol'],source['policy'],source['signals'])==
          (rank.PLAN,rank.POLICY,rank.noise.SIGNALS),'INPUT')
    market = {ref.at(r['at']):r for r in source['market'] if r['frequency']=='15m'}
    strict,_,_ = base.signal_inputs(q,chain.STRICT)
    rows = {}
    for contract,part in q[1].items():
        tape = chain.base.entry.Tape(part.item)
        learned = rank.Prefix(part.data['15m'],contract,'15m')
        for cross in part.item['crossings']['15m']:
            stamp = ref.at(cross['bar_end'])
            saved = market[stamp]
            p = learned.bind(saved)
            check(ref.wire(p)==saved['decision'] and stamp not in rows,'REBUILD')
            scale = dict(p,target_source=p['source'],last_reference=p['last'])
            scale['source'] = ref.digest((rank.POLICY,contract,'15m',p))
            row = chain.h.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
            chain.bind_gate(strict[stamp],row,strict[stamp]['day'])
            check(row['action'].startswith('OPEN_')==
                  (strict[stamp]['gap']=='D3' and p['verdict']=='NEAR'),'D3')
            rows[stamp] = row
    check(rows.keys()==strict.keys()==market.keys() and len(rows)==1379,'PANEL')
    rows = dict(sorted(rows.items()))
    scale_id = ref.digest([r['scale_source'] for r in rows.values()])
    proof = ref.store(OUTPUT/'signals',dict(protocol=rank.PLAN,arm=ARM,original=chain.original.SEALED,
                    geometry=rank.POLICY,scale=scale_id,rows=list(rows.values()))).stem
    return rows,scale_id,proof


def build(q,t,bundle):
    run = Replay(q,ARM,t,bundle)
    run.mode = VERSION
    run.policy = ':'.join((VERSION,rank.PLAN,quarter.POLICY,ref.prior.VERSION,ref.prior.PLAN,run.policy))
    ref.manager.install(run,candidate=ARM)
    quarter.install(run,candidate=ARM)
    report = chain.h.c.audited_report(run.drive())
    report.update(protocol=rank.PLAN,proof=run.proof,management_policy=quarter.POLICY,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=t,
                  dif_overrides=run.dif_overrides,quarter_reviews=run.quarter_reviews)
    return ref.store(OUTPUT/'accounts',report).stem


def rebuild():
    q = chain.h.prepare(market_only=True)
    bundle = inputs(q)
    print(bundle[2],Counter(r['action'] for r in bundle[0].values()),flush=True)
    for t in (1,2):
        print(t,build(q,t,bundle),flush=True)


def check_account(book,old,bundle,t):
    check(book['arm']==ARM and book['mode']==VERSION and book['protocol']==rank.PLAN
          and book['scale']==bundle[1] and book['proof']==bundle[2] and book['run_id']!=old['run_id']
          and book['signals']==ref.digest(book['signal_decisions'])
          and book['signal_decisions']==ref.wire(list(bundle[0].values()))
          and book['slippage_ticks']==t and not book['withheld'],'IDENTITY')
    check(all(book[k]==old[k] for k in ('management_policy','discipline','fee_factor','costs','terms',
          'window','minute_count','factors','slippage_ticks'))
          and [(r['day'],r['settlement'],r['at']) for r in book['daily']]==
          [(r['day'],r['settlement'],r['at']) for r in old['daily']]
          and [(r['at'],r['previous'],r['current']) for r in book['switches']]==
          [(r['at'],r['previous'],r['current']) for r in old['switches']],'PAIR')
    changes = Counter()
    for before,after in zip(old['signal_decisions'],book['signal_decisions'],strict=True):
        check(all(before[k]==after[k] for k in ('contract','at','confirmed_at','source','side','higher',
                  'range_reason','range_exit','aligned','volume_ratio')),'ENTRY_INVARIANTS')
        changes[before['action']+' -> '+after['action']] += 1
    proposals = [r for r in book['signal_decisions'] if r['action'].startswith('OPEN_')]
    for r,attempt,review in zip(proposals,book['attempts'],book['preflight'],strict=True):
        check(r['geometry']=='NEAR' and r['range_reason']==base.discipline.P17 and
              all(r[k]==attempt[k]==review[k] for k in ('at','contract','side')) and
              r['confirmed_at']==review['known_at']==attempt['known_at'] and
              r['evidence']==attempt['evidence'],'ATTEMPT')
    return changes


def verify(pins,*,rerun=False):
    q = chain.h.prepare(market_only=True)
    bundle = inputs(q)
    market = chain.grid.retry.Market(q[0])
    books = {t:ref.read(OUTPUT/'accounts',pins[t]) for t in (1,2)}
    terms = concentration._market(books.values())
    paths,results = {},{}
    for t,book in books.items():
        if rerun:
            check(build(q,t,bundle)==pins[t],'REBUILD')
        old = ref.read(ref.OUTPUT/'accounts',ref.PINS[t])
        changes = check_account(book,old,bundle,t)
        details = base.continuous(q,market,chain.PROBE,t,old,book)
        details['account'] = pins[t]
        paths[t],summary = concentration._account(book,terms)
        stats = concentration.concentration(paths[t])
        check(stats['net']==D(book['settled_net']),'NET')
        results[str(t)] = dict(details=details,base=ref.PINS[t],changes=changes,summary=summary,
                               concentration=stats,quarters=blocks.changes(book['daily'],stats['net']),
                               ending_lots=book['ending_lots'],pending=book['pending_orders'])
    delta = D(books[2]['settled_net'])-D(books[1]['settled_net'])
    reference = [ref.read(ref.OUTPUT/'accounts',ref.PINS[t]) for t in (1,2)]
    old_delta = D(reference[1]['settled_net'])-D(reference[0]['settled_net'])
    check(books[1]['signal_decisions']==books[2]['signal_decisions'] and
          delta-old_delta==results['2']['details']['delta']-results['1']['details']['delta'],'DELTA')
    return ref.store(OUTPUT,dict(protocol=rank.PLAN,policy=VERSION,input=INPUT,signals=bundle[2],
                     results=results,bridge=concentration.bridge(paths[1],paths[2]),
                     delta=delta,reference_delta=old_delta))


PINS = {1:'c992296e9232bb3e669e0b779d75f53ec014fadb857f58fb5f3567d349e5ca7c',
        2:'76e67e39f86b05414fa706a2c39a8c141ed92815676ff1469682d06a16924b3b'}


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    args = parser.parse_args()
    print(verify(PINS,rerun=args.rerun))
