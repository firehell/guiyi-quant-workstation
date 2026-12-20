"""Isolate adverse opening and exit ticks on the frozen continuous JM joint policy."""
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant import subing_original_risk24 as p6
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy, _quote
from scripts.research import subing_adaptive_boundary61 as bound
from scripts.research import subing_adaptive_fragility63 as frag
from scripts.research import subing_adaptive_joint62 as joint
from scripts.research import subing_adaptive_streak57 as streak

base,h,f,w,c,t = joint.base,joint.history,joint.friction,joint.w,joint.c,joint.timing
AT,ZERO = f.AT,D(0)
PLAN = '61902d2be59e2d247dd6dede61d662484bdffa83528d72de1ccffbdd8fee54d5'
SOURCE = frag.SOURCE
OUTPUT = f.ROOT/'output/subing-adaptive-66/legs'
SPLITS = ((1,1),(2,1),(1,2),(2,2))


def check(ok, why):
    if not ok:
        raise ValueError('LEGS66_' + why)


@dataclass(frozen=True)
class Policy(ResearchPolicy):
    exit_ticks: int = 1

    def __post_init__(self):
        super().__post_init__()
        check(type(self.exit_ticks) is int and (self.slippage_ticks,self.exit_ticks) in SPLITS and
              self.fee_factor==1,'POLICY')


class Account(bound.Account):
    def __post_init__(self):
        super().__post_init__()
        check(isinstance(self.policy,Policy),'IMMUTABLE_LEG_POLICY')
        self._exit_policy = replace(self.policy,slippage_ticks=self.policy.exit_ticks)

    def _try_close(self, row, received):
        if row.execution.bar.physical_contract not in self.pending_exits:
            return super()._try_close(row,received)
        original = self.policy
        self.policy = self._exit_policy
        try:
            return super()._try_close(row,received)
        finally:
            self.policy = original

    def estimate(self, basis):
        # The native estimator exposes only a one-setting policy. Bind the same
        # P6 inputs and call its existing two-leg sizing function.
        rules = p6.rules
        at = basis.bar_end
        row = self.marks.get(basis.contract)
        check(row is not None and row.active_rank1 and self.last_at==row.received_at==self.last_received_at==at and
              row.execution.bar.bar_end==at and self.rank1.get(row.execution.bar.product)==basis.contract and
              basis.frequency in ('15m','30m','60m','1d'),'P6_CURRENT_OPENING_BAR')
        bar = row.execution.bar
        session = self._active_session(bar)
        check(session is not None,'P6_SESSION')
        day = bar.trading_day
        entry = rules.capital.EntryPrice(basis.contract,day,basis.frequency,basis.side,bar.close,at,bar.source_identity)
        average = rules.Average(basis.contract,basis.frequency,day,at,at,basis.ema,basis.source_identity,'EMA21')
        terms = rules.capital.ExecutionReceipt(row.execution.facts,row.facts_known_at,row.minimum_order,row.maximum_order,bar.source_identity)
        return rules.review_sizing(at=at,entry=entry,average=average,execution=terms,
                                   costs=rules.capital.KnownCosts(self.policy.slippage_ticks,self.policy.exit_ticks,at,p6.VERSION),
                                   completion=rules.Completion(basis.contract,basis.frequency,at,at,session,
                                                               session==self._windows[basis.contract,day][-1]))


def protocol():
    raw = (f.ROOT/'docs/research/subing-adaptive-legs66.md').read_bytes()
    plan,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(plan).hexdigest()==PLAN,'PLAN')
    refs = frag.protocol()
    source = f.holding.read(joint.OUTPUT,SOURCE)
    check(source['equivalent'] and source['protocol']==joint.PLAN and all(
        source['results'][str(k)]['accounts']['joint']['account']==digest for k,(digest,_) in refs.items()),'BOUNDARY')
    return refs


