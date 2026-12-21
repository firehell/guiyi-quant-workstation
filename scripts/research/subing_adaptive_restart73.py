"""Recovery sensitivity of already opened JM development replays, never an execution policy."""
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_directions72 as previous

chain, AT = previous.chain, previous.AT
read, store, digest, wire = previous.read, previous.store, previous.digest, previous.wire
OUTPUT = chain.ROOT/'output/subing-adaptive-73/restart'
PLAN = '9654f86f94f9ddf69b24a9259a0f6292215f4d33e6616fc380547f4f304a7c18'
VERSION = 'subing_jm15_offline_restart73_v1'
ROLLING = chain.pause.s57.ROLLING_RECOVERY
# Entry, rolling three completed losses, B14 hypothesis.
ARMS = {'base':('base',False,False),'roll':('base',True,False),
        'hand':('base',False,True),'joint':('base',True,True),
        'long':('long',False,False),'long_roll':('long',True,False)}
ADDITION = '9d6d924324ef0e13cc5479705ed33e6030df6f1141d88b3ec476f81d2426d6a6'
NARROW = {'narrow':('base',False,True),'narrow_roll':('base',True,True)}
SCENARIOS = ARMS | NARROW
RUNS = tuple((k,t) for k,(_,roll,hand) in SCENARIOS.items() if roll or hand for t in previous.TICKS)


def check(ok,reason):
    if not ok:
        raise ValueError('RESTART73_'+reason)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-restart73.md').read_bytes()
    head,marker,_ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    addition = raw.partition('\n## 结果\n'.encode())[2].split('\n### 结果核对'.encode(),1)[0].strip()
    check(sha256(addition).hexdigest()==ADDITION,'ADDITION')
    previous.protocol()


class RollingAccount(chain.base.p9.Account):
    """Retain only the unbroken last two settled losses after a valid original review."""

    def _review(self,evidence):
        key = evidence.contract,evidence.bar_end,evidence.source_identity
        duplicate = key in self.reviews
        prior = self.risk
        super()._review(evidence)
        if duplicate or not self.reviews[key][1]:
            return
        product = self.marks[evidence.contract].execution.bar.product
        counts = dict(self.risk.counters)
        check(product=='jm' and dict(prior.halted_products)[product]<self.day and
              dict(prior.counters)[product]==3 and counts[product]==0 and
              product not in dict(self.risk.halted_products),'RECOVERY')
        counts[product] = 2
        self.risk = replace(self.risk,counters=tuple(sorted(counts.items())))


def reference(entry,t):
    if entry=='base':
        pin,folder = chain.PINS[chain.PROBE,t],chain.OUTPUT
    else:
        check(entry=='long','ENTRY')
        pin,folder = previous.PINS['long',t],previous.OUTPUT
    return pin,read(folder/'accounts',pin)


def frozen_run(prepared,entry,t):
    if entry=='base':
        proof = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
        signals = read(chain.OUTPUT/'signals',proof)
        rows = {AT(x['at']):dict(x,at=AT(x['at']),confirmed_at=AT(x['confirmed_at'])) for x in signals['rows']}
        run = chain.Chain(prepared,chain.PROBE,t,(rows,signals['scale'],proof))
    else:
        design = read(previous.OUTPUT/'design',previous.DESIGN)
        run = previous.Replay(prepared,entry,t,previous.bundle(design,entry))
    pin,control = reference(entry,t)
    check(run.book.run_id==control['run_id'] and run.signal_hash==control['signals'] and
          len(run.rows)==1379 and not run.book.tape and not run.managed,'CONTROL')
    return run,pin


