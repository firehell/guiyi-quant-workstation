"""Review 13 replay and chart generation on opened JM2605 training inputs."""

from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding29 as rule
from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit
from guiyi_quant.subing_original.decision import DecisionFrame, apply_account_protection, apply_entry_cancellation
from scripts.research import subing_original_holding28 as prior
from scripts.research import subing_original_structure29 as structure

old, journal, p9, longs = prior.old, prior.ledger, prior.p9, prior.longs
CONTRACT, TICK, DT = prior.CONTRACT, old.TICK, old.DT
B16_OPEN = DT('2025-12-22T21:30:00+08:00')
B16_TRIGGER = DT('2025-12-22T22:15:00+08:00')
B16_WITNESS = (D('1126.5'), D('1126'), D('1116.585677'), D('1129.5'))
LONG_CARDS = (
    ('B17', DT('2026-01-08T10:00:00+08:00'), DT('2026-01-08T10:15:00+08:00')),
    ('B18', DT('2026-01-07T10:15:00+08:00'), DT('2026-01-07T11:00:00+08:00')),
)
KEYS = {'S8': '算背离，减 1 手', 'S9': '算背离，减 1 手', 'B16': '再减 1 手留 2 手'}


class Study(prior.Study):
    """The inherited simulation; review labels are attached after the exit decision."""
    def __init__(self, data, scenario, lane, *, review=None, card=None):
        super().__init__(data, scenario, lane)
        run = f'holding29:{lane}:{scenario.frequency}:{scenario.entry_at.isoformat()}'
        self.engine.account = p9.Account(run, self.account.policy, calendar=self.calendar)
        self.review, self.card = review, card

    def _evaluate(self, minute):
        before = self.cursor
        count = len(self.trace)
        super()._evaluate(minute)
        if self.card is None or count == len(self.trace):
            return
        row = self.trace[-1]
        if (row['period'], row['at']) != (self.card['period'], self.card['at']):
            return
        if (row['status'] != 'EXIT_INTENT' or row['exit']['reasons'] != (prior.rule.short27.A20,)
                or row['exit']['quantity'] != 1 or row['quantity'] != self.card['quantity']):
            raise ValueError('HOLDING29_SIGNED_SHORT_EXIT_DRIFT')
        frequency, at = row['period'], row['at']
        older_at = self.predecessors[frequency][at]
        bars = self.factors[frequency]
        frame = old.previous._frame(before, None, minute, self.index[older_at], bars[at], bars[older_at])
        exact = old.previous._gold(frame, bars[at], bars[older_at])
        evidence = prior.rule.FarCrossEvidence(exact, self.card['height'], 'SHORT',
                                               DT(self.review['recorded_at']), self.review['sources']['13'])
        active_last = (before.position.decision.exit_state.last_confirmed_at if before.first_upper is None
                       else frame.previous_confirmed_at)
        reading = prior.rule.adverse_cross(exact, frame.bar, 'SHORT',
                                           previous_confirmed_at=frame.previous_confirmed_at,
                                           active_last=active_last, far_evidence=evidence)
        row['review13'] = dict(code=self.card['code'], **asdict(reading),
                               evidence=asdict(evidence), action='REDUCE', quantity=1,
                               established_exit_id=row['exit']['intent_id'], post_hoc=True)
        self._checkpoint(f'{self.card["code"]}_reduction_pending')


