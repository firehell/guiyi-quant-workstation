"""Compare Original holding receipts and cold restart across the two offline account routes."""
from dataclasses import asdict
from decimal import Decimal as D

from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_adaptive_account47 as original_driver
from scripts.research import subing_original_holding93 as holding
from scripts.research import subing_original_portfolio93 as shared
from scripts.research import subing_original_route93 as single

ROOT = single.chain.ROOT
OUTPUT = ROOT/'output/subing-original-97/management'
POLICY = 'subing_original97_shared_holding_parity_v1'
SHARED93 = 'c72a0211b54e98490b6d818d3bbce27388d44ccdf3e0dc48f38fe57d623705e4'
SINGLE93 = '416088219c2974944ba7961c47f1c47f3d9686847047130163d39b0e9e61a4b1'
HOLDING93 = '298a0b43c01dd5ed2f646e184c7a055585cc0403fae558759133a13611cff66b'
MANAGER_FIELDS = ('state','cursor','opening_fill','last_endpoint','managed','completed_count',
                  'interrupted','_s1_first','_s1_second')


def require(ok, why):
    if not ok:
        raise ValueError('MANAGEMENT97_'+why)


def shared_checkpoint(engine):
    require(all(m.b17_reclassification is None for m in engine.managers.values()),'PARTIAL_B17')
    state = {k:{f:getattr(m,f) for f in MANAGER_FIELDS} for k,m in engine.managers.items()}
    book = engine.book
    batches = [shared.journal.record(c) for c in book.tape if isinstance(c,MinuteBatch)]
    return dict(run=book.run_id,minutes=len(batches),input_minutes=single.chain.digest(batches),
                ledger=single.chain.digest(shared.journal.projection(book)),
                managers=single.chain.digest(single._stable(state)),
                decisions=single.chain.digest((engine.management,engine.reads,engine.b17_reclassifications)))


def reconstruct_shared(factory, batches, checkpoint):
    """Recompute the same manager state from the original minutes, not a ledger-only snapshot."""
    require(type(checkpoint['minutes']) is int and 0<checkpoint['minutes']<=len(batches),'OFFSET')
    engine = factory()
    require(engine.book.run_id==checkpoint['run'] and not engine.book.tape,'RUN')
    for batch in batches[:checkpoint['minutes']]:
        engine.advance(batch)
    require(shared_checkpoint(engine)==checkpoint,'RESTORE_PREFIX')
    return engine


def observation(book, manager):
    key = manager.contract
    position = book.positions.get(key)
    pending = book.pending_exits.get(key)
    return dict(quantity=position.quantity if position else 0,
                position_cost=tuple((x.price,x.trading_day,x.quantity) for x in position.lots) if position else (),
                period=book.management_period(key) if position else None,
                pending=None if pending is None else (pending.action,pending.quantity,pending.remaining,
                                                       pending.confirmed_at,pending.reasons),
                open=bool(book.pending_opens.get(key)),cash=book.cash,
                fills=tuple((x.action,x.side,x.quantity,x.price,x.fee,x.gross,x.fee_kind,x.fill_at,x.bar_source)
                            for x in book.fills if x.contract==key))


def compare_holding(one,many,contract):
    a,b = observation(one.book,one.managers[contract]),observation(many.book,many.managers[contract])
    require(a==b,'NATIVE_OWNERSHIP_PARITY')
    require(one.managed==many.management,'HOLDING_DECISION_PARITY')
    left = [x['order'] | dict(intent_id=None,position_id=None) for x in one.b17_reclassifications]
    right = [x['order'] | dict(intent_id=None,position_id=None) for x in many.b17_reclassifications]
    require(left==right,'B17_PROVENANCE_PARITY')
    return a


def historical_shared():
    report = shared.run()
    require(single.chain.digest(report)==SHARED93 and not report['management'],'HISTORICAL_93_IDENTITY')
    account=single.chain.read(single.OUTPUT/'accounts',SINGLE93)
    require(account['mode']==single.VERSION and account['arm']==single.ARM and not account['fills'] and
            not account['management'] and not account['pending'],'SINGLE_93_ACCOUNT')
    matched=single.compare_shared(account['signal_decisions'],report)
    return dict(report=SHARED93,single=SINGLE93,matched=matched,shared_clocks=report['commands']['MinuteBatch'],
                tape=report['tape_sha256'],
                accepted=sum(1 for row in report['rows'] if row['account']['result']=='RESEARCH_OPEN_QUEUED'),
                management=len(report['management']),independent_score=report['independent_score'])


class GivenSingle(original_driver.Replay):
    """One already-authorized study entry. Use the same single-account holding driver."""

    def __init__(self, book, part, settles, sessions):
        self.book,self.settlements=book,settles
        key=part.contract
        self.managers={key:holding.ManagementReplay('jm',key,sessions,require_p9_handover=True)}
        self.segments={key:(shared.admission.TAPE(part.item),part)}
        self.rows={}
        self.daily,self.managed,self.switches,self.b17_reclassifications=[],[],[],[]
        self.peak,self.dd=book.cash,D(0)

    def manage(self, minute):
        super().manage(minute)
        key=minute.execution.bar.physical_contract
        owner=self.managers[key]
        if review:=owner.b17_reclassification:
            require(asdict(self.book.pending_exits[key])==review['order'],'SINGLE_B17_RECEIPT')
            self.b17_reclassifications.append(review)
            owner.b17_reclassification=None


