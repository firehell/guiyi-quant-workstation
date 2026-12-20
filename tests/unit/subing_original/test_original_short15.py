from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_short15 as short
from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, replay_account
from guiyi_quant.subing_original.exits import ExitObservation
from tests.unit.subing_original.test_account import START, minute as fixture_minute


END = START + timedelta(minutes=30)


def minute(n, **kwargs):
    row = fixture_minute(1, **kwargs)
    shift = (n - 1) * short.MINUTE
    bar = row.execution.bar
    execution = replace(row.execution, bar=replace(bar, bar_end=bar.bar_end + shift,
                        confirmed_at=bar.confirmed_at + shift, session_close_at=END))
    return replace(row, execution=execution, received_at=row.received_at + shift, facts_known_at=row.facts_known_at + shift)


def bridge(*, day_limit=D(20000)):
    clock = short.ArchivedDayClock(START.date(), "jm", "JM2605", "5m", "a" * 64, ((START, END),),
        tuple(START + n * short.MINUTE for n in range(1, 31)),
        tuple(START + n * short.MINUTE for n in range(5, 31, 5)))
    return short.GivenShortReplay(OriginalAccount("test-short", ResearchPolicy(("jm",), day_loss_limit=day_limit)),
                                  "jm", "JM2605", clock)


def open_given(engine):
    for n in range(1, 6):
        engine.apply_minute(minute(n))
    request = engine.request_given_short(quantity=4, risk_stop=D(110))
    assert engine.state.pending_entry.bar_end == minute(5).execution.bar.bar_end
    assert engine.state.pending_entry.confirmed_at == request.confirmed_at == minute(5).received_at + short.TICK
    assert request.evidence_id == "GIVEN_RESEARCH_SHORT" and engine.state.quantity == 0
    assert not engine.account.fills
    engine.apply_minute(minute(6, close="99"))
    assert engine.state.quantity == 4 and engine.account.fills[0].bar_end > request.confirmed_at


def test_intent_tracks_a_delayed_minute_receipt_separately_from_its_bar_end():
    engine = bridge()
    for n in range(1, 6):
        engine.apply_minute(minute(n, lag=3))
    request = engine.request_given_short(quantity=4, risk_stop=D(110))
    pending = engine.state.pending_entry
    assert pending.bar_end == START + 5 * short.MINUTE
    assert pending.confirmed_at == request.confirmed_at == pending.bar_end + timedelta(seconds=3) + short.TICK
    assert not engine.account.fills


def completed(row, previous, high, low):
    b = row.execution.bar
    observation = ExitObservation(b.product, b.physical_contract, "5m", b.bar_end, row.received_at + short.TICK,
                                  b.close, previous.execution.bar.bar_end, D(low), D(high), D(110))
    return short.ShortHoldingFrame(observation, b.trading_day, True, previous.received_at + short.TICK)