def record(run, execution, coords, parent):
    book = run.book
    recovered = Account(book.run_id,book.policy,calendar=book.calendar)
    others, offset = [], 0
    for command in book.tape:
        if isinstance(command,MinuteBatch):
            exact = execution.minutes[offset:offset+len(command.rows)]
            check(command.rows==exact,'RESTORE_MINUTES')
            recovered.apply(MinuteBatch(exact))
            offset += len(exact)
        else:
            raw = base.journal.record(command)
            others.append(dict(after=offset,command=raw))
            recovered.apply(base.journal._command(raw))
    actual = base.journal.projection(book)
    check(offset==len(execution.minutes) and base.journal.projection(recovered)==actual and
          recovered.fills==book.fills and recovered.order_events==book.order_events and
          recovered.daily==book.daily and recovered.policy==book.policy,'RESTART_PARITY')
    index = {fill.fill_id:fill for fill in book.fills}
    closed = [dict(contract=r.contract,entry=index[r.fill_ids[0]].fill_at,side=index[r.fill_ids[0]].side,
                   exit=r.closed_at,net=r.gross-r.fees,legs=r.fill_ids) for r in book.closed_rounds]
    in_ticks,out_ticks = coords
    return dict(protocol=PLAN,parent=parent,source=SOURCE,entry_ticks=in_ticks,exit_ticks=out_ticks,fee_factor=D(1),
                version=run.policy,run_id=book.run_id,window=run.window,terms=run.archives[0],factors=run.archives[1],
                signals=run.signal_hash,switches=run.switches,lane=run.lane,costs=run.profile,minute_count=offset,
                fees=sum((x.fee for x in book.fills),ZERO),gross=sum((x.gross for x in book.fills),ZERO),
                settled_net=run.daily[-1]['equity']-book.policy.initial_cash,minute_drawdown=run.dd,
                closed=closed,pending_orders=len(book.pending_opens)+len(book.pending_exits),
                ending_lots=sum(p.quantity for p in book.positions.values()),attempts=run.attempts,
                management=run.managed,daily=run.daily,projections=actual,ledger_commands=others,
                fills=[asdict(x) for x in book.fills],order_events=[asdict(x) for x in book.order_events],
                arm=run.arm,mode=run.mode,scale=run.scale_hash,withheld=run.withheld,
                signal_decisions=list(run.rows.values()),positions=[asdict(x) for x in book.positions.values()],
                pending=[asdict(x) for x in (*book.pending_opens.values(),*book.pending_exits.values())])


def replay(prepared, late, reference, waits, coords):
    digest, before = reference
    ent,exit_ = coords
    run = h.Replay(prepared,'rank59','base',late)
    original = run.book
    run.rows = joint.filt.filtered(run.rows,waits)
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    check((run.signal_hash,run.scale_hash,c.short._wire(list(run.rows.values())))==
          (before['signals'],before['scale'],before['signal_decisions']),'BASE_SIGNALS')
    run.arm = before['arm']
    run.profile = f'entry{ent}_exit{exit_}'
    run.policy = before['version']+':'+PLAN
    uid = w.payload_hash((before['run_id'],run.policy,SOURCE,coords))
    policy = Policy(**dict(asdict(original.policy),slippage_ticks=ent,exit_ticks=exit_))
    run.book = Account(uid,policy,calendar=original.calendar)
    report = record(run.drive(),prepared[0],coords,digest)
    return base.entry.store(OUTPUT/'accounts',report).stem