def build(prepared,arm,t):
    protocol()
    check((arm,t) in RUNS,'SCOPE')
    entry,rolling,hand = SCENARIOS[arm]
    run,parent = frozen_run(prepared,entry,t)
    policy = chain.management.POLICY
    if hand:
        from scripts.research import subing_adaptive_handover73 as variant
        factory = variant.NarrowManagementReplay if arm in NARROW else variant.ManagementReplay
        policy = factory.candidate_policy
        run.managers = {k:factory('jm',k,m.sessions,require_p9_handover=True)
                        for k,m in run.managers.items()}
    book = run.book
    risk = ROLLING if rolling else None
    protocol_id = ADDITION if arm in NARROW else PLAN
    run.policy = ':'.join((VERSION,protocol_id,arm,policy,risk or 'reset',run.policy))
    kind = RollingAccount if rolling else type(book)
    uid = digest((book.run_id,run.policy,parent))
    run.book = kind(uid,book.policy,calendar=book.calendar)
    body = chain.h.c.audited_report(run.drive())
    body.update(protocol=protocol_id,proof=run.proof,parent=parent,management_policy=policy,
                research_recovery=risk,experiment=arm,fee_factor=D(1),slippage_ticks=t)
    pin = store(OUTPUT/'accounts',body).stem
    print(arm,t,pin,body['settled_net'],len(body['closed']),flush=True)
    return pin


PINS = {
    ('narrow',1):'d8ef3bb2b4839e8b6adf3e81db9c17a6fa761c531d32086d5a494f96e82aae65',
    ('narrow',2):'206ce3361c418515773c348bf08ab8b29faaffc6971f36daf0522e9f4e5f1c83',
    ('narrow_roll',1):'150ebd735c94f90f4b9b9067c322805c641cdfee5c95ddfa5b21438dbc6e655d',
    ('narrow_roll',2):'abc86a0916bfb3479cad1942ee445b709363cd6a25b14e67d6c7b9cc24e382ff',
    ('roll',1):'13f20dc30ec43cca1a9034e0fd8237679d4c192ab927aaca39a87e99b3be4792',
    ('roll',2):'1b2786895c323ba5554d7c1801ca5e0f65e6efd3187c1f8c78058953b9adbdb1',
    ('long_roll',1):'40b63471ca8f14d84e5878d35078d8a0572d115cad11485de119616ced82aead',
    ('long_roll',2):'1e0ee61a1536aef2bdf89ffdb5f13ed8d6083db37f51135a63a7507950bf5eae',
    ('hand',1):'aa31ad6e2fa00b1823a119dfe21ab9acf4ed584b324691eacb442f53cb243158',
    ('hand',2):'84870ef1253a8e137526253e5e6ddee1313ccbcf4aa6bbf0e9657c2a21c1dd9e',
    ('joint',1):'f66cbf19cc0d96b8ea5e210d35bf401943b8dabd0cecd66368614dd57aa5c385',
    ('joint',2):'0c16423a7e4ce4418463a80a15728f9bc075e9741b06dafbff38220e8814c565',
}


def load_book(name,ticks):
    entry,rolling,hand = SCENARIOS[name]
    parent,control = reference(entry,ticks)
    if not rolling and not hand:
        return parent,control
    from scripts.research import subing_adaptive_handover73 as variant
    pin = PINS[name,ticks]
    book = read(OUTPUT/'accounts',pin)
    risk = ROLLING if rolling else None
    manager = variant.NARROW_POLICY if name in NARROW else variant.POLICY if hand else chain.management.POLICY
    protocol_id = ADDITION if name in NARROW else PLAN
    check((book['protocol'],book['parent'],book['experiment'],book['management_policy'],
           book['research_recovery'])==(protocol_id,parent,name,manager,risk),'IDENTITY')
    check(book['run_id']==digest((control['run_id'],book['version'],parent)) and
          book['version']==':'.join((VERSION,protocol_id,name,manager,risk or 'reset',control['version'])) and
          all(book[k]==control[k] for k in ('terms','factors','minute_count','signal_decisions','signals',
              'scale','proof','arm','mode','costs','fee_factor','slippage_ticks','window','switches')),
          'PAIR')
    return pin,book


