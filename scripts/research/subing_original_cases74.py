"""Reconcile the answered JM2605 S6 case against the receipt-driven Original manager."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding22 as s2
from guiyi_quant.subing_original.account import Fill, _quote
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_adaptive_walk51 as walk
from scripts.research import subing_original_holding28 as legacy
from scripts.research import subing_original_management71 as original
from scripts.research import subing_original_structure28 as structure

AT = datetime.fromisoformat
ROOT = Path(__file__).resolve().parents[2]
CONTRACT, FREQUENCY = 'JM2605', '30m'
BOX_AT = structure.old.BOX_AT
ORIGIN = structure.BOX_BREAK
OPEN_FILL = AT('2025-12-10T21:01:00+08:00')
FIRST_REDUCE_FILL = AT('2025-12-10T22:01:00+08:00')
THIRD_INSIDE = AT('2025-12-10T23:00:00+08:00')
REDUCE_FILL = AT('2025-12-11T09:01:00+08:00')
OWNER = '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40'
GIVEN_RECEIPTS = {
    OPEN_FILL: 'd984eb6f2fb5a479b032592290bfc49f6609387fc2e37bd846bf4b4572f44ca4',
    FIRST_REDUCE_FILL: 'a89f4a109fb58bd0821d8f14ba9d310c275dd8f3590168ad316809dde75351ca',
}
BOX_SOURCE = ('GIVEN_RESEARCH_BOX:subing_original_short_structure_hypothesis_v2:'
              'jm_original_structure_review_02_v1:jm2605-open-calibration:JM2605:30m:'
              'bounded_confirmed:2025-12-09T14:30:00+00:00:0:2025-12-10T07:00:00+00:00')
ACCOUNTS = (
    '3e15ced2ee8275303e05d2360de687b6fd144c608392d6ba317651f1590ead67',
    '50378589205804c02c52537d02ed6cc99ae02e2fe0743f2f462352522c69a6ea',
)


def _require(ok, reason):
    if not ok:
        raise ValueError(f'CASES74_{reason}')


@dataclass(frozen=True)
class ReviewedS6:
    box: s2.short.RangeReentry
    opening: Fill
    answer_sha256: str

    def __post_init__(self):
        box, fill = self.box, self.opening
        _require((box.contract, box.frequency, box.lower, box.upper, box.confirmed_at,
                  box.breakout_bar_end, box.breakout_close, self.answer_sha256) ==
                 (CONTRACT, FREQUENCY, D(1074), D('1099.5'), BOX_AT + legacy.old.TICK,
                  ORIGIN, D(1070), OWNER) and box.source_identity == BOX_SOURCE
                 and (fill.contract, fill.side, fill.action, fill.quantity, fill.fill_at) ==
                 (CONTRACT, 'SHORT', 'OPEN', 4, OPEN_FILL) and fill.bar_end == fill.fill_at
                 and payload_hash(asdict(fill)) == GIVEN_RECEIPTS[OPEN_FILL], 'REVIEWED_S6_SCOPE')


class ManagementReplay(original.ManagementReplay):
    """71-compatible manager with one explicit, receipt-bound historical diagnostic."""

    def __init__(self, product, contract, sessions, *, require_p9_handover=False,
                 allow_reviewed_b16=False, given_s6=None):
        super().__init__(product, contract, sessions, require_p9_handover=require_p9_handover,
                         allow_reviewed_b16=allow_reviewed_b16)
        _require(given_s6 is None or isinstance(given_s6, ReviewedS6) and contract == CONTRACT, 'GIVEN_CASE')
        self.given_s6 = given_s6
        self.uses_s6 = False
        if given_s6 is not None:
            self.policy += ':given_answered_jm2605_s6_v1'

    def queue(self, intent):
        super().queue(intent)
        self.uses_s6 = bool(self.given_s6 and
                            (intent.decision_id, intent.side, intent.frequency, intent.bar_end,
                             intent.confirmed_at) == (self.given_s6.opening.decision_id, 'SHORT',
                                                      FREQUENCY, ORIGIN, ORIGIN + legacy.old.TICK))

    def _short(self, frame, adverse):
        witness = self.given_s6
        if (self.uses_s6 and self.opening_fill == witness.opening and frame.bar.frequency == FREQUENCY
                and OPEN_FILL < frame.bar.bar_end <= THIRD_INSIDE):
            frame = replace(frame, range_reentry=witness.box)
        return super()._short(frame, adverse)

    def receive(self, fill):
        if self.uses_s6 and fill.fill_at <= THIRD_INSIDE:
            _require(GIVEN_RECEIPTS.get(fill.fill_at) == payload_hash(asdict(fill)), 'GIVEN_RECEIPT')
        super().receive(fill)


def _answer():
    raw = (ROOT/'output/subing-original-owner-review'/f'{OWNER}.txt').read_bytes()
    _require(sha256(raw).hexdigest() == OWNER, 'ANSWER_IDENTITY')
    selected = {}
    for line in raw.decode().splitlines():
        if line.startswith(('[S6] ', '[S7] ')):
            selected[line[1:3]] = line[5:]
    _require(set(selected) == {'S6', 'S7'}, 'ANSWER_SCOPE')
    return selected


def _fill(row):
    return Fill(**dict(row, price=D(row['price']), fee=D(row['fee']), gross=D(row['gross']),
                       bar_end=AT(row['bar_end']), fill_at=AT(row['fill_at']),
                       trading_day=AT(row['trading_day']).date()))


def _original_position(tape, minutes, sessions, policy, day):
    result = {}
    for identity in ACCOUNTS:
        raw = (ROOT/'output/subing-original-71/chain/accounts'/f'{identity}.json').read_bytes()
        _require(sha256(raw).hexdigest() == identity, 'ACCOUNT_IDENTITY')
        report = json.loads(raw)
        marks = {}
        for at in (OPEN_FILL, THIRD_INSIDE, structure.old.BOTTOM_AT):
            quantity = 0
            opening = None
            for row in report['fills']:
                if row['contract'] != CONTRACT or AT(row['fill_at']) > at:
                    continue
                if row['action'] == 'OPEN':
                    _require(not quantity, 'AUTONOMOUS_OVERLAPPING_OPEN')
                    quantity, opening = row['quantity'], row
                else:
                    _require(opening is not None and 0 < row['quantity'] <= quantity, 'AUTONOMOUS_EXIT_WITHOUT_OPEN')
                    quantity -= row['quantity']
            marks[at.isoformat()] = dict(lots=quantity, side=opening['side'] if quantity else None,
                                         opened_at=opening['fill_at'] if quantity else None)
        signal, = [row for row in report['signal_decisions'] if AT(row['at']) == ORIGIN and row['contract'] == CONTRACT]
        attempt, = [row for row in report['attempts'] if AT(row['at']) == ORIGIN and row['contract'] == CONTRACT]
        receipts = {f.fill_at:f for f in (_fill(row) for row in report['fills'] if row['contract'] == CONTRACT
                    and ORIGIN < AT(row['fill_at']) <= REDUCE_FILL)}
        opening = receipts[OPEN_FILL]
        _require(signal['action'] == 'OPEN_SHORT' and attempt['request_id'] == opening.decision_id
                 and attempt['known_at'] == signal['confirmed_at'] and AT(attempt['known_at']) == ORIGIN + legacy.old.TICK
                 and list(receipts) == [OPEN_FILL, AT('2025-12-10T21:31:00+08:00')], 'AUTONOMOUS_RECEIPTS')
        manager = original.ManagementReplay('jm', CONTRACT, sessions, require_p9_handover=True)
        manager.queue(EntryIntent(opening.decision_id, 'jm', CONTRACT, 'SHORT', AT(signal['confirmed_at']),
                                  signal['frequency'], ORIGIN, day))
        events = _execute(manager, tape, minutes, receipts, None, start=ORIGIN, through=REDUCE_FILL,
                          policy=replace(policy, slippage_ticks=report['slippage_ticks'],
                                         fee_factor=D(report['fee_factor'])), preserve_scope=True)
        recorded = [r for r in report['management'] if r['contract'] == CONTRACT
                    and OPEN_FILL < AT(r['at']) < REDUCE_FILL]
        for old, new in zip(recorded, (r for r in events if 'frequency' in r), strict=True):
            _require((AT(old['at']), old['frequency'], old['quantity'], old['status'], tuple(old['reasons'])) ==
                     (new['at'], new['frequency'], new['lots'], new['status'], new['reasons']), 'AUTONOMOUS_MANAGEMENT')
        _require(manager.state.quantity == marks[THIRD_INSIDE.isoformat()]['lots'] == 3
                 and manager.state.period.active_frequency == '15m', 'AUTONOMOUS_CONTEXT')
        result[report['costs']] = dict(account_sha256=identity, positions=marks, entry_signal=signal,
                                      decision=attempt, events=events, case_scope='ACTUAL_15M_RESEARCH_POSITION')
    return result


def _execute(manager, tape, minutes, given, old_index, *, start, through, policy, preserve_scope):
    events = []
    for minute in minutes:
        bar, facts = minute.execution.bar, minute.execution.facts
        at = bar.bar_end
        if not start < at <= through:
            continue
        qty = manager.state.quantity
        if at in given:
            fill = given[at]
            opening = fill.action == 'OPEN'
            price, refusal = _quote(minute, fill.side, opening, policy.slippage_ticks)
            old_minute = old_index[at] if old_index is not None else minute
            old_bar, old_facts = old_minute.execution.bar, old_minute.execution.facts
            fields = ('physical_contract', 'close', 'low', 'high', 'volume', 'trading_day', 'bar_end')
            fee_kind = 'open' if opening else ('close_today' if
                       manager.opening_fill.trading_day == fill.trading_day else 'close')
            fee = old_facts.fees.amount(fee_kind, price, old_facts.multiplier) * policy.fee_factor * fill.quantity
            gross = D(0) if opening else (manager.opening_fill.price-price)*facts.multiplier*fill.quantity
            _require(refusal is None and fill.price == price and fill.bar_source == old_bar.source_identity
                     and fill.execution_source == old_facts.source_id and fill.fee_source == old_facts.fees.source_id
                     and (fill.gross, fill.fee, fill.fee_kind) == (gross, fee, fee_kind)
                     and minute.received_at == old_minute.received_at == at and minute.facts_known_at < at
                     and minute.active_rank1 and bar.observation_eligible and bar.volume >= fill.quantity
                     and tuple(getattr(bar, k) for k in fields) == tuple(getattr(old_bar, k) for k in fields),
                     'PHYSICAL_FILL')
            if not opening:
                pending = manager.pending
                if pending is None and not preserve_scope:
                    events.append(dict(at=at, result='NO_MATCHING_OBLIGATION', old_fill=asdict(fill)))
                    continue
                _require(pending is not None and pending.confirmed_at < at
                         and (pending.action, pending.remaining) == (fill.action, fill.quantity), 'FILL_OBLIGATION')
                if preserve_scope:
                    _require(pending.intent_id == fill.decision_id, 'FILL_DECISION_ID')
                fill = replace(fill, decision_id=pending.intent_id)
            manager.receive(fill)
            events.append(dict(at=at, fill=asdict(fill), lots_before=qty, lots_after=manager.state.quantity,
                               independent_minute_source=bar.source_identity))
        if manager.expects(at, bar.trading_day):
            frequency = manager.state.period.active_frequency
            pair = tape.pair(frequency, at)
            _require(pair is not None and pair[-1].close == bar.close and pair[-1].trading_day == bar.trading_day,
                     'COMPLETED_PHYSICAL_PAIR')
            before = manager.state.quantity
            gross = (manager.opening_fill.price-bar.close)*before*facts.multiplier
            row = manager.completed(*pair, gross_floating=gross, upper=tape.upper(frequency, at, 'SHORT'))
            row = {key: asdict(value) if key in ('exit', 'handover') and value is not None else value
                   for key, value in row.items()}
            events.append(dict(at=at, frequency=frequency, lots=before, close=bar.close,
                               previous_high=pair[0].high, ema21=pair[1].ema, source=pair[1].source,
                               inside_streak=manager.cursor.box_inside_run, **row))
        if manager.state.quantity:
            _require(manager.minute_mark(minute) is None, 'UNEXPECTED_INDEPENDENT_TIME_EXIT')
    return events


def report():
    data, points = legacy.old.previous._load()
    _, _, warm, factors, _ = data
    # The shape identity is generated from this strict prefix before reading the answer.
    before, after, confirmation, _, _ = structure.old._prefix(warm[FREQUENCY], factors[FREQUENCY], BOX_AT)
    _, _, breakout, _, _ = structure.old._prefix(warm[FREQUENCY], factors[FREQUENCY], ORIGIN)
    market_box = after.market.range_candidate
    broken = breakout.box_break
    _require(market_box and market_box != before.market.range_candidate and broken and broken.box == market_box
             and market_box.lower_proof.confirmed_at == confirmation.confirmed_at < broken.bar_end,
             'INDEPENDENT_MARKET_PREFIX')
    shapes, approved = structure.replay(data, points, _answer())
    _require(approved == broken, 'INDEPENDENT_BREAKOUT_IDENTITY')

    run = legacy.Study(data, legacy.old.Scenario(FREQUENCY, ORIGIN, broken, ()), 'cases74')
    run.run(minute for minute in run.minutes if minute.execution.bar.bar_end <= REDUCE_FILL)
    old_fills = {fill.fill_at: fill for fill in run.account.fills}
    _require(list(old_fills) == [OPEN_FILL, FIRST_REDUCE_FILL, REDUCE_FILL], 'LEGACY_FILLS')
    opening = old_fills[OPEN_FILL]
    witness = ReviewedS6(legacy.old.previous._bounds(broken), opening, OWNER)
    execution, tapes = walk.prepare(8)
    tape = tapes[CONTRACT]
    minutes = tuple(m for m in execution.minutes if m.execution.bar.physical_contract == CONTRACT
                    and ORIGIN < m.received_at <= REDUCE_FILL)
    days = [d for d in execution.calendar if d.contract == CONTRACT]
    sessions = tuple(session for day in days for session in day.sessions)

    def manager(cls, **options):
        r = cls('jm', CONTRACT, sessions, require_p9_handover=True, **options)
        r.queue(EntryIntent(opening.decision_id, 'jm', CONTRACT, 'SHORT', ORIGIN + legacy.old.TICK,
                           FREQUENCY, ORIGIN, run.index[ORIGIN].execution.bar.trading_day))
        return r

    def play(m, start=ORIGIN, through=REDUCE_FILL, *, preserve_scope=False):
        return _execute(m, tape, minutes, old_fills, run.index, start=start, through=through,
                        policy=run.account.policy, preserve_scope=preserve_scope)

    baseline = manager(original.ManagementReplay)
    prior = play(baseline)
    candidate = manager(ManagementReplay, given_s6=witness)
    reviewed = play(candidate, preserve_scope=True)
    replayed = manager(ManagementReplay, given_s6=witness)
    prefix = play(replayed, through=THIRD_INSIDE, preserve_scope=True)
    _require(replayed.pending is not None and replayed.state.quantity == 3
             and candidate.state.quantity == 2 and baseline.state.quantity == 3, 'QUANTITY_OR_PENDING')
    suffix = play(replayed, start=THIRD_INSIDE, preserve_scope=True)
    _require(prefix + suffix == reviewed and replayed.state == candidate.state, 'PREFIX_SUFFIX')
    for old, new in zip(run.trace, (r for r in reviewed if 'frequency' in r), strict=True):
        _require((old['at'], old['period'], old['quantity'], old['status'], old['reasons']) ==
                 (new['at'], new['frequency'], new['lots'], new['status'], new['reasons']), 'LEGACY_MANAGEMENT')
    return _wire(dict(window='OPENED_META_AND_PHYSICAL_ONLY', S6=dict(
        source=shapes['S6'], market_prefix_formed_without_answer=True, market_tape=tape.identity,
        answer_sha256=OWNER, predecessor='GIVEN_SIMULATED_OPEN_AND_FIRST_REDUCTION_RECEIPTS',
        baseline=prior, given_reviewed=reviewed, checkpoint=THIRD_INSIDE, receipts=tuple(asdict(f) for f in old_fills.values()),
        baseline_lots=baseline.state.quantity, reviewed_lots=candidate.state.quantity),
        S7=dict(source=shapes['S7'], predecessor='NO_LINKED_OWNER_POSITION', action='SHAPE_ONLY'),
        original71=_original_position(tape, minutes, sessions, run.account.policy,
                                     run.index[ORIGIN].execution.bar.trading_day)))


if __name__ == '__main__':
    result = report()
    print(json.dumps(dict(sha256=payload_hash(result), report=result), ensure_ascii=False, sort_keys=True))