def audit_rounds(report, market, coords):
    entry_ticks,exit_ticks = coords
    ledger = f.holding.Ledger(report)
    positions = {p['position_id']:p for p in report['positions']}
    result = {}
    for path in ledger.rounds.values():
        anchor = path.contract,path.side,AT(path.signal_at)
        check(anchor not in result,'ROUND_ANCHOR')
        legs = path.opening,*path.exits
        opened = path.opening
        direction = 1 if path.side=='LONG' else -1
        net = ZERO
        for leg in legs:
            at = AT(leg['fill_at'])
            row = market.rows[path.contract,at]
            bar,facts = row.execution.bar,row.execution.facts
            first = leg is opened
            price,rejected = _quote(row,path.side,first,entry_ticks if first else exit_ticks)
            mark = 'open' if first else 'close_today' if leg['trading_day']==opened['trading_day'] else 'close'
            count = leg['quantity']
            gross = ZERO if first else direction*count*(price-D(opened['price']))*facts.multiplier
            fee = count*facts.fees.amount(mark,price,facts.multiplier)
            pending, = (ev for ev in ledger.orders[leg['decision_id']] if ev['status']=='PENDING')
            check(rejected is None and at==AT(leg['bar_end']) and at>max(AT(pending['at']),row.facts_known_at) and
                  facts.physical_contract==leg['contract']==path.contract and str(bar.trading_day)==leg['trading_day'] and
                  (bar.source_identity,facts.source_id,facts.fees.source_id)==
                  (leg['bar_source'],leg['execution_source'],leg['fee_source']) and
                  (price,mark,gross,fee)==(D(leg['price']),leg['fee_kind'],D(leg['gross']),D(leg['fee'])) and
                  row.minimum_order<=count<=min(row.maximum_order,bar.volume) and
                  (not first or row.active_rank1 and count==4*row.minimum_order),'MIXED_LEG_PROOF')
            net+=gross-fee
        floating,close = ZERO,ZERO
        if path.closed is None:
            bar,terms = market.end.execution.bar,market.end.execution.facts
            pos = positions[path.position]
            check(path.contract==pos['contract']==bar.physical_contract and pos['side']==path.side and
                  all(D(lot['price'])==D(opened['price']) and lot['trading_day']==opened['trading_day']
                      for lot in pos['lots']), 'FINAL_PHYSICAL')
            quantity = sum(x['quantity'] for x in pos['lots'])
            mark = market.execution.physical_settlement[path.contract,bar.trading_day]
            margin_value = lambda price: direction*quantity*terms.multiplier*(price-D(opened['price']))
            floating,close = margin_value(mark),margin_value(bar.close)
        result[anchor] = f.Round(path,legs,net,floating,close)
    day = report['daily'][-1]
    check((sum(r.realized for r in result.values()),sum(r.settled for r in result.values()),
           sum(r.realized+r.close_floating for r in result.values()))==
          (D(day['cash'])-1_000_000,D(report['settled_net']),D(day['close_equity'])-1_000_000),'BALANCE')
    return result


def check_plans(report, market, coords):
    entry,exit_ = coords
    plans = report['projections']['opening_plans']
    _,_,requests = f.retry.attempts(report)
    check(requests.keys()==plans.keys(),'P6_REQUESTS')
    for ident,(basis,plan) in plans.items():
        at,contract = AT(basis['bar_end']),basis['contract']
        row = market.rows[contract,at]
        bar,facts = row.execution.bar,row.execution.facts
        side = basis['side']
        sign = 1 if side=='LONG' else -1
        stop = D(basis['ema'])-sign*15
        tick_protection = p6.rules._adverse_tick(stop,facts.tick_size,side)
        quote = bar.close+sign*facts.tick_size*entry
        planned = p6.rules.planned_loss(quote,tick_protection,side,facts,exit_)
        request = requests[ident]
        check(plan['status']=='P6_RISK_ESTIMATED' and D(plan['formula_price'])==D(request['risk_stop'])==stop and
              D(plan['execution_protection'])==tick_protection and D(plan['exit_with_slippage'])==
              (tick_protection-sign*facts.tick_size*exit_) and D(plan['loss_per_lot'])==planned and
              plan['target_lots']==request['quantity']==4*row.minimum_order and
              D(plan['target_loss'])==planned*request['quantity'], 'MIXED_P6_PLAN')
    return len(plans)


def obligation(ledger, report):
    from_management = {x['obligation']['intent_id']:x['obligation'] for x in report['projections']['management_closes']
                       if x['obligation'] is not None}
    return from_management | ledger.exits


def matched_delay(low, high, old, new, market):
    low_ledger,high_ledger = (f.holding.Ledger(r) for r in (low,high))
    low_orders,high_orders = obligation(low_ledger,low),obligation(high_ledger,high)
    quote = t.exit_quotes(high,new,market,2)
    rows = []
    for failed in quote:
        if failed['quote']['prior_issue'] is not None:
            continue
        anchor,identifier,at = failed['anchor'],failed['order'],failed['at']
        lower = old.get(anchor)
        before = next((leg for leg in lower.legs[1:] if AT(leg['fill_at'])==at),None) if lower else None
        smaller,larger = (low_orders.get(before['decision_id']) if before else None),high_orders.get(identifier)
        def terms(o):
            return o['action'],o['quantity'],o['confirmed_at'],tuple(o['reasons'])
        equivalent = bool(smaller and larger and terms(smaller)==terms(larger))
        rows.append(dict(**failed,one_tick_fill=before,one_tick_obligation=smaller,
                         two_tick_obligation=larger,matched_obligation=equivalent))
    strict = [x for x in rows if x['matched_obligation']]
    later = [x for x in strict if x['next_fill'] is not None]
    return dict(two_tick_failures=len(quote),one_tick_price_compatible=len(rows),same_earlier_order=len(strict),
                same_earlier_order_rounds=len({r['anchor'] for r in strict}),
                proven_delay_minutes=[x['delay_minutes'] for x in later],events=rows)


