"""Single offline JM15 driver. Historical labels never enter either decision stream."""
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_management71 as management
from scripts.research import subing_original_separation62 as original
from scripts.research import subing_adaptive_pause70 as pause
from scripts.research import subing_adaptive_timing61 as timing

h, grid, base = original.h, original.grid, original.h.base
digest, wire, read, store = h.w.payload_hash, h.c.short._wire, h.d.read, base.entry.store
PLAN = 'b3b1476db8d26cfe0f0a1a4c4af30983f30241fac12ba1577d89147a363e42a3'
ROOT = grid.ROOT
OUTPUT = ROOT/'output/subing-original-71/chain'
STRICT = 'original_unlabelled'
PROBE = 'candidate_rank59'
RUNS = ((STRICT, 1), (PROBE, 1), (PROBE, 2))
VERSION = 'subing_jm15_confirmed_management_study_v1'


def require(ok, msg):
    if not ok:
        raise ValueError('CHAIN71_' + msg)


def check_plan():
    head, marker, _ = (ROOT/'docs/research/subing-original-chain71.md').read_bytes().partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest() == PLAN, 'PLAN')


def bind_gate(actual, proposed, day):
    require((actual['contract'],actual['side'],actual['source'],actual['day'],actual['at'],actual['confirmed_at']) ==
            (proposed['contract'],proposed['side'],proposed['source'],day,
             proposed['at'],proposed['confirmed_at']) and
            actual['higher']==proposed['higher'] and actual['range_reason']==proposed['range_reason'] and actual['range_exit']==proposed['range_exit'],
            'ENTRY_FACTS')
    if actual['action']=='DO_NOT_OPEN':
        require(proposed['action']=='DO_NOT_OPEN' and proposed['reason']==actual['reason'], 'VETO')
    if proposed['action'].startswith('OPEN_'):
        require(actual['action']=='WAIT_EVIDENCE' and actual['gap']=='D3' and
                proposed['action']=='OPEN_'+actual['side'] and proposed['geometry']=='NEAR' and
                proposed['aligned'] and proposed['range_reason']=='P17_RANGE_EXIT_CONFIRMED', 'ADMISSION')


def signals(prepared, arm):
    check_plan()
    require(arm in (STRICT,PROBE), 'ARM')
    execution, physical, _ = prepared
    require(original.seal(prepared)==original.SEALED, 'STRICT_MARKET')
    sealed = read(original.OUTPUT, original.SEALED)
    rows, scales = {}, {}
    for contract, part in physical.items():
        tape = base.entry.Tape(part.item)
        estimator = h.rank.RankTape(tape.rows['15m'], contract=contract, frequency='15m') if arm==PROBE else None
        for cross in part.item['crossings']['15m']:
            at = timing.AT(cross['bar_end'])
            actual = original.original(tape, at)
            require(at not in rows and actual['source']==cross['source'] and
                    execution.rank1_by_day[base.entry.DAY(actual['day'])]==contract, 'SCOPE')
            if estimator is None:
                # Counterfactual opinions stay in the independent audit, outside the book.
                rows[at] = dict({k:v for k,v in actual.items() if k!='equal_volume_check'}, frequency='15m')
            else:
                scale = estimator.evaluate(cross)
                scales[contract,'15m',at] = scale
                rows[at] = h.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
                bind_gate(actual, rows[at], cross['trading_day'])
    ordered = dict(sorted(rows.items()))
    require(len(ordered)==len(sealed['rows'])==1379, 'COVERAGE')
    if arm==STRICT:
        observed = [{k:v for k,v in row.items() if k!='frequency'} for row in ordered.values()]
        require(wire(observed)==[{k:v for k,v in row.items() if k!='equal_volume_check'} for row in sealed['rows']]
                and not scales, 'STRICT')
    scale_hash = digest([scales[k] for k in sorted(scales)]) if scales else None
    identity = store(OUTPUT/'signals', dict(protocol=PLAN,arm=arm,original=original.SEALED,
                    geometry=h.rank.POLICY if scales else None,scale=scale_hash,rows=list(ordered.values()))).stem
    return ordered, scale_hash, identity


