"""An offline shared-account route for independently re-evaluated Original entries."""
from collections import Counter, defaultdict
from bisect import bisect_right
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk22 as risk, subing_original_risk23 as p7, subing_original_risk27 as p9
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.account import OpenRequest, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from scripts.research.subing_adaptive_account47 import frozen_management_close
from scripts.research import subing_adaptive_management47 as physical
from scripts.research import subing_original_admission87 as admission
from scripts.research import subing_original_basis25 as basis25
from scripts.research import subing_original_discipline83 as discipline
from scripts.research import subing_original_holding93 as management
from scripts.research import subing_original_portfolio84 as prior
from scripts.research import subing_original_risk27 as journal
from scripts.research import subing_original_shared84 as source


AT, DAY, TICK = datetime.fromisoformat, date.fromisoformat, prior.TICK
RUN = 'subing_original93_shared_p9_forward_v1'
TERMINAL = frozenset(('FILLED','PARTIAL','REJECTED','CANCELLED','EXPIRED','SUPERSEDED'))


def require(ok, tag):
    if not ok:
        raise ValueError('PORTFOLIO93_'+tag)


class Account(basis25.Account,p9.Account):
    """Enforce immutable 84 market facts and retain native P6/P7/P9 and execution."""


def facts(market):
    """Replay indicators on the sealed raw rows and retain the authenticated opening-basis prefix."""
    items,bases={},{}
    for frequency,rows in market['rows']['jm'].items():
        state=source.clock.clock.Series(frequency)
        state.structure=None
        for raw in rows:
            contract=raw['contract']
            state.step(source.clock.clock._raw(raw))
            current=state.bars[-1]
            at=AT(current['bar_end'])
            phase='OWNED' if raw['trading_day'] in prior.shared.DAYS else 'LISTING_PREFIX'
            fields={k:str(current[k]) if current[k] is not None else None for k in ('ema','dif','dea')}
            bar=source._bar(current,'jm',contract,frequency)
            bar.update(fields,phase=phase,epoch=f'{contract}:{frequency}',source=state.source,
                       factor_ready=all(x is not None for x in fields.values()))
            if len(state.bars)>1 and current['ema'] is not None and state.bars[-2]['ema'] is not None:
                bar['ema_slope']=str(D(str(current['ema']))-D(str(state.bars[-2]['ema'])))
            items.setdefault(contract,defaultdict(list))[frequency].append(bar)
            bases[contract,frequency,at]=state.source
    return ({contract:admission.TAPE(dict(product='jm',physical_contract=contract,
                         frequencies={f:dict(bars=bars) for f,bars in streams.items()})) for contract,streams in items.items()},bases)


def crossing(tape, at):
    pair=tape.pair('15m',at)
    if pair is None or not all(b['factor_ready'] for b in pair):
        return None
    old,new=pair
    point=cross_point((float(old['dif']),float(old['dea'])),float(new['dif']),float(new['dea']))
    if point.cross not in ('GOLDEN','DEATH') or new['phase']!='OWNED':
        return None
    return dict(new,product=tape.product,physical_contract=tape.contract,frequency='15m',
                direction='LONG' if point.cross=='GOLDEN' else 'SHORT',height=str(point.height))


def _visible(tape, at):
    return admission.TAPE(dict(product=tape.product,physical_contract=tape.contract,
        frequencies={f:dict(bars=rows[:bisect_right(tape.ends[f],at)]) for f,rows in tape.rows.items()}))


