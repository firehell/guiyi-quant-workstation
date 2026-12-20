"""Run review 14 on the opened physical JM2605 training archive only."""

from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding30 as rule
from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit
from guiyi_quant.subing_original.decision import DecisionFrame, apply_account_protection, apply_entry_cancellation
from scripts.research import subing_original_holding29 as prior

CONTRACT, TICK, DT = prior.CONTRACT, prior.TICK, prior.DT
longs, journal, p9 = prior.longs, prior.journal, prior.p9
B20_TRIGGER = DT('2025-12-22T22:30:00+08:00')
KEYS = {'B17': '算背离，减 1 手 ｜其实只要持仓多头，出现死叉就可以减1手',
        'B18': '算背离，减 1 手', 'B20': '全平余 2 手'}


class GivenLong(prior.GivenLong):
    def __init__(self, prepared, origin, lane, *, b16=False):
        super().__init__(prepared, origin, lane)
        self.b16 = b16
        self.account = p9.Account(f'holding30:{lane}:{origin.isoformat()}', self.account.policy, calendar=self.calendar)
        self.evidence = {}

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
            raise ValueError('HOLDING30_LONG_OWNERSHIP')
        self.state = state

    def _manage(self, minute, frequency, at):
        if (frequency, at) not in self.verified:
            raise ValueError('HOLDING30_LONG_CLOCK')
        previous, current = self.market[at][frequency]
        stamp = minute.received_at + TICK
        bar = longs.training.blind.technical_observation(
            tuple({**row, 'ema21': row['ema']} for row in (previous, current)), frequency, stamp,
        )
        physical = minute.execution.bar
        if bar.bar_end != at or bar.close != physical.close:
            raise ValueError('HOLDING30_LONG_PHYSICAL_MARK')
        position = self.account.positions[CONTRACT]
        source = payload_hash((self.source_hash(frequency), current, physical.source_identity))
        if not self.account.expects_management_close(CONTRACT):
            return
        self.account.apply(p9.ManagementClose(position.position_id, CONTRACT, frequency, at, stamp, bar.close, source))
        pending = self.account.pending_exits.get(CONTRACT)
        if pending is not None and self.state.exit_state.pending != pending:
            self.state = apply_account_protection(self.state, pending)
            return
        adverse = rule.old.GoldenCross(CONTRACT, frequency, at, stamp, bar.previous_bar_end,
                                       previous['dif'], previous['dea'], current['dif'], current['dea'], source
                                       ) if bar.raw_macd_cross else None
        previous_known = self.minute_index[bar.previous_bar_end].received_at + TICK
        if adverse is not None:
            self.evidence[at] = (bar, adverse, previous_known, self.state.exit_state.last_confirmed_at)
        separated = None
        if self.b16 and at == prior.B16_TRIGGER:
            actual = bar.close, D(current['low']), bar.ema21, bar.previous_low
            if actual != prior.B16_WITNESS:
                raise ValueError('HOLDING30_B16_OPEN_CHART_DRIFT')
            separated = prior.rule.B16Separation(bar, D(current['low']), source)
        decision = rule.advance_jm_research(
            self.state, DecisionFrame(stamp, exit=bar), previous_close=D(previous['close']),
            structure_point=self.structures[frequency, at], adverse_macd=adverse, previous_confirmed_at=previous_known,
            b16_separation=separated, owner_sha=prior.rule.OWNER_SHA if self.b16 else None,
        ).decision
        if decision.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(decision.exit))
        self.state = decision.state
        self.management.append(dict(at=at, close=bar.close, previous_low=bar.previous_low, ema21=bar.ema21,
                                    quantity=self.state.quantity, **longs.training.blind.decision_view(decision)))


def _run(prepared, lane, origin, at, through, *, b16=False, extra_checkpoints=()):
    run = GivenLong(prepared, origin, lane, b16=b16).drive(through=through)
    commands = prior.prior.prior._commands(run.account)
    for checkpoint in (*extra_checkpoints, at):
        clone = GivenLong(prepared, origin, lane, b16=b16).drive(through=checkpoint)
        prefix = prior.prior.prior._commands(clone.account)
        clone._restart(checkpoint)
        clone.minutes = tuple(minute for minute in clone.minutes if minute.execution.bar.bar_end > checkpoint)
        clone.drive(through=through)
        if (prefix != commands[:len(prefix)] or prior.prior.prior._commands(clone.account) != commands
                or clone.state != run.state or clone.management != run.management or clone.evidence != run.evidence
                or journal.projection(clone.account) != journal.projection(run.account)):
            raise ValueError('HOLDING30_PREFIX_SUFFIX')
    if not run.account.fills or run.account.fills[0].action != 'OPEN' or run.account.fills[0].quantity != 4:
        raise ValueError('HOLDING30_GIVEN_ORIGIN')
    return run, dict(
        given_long=True, post_hoc_origin=True, entry_at=origin, management=run.management,
        fills=[asdict(fill) for fill in run.account.fills], market_sha256=prepared[1], tape_sha256=payload_hash(commands),
        restart_at=(*extra_checkpoints, at), terminal_quantity=run.state.quantity,
        account=journal.projection(run.account),
    )