class GivenLong(prior.GivenLong):
    """Reuse open admission; evaluate every close in the given training position."""
    def __init__(self, prepared, start, lane, *, review=None):
        super().__init__(prepared)
        self.entry_at, self.review = start, review
        self.market_hash = prepared[1]
        self.account = p9.Account(f'holding29:{lane}:{start.isoformat()}', self.account.policy, calendar=self.calendar)
        self.inputs = {start: None}
        day = self.minute_index[start].execution.bar.trading_day
        self.minutes = tuple(minute for minute in prepared[2] if minute.execution.bar.trading_day == day)

    def _minute(self, minute):
        book, state = self.account, self.state
        fills, orders = len(book.fills), len(book.order_events)
        book.apply(MinuteBatch((minute,)))
        for event in book.order_events[orders:]:
            if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                    and event.status in ('REJECTED', 'CANCELLED', 'EXPIRED')):
                state = apply_entry_cancellation(state, event)
        for fill in book.fills[fills:]:
            state = rule.apply_jm_research_fill(state, fill)
        pending = book.pending_exits.get(CONTRACT)
        if pending is not None and (state.exit_state is None or state.exit_state.pending != pending):
            state = apply_account_protection(state, pending)
        position = book.positions.get(CONTRACT)
        if (state.quantity != (position.quantity if position else 0)
                or (state.exit_state.pending if state.exit_state else None) != pending
                or (state.pending_entry.decision_id if state.pending_entry else None)
                != (book.pending_opens[CONTRACT].decision_id if CONTRACT in book.pending_opens else None)):
            raise ValueError('HOLDING29_LONG_OWNERSHIP')
        self.state = state

    def _manage(self, minute, frequency, at):
        if at not in self.market or (frequency, at) not in self.verified:
            raise ValueError('HOLDING29_LONG_CLOCK')
        previous, current = self.market[at][frequency]
        stamp = minute.received_at + TICK
        bar = longs.training.blind.technical_observation(
            tuple({**row, 'ema21': row['ema']} for row in (previous, current)), frequency, stamp,
        )
        physical = minute.execution.bar
        if bar.bar_end != at or bar.close != physical.close:
            raise ValueError('HOLDING29_LONG_PHYSICAL_MARK')
        position = self.account.positions[CONTRACT]
        source = payload_hash((self.source_hash(frequency), current, physical.source_identity))
        if not self.account.expects_management_close(CONTRACT):
            return
        self.account.apply(p9.ManagementClose(position.position_id, CONTRACT, frequency, at, stamp, bar.close, source))
        pending = self.account.pending_exits.get(CONTRACT)
        if pending is not None and self.state.exit_state.pending != pending:
            self.state = apply_account_protection(self.state, pending)
            return
        cross = prior.rule.cross_point((previous['dif'], previous['dea']), current['dif'], current['dea'])
        adverse = prior.rule.GoldenCross(CONTRACT, frequency, at, stamp, bar.previous_bar_end,
                                         previous['dif'], previous['dea'], current['dif'], current['dea'], source
                                         ) if cross.cross == 'DEATH' else None
        prior_at = self.minute_index[bar.previous_bar_end].received_at + TICK
        separated = None
        if self.review is not None and self.entry_at == B16_OPEN and at == B16_TRIGGER:
            actual = bar.close, D(current['low']), bar.ema21, bar.previous_low
            if actual != B16_WITNESS or D(current['low']) <= bar.ema21:
                raise ValueError('HOLDING29_B16_OPEN_CHART_DRIFT')
            separated = rule.B16Separation(bar, D(current['low']), source)
        decision = rule.advance_jm_research(
            self.state, DecisionFrame(stamp, exit=bar), previous_close=D(previous['close']),
            structure_point=self.structures[frequency, at], adverse_macd=adverse, previous_confirmed_at=prior_at,
            b16_separation=separated, owner_sha=self.review['sources']['13'] if self.review else None,
        ).decision
        if decision.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(decision.exit))
        self.state = decision.state
        self.management.append(dict(at=at, close=bar.close, previous_low=bar.previous_low, ema21=bar.ema21,
                                    quantity=self.state.quantity,
                                    **longs.training.blind.decision_view(decision)))

    def source_hash(self, frequency):
        return self.market_hash[frequency + '.json']


def _short(data, scenario, lane, *, review=None, card=None):
    run = Study(data, scenario, lane, review=review, card=card)
    run.run()
    old._reconciled(run)
    snapshot, commands = run.snapshot(), prior.prior._commands(run.account)
    checks = {}
    for name, count in run.checkpoints.items():
        clone = Study(data, scenario, lane, review=review, card=card)
        clone.run(run.minutes[:count])
        prefix = prior.prior._commands(clone.account)
        restored = journal.restore(clone.account.run_id, clone.account.policy, prefix, calendar=clone.calendar)
        if prefix != commands[:len(prefix)] or journal.projection(restored) != journal.projection(clone.account):
            raise ValueError('HOLDING29_SHORT_PREFIX')
        clone.engine.account = restored
        if clone.finish is None:
            clone.run(run.minutes[count:])
        if clone.snapshot() != snapshot or prior.prior._commands(restored) != commands:
            raise ValueError('HOLDING29_SHORT_SUFFIX')
        checks[name] = count
    annotated = next((row['review13'] for row in snapshot['management'] if 'review13' in row), None)
    if annotated is not None:
        receipts = [asdict(fill) for fill in run.account.fills if fill.decision_id == annotated['established_exit_id']]
        snapshot['reviewed_receipts'] = receipts
    return dict(**snapshot, restart_checks=checks, tape_sha256=payload_hash(commands))


def _long(prepared, lane, origin, trigger, through, *, review=None):
    run = GivenLong(prepared, origin, lane, review=review).drive(through=through)
    clone = GivenLong(prepared, origin, lane, review=review).drive(through=trigger)
    prefix = prior.prior._commands(clone.account)
    commands = prior.prior._commands(run.account)
    clone._restart(trigger)
    clone.minutes = tuple(minute for minute in clone.minutes if minute.execution.bar.bar_end > trigger)
    clone.drive(through=through)
    if (prefix != commands[:len(prefix)] or prior.prior._commands(clone.account) != commands
            or clone.state != run.state or clone.management != run.management
            or journal.projection(clone.account) != journal.projection(run.account)):
        raise ValueError('HOLDING29_LONG_PREFIX_SUFFIX')
    fills = prior.prior.prior._fills(run.account)
    if not fills or fills[0]['action'] != 'OPEN' or fills[0]['quantity'] != 4:
        raise ValueError('HOLDING29_LONG_GIVEN_ORIGIN')
    return dict(given_long=True, post_hoc_origin=True, entry_at=origin, management=run.management, fills=fills,
                market_sha256=prepared[1], tape_sha256=payload_hash(commands), restart_at=trigger,
                terminal_quantity=run.state.quantity, stable_ledger=journal.projection(run.account))


