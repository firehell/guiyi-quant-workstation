"""Safety and time boundaries for the independent FOUR644 daily run."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from scripts.research import htdy_four_daily as daily
from scripts.research import phase1_htdy_repaint as rules


def test_signal_window_uses_pre_activation_context_but_only_completed_later_ends(monkeypatch):
    start = datetime(2026, 12, 20, 6, tzinfo=UTC)
    bars = [
        SimpleNamespace(bar_end=start + timedelta(hours=i - 30), trading_day=daily.FIRST) for i in range(33)
    ]
    owner = SimpleNamespace(contract="pk2703", start_trading_day=daily.FIRST, end_trading_day=daily.FIRST)
    windows = []

    def record(rows, index):
        assert index == 31
        windows.append(rows)
        return ("buy",) if rows[-1] is bars[-1] else ()

    monkeypatch.setattr(rules, "outputs", record)
    mapping = {daily.FIRST: "PK2703"}
    assert daily.add_signals(bars, [owner], mapping, start) == [[31, "PK2703", []], [32, "PK2703", ["buy"]]]
    assert windows == [bars[:32], bars[1:]]
    with pytest.raises(ValueError, match="PREFIX_OR_OWNER"):
        daily.add_signals(bars[1:], [owner], mapping, start)
    with pytest.raises(ValueError, match="PREFIX_OR_OWNER"):
        daily.add_signals(bars, [owner, owner], mapping, start)
    with pytest.raises(ValueError, match="PREFIX_OR_OWNER"):
        daily.add_signals(bars, [owner], {daily.FIRST: "PK2704"}, start)


def test_rollover_keeps_old_execution_day_and_uses_its_own_next_margin():
    days = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
    prev = dict(contract="EB2701", start=days[0], through=days[1])
    cur = dict(contract="EB2702", start=days[1], through=days[3])
    packet = dict(rank1=[dict(trading_day=d) for d in days], successor="2026-12-25", segments=[prev, cur])
    assert daily.rate_window(packet, prev) == days[:3]
    assert daily.rate_window(packet, cur) == days[1:] + ["2026-12-25"]

    def context(day):
        return SimpleNamespace(ends={("eb", "1m"): [datetime(day.year, day.month, day.day, 7, tzinfo=UTC)]})

    feed = SimpleNamespace(_day=context)
    by_day = daily.coverage(feed, {"eb": packet})
    assert [(d.isoformat(), list(contracts)) for d, contracts in by_day.items()] == [
        (days[1], ["EB2701"]),
        (days[3], ["EB2702"]),
    ]
    assert next(iter(by_day.values()))["EB2701"][0].hour == 15
    for invalid in (prev, dict(cur, contract="OI2701"), dict(cur, contract="../EB2701")):
        with pytest.raises(ValueError, match="CONTRACT_SCOPE"):
            daily.coverage(feed, {"eb": dict(segments=[prev, invalid])})


def test_existing_evidence_is_immutable_and_cannot_escape(tmp_path, monkeypatch):
    base = tmp_path.resolve() / "reports"
    monkeypatch.setattr(daily, "BASE", base)
    target = base / "day" / "INPUTS.json.gz"
    daily.save(target, b"one")
    inode = target.stat().st_ino
    daily.save(target, b"one")
    with pytest.raises(ValueError, match="OUTPUT_CONFLICT"):
        daily.save(target, b"other")
    assert target.read_bytes() == b"one" and target.stat().st_ino == inode
    (base / "link").symlink_to(tmp_path, target_is_directory=True)
    for path in (base / "link" / "other", base.parent / "other"):
        with pytest.raises(ValueError, match="OUTPUT_PATH"):
            daily.save(path, b"other")
    assert not (tmp_path / "other").exists()