def _review():
    from scripts.research import subing_original_owner30 as owner

    review = owner.report()
    if (review['sources']['14'] != rule.OWNER_SHA or DT(review['recorded_at']).utcoffset() is None
            or {key: review['answers'].get(key) for key in KEYS} != KEYS):
        raise ValueError('HOLDING30_OWNER_SOURCE')
    return review


def _annotate(run, path, at, card, review):
    row, = [row for row in path['management'] if row['at'] == at]
    bar, adverse, previous_known, active_last = run.evidence[at]
    evidence = rule.old.FarCrossEvidence(adverse, card['height'], 'LONG', DT(review['recorded_at']),
                                          review['sources']['14'])
    label = rule.old.adverse_cross(adverse, bar, 'LONG', previous_confirmed_at=previous_known,
                                   active_last=active_last, far_evidence=evidence)
    receipt, = [fill for fill in path['fills'] if fill['decision_id'] == row['exit']['intent_id']]
    if (label.status != rule.old.DIVERGENCE or row['exit']['reasons'] != [rule.DEATH_REDUCE]
            or receipt['quantity'] != 1 or receipt['fill_at'] <= bar.confirmed_at
            or row['quantity'] != card['quantity'] or row['close'] != card['close']
            or row['ema21'] != card['ema21'] or row['previous_low'] != card['previous_low']
            or bar.previous_bar_end != card['previous_at'] or bar.confirmed_at != card['confirmed_at']
            or path['terminal_quantity'] != 3):
        raise ValueError('HOLDING30_APPROVED_LONG_CARD_EXECUTION')
    return dict(geometry=asdict(label), evidence=asdict(evidence), post_hoc=True,
                chart_sha256=sha256(card['image'].encode()).hexdigest(), execution=receipt)


def replay():
    review = _review()
    prepared = longs._prepared()
    cards = prior.cross_cards()
    approved = {}
    for chart, (code, origin, at) in zip(cards, prior.LONG_CARDS, strict=True):
        if (chart['code'], chart['entry_at'], chart['at']) != (code, origin, at):
            raise ValueError('HOLDING30_OLD_CARD_DRIFT')
        run, path = _run(prepared, code, origin, at, at + timedelta(minutes=17))
        path['owner_geometry'] = _annotate(run, path, at, chart, review)
        approved[code] = path

    from scripts.research import subing_original_examples29 as examples

    third = examples.third_break()
    _, b20 = _run(prepared, 'B20', prior.B16_OPEN, B20_TRIGGER, B20_TRIGGER + timedelta(minutes=1),
                  b16=True, extra_checkpoints=(prior.B16_TRIGGER,))
    if (third['code'] != 'B20' or [(fill['action'], fill['quantity']) for fill in b20['fills']]
            != [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1), ('CLEAR', 2)]
            or b20['terminal_quantity'] != 0 or b20['management'][-1]['reasons'] != [rule.B20_CLEAR]
            or b20['fills'][-1]['decision_id'] != b20['management'][-1]['exit']['intent_id']):
        raise ValueError('HOLDING30_B16_TO_B20_CHAIN')
    b20['chart_sha256'] = sha256(third['image'].encode()).hexdigest()
    _, b15 = _run(prepared, 'B15', prior.prior.B15_START, prior.prior.B15_TRIGGER,
                  prior.prior.B15_TRIGGER + timedelta(minutes=1))
    if (b15['terminal_quantity'] != 0 or rule.old.B15_CLEAR not in b15['management'][-1]['reasons']
            or b15['fills'][-1]['quantity'] != 3):
        raise ValueError('HOLDING30_B15_BASELINE')
    return _wire(dict(scope='OPENED_JM2605_REVIEW14_HOLDING_RESEARCH_ONLY', policy=rule.POLICY,
                      owner_sha256=review['sources']['14'], recorded_at=review['recorded_at'],
                      approved_crosses=approved, long_b15=b15, long_b20=b20,
                      owner_geometry_post_hoc=True, autonomous_entries=0, independent_score=None,
                      h2='APPROVED_LONG_DEATH_CROSS_EXECUTION_WITH_EXISTING_RANGE_AND_EMA_PRECEDENCE',
                      unresolved=('B19_EMA_TOUCH',)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, allow_nan=False, sort_keys=True))
