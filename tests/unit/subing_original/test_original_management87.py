from dataclasses import replace
from types import SimpleNamespace

import pytest

from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_management87 as candidate
from tests.unit.subing_original.test_adaptive_management47 import (
    CONTRACT, DAY, D, ONE, START, TICK, _bar, _fill, _minute, _session,
)


class Market:
    def __init__(self, previous, current):
        self.previous = previous
        self.current = current
        self.observed = candidate.HoldingObservation(
            'jm', CONTRACT, current.frequency, current.end, current.known_at,
            current.close < current.ema < previous.ema and current.dif < current.dea,
        )

    def upper(self, frequency, at, side):
        assert candidate.HIGHER[frequency] == self.current.frequency and side == 'SHORT'
        return self.observed

    def pair(self, frequency, at, *, owned):
        assert frequency == self.current.frequency and at == self.current.end and owned is False
        return self.previous, self.current


def at(minute):
    return START+minute*ONE


def setup(frequency='15m', end=480):
    engine = candidate.ManagementReplay('jm', CONTRACT, (_session(DAY, START, at(end)),))
    width = int(frequency[:-1])
    engine.queue(EntryIntent('entry', 'jm', CONTRACT, 'SHORT', at(width)+TICK, frequency, at(width), DAY))
    engine.receive(_fill(at(width+1)))
    previous = _bar(at(width), '100', frequency=frequency)
    for i in range(2, 7):
        bar = _bar(at(i*width), '100', frequency=frequency)
        engine.completed(previous, bar, gross_floating=D('720'))
        previous = bar
    assert engine.cursor.safe_handover_run == 5
    current = _bar(at(7*width), '100', frequency=frequency)
    upper = candidate.HIGHER[frequency]
    market = Market(_bar(at(4*width), '100', '112', frequency=upper),
                    replace(_bar(at(6*width), '100', '110', frequency=upper), dif=D('2'), dea=D('2')))
    return engine, previous, current, market


def finish(engine, previous, current, market, gross=D('720')):
    review = candidate.review_upper(market, engine, current.frequency, current.end, 'SHORT', gross_floating=gross)
    engine.dif_review = review
    selected = review.target if review is not None else market.observed
    step = engine.completed(previous, current, gross_floating=gross, upper=selected)
    engine.dif_review = None
    return step


@pytest.mark.parametrize('frequency,upper', [('15m', '30m'), ('30m', '60m')])
def test_s2_only_changes_the_upper_veto_and_first_complete_clock(frequency, upper):
    engine, previous, current, market = setup(frequency)
    original, old_previous, old_current, _ = setup(frequency)
    assert original.completed(old_previous, old_current, gross_floating=D('720'), upper=market.observed)['handover'] is None
    step = finish(engine, previous, current, market)
    assert candidate.S2 in step['reasons'] and step['exit'] is None and engine.state.quantity == 4
    transfer = step['handover']
    assert transfer.active_frequency == upper and transfer.active_since == current.known_at
    assert transfer.handover_evidence_id.startswith(candidate.POLICY)
    receipt = engine.dif_receipt
    assert receipt['upper']['dif'] == receipt['upper']['dea'] == 2
    assert receipt['original_upper']['supports_holding'] is False and receipt['candidate_upper']['supports_holding'] is True
    bucket = engine.cursor.first_upper
    assert bucket.start >= transfer.active_since and bucket.end > bucket.start
    before = _bar(bucket.previous_end, '100', frequency=upper)
    after = _bar(bucket.end, '100', frequency=upper)
    assert engine.expects(after.end, DAY)
    engine.completed(before, after)
    assert engine.cursor.first_upper is None and engine.state.period == transfer


def test_retains_nonpositive_gross_exit_and_end_of_schedule():
    engine, previous, current, market = setup()
    assert candidate.review_upper(market, engine, '15m', current.end, 'SHORT', gross_floating=D(0)) is None
    step = finish(engine, previous, current, market, D(0))
    assert step['handover'] is None and engine.dif_receipt is None and engine.state.period.active_frequency == '15m'
    engine, previous, current, market = setup()
    close = replace(current, close=D(111), high=D(112))
    step = finish(engine, previous, close, market)
    assert step['handover'] is None and step['exit'].action == 'CLEAR' and engine.dif_receipt is None
    engine, previous, current, market = setup(end=105)
    step = finish(engine, previous, current, market)
    assert step['handover'] is None and engine.dif_receipt is None and engine.state.quantity == 4


def test_never_uses_same_clock_ema_or_wrong_side_and_leaves_existing_approval_intact():
    engine, previous, current, market = setup()
    assert candidate.review_upper(market, engine, '15m', current.end, 'LONG', gross_floating=D('720')) is None
    assert candidate.review_upper(market, engine, '15m', market.current.end, 'SHORT', gross_floating=D('720')) is None
    no_slope = Market(replace(market.previous, ema=market.current.ema), market.current)
    assert candidate.review_upper(no_slope, engine, '15m', current.end, 'SHORT', gross_floating=D('720')) is None
    price_mismatch = Market(market.previous, replace(market.current, close=market.current.ema, high=market.current.ema))
    assert candidate.review_upper(price_mismatch, engine, '15m', current.end, 'SHORT', gross_floating=D('720')) is None
    already_supported = Market(market.previous, replace(market.current, dif=D('1')))
    step = finish(engine, previous, current, already_supported)
    assert step['handover'] and not step['handover'].handover_evidence_id.startswith(candidate.POLICY)
    assert engine.dif_receipt is None


def test_install_rekeys_only_empty_original_84_instances():
    class EmptyBook:
        def __init__(self, run_id, policy, *, calendar):
            self.run_id, self.policy, self.calendar = run_id, policy, calendar
            self.tape, self.fills = [], []
            self.positions, self.pending_opens, self.pending_exits = {}, {}, {}

    run = object.__new__(candidate.replay.Replay)
    run.arm = candidate.replay.chain.STRICT
    run.book, run.policy = EmptyBook('original', object(), calendar=()), 'existing-policy'
    run.managers = {CONTRACT: candidate.original.ManagementReplay(
        'jm', CONTRACT, (_session(DAY, START, at(480)),), require_p9_handover=True)}
    run.segments = {CONTRACT: (object(), object())}
    run.attempts, run.managed, run.reviews = [], [], []
    run.manage = lambda minute: minute
    book = run.book
    with pytest.raises(ValueError, match='EMPTY_84_REPLAY'):
        candidate.install(run)
    run.arm = candidate.replay.chain.PROBE
    assert candidate.install(run) is run
    assert run.book.run_id != book.run_id and run.book.policy is book.policy
    assert run.policy.endswith(candidate.POLICY) and run.dif_overrides == []
    assert isinstance(run.managers[CONTRACT], candidate.ManagementReplay)
    with pytest.raises(ValueError, match='EMPTY_84_REPLAY'):
        candidate.install(run)
    manager = run.managers[CONTRACT]
    manager.queue(EntryIntent('entry', 'jm', CONTRACT, 'SHORT', at(15)+TICK, '15m', at(15), DAY))
    manager.receive(_fill(at(16)))
    run.book.positions[CONTRACT] = SimpleNamespace(side='SHORT', lots=(SimpleNamespace(price=D(103), quantity=4),))
    minute = _minute(at(30), START, at(480), '100')
    assert run.manage(minute) is minute and run.dif_overrides == []