class Chain(base.Replay):
    _inputs = h.c.Replay._inputs
    _physical = h.c.Replay._physical
    runs = RUNS
    probes = {PROBE:h.rank.POLICY}
    # Forward Original routes are separate from candidate-only installers.
    original_routes = {}
    origin = original.SEALED
    market_window = '2023_2026Q1_JM15'
    directory = OUTPUT
    protocol = PLAN
    version = VERSION

    def _segment_decisions(self, physical, tape):
        return self.by_contract[physical.contract]

    def __init__(self, prepared, arm, ticks, bundle):
        routes = self.probes | self.original_routes
        require((arm,ticks) in self.runs and (arm==STRICT or arm in routes)
                and STRICT not in routes and not self.probes.keys() & self.original_routes.keys(), 'GROUP')
        ex, self.physical, _ = prepared
        self.source = ex.sources['snapshot']
        rows, self.scale_hash, self.proof = bundle
        frozen = read(self.directory/'signals', self.proof)
        require(frozen == dict(protocol=self.protocol,arm=arm,original=self.origin,
                geometry=routes.get(arm),scale=self.scale_hash,
                rows=wire(list(rows.values()))) and (arm==STRICT)==(self.scale_hash is None), 'SEAL')
        self.by_contract = {k:[] for k in self.physical}
        for row in rows.values():
            self.by_contract[row['contract']].append(row)
        super().__init__(dict(window=self.market_window), ex, 'base', 'timed', require_p9_handover=True)
        require(list(self.rows.items())==list(rows.items()) and not self.book.tape and not self.attempts, 'ORDER')
        self.managers = {k:management.ManagementReplay('jm', k, m.sessions, require_p9_handover=True)
                         for k,m in self.managers.items()}
        self.profile = grid.key(D(1),ticks)
        self.arm, self.mode, self.withheld = arm, 'confirmed71', []
        self.policy = ':'.join((self.version, self.protocol, original.e.entry.POLICY, original.e.opening.POLICY,
                               management.POLICY, base.p9.VERSION, arm, self.policy))
        b = self.book
        uid = digest((b.run_id,self.policy,self.proof,self.archives,self.signal_hash,self.profile,self.scale_hash))
        self.book = type(b)(uid, replace(b.policy, slippage_ticks=ticks), calendar=b.calendar)

    def attempt(self, minute, row, changed):
        require(self.arm!=STRICT, 'STRICT_ORDER')
        if self.arm in self.original_routes:
            require(self.confirm_original(minute, row) is True, 'ORIGINAL_QUALIFICATION')
        else:
            require(self.arm in self.probes, 'STRICT_ORDER')
        return super().attempt(minute, row, changed)

    def confirm_original(self, minute, row):
        return False


def build(prepared, arm, ticks, bundle):
    run = Chain(prepared, arm, ticks, bundle)
    body = h.c.audited_report(run.drive())
    body.update(protocol=PLAN, proof=run.proof, management_policy=management.POLICY,
                fee_factor=D(1), slippage_ticks=ticks)
    return store(OUTPUT/'accounts',body).stem


PINS = {(STRICT,1):'7445423de4b2382181f8b078005e88875482804eb455f22596732d4b255c5ecf',
        (PROBE,1):'3e15ced2ee8275303e05d2360de687b6fd144c608392d6ba317651f1590ead67',
        (PROBE,2):'50378589205804c02c52537d02ed6cc99ae02e2fe0743f2f462352522c69a6ea'}