def test_short_day_high_pending_survives_zero_volume_and_partial_until_receipt():
    engine = bridge()
    open_given(engine)
    for n in range(7, 11):
        engine.apply_minute(minute(n, close="99"))
    engine.review_completed(completed(minute(10, close="99"), minute(5), 104, 96))
    for n in range(11, 15):
        engine.apply_minute(minute(n, close="99"))
    c2_only = minute(15, close="104")
    engine.apply_minute(c2_only)
    c2 = engine.review_completed(completed(c2_only, minute(10, close="99"), 103, 95))
    assert c2.review_actions == ("REVIEW_REDUCE_OR_CLOSE",) and c2.holding.exit is None
    assert engine.state.quantity == 4
    for n in range(16, 20):
        engine.apply_minute(minute(n, close="104"))
    signal = minute(20, close="105")
    engine.apply_minute(signal)
    valid = completed(signal, c2_only, 108, 95)
    for false in (replace(valid.bar, confirmed_at=signal.received_at), replace(valid.bar, close=D(106))):
        with pytest.raises(ValueError, match="SHORT15_MANAGEMENT_CLOCK_OR_CLOSE"):
            engine.review_completed(replace(valid, bar=false))
    for false in (replace(valid.bar, previous_bar_end=minute(10).execution.bar.bar_end),
                  replace(valid.bar, previous_high=D(106))):
        with pytest.raises(ValueError, match="SHORT15_PREVIOUS_MANAGEMENT_BAR"):
            engine.review_completed(replace(valid, bar=false))
    exit_order = engine.review_completed(valid).holding.exit
    assert exit_order.quantity == 4 and engine.state.quantity == 4 and len(engine.account.fills) == 1
    checkpoint = len(engine.account.tape)
    for n in range(21, 25):
        engine.apply_minute(minute(n, volume=0, close="106"))
    zero = minute(25, volume=0, close="106")
    engine.apply_minute(zero)
    waiting = engine.review_completed(completed(zero, signal, 109, 100))
    assert waiting.holding.status == "EXIT_PENDING" and waiting.holding.exit == exit_order and not waiting.review_actions
    assert engine.account.order_events[-1].reason == "ZERO_VOLUME"
    engine.apply_minute(minute(26, volume=1, close="107"))
    assert engine.state.quantity == 3 and engine.state.exit_state.pending.remaining == 3
    engine.apply_minute(minute(27, close="107"))
    assert engine.state.quantity == 0 and engine.state.exit_state is None
    assert [(f.action, f.quantity, f.price) for f in engine.account.fills] == [
        ("OPEN", 4, D(98)), ("CLEAR", 1, D(108)), ("CLEAR", 3, D(108)),
    ]
    restored = replay_account(engine.account.run_id, engine.account.policy, engine.account.tape[:checkpoint])
    for command in engine.account.tape[checkpoint:]:
        restored.apply(command)
    assert restored.fills == engine.account.fills and restored.cash == engine.account.cash


def test_short_pending_account_protection_precedes_chart_exit():
    engine = bridge(day_limit=D(150))
    open_given(engine)
    for n in range(7, 10):
        engine.apply_minute(minute(n, close="99"))
    rising = minute(10, close="110")
    engine.apply_minute(rising)
    original = engine.account.pending_exits["JM2605"]
    chart = engine.review_completed(completed(rising, minute(5), 104, 96))
    assert original.reasons == ("RESEARCH_DAY_LOSS_LIMIT",)
    assert chart.holding.exit == original and chart.holding.status == "EXIT_PENDING"
    assert len([event for event in engine.account.order_events if event.reason == "RESEARCH_DAY_LOSS_LIMIT"]) == 1


def test_given_short_requires_unbroken_physical_prefix_before_order():
    engine = bridge()
    with pytest.raises(ValueError, match="SHORT15_PHYSICAL_MINUTE_IDENTITY"):
        engine.apply_minute(minute(1, contract="JM2609"))
    late = minute(6)
    section = replace(late.execution.bar, session_open_at=START + 5 * short.MINUTE)
    with pytest.raises(ValueError, match="SHORT15_ARCHIVED_MINUTE_CLOCK"):
        engine.apply_minute(replace(late, execution=replace(late.execution, bar=section)))
    assert not engine.account.positions and not engine.account.pending_opens


def test_ordinary_one_minute_cannot_be_relabelled_as_management_bar():
    engine = bridge()
    shifted = (engine.clock.minute_ends[0], *engine.clock.management_ends[1:])
    with pytest.raises(ValueError, match="SHORT15_ARCHIVED_SCHEDULE_CONFLICT"):
        replace(engine.clock, management_ends=shifted)
    open_given(engine)
    early = minute(7, close="105")
    engine.apply_minute(early)
    with pytest.raises(ValueError, match="SHORT15_MANAGEMENT_CLOCK_OR_CLOSE"):
        engine.review_completed(completed(early, minute(5), 104, 96))
    assert not engine.account.pending_exits and engine.state.quantity == 4
