from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest

from app.market_data.research_inputs import ResearchInputError
from scripts.research import subing_original_pending_open as pending
from scripts.research import subing_original_review01_replay as opened


h = pending.holding
DT = datetime.fromisoformat


class OpenedMinutes:
    def __init__(self, data, *, late_until='13:31', insufficient=None, reject=None, bad_bar=False):
        self.case, self.model, anchor, tape, pairs, self.identity = data
        self.rows = {minute.execution.bar.bar_end: minute for minute in (anchor, *tape)
                     if minute.execution.bar.bar_end <= self.at('14:00')}
        self.management = [pairs['15m'][i][-1] for i in (0, 1)]
        self.price_reads = []
        self.late_until = self.at(late_until)
        self.reject = self.at(reject) if reject else None
        self.insufficient = self.at(insufficient) if insufficient else None
        self.bad_bar = bad_bar

    @staticmethod
    def at(value):
        return DT(f'2026-03-02T{value}:00+08:00')

    @contextmanager
    def source(self):
        yield self

    def next_endpoint(self, frequency, day, after):
        times = self.rows if frequency.value == '1m' else [DT(b['bar_end']) for b in self.management]
        stamp = next((at for at in times if at > after), None)
        if stamp is None:
            raise ResearchInputError('MDS_COMPLETED_ENDPOINT_MISSING')
        return stamp, day

    def minute(self, stamp, day):
        self.price_reads.append(('1m', stamp))
        if stamp == self.insufficient:
            raise ResearchInputError('MDS_EXECUTION_FACTS_UNPROVEN')
        row = self.rows[stamp]
        assert day == row.execution.bar.trading_day
        if stamp == self.reject:
            return replace(row, execution=replace(row.execution, bar=replace(row.execution.bar, volume=Decimal(2))))
        if self.at('13:31') <= stamp <= self.late_until:
            return replace(row, facts_known_at=stamp)
        return row

    def context(self, frequency, day, cutoff):
        assert frequency.value == '15m' and day.isoformat() == self.case['trading_day']
        self.price_reads.append(('15m', cutoff))
        added = [bar for bar in self.management if DT(bar['bar_end']) <= cutoff]
        if self.bad_bar:
            added[-1] = {**added[-1], 'close': '1'}
        facts = self.case['context'][len(added):] + added
        return facts, {'rank1': h.CONTRACT, 'prefix_sha256': h.digest(h.encoded(facts))}

    def initialize(self):
        return pending.bridge._first_point(self.case, self.model, self.identity, {'status': self.model['status']}, self.source)


@pytest.fixture(scope='module')
def data():
    return opened._read_tape(h.OUTPUT)


def _resume(data, **kwargs):
    source = OpenedMinutes(data, **kwargs)
    first = source.initialize()
    assert first['status'] == 'OPEN_STILL_PENDING'
    source.price_reads.clear()
    snapshot = deepcopy(first)
    result = pending.resolve(source.case, source.model, first, source)
    assert first == snapshot
    assert first['opening']['anchor'] == result['opening']['anchor']
    assert first['opening']['minutes'] == result['opening']['minutes'][:1]
    assert result['identity'] == first['identity']
    return source, result


def _assert_one_ledger(result, fill_time):
    owner, independent = result['opening']['projection'].values()
    assert len(owner['fills']) == 1 and independent['fills'] == []
    fill, = owner['fills']
    assert DT(fill['fill_at']) == OpenedMinutes.at(fill_time) and fill['quantity'] == 4
    assert [row['status'] for row in owner['order_events']] == ['PENDING', 'FILLED']
    assert {row['decision_id'] for row in owner['order_events']} == {fill['decision_id']}


def test_same_opening_after_one_ineligible_minute_and_before_first_management(data):
    source, result = _resume(data)
    assert result['status'] == 'AWAITING_ANSWER' and len(result['opening']['minutes']) == 2
    _assert_one_ledger(result, '13:32')
    management = result['first_management']
    assert DT(management['cutoff']) == source.at('13:45')
    assert management['forecast']['owner_position']['quantity'] == 4
    assert management['forecast']['autonomous_model_decision'] is None
    assert source.price_reads[0] == ('1m', source.at('13:32'))
    assert source.price_reads[-1] == ('15m', source.at('13:45'))
    assert all(when <= source.at('13:45') for _, when in source.price_reads)


def test_fill_on_a_management_endpoint_waits_for_strictly_next_and_proves_both_candles(data):
    source, result = _resume(data, late_until='13:44')
    _assert_one_ledger(result, '13:45')
    assert result['status'] == 'AWAITING_ANSWER' and len(result['opening']['minutes']) == 15
    assert DT(result['first_management']['cutoff']) == source.at('14:00')
    assert source.price_reads[-1] == ('15m', source.at('14:00'))
    assert all(when <= source.at('14:00') for _, when in source.price_reads)


def test_terminal_rejection_preserves_waiting_id_and_never_fetches_management(data):
    source, result = _resume(data, reject='13:32')
    assert result['status'] == 'OPEN_TERMINATED_NO_FILL'
    assert result['first_management'] == {'minutes': [], 'status': 'NO_MANAGEMENT_QUESTION'}
    owner = next(iter(result['opening']['projection'].values()))
    assert not owner['fills'] and not owner['pending_open']
    assert [event['status'] for event in owner['order_events']] == ['PENDING', 'REJECTED']
    assert len({event['decision_id'] for event in owner['order_events']}) == 1
    assert source.price_reads == [('1m', source.at('13:32'))]


def test_missing_input_retains_consumed_prefix_without_reading_past_gap(data):
    source, result = _resume(data, late_until='13:32', insufficient='13:33')
    assert result['status'] == 'DATA_INSUFFICIENT'
    assert result['first_management']['reason'] == 'MDS_EXECUTION_FACTS_UNPROVEN'
    assert result['opening']['status'] == 'OPEN_STILL_PENDING' and len(result['opening']['minutes']) == 2
    assert [t for _, t in source.price_reads] == [source.at('13:32'), source.at('13:33')]
    with pytest.raises(ValueError, match='REQUIRES_ORIGINAL_FIRST_PACKET'):
        pending.resolve(source.case, source.model, result, source)


def test_invalid_first_aggregation_keeps_actual_fill_and_no_question(data):
    _, result = _resume(data, bad_bar=True)
    assert result['status'] == 'DATA_INSUFFICIENT'
    assert result['first_management']['reason'] == 'PENDING_OPEN_MANAGEMENT_AGGREGATION'
    assert result['opening']['status'] == 'OPEN_FILLED' and 'forecast' not in result['first_management']
    _assert_one_ledger(result, '13:32')


def test_invalid_original_projection_is_rejected_before_source_reads(data):
    source = OpenedMinutes(data)
    first = source.initialize()
    source.price_reads.clear()
    owner = next(iter(first['opening']['projection'].values()))
    owner['pending_open'] = False
    with pytest.raises(ValueError, match='PENDING_OPEN_PREFIX_REPLAY'):
        pending.resolve(source.case, source.model, first, source)
    assert not source.price_reads