def verify(arm, ticks, report):
    require((arm,ticks) in RUNS and report['protocol']==PLAN and report['arm']==arm and
            report['mode']=='confirmed71' and report['management_policy']==management.POLICY and
            report['slippage_ticks']==ticks and D(report['fee_factor'])==1 and
            report['costs']==grid.key(D(1),ticks) and not report['withheld'], 'IDENTITY')
    proof = read(OUTPUT/'signals',report['proof'])
    rows = report['signal_decisions']
    require(proof==dict(protocol=PLAN,arm=arm,original=original.SEALED,rows=rows,
                        geometry=h.rank.POLICY if arm==PROBE else None,scale=report['scale'])
            and len(rows)==1379 and digest(rows)==report['signals'], 'STREAM')
    require(len(report['daily'])==783 and report['minute_count']==270720 and len(report['switches'])==9, 'CLOCK')
    if arm==STRICT:
        require(report['scale'] is None and Counter(r['action'] for r in rows)==dict(
            DO_NOT_OPEN=726,WAIT_EVIDENCE=653) and not any(report[k] for k in (
                'ledger_commands','fills','order_events','attempts','positions','pending','management','closed',
                'ending_lots','pending_orders')) and all(D(x['equity'])==D(x['cash'])==D(x['close_equity'])==
                1_000_000 and x['open_quantity']==0 for x in report['daily']), 'ORIGINAL_FLAT')
    return dict(account=PINS[arm,ticks],proof=report['proof'],actions=Counter(r['action'] for r in rows),
                minutes=report['minute_count'],days=len(report['daily']),switches=len(report['switches']))


def transfers(report):
    approvals = [x['command']['value'] for x in report['ledger_commands']
                 if x['command']['kind']=='ManagementHandover']
    held = [x for x in report['management'] if x.get('handover')]
    require(len(approvals)==len(held), 'HANDOVER')
    for cmd, row in zip(approvals,held,strict=True):
        target, a, mark = cmd['target'], cmd['approval'], row['handover']
        require(row['contract']==a['contract']==target['contract'] and
                row['frequency']==a['from_frequency'] and target['supports_holding'] is True and
                mark['active_frequency']==a['to_frequency']==target['frequency'] and
                a['target_bar_end']==target['bar_end'] and
                a['known_at']==mark['active_since'] and a['evidence_id']==mark['handover_evidence_id'] and
                timing.AT(target['bar_end'])<timing.AT(target['confirmed_at'])<timing.AT(row['at']) and
                timing.AT(row['at'])+base.p9.TICK==timing.AT(a['known_at']), 'HANDOVER_PROOF')
        require(row['status']=='HANDOVER' or (row['status']=='WAIT_EVIDENCE' and
                row['reasons']==['S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK']), 'HANDOVER_STATE')
    return len(held)


def coverage(report, rounds):
    # An unresolved management decision taints the whole round for replication evidence.
    tally, first, waiting = Counter(), Counter(), Counter()
    paths, assigned, resolved = [], 0, 0
    handovers = transfers(report)
    for key, item in sorted(rounds.items(),key=lambda pair:pair[0][2]):
        opened = timing.AT(item.legs[0]['fill_at'])
        end = timing.AT(item.legs[-1]['fill_at']) if item.path.closed else None
        held = [x for x in report['management'] if x['contract']==key[0] and
                opened<=timing.AT(x['at']) and (end is None or timing.AT(x['at'])<end)]
        assigned += len(held)
        checks = [x for x in held if x['status']=='WAIT_EVIDENCE']
        waits = [x for x in checks if not x.get('handover')]
        resolved += len(checks)-len(waits)
        reduced = [x for x in item.legs if x['action']=='REDUCE']
        if waits:
            first[waits[0]['reasons'][0]] += 1
            waiting[key[1]] += 1
        category = ('closed' if end else 'open')+('_wait' if waits else '_no_wait')
        tally[category] += 1
        if reduced:
            tally[category+'_reduced'] += 1
        paths.append(dict(anchor=key,category=category,first_wait=waits[0] if waits else None,waits=len(waits),
                          reductions=len(reduced),handovers=sum(bool(x.get('handover')) for x in held),
                          steps=len(held),settled=item.settled,fills=[leg['fill_id'] for leg in item.legs]))
    require(assigned==len(report['management']) and resolved+sum(x['waits'] for x in paths)==sum(
            x['status']=='WAIT_EVIDENCE' for x in report['management']), 'MANAGEMENT_TIME')
    require(handovers==sum(x['handovers'] for x in paths), 'TRANSFER_COVERAGE')
    return dict(handovers=handovers,resolved_by_transfer=resolved,classes=tally,first_wait=first,waiting_by_side=waiting,paths=paths)