def rechecks(book):
    """Count the last consecutive closed losses separately from counters in the ledger."""
    stops = dict()
    settled = book['projections']['closed_rounds']
    reviews = book['projections']['recoveries']
    events = [(r['closed_at'],'close',r) for r in settled]
    events.extend((x['evidence']['known_at'],'resume',x) for x in reviews)
    keep = book.get('research_recovery')==ROLLING
    count,continuous,halted = 0,0,None
    attempts = {x['known_at']:x for x in book['attempts']}
    fills = {x['decision_id']:x for x in book['fills'] if x['action']=='OPEN'}
    actual = []
    for at,kind,item in sorted(events,key=lambda x:AT(x[0])):
        if kind=='resume':
            check(item['allowed'] and halted and halted<item['evidence']['day'] and count==3,'RESUME_GATE')
            request = attempts[at]['request_id']
            actual.append(dict(at=at,prior=continuous,halted=halted,filled=request in fills))
            count,halted = (2 if keep else 0),None
            continue
        check(halted is None,'WHILE_HALTED')
        loss = D(item['gross'])<D(item['fees'])
        count,continuous = (count+1,continuous+1) if loss else (0,0)
        if count==3:
            halted = item['trading_day']
            stops[at] = dict(day=halted,continuous=continuous,contract=item['contract'])
    check(book['projections']['halted_products']==([['jm',halted]] if halted else []) and
          book['projections']['counters']==([['jm',count]] if settled else []),'TERMINAL_RISK')
    return dict(stops=stops,rechecks=actual,continued=sum(x['continuous']>3 for x in stops.values()),
                no_open=sum(not x['filled'] for x in actual))


def diagnosis(book,paths):
    stamp = AT('2025-09-26T14:00:00+08:00')
    key = 'JM2601','SHORT',stamp
    attempt, = [x for x in book['attempts'] if AT(x['at'])==stamp and (x['contract'],x['side'])==key[:2]]
    window = AT('2025-09-23T09:30:00+08:00')
    stops = rechecks(book)
    return dict(status=attempt['status'],result=paths[key].settled if key in paths else None,
                stops=[(at,x) for at,x in stops['stops'].items() if window<=AT(at)<=stamp],
                reviews=[x for x in stops['rechecks'] if window<=AT(x['at'])<=AT(attempt['known_at'])])


def compare(left,right,ticks,market,stats,books):
    before,after = books[left],books[right]
    delta = previous.paired.attribute(before,after,market,ticks)
    check(all(r['kind'] not in ('ADDED','REMOVED') for r in delta['rows']),'ENTRY_DRIFT')
    attr = previous.exits.attribute(before[0],after[0],market)
    check(delta['net']==D(attr['net']) and delta['cash']==D(attr['cash']),'BRIDGE')
    quarters = previous.paired.pair.quarter_deltas(stats[left]['quarters'],stats[right]['quarters'])
    sides = Counter()
    for r in delta['rows']:
        sides[r['key'][1]] += r['net']
    check(sum(sides.values())==delta['net']==sum(quarters['deltas']),'SPLIT')
    return dict(quarters=quarters,by_side=sides,**attr)


def analyze(prepared,ticks):
    protocol()
    ex = prepared[0]
    market,minutes = chain.grid.retry.Market(ex),chain.pause.s57.Market(ex)
    stats,books,pairs = {},{},{}
    for name in ARMS:
        pin,book = load_book(name,ticks)
        result,paths = previous.audit(book,ticks,market,minutes)
        stats[name] = dict(result,account=pin,focus=diagnosis(book,paths),streak=rechecks(book))
        check(stats[name]['pauses']==len(stats[name]['streak']['stops']),'PAUSE_COUNT')
        books[name] = book,paths
    for a,b in (('base','roll'),('hand','joint'),('base','hand'),('roll','joint'),('long','long_roll')):
        pairs[a+'_'+b] = compare(a,b,ticks,market,stats,books)
    geometry = {k:previous.compare(books[x],books[y],ticks,market,stats[x],stats[y])
                for k,x,y in (('reset','base','long'),('rolling','roll','long_roll'))}
    order = ('base','roll','hand','joint')
    effects = previous.effects(dict(zip(previous.SIDES,[stats[x] for x in order],strict=True)))
    def names(values):
        return {dict(long='recovery',short='management').get(k,k):v for k,v in values.items()}
    effects = {k:names(v) if k!='quarters' else [names(q) for q in v] for k,v in effects.items()}
    return store(OUTPUT,dict(protocol=PLAN,ticks=ticks,accounts=stats,pairs=pairs,geometry=geometry,effects=effects)).stem


