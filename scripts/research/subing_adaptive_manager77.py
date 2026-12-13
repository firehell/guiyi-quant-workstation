"""Reissue independently qualified simultaneous short opportunities under A26."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_overlap76 as overlap
from scripts.research import subing_adaptive_directions72 as previous
from scripts.research import subing_adaptive_concentration59 as concentration

chain = overlap.chain
read,store,wire,digest,AT = chain.read,chain.store,chain.wire,chain.digest,chain.timing.AT
PLAN = '586b5104503653adfed5f6ff5ece54fb1078ed9c474083c56639bcb1a9da1f3d'
CROSSINGS = 'd455c534ff1ed5b47912fd26a724d9a82379efb711d5ca07eb6d40dbc2321bac'
BASE = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
VERSION = 'subing_jm15_synchronous_short_30m_manager_v1'
ARM = 'a26_overlap_short'
POLICY = digest((VERSION,PLAN,overlap.PLAN,chain.h.rank.POLICY,chain.management.POLICY))
OUTPUT = chain.ROOT/'output/subing-adaptive-77/manager'


def check(ok,why):
    if not ok:
        raise ValueError('MANAGER77_'+why)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-manager77.md').read_bytes()
    head,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(head).hexdigest()==PLAN,'PLAN')
    chain.check_plan()


def selected(row,opportunity):
    if opportunity is None:
        return row
    lower,upper = opportunity['15m'],opportunity['30m']
    check('accounts' not in opportunity and not opportunity['other_crosses'] and
          opportunity['category']==overlap.category(lower,upper,[])=='A26_30M_WITHIN_OBSERVED_PERIODS' and
          lower['side']==upper['side']==row['side']=='SHORT' and
          row['frequency']=='15m' and row['action']=='OPEN_SHORT' and
          (row['contract'],row['at'],row['confirmed_at'],row['source'])==
          (opportunity['contract'],opportunity['at'],opportunity['confirmed_at'],lower['source']) and
          upper['current_source']==upper['source'] and upper['rank59']['verdict']=='NEAR'
          and upper['rank_technical'] and upper['p17_reached'],'A26')
    return dict(row,entry_frequency='30m',entry_evidence=digest(upper))


def freeze(prepared):
    protocol()
    rank,scale,proof = chain.signals(prepared,chain.PROBE)
    check(proof==BASE,'RANK')
    facts,n15,n30 = overlap.market_overlap(prepared,wire(list(rank.values())))
    chosen = overlap.qualified_pairs(dict(rows=facts))
    check((n15,n30,len(facts),len(chosen))==(1379,725,44,6),'SCOPE')
    rows = [selected(row,chosen.get((row['contract'],at,row['side']))) for at,row in rank.items()]
    check(sum('entry_frequency' in row for row in rows)==6,'BINDING')
    signal = store(OUTPUT/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                                         geometry=POLICY,scale=scale,rows=rows)).stem
    return store(OUTPUT/'market',dict(protocol=PLAN,rank=proof,signal=signal,overlap=overlap.PLAN,
                 market=overlap.scope.PHYSICAL,opportunities=facts)).stem


def control(prepared):
    source = read(OUTPUT/'market',MARKET)
    restored = overlap.study(prepared)
    check(digest(restored)==CROSSINGS and source['opportunities']==[
        {k:v for k,v in r.items() if k!='accounts'} for r in restored['rows']],'OVERLAP76')
    print('overlap',CROSSINGS,flush=True)
    reference = chain.build(prepared,chain.PROBE,1,chain.signals(prepared,chain.PROBE))
    check(reference==chain.PINS[chain.PROBE,1],'REPLAY71')
    print('control',reference,flush=True)


def bundle():
    market = read(OUTPUT/'market',MARKET)
    proof = market['signal']
    stream = read(OUTPUT/'signals',proof)
    known = read(chain.OUTPUT/'signals',BASE)
    chosen = overlap.qualified_pairs(dict(rows=market['opportunities']))
    check(len(chosen)==6 and market['protocol']==PLAN and market['rank']==BASE and
          stream['scale']==known['scale'] and stream['geometry']==POLICY,'SIGNAL_SOURCE')
    expected = [selected(r,chosen.get((r['contract'],AT(r['at']),r['side']))) for r in known['rows']]
    check(stream['rows']==expected,'SIGNALS')
    rows = {AT(r['at']):dict(r,at=AT(r['at']),confirmed_at=AT(r['confirmed_at'])) for r in expected}
    return rows,stream['scale'],proof


class Replay(chain.Chain):
    runs = tuple((ARM,t) for t in previous.TICKS)
    probes = {ARM:POLICY}
    directory = OUTPUT
    protocol = PLAN
    version = VERSION
    arm_name = ARM
    source_bundle = staticmethod(bundle)

    def __init__(self,prepared,ticks):
        super().__init__(prepared,self.arm_name,ticks,self.source_bundle())
        self.dual = {}
        selected_rows = overlap.qualified_pairs(dict(rows=read(OUTPUT/'market',MARKET)['opportunities']))
        for (contract,at,side),r in selected_rows.items():
            matches = [x for x in self.physical[contract].item['crossings']['30m'] if AT(x['bar_end'])==at]
            cross, = matches
            check(self.rows[at]['entry_evidence']==digest(r['30m']) and
                  (cross['direction'],cross['source'],cross['confirmed_at'],cross['trading_day'])==
                  (side,r['30m']['source'],r['confirmed_at'],r['day']),'MATCH')
            self.dual[at] = cross

    def opening_cross(self,at):
        if at in self.dual:
            return self.dual[at]
        return super().opening_cross(at)


def build(prepared,ticks):
    protocol()
    run = Replay(prepared,ticks)
    result = chain.h.c.audited_report(run.drive())
    result.update(protocol=PLAN,proof=run.proof,market=MARKET,management_policy=chain.management.POLICY,
                  fee_factor=D(1),slippage_ticks=ticks)
    pin = store(OUTPUT/'accounts',result).stem
    print(ticks,pin,result['settled_net'],flush=True)
    return pin


MARKET = 'cca2ad061816c200ca70ac6f40bd931f42e8080a0cdac1f18850e573b8028635'


def load(ticks):
    original = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
    chain.verify(chain.PROBE,ticks,original)
    fresh = read(OUTPUT/'accounts',ACCOUNTS[ticks])
    rows,scale,proof = bundle()
    check(fresh['protocol']==PLAN and fresh['market']==MARKET and fresh['proof']==proof and
          fresh['arm']==ARM and fresh['version'].startswith(VERSION+':'+PLAN+':') and
          original['proof']==BASE and original['run_id']!=fresh['run_id'] and not fresh['withheld'] and
          fresh['scale']==original['scale']==scale and fresh['signals']==digest(fresh['signal_decisions']) and
          wire(list(rows.values()))==fresh['signal_decisions'],'SEAL')
    check(all(original[k]==fresh[k] for k in ('window','costs','factors','terms','management_policy',
              'fee_factor','slippage_ticks','mode','lane','minute_count','switches')),'OTHER_CHANGES')
    return original,fresh


def metadata(book,market,t):
    paths = book['rounds']
    report = book['report']
    clocks = chain.check_clocks(report,market,paths)
    plans = chain.pause.legs.check_plans(report,market,(t,t))
    risk = chain.pause.legs.frag.recognize_risk(report,paths)
    return dict(run=report['run_id'],clocks=clocks,plans=plans,pauses=len(risk['halts']),
                reviews=len(risk['recoveries']),**chain.coverage(report,paths),
                **chain.timing.metrics(report,market.execution,market))


def describe(book,key,market):
    state = previous.exits.entry_state(book,key,market)
    path = book['rounds'].get(key)
    plan = book['report']['projections']['opening_plans'].get(state['record'].get('request_id'))
    return dict(status=state['status'],attempt=state['record'],plan=plan,
                events=state['events'],legs=path.legs if path else [],net=path.settled if path else D(0),
                management=list(previous.exits.management(book,path).items()) if path else [])


def decompose(left,right,market,ticks,targets,*,expected=6):
    a,b = left['report'],right['report']
    check(len(targets)==expected and targets<=left['snapshot'][0].keys()==right['snapshot'][0].keys()
          and len(a['attempts'])==len(b['attempts'])==341,'COHORT')
    # Compare all attempts. A changed supervisor must never count as a new opportunity.
    bridge = previous.paired.attribute((a,left['rounds']),(b,right['rounds']),market,ticks)
    affected,other = [],[]
    for change in bridge['rows']:
        key = change['key']
        check(change['kind'] not in ('ADDED','REMOVED'),'ATTEMPT_SET')
        if key not in targets and change['kind'] in ('SAME','NEITHER') and change['before']==change['after']:
            continue
        old,new = describe(left,key,market),describe(right,key,market)
        check(new['net']-old['net']==change['net'],'PAIR')
        common = None
        if key in left['rounds'] and key in right['rounds']:
            common = previous.exits.common_trace(left,right,left['rounds'][key],right['rounds'][key],market)
        (affected if key in targets else other).append(dict(key=key,before=old,after=new,
                     trace=common,net=change['net'],kind=change['kind']))
    direct = sum((r['net'] for r in affected),D(0))
    spill = sum((r['net'] for r in other),D(0))
    check(len(affected)==expected and direct+spill==bridge['net'],'BRIDGE')
    return dict(targets=affected,indirect=other,target_net=direct,other_net=spill,
                net=bridge['net'],cash=bridge['cash'],floating=bridge['settlement_mark'],
                categories=bridge['groups'],p7=bridge['p7'],all_attempts=bridge['rows'])


def paired(prepared,ticks):
    protocol()
    market = chain.grid.retry.Market(prepared[0])
    reference,trial = load(ticks)
    targets = {(c,s,at) for c,at,s in overlap.qualified_pairs(dict(
        rows=read(OUTPUT/'market',MARKET)['opportunities']))}
    first = min(x[2] for x in targets)
    cutoff = first + chain.base.p9.TICK
    for label in ('fills','order_events','attempts','daily','management','switches','recoveries','day_loss_triggers'):
        prior = [chain.h.c.short.neutral(concentration.prior(r,label,cutoff),r['run_id'])
                 for r in (reference,trial)]
        check(prior[0]==prior[1],'PREFIX_'+label)
    before,after = [previous.exits.group_book(report,market,(D(1),ticks,ticks)) for report in (reference,trial)]
    old,new = [metadata(book,market,ticks) for book in (before,after)]
    compare = decompose(before,after,market,ticks,targets)
    check(all(r['key'][2]>=first for r in compare['indirect']),'BEFORE_EFFECT')
    quarters = previous.paired.pair.quarter_deltas(old['quarters'],new['quarters'])
    check(sum(quarters['deltas'])==compare['net']==new['net']-old['net'],'QUARTERS')
    return store(OUTPUT/'paired',dict(protocol=PLAN,market=MARKET,ticks=ticks,baseline=chain.PINS[chain.PROBE,ticks],
                     account=ACCOUNTS[ticks],reference=old,trial=new,changes=compare,quarters=quarters)).stem


ACCOUNTS = {1:'5627ce0411f3463e1f09840c224f33e58d502716517b4df6322376ed879b87bb',
            2:'669af5dcec587a9bb119a88960c4152b7d1393c483f606f2a33312e54a97ee28'}
PAIRED = {1:'dd84167d62d29fa69032a9b3dd8d8efabd6f9cd8e332e62a0a5cef4deaafe379',
          2:'867e9703b85347724a29bc0a58da016c361be99053780d41cdb281f971d8d815'}


def study(*,rerun=False):
    prepared = chain.h.prepare(market_only=True)
    check(freeze(prepared)==MARKET,'MARKET')
    if rerun:
        control(prepared)
        for t in previous.TICKS:
            check(build(prepared,t)==ACCOUNTS[t],'ACCOUNT')
    for t in previous.TICKS:
        check(paired(prepared,t)==PAIRED[t],'PAIRED')
    return PAIRED


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--rerun',action='store_true')
    print(study(**vars(parser.parse_args())),flush=True)