def envelope(bridge):
    """Counterfactual bound on fixed rounds only, without promising a tradable mixture."""
    require(not bridge['opening_changes'] and all(row['group'] in {
        'NO_OPEN_IN_EITHER','SAME_SCHEDULE_DIFFERENT_DECISION','SAME_LEG_SCHEDULE',
        'MANAGEMENT_OBLIGATION_CHANGED'} for row in bridge['rows']), 'SAME_OPEN')
    deltas = [D(row['net']) for row in bridge['rows']]
    lower, upper = sum(min(D(0),v) for v in deltas), sum(max(D(0),v) for v in deltas)
    require(lower+upper==D(bridge['net']), 'ENVELOPE')
    return dict(lower_delta=lower,upper_delta=upper,better=sum(v>0 for v in deltas),worse=sum(v<0 for v in deltas))


def analyze(execution):
    from scripts.research import subing_adaptive_exits71 as exits

    books = {k:read(OUTPUT/'accounts',pin) for k,pin in PINS.items()}
    original_report = books[STRICT,1]
    strict = verify(STRICT,1,original_report)
    refs,_ = timing.protocol()
    market, minutes = grid.retry.Market(execution), pause.s57.Market(execution)
    stats, reports, bridges = {}, {}, {}
    for ticks in (1,2):
        book = books[PROBE,ticks]
        fact = verify(PROBE,ticks,book)
        old_id, old = refs[ticks]
        require(all(book[k]==old[k] for k in ('terms','factors','signals','signal_decisions','scale','minute_count',
                                             'window','costs')) and
                all(book[k]==original_report[k] for k in ('terms','factors','window','switches')), 'REFERENCE')
        for name,pin,report in (('old',old_id,old),('new',fact['account'],book)):
            label = name+str(ticks)
            reports[label] = report
            rounds = grid.audit_rounds(report,market,D(1),ticks)
            clocks = check_clocks(report,market,rounds)
            plans = pause.legs.check_plans(report,market,(ticks,ticks))
            risk = pause.legs.frag.recognize_risk(report,rounds)
            checks = pause.audit(report,minutes)
            require(len(risk['halts'])==len(checks['halts']) and
                    len(risk['recoveries'])==len(checks['reviews']), 'P7')
            stats[label] = dict(account=pin,clocks=clocks,actions=fact['actions'],p6=plans,pauses=len(risk['halts']),
                       reviews=len(risk['recoveries']),pause_proof=digest(checks),filled=len(rounds),
                       **coverage(report,rounds),**timing.metrics(report,execution,market))
    for x,y in (('old1','new1'),('old2','new2'),('old1','old2'),('new1','new2')):
        bridges[x+'_'+y] = exits.attribute(reports[x],reports[y],market)
    require(D(bridges['old1_new1']['net'])+D(bridges['new1_new2']['net'])==
            D(bridges['old1_old2']['net'])+D(bridges['old2_new2']['net']), 'BRIDGE')
    bounds = {str(t):envelope(bridges[f'old{t}_new{t}']) for t in (1,2)}
    return store(OUTPUT,dict(protocol=PLAN,strict=strict,stats=stats,bridges=bridges,bounds=bounds)).stem


def check_clocks(report, market, rounds):
    """Use the native first eligible minute, including the next session when necessary."""
    attempts, events, requests = grid.retry.attempts(report)
    results = Counter()
    for (contract,side,at), attempt in attempts.items():
        if attempt['status']!='QUEUED':
            continue
        request = attempt['request_id']
        known = timing.AT(requests[request]['confirmed_at'])
        first = market.candidate_after(contract,known)
        signal = timing.AT(at)
        held = rounds.get((contract,side,signal))
        terminal, = (x for x in events[request] if x['status'] in timing.TERMINAL)
        require(signal<known and known==timing.AT(attempt['known_at']) and
                (terminal['status']=='FILLED')==(held is not None), 'REQUEST')
        if terminal['status']=='CANCELLED':
            require(first is None and terminal['reason']=='NO_LONGER_RANK1' and
                    any(x['previous']==contract and x['at']==terminal['at'] for x in report['switches']), 'ROLL')
        else:
            require(first==timing.AT(terminal['at'])>known and terminal['reason']!=timing.OUTSIDE, 'FIRST')
        if held:
            require(timing.AT(held.legs[0]['fill_at'])==first and held.legs[0]['decision_id']==request, 'FILL')
        results[terminal['status']] += 1
    require(results['FILLED']==len(rounds), 'ROUND_COUNT')
    return results


