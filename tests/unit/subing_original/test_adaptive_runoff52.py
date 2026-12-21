from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_runoff52 as runoff


def test_scope_stops_at_earlier_of_rank1_end_and_registered_end():
    three = date(2024, 10, 8), date(2024, 12, 16), date(2024, 12, 17)
    mapping = dict.fromkeys(three, runoff.CONTRACT)
    mapping[date(2024, 12, 18)] = 'JM2505'
    assert runoff.continuation_days(mapping, three[1]) == three[:2]
    assert runoff.continuation_days(mapping, date(2024, 12, 18)) == three
    mapping[three[1]] = 'JM2505'
    with pytest.raises(ValueError, match='RANK1_SCOPE'):
        runoff.continuation_days(mapping, three[-1])


def _minute(number, *, contract=runoff.CONTRACT):
    at = datetime(2024, 10, 8, 13, number, tzinfo=timezone.utc)
    bar = SimpleNamespace(bar_end=at, physical_contract=contract, trading_day=date(2024, 10, 9))
    return SimpleNamespace(active_rank1=True, execution=SimpleNamespace(bar=bar))


def _runner():
    book = SimpleNamespace(positions={runoff.CONTRACT: 4}, pending_opens={}, pending_exits={}, fills=[],
                           last_at=_minute(0).execution.bar.bar_end)
    seen = []

    def advance(batch):
        minute, = batch
        book.last_at = minute.execution.bar.bar_end
        seen.append(minute)
        if len(seen) == 1:
            book.pending_exits[runoff.CONTRACT] = 'CLEAR'
        elif len(seen) == 2:
            book.fills.append(SimpleNamespace(action='CLEAR', contract=runoff.CONTRACT))
            book.positions.clear()
            book.pending_exits.clear()

    return SimpleNamespace(book=book, advance=advance), seen


def test_first_completed_close_stops_without_consuming_another_minute():
    run, seen = _runner()
    a, b = _minute(1), _minute(2)

    def bars():
        yield a
        yield b
        raise AssertionError('the minute after the complete exit must not be consumed')

    assert runoff.feed(run, bars()) == (a, b)
    assert seen == [a, b]


def test_end_with_no_fill_retains_the_pending_exit_and_lots():
    run, _ = _runner()
    a = _minute(1)
    assert runoff.feed(run, (a,)) == (a,)
    assert run.book.pending_exits and run.book.positions == {runoff.CONTRACT: 4}


def test_new_contract_or_same_clock_cannot_be_consumed():
    run, seen = _runner()
    for bad in (_minute(0), _minute(1, contract='JM2505')):
        with pytest.raises(ValueError, match='RUNOFF_CLOCK'):
            runoff.feed(run, (bad,))
    assert seen == []


def test_new_entry_is_rejected_during_runoff_before_entry_logic():
    replay = object.__new__(runoff.Replay)
    replay.runoff = True
    with pytest.raises(ValueError, match='NEW_ENTRY_FORBIDDEN'):
        replay.attempt(None, None, False)