def cross_cards():
    """Next calibration cards; chart data is clipped at the adverse cross close."""
    data = old.previous.archive._archive()
    prepared = longs._prepared()
    cards = []
    for code, origin, at in LONG_CARDS:
        result = _long(prepared, code, origin, at, at + timedelta(minutes=20))
        row, = [row for row in result['management'] if row['at'] == at]
        book = [fill for fill in result['fills'] if fill['at'] < at]
        paid = [fill for fill in result['fills'] if fill['at'] > at and fill['action'] == 'REDUCE']
        if (row['status'] != 'EXIT_INTENT' or row['exit']['reasons'] != [prior.rule.short27.A20]
                or row['exit']['quantity'] != 1 or prior.rule.FAR_UNKNOWN not in row['reasons']
                or book[0]['quantity'] - sum(fill['quantity'] for fill in book[1:]) != row['quantity']
                or len(paid) != 1 or paid[0]['quantity'] != 1):
            raise ValueError('HOLDING29_LONG_CARD_ACTION_ISOLATION')
        cards.append(structure.cross_card(code, data, origin, row, book))
    return tuple(cards)


def _review():
    from scripts.research import subing_original_owner29 as owner

    report = owner.report()
    if (report['sources']['13'] != rule.OWNER_SHA or DT(report['recorded_at']).utcoffset() is None
            or {key: report['answers'].get(key) for key in KEYS} != KEYS):
        raise ValueError('HOLDING29_OWNER_SOURCE')
    return report


def replay():
    from scripts.research import subing_original_owner28 as owner28

    review = _review()
    data, points = old.previous._load()
    shapes, box = prior.structure.replay(data, points, owner28.report()['answers'])
    scenarios = {
        'S5_original_given_box': old.Scenario('30m', prior.JAN15, points['30m'][prior.JAN15].box_break, ()),
        'S5_without_other_box': old.Scenario('30m', prior.JAN15, None, ()),
        'S6_confirmed_box': old.Scenario('30m', box.bar_end, box, ('S6_APPROVED_EXACT_BOX',)),
        'S4_old_pullback': old.Scenario('30m', prior.prior.S4_ORIGIN, None, ()),
    }
    shorts = {lane: _short(data, scenario, lane) for lane, scenario in scenarios.items()}
    for published, (code, entry_frequency, origin, active, at) in zip(prior.cross_cards(), prior.CROSS_CHARTS, strict=True):
        if (published['code'], published['at'], published['entry_at']) != (code, at, origin):
            raise ValueError('HOLDING29_REVIEW13_OLD_CARD_DRIFT')
        card = {**published, 'period': active}
        scenario = old.Scenario(entry_frequency, origin, points[entry_frequency][origin].box_break, ())
        path = _short(data, scenario, code, review=review, card=card)
        row, = [row for row in path['management'] if 'review13' in row]
        label = row['review13']
        fills = path.pop('reviewed_receipts')
        if (len(fills) != 1 or fills[0]['quantity'] != 1 or fills[0]['fill_at'] <= at
                or label['status'] != prior.rule.DIVERGENCE):
            raise ValueError('HOLDING29_SHORT_REVIEW_EXECUTION')
        path['reviewed_reduction'] = dict(label=label, execution=fills[0], chart_sha256=sha256(
            published['image'].encode()).hexdigest(), remaining=row['quantity'] - 1)
        shorts[code] = path

    prepared = longs._prepared()
    b15 = _long(prepared, 'B15', prior.B15_START, prior.B15_TRIGGER, prior.B15_TRIGGER + timedelta(minutes=1))
    b16 = _long(prepared, 'B16', B16_OPEN, B16_TRIGGER, B16_TRIGGER + timedelta(minutes=15), review=review)
    if ([(fill['action'], fill['quantity']) for fill in b15['fills']] != [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
            or b15['terminal_quantity'] != 0 or prior.rule.B15_CLEAR not in b15['management'][-1]['reasons']
            or [(fill['action'], fill['quantity']) for fill in b16['fills']] != [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1)]
            or b16['terminal_quantity'] != 2 or not any(rule.B16 in row['reasons'] for row in b16['management'])):
        raise ValueError('HOLDING29_B15_B16_RECONCILIATION')
    return _wire(dict(
        scope='OPENED_JM2605_REVIEW13_HOLDING_RESEARCH_ONLY', owner_sha256=review['sources']['13'],
        owner_recorded_at=review['recorded_at'], shape_replay=shapes, shorts=shorts, long_b15=b15, long_b16=b16,
        market_sha256=data[-1], autonomous_entries=0, independent_score=None,
        h6='MATCHED_OWNER_CALIBRATION_AND_GIVEN_POSITION_EXECUTION',
        h2='MISSING_OWNER_APPROVED_LONG_HIGH_DEATH_CROSS',
        code_sha256={Path(path).name: sha256(Path(path).read_bytes()).hexdigest()
                     for path in (__file__, rule.__file__, structure.__file__)},
    ))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, allow_nan=False, sort_keys=True))