class _Route:
    def __init__(self,book,tapes,bases,library):
        self.book,self.tapes,self.bases,self.library=book,tapes,bases,library
        self.calendar={(cal.contract,cal.sessions[0].trading_day):cal for cal in book.calendar}
        self.managers={contract:management.ManagementReplay('jm',contract,
            [s for (c,_),item in self.calendar.items() if c==contract for s in item.sessions],
            require_p9_handover=True) for contract in tapes}
        self.reads=[]
        self.management=[]
        self.b17_reclassifications=[]

    def _align(self, key):
        owner,book=self.managers[key],self.book
        if (pending:=book.pending_exits.get(key)) is not None and pending!=owner.pending:
            require(pending.action=='CLEAR','EXTERNAL_PROTECTION')
            owner.protect(pending)

    def _manage(self, minute):
        book=self.book
        bar=minute.execution.bar
        at,key=bar.bar_end,bar.physical_contract
        owner,tape,position=self.managers[key],self.tapes[key],book.positions[key]
        frequency=owner.state.period.active_frequency
        require(owner.state.period==book.management_period(key),'MANAGER_STATE')
        if book.expects_management_close(key):
            frozen=frozen_management_close(tape,bar,frequency,position)
            if frozen is None:
                pair=tape.pair(frequency,at)
                require(pair is not None and pair[1]['phase']=='OWNED' and
                        all(row['factor_ready'] for row in pair),'MANAGEMENT_PREFIX')
                before,now=(physical.CompletedBar.read('jm',key,frequency,row) for row in pair)
                require(now.known_at==at+TICK and now.close==bar.close and now.trading_day==bar.trading_day,'MANAGEMENT_MARK')
                command=p9.ManagementClose(position.position_id,key,frequency,at,now.known_at,now.close,now.source)
            else:
                command=frozen
            book.apply(command)
            self._align(key)
            if owner.pending and owner.pending.action=='CLEAR':
                self.management.append(dict(contract=key,at=at,frequency=frequency,status='ACCOUNT_CLEAR',
                                            reasons=owner.pending.reasons))
            else:
                require(frozen is None,'P9_FROZEN_CLEAR_RECEIPT')
                target=physical.short_policy.short27.HIGHER.get(frequency)
                upper=tape.pair(target,at,earlier=True) if target and target in tape.rows else None
                support=None
                if upper and all(row['factor_ready'] for row in upper):
                    old,current=(physical.CompletedBar.read('jm',key,target,row) for row in upper)
                    good=current.close>current.ema if position.side=='LONG' else current.close<current.ema<old.ema and current.dif<current.dea
                    support=HoldingObservation('jm',key,target,current.end,current.known_at,good)
                sign=1 if position.side=='LONG' else -1
                multiplier=minute.execution.facts.multiplier
                gross=sum((bar.close-lot.price)*sign*lot.quantity*multiplier for lot in position.lots)
                step=owner.completed(before,now,gross_floating=gross,upper=support)
                if step['exit'] and step['exit']!=book.pending_exits.get(key):
                    book.apply(SubmitExit(step['exit']))
                period=step['handover']
                if period:
                    require(support is not None,'HANDOVER_WITHOUT_UPPER')
                    approve=HandoverApproval(period.handover_evidence_id,position.position_id,'jm',key,frequency,
                                             period.active_frequency,support.bar_end,now.known_at)
                    book.apply(p9.ManagementHandover(approve,support))
                    require(book.management_period(key)==period,'P9_HANDOVER_RECEIPT')
                if review:=owner.b17_reclassification:
                    pending=book.pending_exits.get(key)
                    require(pending is not None and asdict(pending)==review['order'],'B17_BOOK_RECEIPT')
                    self.b17_reclassifications.append(review)
                    owner.b17_reclassification=None
                self.management.append(dict(contract=key,at=at,frequency=frequency,status=step['status'],
                    reasons=step['reasons'],handover=asdict(period) if period else None,quantity=position.quantity))
        if order:=owner.minute_mark(minute):
            book.apply(SubmitExit(order))
            self.management.append(dict(contract=key,at=at,frequency=owner.state.period.active_frequency,
                                        status='TIME_CLEAR',reasons=order.reasons))

    def _evaluate(self, minute, changed):
        from scripts.research import subing_original_forward93 as forward

        book=self.book
        bar=minute.execution.bar
        key,at,day=bar.physical_contract,bar.bar_end,bar.trading_day
        if key not in self.tapes:
            return None
        source_tape=self.tapes[key]
        if (cross:=crossing(source_tape,at)) is None:
            return None
        tape=_visible(source_tape,at)
        cal=self.calendar[key,day]
        require((bar.product,book.rank1.get('jm'),book.last_at,minute.received_at)==('jm',key,at,at) and
                minute.active_rank1 and D(str(cross['close']))==bar.close and cross['trading_day']==str(day),'ENTRY_MARK')
        judgment=forward.admit(tape,cross,cal,self.library)
        require(judgment==forward.admit(source_tape,cross,cal,self.library),'SIGNAL_PREFIX_PARITY')
        require((judgment['product'],judgment['contract'],judgment['frequency'],judgment['side'],judgment['at'],
                 judgment['confirmed_at'],judgment['day'],judgment['source'])==
                ('jm',key,'15m',cross['direction'],at,at+TICK,str(day),cross['source']) and judgment['intent'] is None,
                'STRICT_ADMISSION_BIND')
        row=dict(admission=judgment,result='NO_ORIGINAL_ENTRY')
        self.reads.append(row)
        if judgment['action']!='OPEN_'+cross['direction']:
            return row
        require(judgment['geometry']=='NEAR' and judgment['aligned'] and judgment['evidence'] and
                judgment['range_reason']==discipline.P17,'ORIGINAL_QUALIFICATION')
        side,known=judgment['side'],judgment['confirmed_at']
        basis=p9.Basis(key,side,'15m',at,D(str(judgment['ema'])),self.bases[key,'15m',at])
        evidence=payload_hash((RUN,judgment['evidence'],asdict(basis),bar.source_identity))
        plan=book.estimate(basis)
        review=discipline.review_opening(tape,cross,cal.sessions,book.risk,book._frame(known),
                  technical_action=judgment['action'],qualification_source=evidence,
                  sized=plan.status=='P6_RISK_ESTIMATED',same_clock_change='jm' in changed)
        row.update(p6=asdict(plan),p7=review)
        verdict=review['verdict']
        if verdict not in ('P7_REVIEW_RECOVERY_OPPORTUNITY','RECHECK_ORDER_PRECONDITIONS'):
            row['result']=plan.status if verdict=='P6_NOT_ESTABLISHED' else verdict
            return row
        if verdict=='P7_REVIEW_RECOVERY_OPPORTUNITY':
            session=book._active_session(bar)
            completion=risk.Completion(key,'15m',at,known,session)
            opportunity=risk.Opportunity(key,day,at,known,evidence,True,completion)
            require(asdict(opportunity)==review['p7']['candidate'],'P7_CURRENT_REVIEW')
            book.apply(p7.ReviewOpportunity(opportunity))
            native=book.reviews.get((key,at,evidence))
            require(native is not None and native[0]==opportunity,'P7_REVIEW_RECEIPT')
        if reason:=book._gate('jm'):
            row['result']=reason
            return row
        request=OpenRequest(f'{book.run_id}:{evidence}','jm',key,side,plan.target_lots,known,
                            plan.formula_price,evidence,protective_stop=True)
        book.apply(basis)
        book.apply(SubmitOpenings(known,(request,)))
        row.update(request_id=request.decision_id,result=book.order_events[-1].reason)
        if book.pending_opens.get(key)==request:
            self.managers[key].queue(EntryIntent(request.decision_id,'jm',key,side,known,'15m',at,day))
            row['result']='RESEARCH_OPEN_QUEUED'
        return row

    def _rollover(self, prior_rank, batch):
        if prior_rank in self.book.positions:
            require(self.book.rank1.get('jm')==prior_rank,'OUTGOING_LEG_MANAGEMENT_UNPROVEN')

    def advance(self,batch):
        book=self.book
        fills,events=len(book.fills),len(book.order_events)
        prior_rank=book.rank1.get('jm')
        book.apply(batch)
        changed=set()
        for item in book.order_events[events:]:
            if item.contract in self.managers and item.status in TERMINAL:
                changed.add('jm')
                owner=self.managers[item.contract]
                pending=owner.state.pending_entry
                if pending and item.decision_id==pending.decision_id and item.status in ('REJECTED','CANCELLED','EXPIRED'):
                    owner.cancel(item)
        for fill in book.fills[fills:]:
            require(fill.contract in self.managers,'UNAUTHORIZED_FILL')
            self.managers[fill.contract].receive(fill)
        self._rollover(prior_rank,batch)
        for minute in batch.rows:
            key=minute.execution.bar.physical_contract
            if key in book.positions:
                self._align(key)
                self._manage(minute)
        active=[m for m in batch.rows if m.active_rank1 and m.execution.bar.product=='jm']
        require(len(active)<=1,'PEER_EXECUTION_IDENTITY')
        result=self._evaluate(active[0],changed) if active else None
        for key,m in self.managers.items():
            position,order=book.positions.get(key),book.pending_opens.get(key)
            require(m.state.quantity==(position.quantity if position else 0) and m.pending==book.pending_exits.get(key) and
                    (m.state.pending_entry.decision_id if m.state.pending_entry else None)==(order.decision_id if order else None),
                    'ACCOUNT_OWNERSHIP')
        return result


