"""Market-first replay of independently qualified 60m overrides on top of 77."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_higher77 as higher
from scripts.research import subing_adaptive_clock77 as clock

m = higher.m
chain,read,store,digest,wire,AT = m.chain,m.read,m.store,m.digest,m.wire,m.AT
PLAN = '20f71bdf3ab09647c12c0eefcd313664ad17d9e86e6b169b598691896285af5e'
OUTPUT = chain.ROOT/'output/subing-adaptive-78/priority'
VERSION = 'subing_jm15_synchronous_short_largest_qualified_v1'
ARM = 'a26_30m_60m_short'
POLICY = digest((VERSION,PLAN,m.POLICY,higher.PIN))


def require(ok,reason):
    if not ok:
        raise ValueError('PRIORITY78_'+reason)


def protocol():
    m.protocol()
    doc = (chain.ROOT/'docs/research/subing-adaptive-priority78.md').read_bytes()
    prefix,marker,_ = doc.partition('\n## 结果\n'.encode())
    require(marker and sha256(prefix).hexdigest()==PLAN,'PLAN')


def choose(row,event,pair):
    at,known = row['at'],row['confirmed_at']
    proof = event['evidence']
    scale,prior = proof['scale'],proof['prior']
    require(row['frequency']=='15m' and 'entry_frequency' not in row and
            row['action']==event['lower_action']==proof['choices']['actual']['median']['action']=='OPEN_SHORT'
            and event['both_short'] and row['side']==event['lower']==event['upper']=='SHORT'
            and row['contract']==event['contract']==scale['contract'] and row['product']=='jm'
            and AT(event['at'])==at==AT(scale['bar_end']) and AT(event['known'])==known==AT(scale['known_at'])
            and known==at+chain.base.p9.TICK and scale['frequency']=='60m' and scale['verdict']=='NEAR'
            and scale['target_source']==event['source'] and AT(scale['last_reference'])<at
            and prior and AT(prior['known'])<at and D(prior['close_minus_average'])<0 and D(proof['slope'])<0
            and proof['opening']['reason']==row['range_reason']=='P17_RANGE_EXIT_CONFIRMED'
            and AT(proof['opening']['first_exit_at'])==AT(row['range_exit'])<=at,'QUALIFICATION')
    if pair is None:
        require(not event['others'],'CONFLICT')
    else:
        require(event['others']==[['30m','SHORT',pair['30m']['source']]] and
                pair['category']=='HIGHER_SAME_CLOCK_UNRESOLVED' and pair['30m']['rank_technical']
                and pair['15m']['source']==row['source'] and pair['confirmed_at']==event['known']
                and pair['other_crosses']==[dict(frequency='60m',direction='SHORT',
                    source=event['source'],confirmed_at=event['known'])],'TRIPLE')
    return dict(row,entry_frequency='60m',entry_evidence=digest(event))


def eligible():
    scan = read(m.OUTPUT/'higher',higher.PIN)
    require(scan['market']==m.MARKET and scan['rule']==higher.gate.PLAN,'HIGHER')
    chosen = [r for r in scan['rows'] if r['both_short']]
    index = {AT(r['at']):r for r in chosen}
    require(len(chosen)==len(index)==2,'TARGETS')
    return index


def bundle():
    protocol()
    rows,scale,_ = m.bundle()
    pairs = {(r['contract'],AT(r['at'])):r for r in read(m.OUTPUT/'market',m.MARKET)['opportunities']}
    for at,event in eligible().items():
        rows[at] = choose(rows[at],event,pairs.get((event['contract'],at)))
    require(len(rows)==1379 and sum('entry_frequency' in r for r in rows.values())==8,'SCOPE')
    pin = store(OUTPUT/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                                      geometry=POLICY,scale=scale,rows=list(rows.values()))).stem
    return rows,scale,pin


def freeze(prepared):
    protocol()
    require(m.freeze(prepared)==m.MARKET and higher.study(prepared)==higher.PIN,'REPRODUCE')
    return bundle()[2]


class Replay(m.Replay):
    arm_name = ARM
    source_bundle = staticmethod(bundle)
    runs = tuple((ARM,t) for t in (1,2))
    probes = {ARM:POLICY}
    directory = OUTPUT
    protocol = PLAN
    version = VERSION

    def __init__(self,prepared,ticks):
        super().__init__(prepared,ticks)
        for at,event in eligible().items():
            contract = event['contract']
            raw, = (c for c in self.physical[contract].item['crossings']['60m'] if AT(c['bar_end'])==at)
            identity = m.overlap.raw_identity(raw,contract,'60m',at)
            require(at not in self.dual and identity==(at,AT(event['known']),event['day'])
                    and m.overlap.raw_identity(self.crosses[at],contract,'15m',at)==identity
                    and raw['source']==event['source'] and raw['direction']=='SHORT'
                    and self.rows[at]['entry_evidence']==digest(event),'CROSS')
            self.dual[at] = raw


def build(prepared,ticks):
    run = Replay(prepared,ticks)
    require(run.proof==SIGNAL,'SOURCE')
    result = chain.h.c.audited_report(run.drive())
    result.update(protocol=PLAN,proof=run.proof,market=higher.PIN,management_policy=chain.management.POLICY,
                  fee_factor=D(1),slippage_ticks=ticks)
    pin = store(OUTPUT/'accounts',result).stem
    print(ticks,pin,result['settled_net'],flush=True)
    return pin


SIGNAL = '4deb75b22086459cdeac70ab265beeb8079369a339eb41c1e65e3c525e1fe23f'


def load(ticks):
    protocol()
    reference = m.load(ticks)[1]
    trial = read(OUTPUT/'accounts',ACCOUNTS[ticks])
    rows,scale,proof = bundle()
    require(trial['protocol']==PLAN and trial['proof']==proof==SIGNAL and trial['market']==higher.PIN
            and trial['version'].startswith(VERSION+':'+PLAN+':') and trial['arm']==ARM
            and trial['run_id']!=reference['run_id'] and trial['scale']==scale and not trial['withheld']
            and trial['signals']==digest(trial['signal_decisions'])
            and trial['signal_decisions']==wire(list(rows.values())),'ACCOUNT')
    require(all(trial[k]==reference[k] for k in ('window','costs','factors','terms','management_policy',
            'fee_factor','slippage_ticks','mode','lane','minute_count','switches')),'CONSTANTS')
    changes = [AT(b['at']) for a,b in zip(reference['signal_decisions'],trial['signal_decisions'],strict=True)
               if a!=b]
    require(changes==list(eligible()),'SIGNAL_DELTA')
    cutoff = changes[0]+chain.base.p9.TICK
    for label in ('fills','order_events','attempts','daily','management','switches','recoveries','day_loss_triggers'):
        old,new = (chain.h.c.short.neutral(m.concentration.prior(r,label,cutoff),r['run_id'])
                   for r in (reference,trial))
        require(old==new,'PREFIX_'+label)
    return reference,trial


def audit_inputs(prepared,market,book,ticks):
    report = book['report']
    selected = m.overlap.qualified_pairs(dict(rows=read(m.OUTPUT/'market',m.MARKET)['opportunities']))
    signals = {AT(r['at']):r for r in report['signal_decisions']}
    basis = clock.check_basis(report,prepared[1],market,signals,selected,ticks)
    risk_market = chain.pause.s57.Market(prepared[0])
    adapted,reviews = clock.p7_adapter(report,risk_market,signals)
    p7 = chain.pause.audit(adapted,risk_market,coords=(ticks,ticks))
    book['sessions'] = risk_market.sessions
    book['requests'] = chain.grid.retry.attempts(report)[2]
    carried = clock.check_management(report,book,basis,prepared[1],market)
    native = []
    for at,event in eligible().items():
        candle = clock.physical_pair(prepared[1],event['contract'],'60m',at)
        require(event['source']==candle.source and str(candle.trading_day)==event['day'],'CANDLE')
        key = event['contract'],'SHORT',at
        state = m.previous.exits.entry_state(book,key,market)
        if state['record'].get('request_id'):
            plan = report['projections']['opening_plans'][state['record']['request_id']]
            require(plan[0]['frequency']=='60m' and D(plan[1]['formula_price'])==candle.ema+15,'PROTECTION')
        native.append(dict(at=at,contract=event['contract'],source=candle.source,ema=candle.ema,
                           stop=candle.ema+15,status=state['status'],review=reviews.get(candle.known_at)))
    return dict(native=native,reviews=list(reviews.values()),pause=p7,other_managers=list(carried.values()))


def compare(prepared,ticks):
    reference,trial = load(ticks)
    market = chain.grid.retry.Market(prepared[0])
    left,right = [m.previous.exits.group_book(report,market,(D(1),ticks,ticks)) for report in (reference,trial)]
    old,new = [m.metadata(book,market,ticks) for book in (left,right)]
    controls = audit_inputs(prepared,market,right,ticks)
    targets = {(e['contract'],'SHORT',at) for at,e in eligible().items()}
    bridge = m.decompose(left,right,market,ticks,targets,expected=2)
    quarters = m.previous.paired.pair.quarter_deltas(old['quarters'],new['quarters'])
    require(sum(quarters['deltas'])==bridge['net']==new['net']-old['net']
            and new['reviews']==len(controls['reviews']),'BALANCE')
    previous = read(m.OUTPUT/'paired',m.PAIRED[ticks])
    require(previous['account']==m.ACCOUNTS[ticks] and previous['trial']==wire(old),'BASE')
    return store(OUTPUT/'paired',dict(protocol=PLAN,signal=SIGNAL,ticks=ticks,baseline=m.ACCOUNTS[ticks],
                 account=ACCOUNTS[ticks],reference=old,trial=new,changes=bridge,quarters=quarters,
                 controls=controls)).stem


ACCOUNTS = {1:'4515b1c680a504d8c8819dac0969f132a0b24a3da6340f7f664cb0095a4559ab',
            2:'f04f78ab428dc82ca360deb840e952d0cf4cc9852cb24ed9d49354e6727edc56'}
PAIRED = {1:'179f24c88bda9e1f397104f46a29dec862e0fc4efbc6979a27f703e5bb4dd3ce',
          2:'0d68c6a735f699a477abfaf6f65b00c7bdbdd019ba11916720f396c0e7c51f24'}


def study(*,rerun=False):
    prepared = chain.h.prepare(market_only=True)
    require(freeze(prepared)==SIGNAL,'SIGNALS')
    for ticks in (1,2):
        if rerun:
            require(build(prepared,ticks)==ACCOUNTS[ticks],'REPLAY')
        require(m.paired(prepared,ticks)==m.PAIRED[ticks],'CONTROL')
        require(compare(prepared,ticks)==PAIRED[ticks],'COMPARISON')
    return PAIRED


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--rerun',action='store_true')
    print(study(**vars(parser.parse_args())),flush=True)
