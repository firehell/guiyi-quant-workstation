"""Original's receipted short last-lot protection in the active cursor."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta

from guiyi_quant import subing_original_holding22 as s1
from scripts.research import subing_original_management71 as original

POLICY = 'subing_original84_jm_receipted_short_last_lot_v1'
HOLD = 'S1_RECEIPTED_LAST_LOT_WAIT_MANAGING_EMA'
HIGH_WAIT = frozenset((
    'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED',
    'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED',
    'S1_FIRST_REDUCTION_NOT_SETTLED',
    'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED',
    'S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED',
))
REVERSE_WAIT = frozenset(('OWNER_REVIEW12_ADVERSE_CROSS_DISTANCE_UNCONFIRMED', 'A20_LAST_LOT_WAIT_MANAGING_EMA'))
PASSIVE = frozenset(('KEEP_HOLDING_BASIS','CONTINUE_ACTIVE_BASIS'))


@dataclass(frozen=True, slots=True)
class Reduction:
    basis: tuple[str, str, str, datetime]
    intent: str
    confirmed_at: datetime
    receipts: tuple[tuple[str, datetime, int], ...]

    @property
    def quantity(self):
        return sum(r[2] for r in self.receipts)

    def available(self, known, state):
        return all(self.confirmed_at < at < known and fill_id in state.fill_ids
                   for fill_id, at, _ in self.receipts)


class ManagementReplay(original.ManagementReplay):
    """Evaluate the original cursor, then resolve only a proven inherited last lot."""

    def __init__(self, product, contract, sessions, *, require_p9_handover=False, allow_reviewed_b16=False):
        super().__init__(product, contract, sessions, require_p9_handover=require_p9_handover,
                         allow_reviewed_b16=allow_reviewed_b16)
        self.policy = f'{self.policy}:{POLICY}'
        self._s1_first = None
        self._s1_second = None

    def receive(self, fill):
        state, cursor, order = self.state, self.cursor, self.pending
        super().receive(fill)
        if fill.action in ('OPEN','CLEAR'):
            self._s1_first = self._s1_second = None
        elif fill.side == 'SHORT':
            self._record_s1_fill(state, cursor, order, fill)

    def _record_s1_fill(self, state, cursor, order, fill):
        if (cursor is None or cursor.opened_quantity != 4 or order is None or order.action != 'REDUCE'
                or order.intent_id != fill.decision_id or not order.confirmed_at < fill.fill_at):
            self._s1_first = self._s1_second = None
            return
        receipt = (fill.fill_id, fill.fill_at, fill.quantity)
        if (s1.SHORT_FIRST in order.reasons and (state.quantity,order.quantity,fill.quantity)==(4,1,1)
                and self.pending is None and self.cursor.first_high_intent == order.intent_id
                and fill.fill_id in self.cursor.first_high_fills):
            self._s1_first = Reduction(cursor.basis,order.intent_id,order.confirmed_at,(receipt,))
            self._s1_second = None
            return
        first, second = self._s1_first, self._s1_second
        filled = second.quantity if second else 0
        if (s1.SHORT_SECOND in order.reasons and first is not None and first.basis == cursor.basis
                and first.intent in order.evidence_ids and first.available(order.confirmed_at,state)
                and (order.quantity,order.remaining,state.quantity)==(2,2-filled,3-filled)
                and (second is None or (second.intent,second.confirmed_at)==(order.intent_id,order.confirmed_at))
                and ((self.pending is None)==(filled+fill.quantity==2))):
            self._s1_second = Reduction(cursor.basis,order.intent_id,order.confirmed_at,
                                        (*(second.receipts if second else ()),receipt))
        else:
            self._s1_first = self._s1_second = None

    def _last_lot(self, bar):
        state, cursor = self.state, self.cursor
        first, second = self._s1_first, self._s1_second
        return (
            first is not None and second is not None and cursor is not None
            and state.quantity == 1 and self.pending is None and not cursor.unresolved_structure
            and state.period.handover_evidence_id is not None and cursor.basis[:2]==first.basis[:2]==second.basis[:2]
            and first.basis == second.basis and (first.quantity,second.quantity)==(1,2)
            and first.available(second.confirmed_at,state)
            and second.available(state.period.active_since,state)
            and state.period.active_since < bar.bar_end
            and bar.ema21 is not None and bar.close <= bar.ema21
        )

    def _short(self, frame, adverse):
        step = super()._short(frame, adverse)
        row = frame.bar
        held = step.state.position.decision.exit_state
        reasons = set(step.reasons)
        if (step.status != 'WAIT_EVIDENCE' or step.exit is not None or not frame.coverage_ok
                or held.pending is not None or held.last_bar_end != row.bar_end or held.last_confirmed_at != row.confirmed_at
                or not reasons & HIGH_WAIT or not reasons <= HIGH_WAIT | REVERSE_WAIT | PASSIVE
                or (reasons & REVERSE_WAIT and 'A20_LAST_LOT_WAIT_MANAGING_EMA' not in reasons)
                or step.state.unresolved_structure or not self._last_lot(row)):
            return step
        # Keep the prefix, observed breaks and the count produced on this close.
        # Future eligible bars use the reconciled short state.
        updated = replace(step.state,unresolved_high_protection=False)
        diagnostics = tuple(reason for reason in step.reasons if reason in REVERSE_WAIT)
        return replace(step,state=updated,status='HOLD',reasons=(HOLD,*diagnostics))


def _verify(condition, why):
    if not condition:
        raise ValueError('MANAGEMENT84_' + why)


def replay_case(factory, at, *, through=None):
    """Read-only compare the two named episodes using the normal minute/account driver."""
    from collections import Counter
    from itertools import groupby
    from app.market_data.aggregation import bucket_window_for_bar

    run = factory.fresh(at)
    contract = run.rows[at]['contract']
    manager = ManagementReplay('jm',contract,run.managers[contract].sessions,require_p9_handover=True)
    run.managers[contract] = manager
    market = run.physical[contract]
    beginning = factory.start[factory.day[at]]
    marks, observed_minutes = [], {}
    one = timedelta(minutes=1)
    for end, batch in groupby(run.minutes[beginning:],key=lambda m:m.execution.bar.bar_end):
        if through is not None and end>through:
            break
        buckets = tuple(batch)
        for item in buckets:
            bar = item.execution.bar
            if item.active_rank1 and bar.physical_contract==contract:
                observed_minutes[bar.bar_end] = item
        before = manager.cursor
        pending = manager.pending
        last = len(run.managed)
        run.advance(buckets)
        for row in run.managed[last:]:
            if row['status']=='TIME_CLEAR':
                marks.append(dict(row,timed=True))
                continue
            prior,current = market.pair(row['frequency'],end)
            candle = observed_minutes[end]
            session = next(s for s in manager.days[current.trading_day] if s.start<end<=s.end)
            bucket = bucket_window_for_bar(session,current.frequency,end)
            n = (bucket.end-bucket.start)//one
            minutes = [observed_minutes[bucket.start+i*one] for i in range(1,n+1)]
            bars = [m.execution.bar for m in minutes]
            _verify(bucket.end==end and n>0 and all(m.received_at<=current.known_at for m in minutes)
                    and (bars[-1].close,min(b.low for b in bars),max(b.high for b in bars))==
                    (current.close,current.low,current.high),'COMPLETED_BUCKET')
            above = market.upper(row['frequency'],end,'SHORT')
            cross = original.physical.cross_point((float(prior.dif),float(prior.dea)),float(current.dif),float(current.dea)).cross
            gross = (manager.opening_fill.price-current.close)*row['quantity']*candle.execution.facts.multiplier
            target = None
            if row['handover']:
                upper_previous, upper_bar = market.pair(above.frequency,above.bar_end,owned=False)
                upper_session = next(s for s in manager.days[upper_bar.trading_day] if s.start<upper_bar.end<=s.end)
                upper_bucket = bucket_window_for_bar(upper_session,above.frequency,upper_bar.end)
                _verify(above.confirmed_at < end and upper_bar.close < upper_bar.ema < upper_previous.ema
                        and upper_bar.dif < upper_bar.dea and gross > 0 and pending is None,'P9')
                target = dict(known=above.confirmed_at, source=upper_bar.source, prior=upper_previous.source,
                              close=upper_bar.close,ema=upper_bar.ema,prior_ema=upper_previous.ema,
                              dif=upper_bar.dif,dea=upper_bar.dea,minutes=(upper_bucket.end-upper_bucket.start)//one)
            marks.append(dict(row,previous=prior.source,current=current.source,close=current.close,ema=current.ema,
                              previous_high=prior.high, start=bucket.start, minutes=n, session=session.source_identity,
                              period_before=before.basis if before else None,
                              safe_before=before.safe_handover_run if before else None,
                              safe_after=manager.cursor.safe_handover_run, gross=gross,cross=cross,
                              unresolved_before=bool(before and (before.unresolved_high_protection or before.unresolved_structure)),
                              pending_before=asdict(pending) if pending else None,upper=target,
                              first=asdict(manager._s1_first) if manager._s1_first else None,
                              second=asdict(manager._s1_second) if manager._s1_second else None))
        if (end>=at and run.daily and run.daily[-1]['at']==end and not run.book.positions
                and not run.book.pending_opens and not run.book.pending_exits):
            break
    fills = list(run.book.fills)
    return dict(marks=marks, fills=[asdict(f) for f in fills],
                counts=Counter(r['status'] for r in marks),
                upgrades=[r for r in marks if r.get('handover')],
                corrected=[r for r in marks if HOLD in r['reasons']],
                net=sum((f.gross-f.fee for f in fills),original.physical.D(0)),
                ending=manager.state.quantity)


def safe_run(record, handover):
    marks = [r for r in record['marks'] if r['at']<=handover['at'] and r['frequency']==handover['frequency']]
    last_six = marks[-6:]
    _verify(len(last_six)==6 and [r['safe_before'] for r in last_six]==list(range(6))
            and all(not r['pending_before'] and not r['unresolved_before']
                    and r['close']<=r['previous_high'] and r['close']<=r['ema']
                    and r['cross']!='GOLDEN' for r in last_six), 'HANDOVER_SAFE_RUN')
    return [{k:r[k] for k in ('at','start','minutes','close','ema','previous_high','safe_before','session')}
            for r in last_six]


def study():
    from hashlib import sha256

    from scripts.research import subing_adaptive_episodes82 as old

    root = original.physical.ROOT
    plan = '7bb3dd642ff78667942d87ca46a222976cde9f158b83ad5fc0bd225bc0314286'
    raw = (root/'docs/research/subing-original-management84.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    _verify(sha256(raw).hexdigest()==plan,'PROTOCOL')
    prepared = old.chain.h.prepare(market_only=True)
    frozen = old.prepare(prepared)
    fields = ('action','side','contract','quantity','fill_at','price','fee','gross')
    cases = []
    for ticks in old.TICKS:
        factory = old.Factory(prepared,frozen,ticks)
        for stamp in ('2024-06-21T02:00:00+00:00','2024-12-03T05:45:00+00:00'):
            at = old.AT(stamp)
            before, after = old.episode(ticks,at), replay_case(factory,at)
            _verify(after['corrected'] and after['ending']==0,'ACTUAL_LAST_LOT')
            before_fills = [tuple(f[k] for k in fields) for f in before['fills']]
            after_fills = [tuple(old.wire(f)[k] for k in fields) for f in after['fills']]
            _verify(before_fills[:3]==after_fills[:3] and all(
                r['quantity']==1 and sum(x[2] for x in r['first']['receipts'])==1
                and sum(x[2] for x in r['second']['receipts'])==2 for r in after['corrected']),
                'UNCHANGED_PREDECESSOR_RECEIPTS')
            for upgrade in after['upgrades']:
                if upgrade['handover']['active_frequency']=='60m':
                    upgrade['safe_roots'] = safe_run(after,upgrade)
            cut = after['corrected'][0]['at']
            recovered = replay_case(factory,at,through=cut)
            _verify(recovered['marks']==[r for r in after['marks'] if r['at']<=cut] and recovered['ending']==1,
                    'PREFIX_RECOVERY')
            cases.append(dict(anchor=stamp,ticks=ticks,old=old.index(ticks)[at],old_legs=before_fills,new_legs=after_fills,
                              old_management=before['management'],old_net=before['settled_net'],new=after))
    return old.store(root/'output/subing-original-84/management',dict(protocol=plan,policy=POLICY,cases=cases))


if __name__=='__main__':
    print(study())