def effects(values):
    # Storage order is 1/1, 2/1, 1/2, 2/2.
    change = joint.effects(values)
    return dict(open_only=change['session_only'],exit_only=change['box_only'],interaction=change['interaction'],
                open_allocated=change['session_allocated'],exit_allocated=change['box_allocated'],combined=change['joint'])


def name(coords):
    return f'{coords[0]}/{coords[1]}'


def analyze(prepared, refs, ids):
    ex = prepared[0]
    market = f.retry.Market(ex)
    risk_market = streak.Market(ex)
    accounts, metrics, rounds = {},{},{}
    check(set(ids)=={(1,2),(2,1)} and len(set(ids.values()))==2,'MIXED_GRID')
    for coords in SPLITS:
        ent,exit_ = coords
        parent, original = refs[ent]
        if ent==exit_:
            digest, report = parent,original
        else:
            digest = ids[coords]
            report = f.holding.read(OUTPUT/'accounts',digest)
            check((report['protocol'],report['source'],report['parent'],report['entry_ticks'],report['exit_ticks'],
                   D(report['fee_factor']))==(PLAN,SOURCE,parent,ent,exit_,1),'MIXED_ACCOUNT_IDENTITY')
        joint.verify_report(report,dict(original,costs=report['costs']),original['signal_decisions'],market)
        audits = audit_rounds(report,market,coords)
        audit_risk = frag.recognize_risk(report,audits)
        count = check_plans(report,market,coords)
        fills = defaultdict(list)
        for leg in report['fills']:
            fills[AT(leg['fill_at'])].append(leg)
        _,days,_ = streak.funding(report,risk_market,fills,set())
        check(len(days)==len(audit_risk['daily_triggers']),'P7_DAILY')
        key = name(coords)
        accounts[key] = report
        rounds[key] = audits
        metrics[key] = dict(account=digest,opening_plans=count,streak_pauses=len(audit_risk['halts']),
                            p7_blocks=len(audit_risk['blocked']),**t.metrics(report,ex,market))
        print('audited',key,digest,report['settled_net'],flush=True)
    keys = [name(k) for k in SPLITS]
    components = {k:effects([metrics[n][k] for n in keys]) for k in ('net','realized','floating','fees')}
    quarters = [dict(end=group[0]['end'],**effects([r['net'] for r in group]))
                for group in zip(*(metrics[n]['quarters'] for n in keys),strict=True)]
    check(all(sum(q[k] for q in quarters)==components['net'][k] for k in components['net']) and
          all(components['realized'][k]+components['floating'][k]==v for k,v in components['net'].items()),'QUARTER_BRIDGE')
    edges = {}
    for a,b in ((0,1),(0,2),(1,3),(2,3),(0,3)):
        k,q = keys[a],keys[b]
        pair = t.compare(accounts[k],accounts[q],rounds[k],rounds[q],market,SPLITS[a][0],SPLITS[b][0])
        if (SPLITS[a][1],SPLITS[b][1])==(1,2):
            pair['exit_delays'] = matched_delay(accounts[k],accounts[q],rounds[k],rounds[q],market)
        edges[k+':'+q] = pair
    return dict(protocol=PLAN,source=SOURCE,accounts=metrics,attribution=components,quarters=quarters,edges=edges)


def study(account_digests=None):
    refs = protocol()
    prepared = h.prepare(market_only=True)
    origins,late,_,narrow = joint.protocol()
    waits,_,_ = joint.prove_filter(prepared,joint.geometry(origins[1][1]),narrow)
    ids = {} if account_digests is None else dict(account_digests)
    if account_digests is None:
        for ent,exit_ in ((1,2),(2,1)):
            ids[ent,exit_] = replay(prepared,late,refs[ent],waits,(ent,exit_))
            print('mixed',ent,exit_,ids[ent,exit_],flush=True)
    return base.entry.store(OUTPUT,analyze(prepared,refs,ids))


if __name__=='__main__':
    print(study())