PRIMARY = {1:'dbfaf29d888c502545a070dde33c25eba6cad6e0d3cd22fe76e40755f2c2db9f',
           2:'920e642270828ec12e83f61899fb00b73a43fc73196eded0184a7c5dd37eb0e6'}


def check_obligations(order,commands,held,bar,stamp,short):
    from scripts.research import subing_adaptive_handover73 as manager
    expected = [manager.SHORT_REASON if short else manager.LONG_REASON]
    check(order['reasons']==bar['reasons']==expected and bar['status']=='EXIT_INTENT' and
          not bar['handover'],'DIRECTION')
    earlier = [r for r in commands if r['position_id']==order['position_id'] and
               AT(r['confirmed_at'])<=AT(order['confirmed_at']) and r is not order]
    check(all(AT(r['confirmed_at'])<stamp for r in earlier) and
          Counter(r['intent_id'] for r in earlier)==Counter(r['decision_id'] for r in held),
          'OUTSTANDING_EXIT')


def check_reductions(book,paths,physical):
    """Independently verify admission of each extra reduction from fills and completed marks."""
    from scripts.research import subing_adaptive_handover73 as manager
    policy = book['management_policy']
    commands = [x['command']['value']['obligation'] for x in book['ledger_commands']
                if x['command']['kind']=='SubmitExit']
    by_order = {x['intent_id']:x for x in commands}
    legs = {v.path.position:v.legs for v in paths.values()}
    actions = {(r['contract'],AT(r['at'])):r for r in book['management']}
    outputs = []
    seen = set()
    for order in commands:
        if not set(order['reasons']).intersection(manager.REASONS):
            continue
        evidence,at = order['evidence_ids'],AT(order['confirmed_at'])
        stamp = at-chain.base.p9.TICK
        contract = order['contract']
        bar = actions[contract,stamp]
        freq = bar['frequency']
        own = legs[order['position_id']]
        opening = own[0]
        held = [r for r in own[1:] if AT(r['fill_at'])<=stamp]
        received = [r for r in own if r['decision_id']==order['intent_id']]
        transfers = [r for (c,t),r in actions.items() if c==contract and
                     AT(opening['fill_at'])<=t<stamp and r.get('handover')]
        hand = transfers[-1]['handover']
        since = AT(hand['active_since'])
        short = opening['side']=='SHORT'
        check_obligations(order,commands,held,bar,stamp,short)
        prior = manager.SHORT_PRIOR if short else manager.LONG_PRIOR
        reductions = [r for r in held if AT(r['fill_at'])<since and r['action']=='REDUCE' and
                      prior.intersection(by_order[r['decision_id']]['reasons'])]
        qty = opening['quantity']-sum(r['quantity'] for r in held)
        check(reductions and qty==bar['quantity'] and qty in (2,3) and opening['quantity']==4 and
              order['quantity']==1 and order['action']=='REDUCE' and
              hand['active_frequency']==freq and freq in ('30m','60m') and
              (short or policy!=manager.NARROW_POLICY or freq=='60m'),'QUANTITY')
        prev,now = physical[contract].pair(freq,stamp)
        check(now.known_at==at and prev.known_at<stamp and
              (prev.high<now.close<=now.ema if short else prev.low>now.close>=now.ema),'BREAK')
        for (c,t),r in actions.items():
            if c==contract and since<t<stamp and r['frequency']==freq:
                a,b = physical[c].pair(freq,t)
                check(b.close<=a.high if short else b.close>=a.low,'EARLIER_BREAK')
        position = order['position_id'],since
        check(position not in seen and evidence[:5]==[policy,hand['handover_evidence_id'],
              opening['fill_id'],prev.source,now.source] and
              evidence[5:]==[value for r in reductions for value in (r['decision_id'],r['fill_id'])],
              'RECEIPT_SOURCE')
        seen.add(position)
        history = [x for x in book['order_events'] if x['decision_id']==order['intent_id']]
        check(history and history[0]['status']=='PENDING' and AT(history[0]['at'])==at and
              len(received)<=1 and (history[-1]['status']=='FILLED')==bool(received) and
              all(AT(r['fill_at'])>at and r['quantity']==1 and r['action']=='REDUCE' for r in received),
              'EXECUTION')
        outputs.append(dict(at=at,contract=contract,side=opening['side'],frequency=freq,qty=qty,
                            terminal=history[-1]['status'],earlier=[r['fill_id'] for r in reductions],
                            received=received,receipt=order['intent_id']))
    check(len(outputs)==sum(bool(set(r['reasons']).intersection(manager.REASONS))
                            and r['status']=='EXIT_INTENT' for r in book['management']),'MANAGER')
    return outputs


