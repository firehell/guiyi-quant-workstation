"""Exercise offline management using the native book, physical evidence and controlled receipts."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from app.backtest_center.subing_jm_native import DecisionState
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant import subing_original_risk28 as p11
from guiyi_quant import subing_original_risk29 as p14
from guiyi_quant.subing_original.account import Fill, Lot, OrderEvent, Position, ResearchPolicy, SubmitExit
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research.subing_adaptive_management47 import PhysicalEvidence
from scripts.research.subing_course_holding import HoldingPolicy
from tests.unit.subing_original.test_account import START, minute


KEY = 'RB2605'
MINUTE = timedelta(minutes=1)
DAY = START.date()


class Study(HoldingPolicy):
    def __init__(self, side='LONG', freq='15m', qty=4, *, open_position=True):
        self.session = SessionProof(DAY, START, START + 360 * MINUTE, START, 'fixture')
        self.book = DecisionState('native', ResearchPolicy(('rb',)),
                                  calendar=(p9.InstrumentDay(KEY, (self.session,)),))
        self.book.observe(self.point(1), D(1000000), D(1000000))
        self.sign = 1 if side == 'LONG' else -1
        physical = PhysicalEvidence.__new__(PhysicalEvidence)
        physical.product, physical.contract = 'rb', KEY
        physical.ends, physical.data = {}, {}
        for width in (15, 30, 60):
            f = f'{width}m'
            ends = [START + n * MINUTE for n in range(0, 361, width)]
            physical.ends[f] = ends
            physical.data[f] = [
                dict(quality='VERIFIED', completed=True, factor_ready=True, phase='OWNED', epoch=1,
                     trading_day=DAY.isoformat(), bar_end=end.isoformat(), confirmed_at=(end+p9.TICK).isoformat(),
                     high='110', low='90', close=str(100 + self.sign * 4), source=f + str(i),
                     dif=str(self.sign), dea='0', ema=str(100 + self.sign * (D(i) / 10 - 3)))
                for i, end in enumerate(ends)
            ]
        self.physical = {KEY: physical}
        self.managed = []
        self.init_holding()
        self.m = self.managers[KEY]
        self.m.queue(EntryIntent('open', 'rb', KEY, side, START+p9.TICK, freq, START, DAY))
        if not open_position:
            return
        fill = Fill('fill', 'open', KEY, side, 'OPEN', qty, D(100), D(1), 'open', D(0),
                    START+MINUTE, START+MINUTE, DAY, 'bar', 'execution', 'fee')
        self.book.positions[KEY] = Position('open', 'rb', KEY, side, [Lot(qty, D(100), DAY)],
                                            D(100 - self.sign*15))
        self.book.round_legs[KEY] = [fill]
        self.book.plans['open'] = (p9.Basis(KEY, side, freq, START, D(100), 'ema'), None)
        self.m.receive(fill)

    def point(self, n, close=100):
        row = minute(1, product='rb', contract=KEY, close=close)
        at = START + n*MINUTE
        bar = replace(row.execution.bar, bar_end=at, confirmed_at=at, session_close_at=self.session.end)
        return replace(row, execution=replace(row.execution, bar=bar), received_at=at, facts_known_at=at-MINUTE)

    def step(self, n, **fields):
        f = self.m.state.period.active_frequency
        segment = self.physical[KEY]
        i = segment.ends[f].index(START + n*MINUTE)
        row = segment.data[f][i]
        row.update(fields)
        mark = self.point(n, row['close'])
        self.book.observe(mark, D(1000000), D(1000000))
        self.sync_exit(KEY)
        assert self.book.expects_management_close(KEY)
        self.manage(mark)
        assert self.m.pending == self.book.pending_exits.get(KEY)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize('freq, width', [('15m', 15), ('30m', 30), ('60m', 60)])
def test_management_is_symmetric_and_only_a_receipt_changes_quantity(side, freq, width):
    p = Study(side, freq, qty=8)
    # First extreme breach and simultaneous MACD reversal produce only the larger reduction.
    p.step(width, close=str(100 - 11*p.sign), high='114', low='86', ema=str(100-12*p.sign),
           dif=str(-p.sign))
    m = p.m
    assert m.pending.quantity == 2 and m.state.quantity == 8
    t = START + (width+2)*MINUTE
    fill = Fill('receipt', m.pending.intent_id, KEY, side, 'REDUCE', 2, D(99), D(1), 'close_today',
                D(-2), t, t, DAY, 'bar', 'execution', 'fee')
    m.receive(fill)
    assert m.state.quantity == 6 and not m.pending
    with pytest.raises(ValueError):
        m.receive(fill)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_six_safe_closes_and_strict_previous_upper(side):
    p = Study(side)
    p.physical[KEY].data['30m'][3]['dif'] = str(-p.sign)  # simultaneous bar is ineligible
    for n in range(15, 91, 15):
        p.step(n)
    assert p.m.state.period == p.book.management_period(KEY)
    assert p.m.state.period.active_frequency == '30m'
    assert p.managed[-1]['handover']['upper_end'] == (START+60*MINUTE).isoformat()
    json.dumps(p.managed)


def test_six_closes_do_not_use_a_late_confirmation_or_switch_with_a_pending_order():
    p = Study()
    p.physical[KEY].data['30m'][2]['confirmed_at'] = (START+90*MINUTE).isoformat()
    for n in range(15, 91, 15):
        p.step(n)
    assert p.m.state.period.active_frequency == '15m'
    p.step(105, dif='-1')
    assert p.m.pending.quantity == 1 and p.m.safe == 0
    p.step(120, close='99')
    assert p.m.pending.quantity == 1
    p.step(135, close='96')
    assert p.m.pending.action == 'CLEAR' and p.m.pending.quantity == 4
    assert p.m.state.quantity == 4


def test_roll_and_p9_take_priority_and_cancellation_has_no_position():
    p = Study(open_position=False)
    p.m.cancel(OrderEvent('open', KEY, START+MINUTE, 'CANCELLED', 'ROLLOVER'))
    assert not p.m.state.pending_entry and not p.m.state.quantity
    p = Study()
    p.step(15, low='84', close='85')
    assert p.m.pending.reasons == (p9.REASON,)
    p = Study()
    p.step(15, dif='-1')
    p.book._protect(p.book.positions[KEY], START + 16*MINUTE, 'RANK1_CHANGED_CLOSE_OLD')
    p.sync_exit(KEY)
    assert p.m.pending.action == 'CLEAR' and p.m.state.quantity == 4


def test_reverse_on_last_lot_waits_and_bad_prefix_fails():
    p = Study(qty=1)
    p.step(15, dif='-1')
    assert not p.m.pending and p.m.safe == 0
    with pytest.raises(ValueError, match='PREFIX'):
        p.step(45)  # The 30-minute mark was missing from the held 15m sequence.


def test_post_handover_straddling_bar_does_not_count_as_a_complete_hour():
    p = Study(freq='30m')
    p.session = replace(p.session, end=START + 600*MINUTE)
    p.book._windows[KEY, DAY] = (p.session,)
    physical = p.physical[KEY]
    physical.data['60m'][2]['dif'] = '-1'  # Block at minute 180. Promote at 210.
    for n in range(30, 211, 30):
        p.step(n)
    assert p.m.state.period.active_frequency == '60m'
    p.book.observe(p.point(240), D(1000000), D(1000000))
    assert not p.book.expects_management_close(KEY)
    for n in range(300, 361, 60):
        p.step(n, close='99')
    assert p.m.completed == 2 and p.m.pending is None
    for n in range(420, 601, 60):
        end = START+n*MINUTE
        physical.ends['60m'].append(end)
        physical.data['60m'].append(dict(physical.data['60m'][-1], bar_end=end.isoformat(),
                                          confirmed_at=(end+p9.TICK).isoformat()))
        p.step(n, close='99')
    assert p.m.completed == 6 and p.m.pending.reasons == (p14.HANDOVER_REASON,)


def test_day_risk_overrides_a_queued_reduction_before_next_technical_close():
    p = Study(qty=400)
    p.step(15, dif='-1')
    assert p.m.pending.action == 'REDUCE'
    p.book.observe(p.point(16, '80'), D(1000000), D(1000000))
    p.sync_exit(KEY)
    assert p.book.day_halted and p.m.pending.action == 'CLEAR' and p.m.pending.quantity == 400


def test_direct_60_loss_and_short_period_tail():
    p = Study(freq='60m')
    for n in range(60, 361, 60):
        p.step(n, close='99')
    assert p.m.pending.reasons == (p11.SIXTY_REASON,)
    p = Study('SHORT', '30m')
    assert not p.m.minute_mark(p.point(349, '101'))
    row = p.point(350, '101')
    p.book.observe(row, D(1000000), D(1000000))
    intent = p.m.minute_mark(row)
    p.book.apply(SubmitExit(intent))
    assert p.m.pending == p.book.pending_exits[KEY] and intent.reasons == (p14.TAIL_REASON,)
