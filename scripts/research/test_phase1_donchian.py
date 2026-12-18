"""Deterministic contract checks for the research-only benchmark."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest
from phase1_donchian_model import Bar, Channel, quote, size
from phase1_donchian_native import ChannelLeg, verify_cash_reference
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_signal_bars import next_published_open

START = datetime(2025, 1, 1, 9, tzinfo=UTC)
MIN = timedelta(minutes=1)


def sample(i, high=110, low=90, close=100):
    end = START + i * MIN
    return Bar(end, end + timedelta(seconds=2), *map(D, (high, low, close)))


def calc(bars):
    channel = Channel()
    return [channel.push(b) for b in bars]


def test_prefix_restart_and_both_directions():
    bars = [sample(i) for i in range(20)]
    for close, side in [(110, 0), (111, 1), (90, 0), (89, -1)]:
        seq = bars + [sample(20, 115, 85, close)]
        last = calc(seq)[-1]
        assert (
            last.entry == side
            and last.exit_short == (side == 1)
            and last.exit_long == (side == -1)
        )
        assert last.atr == D("20.5")
        assert calc(seq + [sample(21, 500, 50, 400)])[:-1] == calc(seq)
        assert [calc(seq[:i])[-1] for i in range(1, len(seq) + 1)] == calc(seq)


def test_recent_exit_only():
    bars = [sample(i, 115, 85) for i in range(10)] + [
        sample(i, 104, 96) for i in range(10, 20)
    ]
    for close, exits in [
        (95, (True, False)),
        (96, (False, False)),
        (104, (False, False)),
        (105, (False, True)),
    ]:
        signal = calc(bars + [sample(20, 110, 90, close)])[-1]
        assert (signal.exit_long, signal.exit_short) == exits and not signal.entry


@pytest.mark.parametrize(
    ("equity", "cash", "limits", "opened", "expected"),
    [
        (1000000, 1000000, (1, 100, 100), 0, 25),
        (960000, 1000000, (1, 100, 100), 0, 24),
        (1000000, 999, (2, 100, 100), 0, 0),
        (1000000, 1000000, (1, 6, 8), 5, 3),
    ],
)
def test_size(equity, cash, limits, opened, expected):
    assert size(D(equity), D(cash), D(10), 10, D(1000), limits, opened) == expected


def test_quote_guards():
    m = NS(open=D(100), high=D(101), low=D(99), volume=5)
    day = NS(limit_up=D(105), limit_down=D(95))
    assert quote(m, day, D(1), 1, True) == (101, None)
    assert quote(m, day, D(1), 1, False) == (99, None)
    assert quote(m, day, D(1), 2, True)[1] == "SLIPPAGE_OUTSIDE_MINUTE_RANGE"
    m.open = m.high = D(105)
    assert quote(m, day, D(1), 1, True)[1] == "FIRST_CANDIDATE_AT_LIMIT"
    m.volume = 0
    assert quote(m, day, D(1), 1, True)[1] == "FIRST_CANDIDATE_ZERO_VOLUME"


def test_exit_obligation_and_strict_reversal_clock():
    calls = []
    from collections import deque

    leg = ChannelLeg.__new__(ChannelLeg)
    leg.stream, leg.witness, leg.previous_quote = deque(), NS(quantity=lambda: 1), None
    leg.pending = dict(
        signal_available_at=START.isoformat(), intent_created_at=START.isoformat()
    )
    leg.exit = dict(
        signal_available_at=START.isoformat(), intent_created_at=START.isoformat()
    )
    leg.flat_at = None
    leg.submit = lambda minute, target, opening: calls.append((minute.end, opening))
    session = NS(end=START + 20 * MIN)

    def advance(minute):
        leg.drive(NS(end=minute, session=session, close=D(100)), True, False)

    advance(START + MIN)
    advance(START + 2 * MIN)
    assert calls == [(START + MIN, False), (START + 2 * MIN, False)] and leg.pending
    leg.witness.quantity = lambda: 0
    leg.exit, leg.flat_at = None, START + 3 * MIN
    advance(START + 3 * MIN)
    advance(START + 4 * MIN)
    assert (
        calls[-1] == (START + 4 * MIN, True) and len(calls) == 3 and leg.pending is None
    )
    assert (
        next_published_open(
            [NS(start=START, end=session.end)], START - timedelta(seconds=1), 0
        )
        == START + MIN
    )


def test_intent_must_exist_before_submission_callback():
    from collections import deque

    leg = ChannelLeg.__new__(ChannelLeg)
    leg.stream = deque()
    leg.flat_at = leg.previous_quote = leg.exit = None
    leg.pending = {
        "signal_available_at": (START - MIN).isoformat(),
        "intent_created_at": START.isoformat(),
    }
    calls = []
    leg.witness = NS(quantity=lambda: 0)
    leg.submit = lambda minute, target, opening: calls.append(minute.end)
    for at in [START, START + MIN]:
        leg.drive(
            NS(end=at, session=NS(end=START + 5 * MIN), close=D(100)), True, False
        )
    assert calls == [START + MIN]


def test_exchange_tick_tracks_trading_day():
    from datetime import date

    leg = ChannelLeg.__new__(ChannelLeg)
    leg.config = NS(product="p")
    leg.env = NS(trading_dt=NS(date=lambda: date(2026, 4, 9)))
    assert leg.tick == 2
    leg.env.trading_dt = NS(date=lambda: date(2026, 4, 10))
    assert leg.tick == 1


def test_cash_control_ignores_both_entry_directions():
    leg = ChannelLeg.__new__(ChannelLeg)
    leg.manager = NS(direction="cash")
    leg.initial_session = START
    leg.pending = leg.exit = None
    for close, side in [(111, 1), (89, -1)]:
        breakout = calc([sample(i) for i in range(20)] + [sample(20, 115, 85, close)])[-1]
        assert breakout.entry == side
        leg.accept(breakout, True, breakout.bar.known + MIN)
        assert leg.pending is None and leg.exit is None


def test_cash_control_reconciles_native_zero_exposure_and_cash():
    settlement = {
        "previous_equity": "1000000",
        "equity": "1000000",
        "fees": "0",
        "positions": {},
        "after": {
            "native_equity": {"repr": "1000000"},
            "native_cash": {"repr": "1000000"},
            "native_margin": {"repr": "0"},
            "native_frozen_cash": {"repr": "0"},
        },
    }
    result = {
        "report": {
            "attempts": [],
            "native_fills": [],
            "terminal_position": None,
            "rollovers": [{"outcome": "FLAT"}],
            "native_settlements": [settlement],
        },
        "trades": [],
    }
    verify_cash_reference(result, D(1000000))
    settlement["after"]["native_frozen_cash"]["repr"] = "1"
    with pytest.raises(BacktestError, match="DONCHIAN_CASH_CONTROL_SETTLEMENT"):
        verify_cash_reference(result, D(1000000))


@pytest.mark.parametrize('seconds,accepted', [(0, False), (2, False), (60, True), (3600, True)])
def test_v2_waits_for_previous_minute_outcome(monkeypatch, seconds, accepted):
    from phase1_donchian_native import ChannelRun
    calls = []
    leg = ChannelRun.leg_type.__new__(ChannelRun.leg_type)
    monkeypatch.setattr(ChannelLeg, 'submit', lambda self, m, a, o: calls.append(a['ready_after']))
    attempt = dict(orders=[dict(candidate_bar_end=START.isoformat(), position_effect='CLOSE', filled=0)],
                   ready_after=(START - MIN).isoformat())
    leg.submit(NS(end=START+timedelta(seconds=seconds)), attempt, False)
    assert calls == ([(START+timedelta(seconds=2)).isoformat()] if accepted else [])