def additional(prepared,ticks):
    protocol()
    ex,physical,_ = prepared
    market,minutes = chain.grid.retry.Market(ex),chain.pause.s57.Market(ex)
    original = read(OUTPUT,PRIMARY[ticks])
    stats,books,pairs,reductions = {},{},{},{}
    for name in ('base','hand','roll','joint',*NARROW):
        pin,book = load_book(name,ticks)
        if name in NARROW:
            score,paths = previous.audit(book,ticks,market,minutes)
            stats[name] = dict(score,account=pin,streak=rechecks(book))
        else:
            paths = chain.grid.audit_rounds(book,market,D(1),ticks)
            stats[name] = original['accounts'][name]
            check(stats[name]['account']==pin,'CONTROL_SHA')
        books[name] = book,paths
        if SCENARIOS[name][2]:
            reductions[name] = check_reductions(book,paths,physical)
    for left,right in (('base','narrow'),('roll','narrow_roll'),('hand','narrow'),('joint','narrow_roll')):
        pairs[left+'_'+right] = compare(left,right,ticks,market,stats,books)
    return store(OUTPUT/'narrow',dict(source=PRIMARY[ticks],protocol=ADDITION,receipts=reductions,
                       pairs=pairs,accounts={n:stats[n] for n in NARROW})).stem


SUPPLEMENT = {1:'6a3f218887918625831d8dc847a4314b8e83d16511e435439f565b94b0ec702e',
              2:'8b192d6200adbd34281456a65ba8af37cc9e48bee5d71cdbeb69c3be5a53af2f'}


def study(ticks, *, rerun=False):
    check(ticks in previous.TICKS and set(PINS)==set(RUNS),'SCOPE')
    protocol()
    prepared = chain.h.prepare(market_only=True)
    if rerun:
        for name,t in RUNS:
            if t==ticks:
                check(build(prepared,name,t)==PINS[name,t],'ACCOUNT_SHA')
    primary = analyze(prepared,ticks)
    check(primary==PRIMARY[ticks],'ANALYSIS_SHA')
    extra = additional(prepared,ticks)
    check(extra==SUPPLEMENT[ticks],'SUPPLEMENT_SHA')
    return primary,extra


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ticks',required=True,type=int,choices=previous.TICKS)
    parser.add_argument('--rerun',action='store_true',help='rebuild six offline books before auditing')
    args = parser.parse_args()
    print(study(args.ticks,rerun=args.rerun))
