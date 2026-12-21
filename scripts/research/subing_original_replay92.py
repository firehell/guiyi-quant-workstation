"""One entry change relative to replay89, no case labels in the replay."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_local_account85 as audit
from scripts.research import subing_original_noise92 as noise
from scripts.research import subing_original_quarter89 as quarter
from scripts.research import subing_original_replay89 as ref

base, chain, check = ref.base, ref.chain, noise.check
PLAN = '04636173e3395aa8f577f26bec50726f8c9fabe342938c908db861cfaf5de926'
INPUT = '8e622d37338dc07ea9643d4f3b36eac5f8898beb4bf9c7f8312fa879c630b961'
OUTPUT = noise.OUTPUT.parent/'accounts92'
ARM = 'candidate_rms26_92'
VERSION = 'subing_candidate92_replay_v1'


class Replay(base.Replay):
    runs = ((ARM,1),(ARM,2))
    directory = OUTPUT
    protocol = PLAN
    version = VERSION
    probes = {ARM:noise.POLICY}


def project(strict, ref_row, scaled):
    proof = scaled['decision']
    check(scaled['source']==strict['source'] and scaled['contract']==strict['contract']
          and scaled['side']==strict['side'] and ref.at(scaled['confirmed_at'])==strict['confirmed_at']
          and strict['at']==ref.at(scaled['at']) and D(proof['height'])==D(strict['height'])
          and ref.at(proof['last'])<strict['at'] and scaled['frequency']=='15m', 'TARGET_BINDING')
    sha = ref.digest((noise.POLICY,scaled))
    row = dict(ref_row, geometry=proof['verdict'],scale_source=sha,
               evidence=ref.digest((VERSION,ref_row['evidence'],sha)))
    if strict['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN':
        action = {'NEAR':'OPEN_'+strict['side'],'FAR':'DO_NOT_OPEN','UNPROVEN':'WAIT_EVIDENCE'}[proof['verdict']]
        row.update(before_range=action,reason=proof['reason'],action=(
            'WAIT_OPENING_RANGE' if action.startswith('OPEN_') and row['range_reason']!=base.discipline.P17 else action))
    else:
        check(row['action']==strict['action'] and row['reason']==strict['reason'],'UNCHANGED_VETO')
    chain.bind_gate(strict,row,strict['day'])
    # The strict display does not resolve two missing inputs at once. In both
    # candidate accounts, however, geometry precedes the same P17 range gate.
    expected = scaled['conditional']
    if scaled['gap']=='D3_AND_OPENING':
        check(expected=='WAIT_EVIDENCE' and row['range_reason']!=base.discipline.P17, 'DOUBLE_GAP')
        expected = {'NEAR':'WAIT_OPENING_RANGE','FAR':'DO_NOT_OPEN','UNPROVEN':'WAIT_EVIDENCE'}[proof['verdict']]
    check(row['action']==expected, 'CONDITIONAL')
    return row


def inputs(q):
    ref.protocol()
    raw = (chain.ROOT/'docs/research/subing-original-replay92.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN, 'PLAN')
    source = noise.io.read(noise.OUTPUT/'inputs',INPUT)
    check(source['protocol']==noise.PLAN and source['policy']==noise.POLICY and
          source['signals']==noise.SIGNALS, 'SEALED')
    market = {ref.at(r['at']):r for r in source['market'] if r['frequency']=='15m'}
    strict,_,_ = base.signal_inputs(q, chain.STRICT)
    rows = {}
    for part in q[1].values():
        tape = chain.base.entry.Tape(part.item)
        bars = part.data['15m']
        positions = noise.index(bars)
        for cross in part.item['crossings']['15m']:
            stamp = ref.at(cross['bar_end'])
            r = market[stamp]
            check(ref.wire(noise.bind(bars,positions[stamp],r))==r['decision'],'RECOMPUTE')
            rows[stamp] = project(strict[stamp], tape.judge(cross), r)
    check(rows.keys()==strict.keys()==market.keys() and len(rows)==1379, 'SCOPE')
    rows = dict(sorted(rows.items()))
    proof = ref.store(OUTPUT/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                      geometry=noise.POLICY,scale=INPUT,rows=list(rows.values()))).stem
    return rows,INPUT,proof


def build(q,t,bundle):
    run = Replay(q,ARM,t,bundle)
    run.mode = VERSION
    run.policy = ':'.join((VERSION,PLAN,quarter.POLICY,ref.prior.VERSION,ref.prior.PLAN,run.policy))
    ref.manager.install(run,candidate=ARM)
    quarter.install(run,candidate=ARM)
    report = chain.h.c.audited_report(run.drive())
    check(len(run.reviews)==len(run.attempts)==sum(
        x['action'].startswith('OPEN_') for x in run.rows.values()), 'PREFLIGHT')
    report.update(protocol=PLAN,proof=run.proof,management_policy=quarter.POLICY,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=t,
                  dif_overrides=run.dif_overrides,quarter_reviews=run.quarter_reviews)
    return ref.store(OUTPUT/'accounts',report).stem


def rebuild(t):
    q = chain.h.prepare(market_only=True)
    return build(q,t,inputs(q))


PINS = {1:'715a6c1fc08bf109fffae261d384d39e1edcb241e1a28b6fb1de3d8d6fda9d7f',
        2:'d9b4812deeef0e5f4357a98fb95afe216684a2eda37977be8be769cfbf547d4c'}


def compare(q, market, bundle, t):
    old = ref.read(ref.OUTPUT/'accounts',ref.PINS[t])
    new = ref.read(OUTPUT/'accounts',PINS[t])
    check(new['arm']==ARM and new['mode']==VERSION and new['protocol']==PLAN
          and new['scale']==INPUT and new['proof']==bundle[2] and new['signals']==ref.digest(new['signal_decisions'])
          and new['signal_decisions']==ref.wire(list(bundle[0].values()))
          and new['run_id']!=old['run_id'] and new['slippage_ticks']==t and not new['withheld']
          and old['protocol']==ref.PLAN and old['mode']==ref.VERSION, 'ACCOUNT')
    check(all(new[k]==old[k] for k in ('management_policy','discipline','fee_factor','costs','terms','factors',
              'window','slippage_ticks','minute_count')) and [r['day'] for r in old['daily']]==[r['day'] for r in new['daily']]
          and [(r['at'],r['previous'],r['current']) for r in old['switches']]==
              [(r['at'],r['previous'],r['current']) for r in new['switches']], 'MARKET_PAIR')
    changes = Counter()
    for a,b in zip(old['signal_decisions'],new['signal_decisions'],strict=True):
        check(all(a[k]==b[k] for k in ('contract','at','confirmed_at','source','side','higher','range_reason',
                  'range_exit','aligned','volume_ratio')), 'SINGLE_CHANGE')
        changes[a['action']+' -> '+b['action']] += 1
    proposals = [r for r in new['signal_decisions'] if r['action'].startswith('OPEN_')]
    for r,attempt,review in zip(proposals,new['attempts'],new['preflight'],strict=True):
        check(r['geometry']=='NEAR' and r['range_reason']==base.discipline.P17 and
              all(r[k]==attempt[k]==review[k] for k in ('at','contract','side')) and
              r['confirmed_at']==review['known_at']==attempt['known_at'] and
              r['evidence']==attempt['evidence'], 'ATTEMPT')
    # The 84 continuous audit selects strict vs. experimental checks with this argument.
    details = base.continuous(q,market,chain.PROBE,t,old,new)
    details['account'] = PINS[t]
    attr = audit.attribution(old,new,market,t)
    check(sum(g['delta'] for g in attr['groups'].values())==details['delta'], 'NET_BRIDGE')
    return dict(details=details,changes=changes,base=ref.PINS[t],attribution=attr,
                quarters=audit.quarterly(details['metrics']),positions=new['positions'])


def study(*, rerun=False):
    q = chain.h.prepare(market_only=True)
    bundle = inputs(q)
    market = chain.grid.retry.Market(q[0])
    result = {}
    for t,pin in PINS.items():
        if rerun:
            check(build(q,t,bundle)==pin,'REBUILD')
        result[str(t)] = compare(q, market, bundle, t)
    return ref.store(OUTPUT,dict(protocol=PLAN,policy=VERSION,inputs=INPUT,signals=bundle[2],results=result))


if __name__=='__main__':
    print(study(rerun=True))
