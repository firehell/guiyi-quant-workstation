"""Compare actual order, receipt and management semantics of the frozen 89/91 books."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_counter95 as reverse
from scripts.research import subing_original_replay91 as replay

transfer, second = reverse.transfer, reverse.second
AT, TICK, ROOT = reverse.AT, reverse.TICK, reverse.ROOT
OUTPUT = ROOT/'output/subing-original-96/consensus'
PLAN = 'e01a5c731e73c7a4ec7000f5776787231980b8090700c39379a52de467d9096d'
REVERSE = '428d53fce5698e3c0b3c99dd09874159274645b3cb5c9b02720734aa6850ac09'
LANES = ('parent','zero','one')
CHANNELS = ('manage','handover','exit','order_event','fill')


def require(ok, reason):
    if not ok:
        raise ValueError('CONSENSUS96_'+reason)


def handover_facts(item, candidate=None):
    signed,target = item['approval'],item['target']
    known = AT(signed['known_at'])
    require(AT(target['confirmed_at'])<known-TICK and signed['target_bar_end']==target['bar_end'] and
            signed['contract']==target['contract'] and signed['to_frequency']==target['frequency'] and
            target['supports_holding'] is True,'P9_SIGNED_CLOCK')
    identity = signed['evidence_id']
    dif_policy = replay.prior.manager.POLICY
    if identity.startswith(dif_policy+':'):
        require(candidate is not None and candidate['p9_receipt']==item and candidate['candidate_approval']==identity
                and candidate['position_id']==signed['position_id'] and D(candidate['gross_floating'])>0,
                'P9_DIF_RECEIPT')
        current,upper,previous = (candidate[k] for k in ('manager_bar','upper','upper_predecessor'))
        origin = candidate['original_approval_basis']
        require(candidate['policy']==dif_policy and candidate['candidate_upper']==target and
                AT(current['known_at'])==known==AT(current['end'])+TICK and upper['end']==target['bar_end'] and
                AT(previous['known_at'])<AT(upper['end']) and upper['known_at']==target['confirmed_at'] and
                all(row['contract']==signed['contract'] for row in (current,upper,previous)),'P9_DIF_FACTS')
        clocks = (dif_policy,origin,current['source'],upper['source'],previous['source'],AT(current['end']))
        require(identity==f'{dif_policy}:{transfer.proof.payload_hash((*clocks,signed["position_id"]))}',
                'P9_DIF_SOURCE_ID')
        identity = (*clocks,candidate['remaining'],D(candidate['gross_floating']))
    return (signed['from_frequency'],signed['to_frequency'],known,identity,
            AT(target['bar_end']),AT(target['confirmed_at']))


@dataclass(frozen=True, slots=True)
class Position:
    quantity: int
    basis: tuple | None
    opening: tuple | None
    reductions: tuple
    pending: tuple
    approvals: tuple
    exit_history: tuple = ()

    @property
    def flat(self):
        return not self.quantity and not self.pending


def relation(a,b):
    """Classify equality of the observed position, excluding the cash and P7 account."""
    if a.flat and b.flat:
        return 'BOTH_FLAT'
    if a==b:
        return 'SAME_HELD_PREFIX'
    if a.quantity==b.quantity and a.quantity>0:
        return 'SAME_QUANTITY_DIFFERENT_PREFIX'
    return 'DIFFERENT_QUANTITY_OR_PENDING'


class Tape:
    def __init__(self, path, ledger, orders, rows, overrides):
        self.path = path
        self.ledger = ledger
        self.orders = orders
        self.fills = (path.opening,*path.exits)
        self.approvals = tuple(handover_facts(x,overrides.get(x['approval']['evidence_id']))
                               for x in ledger.approvals[path.position])
        self.events = defaultdict(lambda: defaultdict(list))
        self.exit_facts = {}
        for order in orders:
            known = AT(order['confirmed_at'])
            source = ledger.closes.get((path.contract,known-TICK))
            basis = ledger.period(path,known)
            facts = (order['action'],order['quantity'],tuple(order['reasons']),basis.active_frequency,
                     basis.active_since,source['source_identity'] if source else None)
            self.exit_facts[order['intent_id']] = facts
            self.events[known]['exit'].append(facts)
            for event in ledger.orders[order['intent_id']]:
                self.events[AT(event['at'])]['order_event'].append((facts,event['status'],event['reason']))
        for signed in self.approvals:
            self.events[signed[2]]['handover'].append(signed)
        for row in rows:
            at = AT(row['at'])
            require(path.entered<at+TICK and path.quantity(at)>0,'TECHNICAL_OWNER')
            source = ledger.closes.get((path.contract,at))
            self.events[at+TICK]['manage'].append((row['frequency'],row['status'],tuple(row['reasons']),
                                                   source['source_identity'] if source else None))
        for fill in self.fills:
            self.events[AT(fill['fill_at'])]['fill'].append(self.fill_facts(fill))

    def fill_facts(self, fill):
        return transfer.fill_facts(fill),self.exit_facts.get(fill['decision_id'])

    def known(self, clock):
        return {kind:tuple(sorted(rows,key=repr)) for kind,rows in self.events.get(clock,{}).items()}

    def state(self, clock):
        if self.path.entered>clock:
            return Position(0,None,None,(),(),())
        reductions = tuple(f for f in self.path.exits if AT(f['fill_at'])<=clock)
        quantity = self.path.opening['quantity']-sum(r['quantity'] for r in reductions)
        active = tuple(r for r in self.approvals if r[2]<=clock)
        receipts = Counter()
        for fill in reductions:
            receipts[fill['decision_id']] += fill['quantity']
        pending = []
        history = []
        for order in self.orders:
            ident, known = order['intent_id'], AT(order['confirmed_at'])
            if known<=clock:
                history.append((known,self.exit_facts[ident]))
                if not any(event['status'] in transfer.proof.replay.ORDER_TERMINAL and
                           AT(event['at'])<=clock for event in self.ledger.orders[ident]):
                    pending.append((self.exit_facts[ident],known,order['quantity']-receipts[ident]))
        # Reconcile fills and working obligations independently. Retain realized history at flat.
        require(0<=quantity and len(pending)<=1 and all(0<p[2]<=quantity for p in pending),'LIVE_QUANTITY')
        basis = (active[-1][1],active[-1][2]) if active else ('15m',self.path.entered)
        return Position(quantity,basis if quantity else None,self.fill_facts(self.path.opening),
                        tuple(map(self.fill_facts,reductions)),tuple(pending),active,tuple(sorted(history,key=repr)))


def compare(tapes, tagged=()):
    """Compare exact clocks and separately report first differences and later equality."""
    require(tuple(tapes)==LANES,'LANES')
    clocks = sorted(set(tagged).union(*(t.events for t in tapes.values())))
    first, relative = {},{arm:{} for arm in LANES[1:]}
    transitions, joint, trace, stats = [],[],[],Counter()
    previous, changed = 'BOTH_FLAT',False
    for now in clocks:
        before = {k:t.state(now-TICK) for k,t in tapes.items()}
        after = {k:t.state(now) for k,t in tapes.items()}
        events = {k:t.known(now) for k,t in tapes.items()}
        zero,one = LANES[1:]
        prior_state = relation(before[zero],before[one])
        current = relation(after[zero],after[one])
        unequal = []
        for channel in CHANNELS:
            p,z,o = (events[k].get(channel,()) for k in LANES)
            if z!=o:
                unequal.append(channel)
                first.setdefault(channel,dict(at=now,zero=z,one=o,pre=prior_state))
            for arm,facts in ((zero,z),(one,o)):
                if p!=facts:
                    relative[arm].setdefault(channel,dict(at=now,parent=p,observed=facts,
                                                         pre=relation(before['parent'],before[arm])))
        if unequal:
            changed = True
        if current!=previous:
            transitions.append(dict(at=now,relation=current,after_divergence=changed,
                                    quantity={k:x.quantity for k,x in after.items()}))
        previous = current
        exits = events[zero].get('exit')
        if exits and exits==events[one].get('exit'):
            cls = 'MATCHED_EXIT_SAME_STATE' if prior_state=='SAME_HELD_PREFIX' else 'MATCHED_EXIT_DIFFERENT_STATE'
            joint.append(dict(at=now,classification=cls,exits=exits,parents_match=exits==events['parent'].get('exit'),
                              prior=prior_state,quantity={k:x.quantity for k,x in before.items()},
                              prior_fill_count={k:len(x.reductions) for k,x in before.items()}))
            stats[cls] += 1
        if now in tagged or unequal or (exits and exits==events[one].get('exit')):
            trace.append(dict(at=now,before={k:asdict(x) for k,x in before.items()},
                              after={k:asdict(x) for k,x in after.items()},events=events,unequal=unequal))
    return dict(first=first,relative=relative,transitions=transitions,joint=joint,trace=trace,counts=stats)


def accounts(ticks):
    locations = [(replay.prior.OUTPUT,replay.prior.PINS[ticks]),
                 *((replay.OUTPUT,replay.PINS[ticks,arm]) for arm in replay.ARMS)]
    result = {key:transfer.read_book(folder/'accounts',pin) for key,(folder,pin) in zip(LANES,locations,strict=True)}
    parent = result['parent'][0]
    require(parent['protocol']==replay.prior.PLAN and parent['mode']==replay.prior.VERSION,'PARENT')
    for arm in replay.ARMS:
        replay.validate_book(parent,result[arm][0],ticks,arm)
    fields = ('signals','signal_decisions','terms','factors','slippage_ticks','fee_factor','minute_count')
    require(all(all(b[0][key]==parent[key] for key in fields) for b in result.values()),'FIXED_INPUTS')
    return result,dict(zip(LANES,(p for _,p in locations),strict=True))


def selected(raw):
    tagged = defaultdict(dict)
    for row in raw['rows']:
        key,clock = second.anchor_key(row['anchor']),AT(row['known'])
        require(clock not in tagged[key],'DUPLICATE_COUNTER95_CLOCK')
        tagged[key][clock] = row['frequency'],row['source']
    return tagged


def classify_reverse(events, expected):
    if not all(any((row[0],row[3])==expected for row in events[arm].get('manage',())) for arm in replay.ARMS):
        return 'MANAGER_CLOCK_NOT_SHARED'
    exits = {arm:tuple(x for x in events[arm].get('exit',()) if reverse.A20 in x[2]) for arm in LANES}
    if exits['zero'] and exits['zero']==exits['one']:
        return 'SAME_A20_EXIT'
    if exits['zero'] or exits['one']:
        return 'DIVERGENT_A20_EXIT'
    return 'NO_NEW_A20_ON_EITHER_ARM'


def account(prepared,ticks,reverse_source):
    execution,factors,_ = prepared
    physical = transfer.proof.replay.Market(execution,factors)
    minutes = {(m.execution.bar.physical_contract,m.received_at):m for m in execution.minutes}
    books,pins = accounts(ticks)
    require(all(b[0]['terms']==execution.sources['snapshot'] for b in books.values()),'MINUTE_SOURCE')
    by_position = {k:second.management_index(b[0],b[1]) for k,b in books.items()}
    orders = {k:{o['intent_id']:o for group in b[2].values() for o in group} for k,b in books.items()}
    dif = {k:{x['candidate_approval']:x for x in b[0]['dif_overrides']} for k,b in books.items()}
    direct,focus = defaultdict(set),selected(reverse_source)
    for arm in replay.ARMS:
        book,ledger,*_ = books[arm]
        for row in book['short_reviews']:
            path = ledger.rounds[row['position_id']]
            key = (path.contract,path.side,AT(path.signal_at))
            known = AT(row['known_at'])
            require(row['arm']==arm and row['quantity']==path.quantity(known-TICK)==3 and
                    row['requested']==int(arm=='one'),'DIRECT_REVIEW')
            direct[key].add(known)
    totals,only,paths = Counter(),[],[]
    all_keys = set().union(*(b[3] for b in books.values()))
    for key in sorted(all_keys):
        present = {k:b[3][key] for k,b in books.items() if key in b[3]}
        if len(present)!=len(LANES):
            only.append(dict(anchor=key,accounts=tuple(present),opened={k:p.entered for k,p in present.items()}))
            continue
        tapes = {k:Tape(p,books[k][1],books[k][2][p.position],by_position[k][p.position],dif[k])
                 for k,p in present.items()}
        tagged = direct.get(key,set()) | focus.get(key,{}).keys()
        study = compare(tapes,tagged)
        totals['COMMON_ROUNDS'] += 1
        totals.update(study['counts'])
        if not (study['first'] or any(study['relative'].values()) or tagged):
            continue
        for k,p in present.items():
            book,ledger,*_ = books[k]
            transfer.proof.audit_receipts(p,orders[k],ledger,minutes,book)
            second.witnessed_prefix(p,ledger,physical,by_position[k][p.position])
        paths.append(dict(anchor=key,direct=sorted(direct.get(key,())),counter95=sorted(focus.get(key,())),
                          net={k:D(p.closed['net']) if p.closed else None for k,p in present.items()}, **study))
    reconsidered = [dict(anchor=p['anchor'],at=r['at'],classification=classify_reverse(
                    r['events'],focus[p['anchor']][r['at']]))
                    for p in paths for r in p['trace'] if r['at'] in p['counter95']]
    absent = [dict(anchor=k,at=sorted(times)) for k,times in focus.items()
              if not all(k in b[3] for b in books.values())]
    require(len(reconsidered)+sum(len(x['at']) for x in absent)==len(reverse_source['rows']),'COUNTER95_COVERAGE')
    return dict(accounts=pins,totals=totals,non_common_entries=only,paths=paths,
                counter95=dict(classified=Counter(x['classification'] for x in reconsidered),
                               rows=reconsidered,absent=absent))


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-consensus96.md').read_bytes()
    require(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PROTOCOL')
    source = replay.read(reverse.OUTPUT,REVERSE)
    require(source['protocol']==reverse.PLAN,'SOURCE95')
    return dict(protocol=PLAN,counter95=REVERSE,
                results={t:account(prepared,t,source['results'][str(t)]) for t in (1,2)})


if __name__=='__main__':
    print(replay.store(OUTPUT,report(replay.chain.h.prepare(market_only=True))))
