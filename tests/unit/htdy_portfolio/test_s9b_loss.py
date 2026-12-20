"""Unit boundaries for batch 9 attribution and completed-close protection."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    import s9b_loss
    import s9b_exit
    import s9b_audit

    return SimpleNamespace(loss=s9b_loss, exit=s9b_exit, audit=s9b_audit)


def test_priority_and_overlapping_flags(study):
    m = study.loss
    base = dict(net=-10, best_move=-1, bars=2, **dict.fromkeys(m.FEATURES, 0))
    samples = [
        dict(base, cost=1, roll=1),
        dict(base, roll=1, giveback=1),
        dict(base, delivery=1),
        dict(base, giveback=1),
        base.copy(),
        dict(base, bars=20),
        dict(base, bars=0),
        dict(base, net=1),
        dict(base, net=0),
    ]
    for row in samples:
        row["cause"] = m.classify(row)
    assert [s["cause"] for s in samples] == [*m.CAUSES, "", ""]
    totals, causes, flags = m.summarize({}, samples)
    assert totals == dict(closed=9, wins=1, losses=7, loss_total=70)
    assert all(row["loss"] == 10 and row["count"] == 1 for row in causes)
    assert dict((row["feature"], row["count"]) for row in flags)["roll"] == 2
    samples[0]["cause"] = "not_a_bucket"
    with pytest.raises(ValueError, match="PARTITION"):
        m.summarize({}, samples)


def test_path_uses_entry_atr_and_completed_bars(study):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    times = [start + timedelta(hours=i) for i in range(24)]
    data = [(t, D(101 + i), D(99 + i), D(100 + i)) for i, t in enumerate(times)]
    data[-1] = (times[-1], D(100), D(10), D(10))
    trade = dict(
        entry_at=(times[20] + timedelta(minutes=2)).isoformat(),
        exit_at=(times[22] + timedelta(minutes=2)).isoformat(),
        contract="X",
        direction="SHORT",
        entry_price="120",
        exit_price="122",
        quantity=8,
        net_pnl="-20",
        fees="2",
    )
    seg = data, {t: i for i, t in enumerate(times)}
    markers = {("X", t): ["sell"] for t in times}
    result = study.loss.path_stats(
        seg, markers, trade, times[20], times[22], "REVERSE_CLOSE"
    )
    assert (
        result["bars"] == 2 and result["best_move"] == -1 and result["worst_move"] == -2
    )
    assert result["atr"] == 2 and result["countertrend"] and result["high_lots"]


def test_peak_and_threshold(study):
    rule = study.exit.protection
    assert rule(D(0), D(-10), D(2)) == (D(0), False)
    assert rule(D("3.99"), D(-1), D(2)) == (D("3.99"), False)
    assert rule(D(4), D("2.01"), D(2)) == (D(4), False)
    assert rule(D(4), D(2), D(2)) == (D(4), True)
    assert rule(D(4), D(7), D(2)) == (D(7), False)
    with pytest.raises(ValueError, match="ATR_MISSING"):
        rule(D(4), D(2), D(0))


def test_protection_is_strict_before_and_entry_scoped(study):
    from collections import deque

    class Base:
        def advance_signals(self, at, active):
            pass

        def attempt(self, *args):
            return dict(role=args[0])

    ht = SimpleNamespace(
        Leg=Base, Sleeve=object, require=lambda x: x or pytest.fail("identity")
    )
    cls = study.exit.variant(ht).leg_type
    leg = cls.__new__(cls)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    delay = timedelta(seconds=2)
    leg.manager = SimpleNamespace(parent=SimpleNamespace(delay=delay))
    leg.witness = SimpleNamespace(side=-1)
    leg.units = {start: D(2)}
    leg.entry_id = leg.exit = None
    leg.fills = [
        dict(
            native_trade_id="1",
            signal_available_at=(start + delay).isoformat(),
            native_fill_at=(start + timedelta(minutes=3)).isoformat(),
            position_effect="OPEN",
            price="100",
        )
    ]
    first, second = start + timedelta(hours=1), start + timedelta(hours=2)
    leg.closes = deque([(start, D(60)), (first, D(96)), (second, D(98))])
    leg.advance_signals(second + delay, True)
    assert leg.peak == 4 and leg.exit is None
    leg.advance_signals(second + delay + timedelta(seconds=1), True)
    assert leg.exit["role"] == "GIVEBACK_CLOSE" and leg.exit["entry_id"] == "1"
    leg.exit = None
    leg.fills[0]["native_trade_id"] = "2"
    leg.closes.append((second + timedelta(hours=1), D(99)))
    leg.advance_signals(second + timedelta(hours=2), True)
    assert leg.peak == 1 and leg.exit is None


def test_signal_deltas_separate_removed_and_changed(study):
    keys = [("X", "LONG", i) for i in range(6)]
    old = dict(zip(keys, map(D, [-8, -9, 10, 6, 1])))
    new = dict(zip(keys[1:], map(D, [-2, 3, -1, 1, 12])))
    details, parts = study.audit.differences(old, new, {})
    assert parts["loss_relief"] == 7 and parts["win_missed"] == -14
    assert [d["reason"] for d in details] == [
        "skipped",
        "loss_relief",
        "win_missed",
        "win_missed",
        "added",
    ]
    assert sum(d["delta"] for d in details) == sum(new.values()) - sum(old.values())