def study():
    prepared = h.prepare(market_only=True)
    for arm in (STRICT, PROBE):
        bundle = signals(prepared, arm)
        if arm==PROBE:
            refs,_ = timing.protocol()
            require(wire(list(bundle[0].values()))==refs[1][1]['signal_decisions'] and
                    bundle[1]==refs[1][1]['scale'], 'PRE_TRADE_PAIR')
        for group,ticks in RUNS:
            if group==arm:
                pin = build(prepared, arm, ticks, bundle)
                require(pin==PINS[arm,ticks], 'REBUILD')
                print(arm,ticks,pin,flush=True)
    key = analyze(prepared[0])
    print('chain',key,flush=True)
    return store(OUTPUT/'checks',dict(source=key,results=review_checks(prepared,read(OUTPUT,key)))).stem


def review_checks(prepared, summary):
    """Reconcile existing short handover and long P9 waits without rewriting that run."""
    ex, physical, _ = prepared
    market = grid.retry.Market(ex)
    results = {}
    for label in ('new1','new2'):
        scores = summary['stats'][label]
        report = read(OUTPUT/'accounts',scores['account'])
        legs = {x['fill_id']:x for x in report['fills']}
        counts, cases = Counter(), []
        for path in scores['paths']:
            row = path['first_wait']
            if not row or row['reasons'][0] not in ('S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK',
                                                    'P9_HANDOVER_NONPOSITIVE_FLOATING'):
                continue
            key,side,_ = path['anchor']
            at = timing.AT(row['at'])
            minute = market.rows[key,at].execution
            _, mark = physical[key].pair(row['frequency'],at)
            higher = physical[key].upper(row['frequency'],at,side)
            opening,*rest = [legs[x] for x in path['fills']]
            known = [x for x in rest if timing.AT(x['fill_at'])<=at]
            size = opening['quantity'] - sum(x['quantity'] for x in known)
            require(size==row['quantity']>0 and row['contract']==key and mark.close==minute.bar.close and
                    opening['side']==side and timing.AT(opening['fill_at'])<=at and
                    (higher is None or higher.bar_end<higher.confirmed_at<at), 'FIRST_WAIT_MARK')
            floating = (1 if side=='LONG' else -1)*(mark.close-D(opening['price']))*size*minute.facts.multiplier
            if side=='LONG':
                require(floating<=0, 'P9_MARK')
            policy = base.management.short_policy.short27
            target = policy.HIGHER.get(row['frequency'])
            if floating<=0:
                gate = 'NONPOSITIVE_FLOATING'
            elif target is None:
                gate = 'NO_HIGHER_IN_POLICY'
            elif higher is None or higher.supports_holding is None:
                gate = 'UPPER_UNKNOWN'
            elif not higher.supports_holding:
                gate = 'UPPER_UNSUPPORTIVE'
            elif policy.first_complete_upper(target,sixth_end=at,confirmed_at=mark.known_at,
                    sessions=[s for day in ex.calendar if day.contract==key for s in day.sessions]) is None:
                gate = 'FIRST_COMPLETE_UPPER_UNPROVEN'
            else:
                gate = 'OTHER_CHECKS_REQUIRED'
            counts[side+'_'+gate] += 1
            cases.append(dict(anchor=path['anchor'],at=at,frequency=row['frequency'],gate=gate,floating=floating,quantity=size,
                              higher=None if higher is None else dict(end=higher.bar_end,confirmed_at=higher.confirmed_at,
                              supports=higher.supports_holding,frequency=higher.frequency),opening=opening['fill_id'],received=[x['fill_id'] for x in known],
                              mark=mark.source))
        results[label] = dict(cases=cases,counts=counts)
    return results


if __name__=='__main__':
    print(study())