def run():
    """The archived entry point always recomputes Original admission from its own fixed inputs."""
    from scripts.research import subing_original_forward93 as forward

    market=source.load_market()
    autonomous=source.build(market)
    observed=prior.independent_crosses(market)
    groups=prior.bind_signals(autonomous['rows'],observed)
    calendar=prior.previous._calendar(market)
    prior.bind_ranges(market,calendar,autonomous['rows'])
    clocks=prior.shared._calendar(market['days'])
    require(tuple(AT(x) for x in autonomous['timeline'])==tuple(at for at,_ in clocks),'FULL_TIMELINE')
    tapes,bases=facts(market)
    engine=_Route(Account(RUN,prior.POLICY,calendar=calendar,market=market),tapes,bases,forward.load_library())
    days,coverage,rows={},defaultdict(Counter),[]
    finals=defaultdict(dict)
    for contract_day in calendar:
        last=contract_day.sessions[-1]
        finals[last.trading_day][contract_day.contract]=last.end
    restored=None
    restart=None
    for (at,expected),record in zip(clocks,market['minutes'],strict=True):
        command=prior.shared._market(record,at,expected)
        result=engine.advance(command)
        book=engine.book
        if restored is not None:
            for command in book.tape[len(restored.tape):]:
                restored.apply(journal._command(journal.record(command)))
        coverage[str(book.day)].update(expected.keys())
        signal_rows=groups.get(at,())
        jm=[r for r,_ in signal_rows if (r['product'],r['frequency'])==('jm','15m')]
        if result:
            signed=result['admission']
            require(len(jm)==1 and (signed['source'],signed['side'],signed['range_reason'])==
                    (jm[0]['indicator_prefix_source'],jm[0]['side'],jm[0]['range_reason']),'INDEPENDENT_SHARED_SIGNAL')
        else:
            require(not jm,'MISSING_JM15_FORWARD_SIGNAL')
        for display,proof in signal_rows:
            require(expected[display['product']]==(display['trading_day'],display['contract']),'SHARED_MARKET_OWNER')
            if display['product']=='jm':
                require(proof['source']==bases[display['contract'],display['frequency'],at],'INDICATOR_CHAIN')
            if display in jm:
                value=result
            else:
                value=dict(result='HOLDING_SCOPE_UNPROVEN' if display['action'] in prior.OPEN else 'NO_ORIGINAL_ENTRY')
            rows.append(dict(signal=display,account=value))
        final=finals[book.day]
        if at==max(final.values()):
            require(all(book.marks[k].execution.bar.bar_end==last for k,last in final.items()),'DAY_FINAL_MARKS')
            days[str(book.day)]=dict(at=at,cash=book.cash,close_equity=book.equity(),
                   settlement_equity=None if book.positions else book.cash,positions=len(book.positions),
                   cumulative_fills=len(book.fills),cumulative_fees=sum((f.fee for f in book.fills),D(0)),margin=book.margin())
            if restored is None:
                restored=Account(RUN,prior.POLICY,calendar=calendar,market=market)
                for native in book.tape:
                    restored.apply(journal._command(journal.record(native)))
                require(journal.projection(restored)==journal.projection(book),'PREFIX_RESTART')
                visible=source.build(market,until=at+TICK)
                require(len(visible['timeline'])==book.minute_count and visible['rows']==[r['signal'] for r in rows],
                        'SHARED_SIGNAL_PREFIX')
                restart=dict(at=at,minute_count=book.minute_count,decision_sha256=payload_hash(visible['rows']),
                             account_sha256=payload_hash(journal.projection(book)))
    require(restored is not None and journal.projection(restored)==journal.projection(book) and
            restored.minute_count==book.minute_count==1110 and len(rows)==len(observed)==83,'SUFFIX_RESTART')
    require(book.cash==book.policy.initial_cash+sum((f.gross-f.fee for f in book.fills),D(0)),'CASH_LEDGER')
    expected_minutes={day:{product:next(x['count'] for x in market['days'][product] if x['day']==day)
                           for product in prior.TRADING_PRODUCTS} for day in prior.shared.DAYS}
    require(coverage==expected_minutes and sum(sum(c.values()) for c in coverage.values())==9810,'MINUTE_COVERAGE')
    tape=tuple(journal.record(c) for c in book.tape)
    e8='SHARED_NATIVE_EXECUTION_OBSERVED_PENDING_ACCEPTANCE' if book.fills else 'NO_AUTONOMOUS_SHARED_EXECUTION_PROVEN'
    return _wire(dict(run=RUN,market=source.MARKET,signal_sha256=payload_hash(autonomous),days=days,coverage=coverage,
                      rows=rows,results=Counter(r['account']['result'] for r in rows),management=engine.management,
                      commands=Counter(c['kind'] for c in tape),tape_sha256=payload_hash(tape),
                      account=journal.projection(book),restart=restart,restart_equal=True,e8=e8,independent_score=None))


if __name__=='__main__':
    print(json.dumps(run(),sort_keys=True))