class GivenShared(shared._Route):
    def _evaluate(self, minute, changed):
        return None


def replay_given(execution, part, path, commands):
    at=holding.AT(path.signal_at)
    end=holding.AT(path.closed['exit'])
    key=path.contract
    basis,submissions=map(shared.journal._command,commands)
    request,=submissions.requests
    require((basis.contract,basis.frequency,basis.bar_end,request.decision_id)==
            (key,'15m',at,path.position) and request.confirmed_at==at+shared.TICK,'GIVEN_ENTRY')
    selected=tuple(m for m in execution.minutes if at<=m.received_at<=end and m.active_rank1)
    require(selected and selected[0].received_at==at and selected[-1].received_at==end and
            all(m.execution.bar.physical_contract==key for m in selected),'GIVEN_REAL_CONTRACT_SCOPE')
    days={m.execution.bar.trading_day for m in selected}
    calendar=tuple(c for c in execution.calendar if c.contract==key and c.sessions[0].trading_day in days)
    sessions=tuple(s for c in calendar for s in c.sessions)
    book=shared.p9.Account('given-single97',ResearchPolicy(('jm',)),calendar=calendar)
    one=GivenSingle(book,part,execution.settlement,sessions)
    peer=shared.p9.Account('given-shared97',ResearchPolicy(('jm','rb')),calendar=calendar)
    many=GivenShared(peer,{key:shared.admission.TAPE(part.item)},{},())
    for i,minute in enumerate(selected):
        one.advance((minute,))
        many.advance(MinuteBatch((minute,)))
        if i==0:
            for lane in (one,many):
                a=lane.book
                a.apply(basis)
                a.apply(submissions)
                require(a.pending_opens.get(key)==request,'GIVEN_OPEN_NOT_ACCEPTED')
                lane.managers[key].queue(EntryIntent(request.decision_id,'jm',key,path.side,request.confirmed_at,
                    '15m',at,minute.execution.bar.trading_day))
        facts=compare_holding(one,many,key)
    projected=[(f.action,f.side,f.quantity,f.price,f.fee,f.gross,f.fee_kind,f.fill_at,f.bar_source) for f in book.fills]
    archived=[(f['action'],f['side'],f['quantity'],D(f['price']),D(f['fee']),D(f['gross']),f['fee_kind'],
               holding.AT(f['fill_at']),f['bar_source']) for f in (path.opening,*path.exits)]
    require(projected==archived and not book.positions and not book.pending_exits,'GIVEN_FROZEN_RECEIPTS')
    return dict(contract=key,side=path.side,signal=at,minute_count=len(selected),legs=facts['fills'],
                handovers=[asdict(cmd) for cmd in book.handover_commands.values()],
                management=one.managed,b17=one.b17_reclassifications,
                net=book.cash-book.policy.initial_cash)


def real_cases(prepared):
    execution,factors,_=prepared
    archived=holding.replay
    pin=archived.PINS[archived.chain.PROBE,1]
    report,ledger,orders,paths,_=holding.transfer.read_book(archived.OUTPUT/'accounts',pin)
    study=archived.read(holding.OUTPUT,HOLDING93)['results']['1']
    require(study['account']==pin and report['terms']==execution.sources['snapshot'],'SOURCE84')
    first=study['b17_legacy'][0]['anchor']
    long=paths[first[0],first[1],holding.AT(first[2])]
    short=next(path for _,path in sorted(paths.items(),key=lambda item: item[0][2]) if path.side=='SHORT' and
        path.closed and any(s['approval']['from_frequency']=='15m' and s['approval']['to_frequency']=='30m'
                            for s in ledger.approvals[path.position]) and
        any(holding.transfer.proof.A20_ORDERS.intersection(order['reasons']) for order in orders[path.position]))
    command_at={row['after']:row['command'] for row in report['ledger_commands'] if row['command']['kind']=='Basis'}
    cases=[]
    for path in (long,short):
        opening,=(row for row in report['ledger_commands'] if row['command']['kind']=='SubmitOpenings' and
                 any(r['decision_id']==path.position for r in row['command']['value']['requests']))
        cases.append(replay_given(execution,factors[path.contract],path,(command_at[opening['after']],opening['command'])))
    require(cases[0]['b17'] and any(cmd['approval']['to_frequency']=='30m' for cmd in cases[1]['handovers']),
            'REAL_BRANCH_COVERAGE')
    return dict(account84=pin,source93=HOLDING93,cases=cases)


if __name__=='__main__':
    print(single.chain.store(OUTPUT,dict(policy=POLICY,historical=historical_shared(),
                                        given=real_cases(single.chain.h.prepare(market_only=True)))))
