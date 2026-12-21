from collections import deque
from dataclasses import replace
from datetime import datetime, timedelta
import json

import pytest

from app.market_data.research_inputs import payload_hash
from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_original_portfolio25 as portfolio
from scripts.research import subing_original_resume_state as resume


OPEN_CLOCK = datetime.fromisoformat('2026-02-03T13:15:00+00:00')
EXIT_CLOCK = datetime.fromisoformat('2026-02-03T13:45:00+00:00')
KEY = ('jm', 'JM2605', '15m')


@pytest.fixture(scope='module')
def prefix():
    source = portfolio.inputs.load(expected_sha256=portfolio.inputs.MARKET_SHA)
    live = portfolio.ReplayStream(source)
    while live.advance() != OPEN_CLOCK:
        assert live.last_at is not None
    opening = resume.snapshot(live.lanes, live.tapes)
    while live.advance() != EXIT_CLOCK:
        assert live.last_at is not None
    return source, live, opening


def test_real_prefix_rebuild_has_equal_state_under_reversed_batch_and_excludes_future_source(prefix):
    source, live, opening = prefix
    cut = portfolio.ReplayStream(source, until=EXIT_CLOCK, reverse=True)
    while cut.advance() is not None:
        pass
    cut.finish()
    forward = resume.snapshot(live.lanes, live.tapes)
    reconstructed = resume.snapshot(cut.lanes, cut.tapes)
    assert forward == reconstructed
    assert json.loads(json.dumps(reconstructed, sort_keys=True, allow_nan=False)) == reconstructed
    assert payload_hash(forward) == payload_hash(reconstructed)
    assert len(forward['series']) == 60
    assert forward['clock'] == EXIT_CLOCK.isoformat()
    strict = forward['lanes']['strict']
    assert not strict['execution']['positions'] and not strict['execution']['pending_exits']
    pending_open = opening['lanes']['conditional']
    assert pending_open['holding']['JM2605']['quantity'] == 0
    assert pending_open['execution']['pending_opens']['JM2605']['quantity'] == 4
    assert pending_open['execution']['open_queue'] == ['JM2605']
    conditional = forward['lanes']['conditional']
    assert conditional['execution']['positions']['JM2605']['quantity'] == conditional['holding']['JM2605']['quantity'] == 4
    assert conditional['holding']['JM2605']['exit_state']['pending'] == conditional['execution']['pending_exits']['JM2605']
    assert conditional['execution']['pending_exits']['JM2605']['remaining'] == 1
    assert conditional['account']['fills']['count'] == 1
    assert conditional['decisions']['management']['count'] > 0
    assert all(datetime.fromisoformat(series['latest_bar_end']) <= EXIT_CLOCK for series in forward['series'])


def test_resume_summary_detects_different_management_risk_and_receipt_cursors(prefix, monkeypatch):
    _, live, _ = prefix
    old = resume.snapshot(live.lanes, live.tapes)
    lane = live.lanes['conditional']
    state = lane.states['JM2605']
    run = state.holding_progress.qualified_run
    monkeypatch.setitem(lane.states, 'JM2605', replace(state, holding_progress=replace(state.holding_progress,
                                                                                     qualified_run=run + 1)))
    monkeypatch.setattr(lane.book, 'risk', replace(lane.book.risk, counters=(('jm', 2),)))
    monkeypatch.delitem(lane.book._seen, lane.book.pending_exits['JM2605'].intent_id)
    changed = resume.snapshot(live.lanes, live.tapes)
    before, after = old['lanes']['conditional'], changed['lanes']['conditional']
    assert before['account'] == after['account']
    assert before['decisions'] == after['decisions']
    assert before['execution']['acknowledged'] != after['execution']['acknowledged']
    assert before['holding'] != after['holding'] and before['risk'] != after['risk']


def test_resume_summary_detects_indicator_and_structure_changes_and_rejects_future_bars(prefix, monkeypatch):
    _, live, _ = prefix
    tape = live.tapes[KEY]
    old = resume.snapshot(live.lanes, live.tapes)
    monkeypatch.setattr(tape, 'indicator', replace(tape.indicator, previous_dif=tape.indicator.previous_dif + 1))
    monkeypatch.setattr(tape, 'structure', replace(tape.structure, broken_range_id='changed-structure'))
    changed = resume.snapshot(live.lanes, live.tapes)
    before = next(row for row in old['series'] if (row['product'], row['contract'], row['frequency']) == KEY)
    after = next(row for row in changed['series'] if (row['product'], row['contract'], row['frequency']) == KEY)
    assert before['indicator'] != after['indicator'] and before['structure'] != after['structure']
    assert before['prefix_sha256'] == after['prefix_sha256'] and old['lanes'] == changed['lanes']
    bars = deque(tape.bars, maxlen=tape.bars.maxlen)
    bars.append(dict(bars[-1], bar_end=(EXIT_CLOCK + timedelta(minutes=1)).isoformat()))
    monkeypatch.setattr(tape, 'bars', bars)
    with pytest.raises(ValueError, match='ORIGINAL_RESUME_SERIES_CLOCK'):
        resume.snapshot(live.lanes, live.tapes)


def test_resume_summary_rejects_future_book_marks_and_journal_rows(prefix, monkeypatch):
    _, live, _ = prefix
    book = live.lanes['conditional'].book
    mark = book.marks['JM2605']
    end = EXIT_CLOCK + timedelta(minutes=1)
    bar = replace(mark.execution.bar, bar_end=end, confirmed_at=end)
    future = replace(mark, execution=replace(mark.execution, bar=bar), received_at=end)
    with monkeypatch.context() as patch:
        patch.setitem(book.marks, 'JM2605', future)
        with pytest.raises(ValueError, match='ORIGINAL_RESUME_FUTURE_ACCOUNT_MARK'):
            resume.snapshot(live.lanes, live.tapes)
    monkeypatch.setattr(book, '_tape', [*book.tape, MinuteBatch((future,))])
    with pytest.raises(ValueError, match='ORIGINAL_RESUME_FUTURE_JOURNAL_MARK'):
        resume.snapshot(live.lanes, live.tapes)
