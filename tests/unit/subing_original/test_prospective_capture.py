"""In-memory completed-stream originals. No external Market, consumer or account."""
from datetime import UTC, date, datetime, timedelta
import json
import os

import pytest

from app.market_data.aggregation import SessionWindow
from app.market_data.catalog import MainMapFact
from app.market_data.market_foundation_scope import MINUTE_SOURCE_POLICY
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream, completed_observation_id
from scripts.research import subing_prospective_capture as capture

DAY = date(2027, 4, 1)
END = datetime(2027, 4, 1, 7, tzinfo=UTC)
NOW = END + timedelta(hours=1)


class Metadata:
    def previous_trading_day(self, p, day):
        return day - timedelta(days=1)

    def main_contracts(self, *, symbol, since, through):
        assert since == through and since in (DAY, DAY - timedelta(days=1))
        return (MainMapFact(symbol, since, symbol.upper() + '2705'),)

    def historical_metadata_evidence(self, *, symbol, since, through):
        return dict(symbol=symbol, calendar=[[DAY.isoformat(), True]])

    def session_windows(self, *, symbol, trading_day):
        return (SessionWindow(END - timedelta(minutes=2), END),)


class ReadOnly:
    """Exact IDs and index payloads are checked by the real ObservationStream."""

    def __init__(self, *, eligible=True, delay=2, arrival=None, bad_hour=False):
        self.rows, self.index = [], {}
        for end, f in [(END - timedelta(minutes=1), '1m'), (END, '1m'), (END, '60m')]:
            for p in capture.PRODUCTS:
                contract = p.upper()+'2705'
                oid = completed_observation_id(DAY, contract, f, end)
                at = end + timedelta(seconds=delay)
                uid = f'{int(end.timestamp() + (arrival or delay)) * 1000}-{len(self.rows)}'
                data = dict(trading_day=DAY.isoformat(), contract=contract, bar_end=end.isoformat(),
                            market_source=MINUTE_SOURCE_POLICY, open='3', high='3', low='3', close='3',
                            volume='2' if f == '60m' and not bad_hour else '1', turnover=None, open_interest=None)
                raw = ObservationEnvelope(oid, DAY, end, capture.live_bar_channel(p, f), data, eligible,
                                          raw_received_at=end, confirmed_at=at,
                                          source_generation='rqdata-minute:'+'a'*32+':1').to_json()
                self.rows.append((uid.encode(), {b'envelope': raw.encode()}))
                self.index[oid] = json.dumps(dict(id=uid, payload=raw))

    def xrange(self, key, *, count, min=None, max=None):
        return [row for row in self.rows if min is None or row[0].decode() == min == max][:count]

    def hget(self, key, oid):
        return self.index.get(oid)

    def xrevrange(self, key, *, count):
        return self.rows[::-1][:count]


def snapshot(redis):
    return capture.collect(ObservationStream(redis, kind='completed'), DAY,
                           capture.schedule(Metadata(), DAY, NOW), NOW, 'a'*64)


def test_complete_originals_and_content_addressed_seal(tmp_path, monkeypatch):
    redis = ReadOnly()
    data = snapshot(redis)
    assert data['status'] == 'ORIGINALS_RETAINED' and not data['gaps']
    assert len(data['metadata']) == 20 and len(data['rows']) == 60
    row = data['rows'][-1]
    assert json.loads(redis.index[row['observation_id']]) == dict(id=row['stream_id'], payload=row['envelope'])
    assert row['first_known_not_before'] == (END + timedelta(seconds=2)).isoformat()
    monkeypatch.setattr(capture, 'OUTPUT_DIR', tmp_path)
    path = capture.seal(data)
    assert capture.seal(data) == path and json.loads(path.read_bytes()) == data
    path.write_bytes(b'changed')
    with pytest.raises(ValueError, match='READBACK'):
        capture.seal(data)
    assert path.read_bytes() == b'changed'


def test_capture_preopen_must_precede_earliest_session_and_bind_exact_original(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, 'OUTPUT_DIR', tmp_path)
    first = datetime(2027, 3, 31, 13, tzinfo=UTC)
    before = first - timedelta(seconds=1)
    windows = (SessionWindow(first, first + timedelta(hours=2)), *Metadata().session_windows(symbol='i', trading_day=DAY))
    market = Metadata()
    monkeypatch.setattr(market, 'session_windows', lambda **kw: windows)
    scope = capture.schedule(market, DAY, before, preopen=True)
    pin = 'a'*64
    with pytest.raises(ValueError, match='ALREADY_OPEN'):
        capture.before_open(DAY, scope, pin, first)
    with pytest.raises(ValueError, match='ALREADY_OPEN'):
        capture.schedule(market, DAY, first, preopen=True)

    def bind():
        result = dict(gaps=[])
        capture.link_preopen(result, DAY, scope, pin)
        return result

    assert bind()['status'] == 'INSUFFICIENT_EVIDENCE'
    path = capture.seal(capture.before_open(DAY, scope, pin, before))
    os.link(path, path.parent / 'preopen.json')
    assert bind() == dict(gaps=[], preopen_sha256=path.stem)
    scope['i'] = ('I2709', *scope['i'][1:])
    assert bind()['status'] == 'INSUFFICIENT_EVIDENCE'


def test_missing_minute_never_replaced_by_hour_and_identity_mismatch_fails():
    redis = ReadOnly()
    redis.rows.pop(0)
    data = snapshot(redis)
    assert len(data['rows']) == 59 and data['status'] == 'INSUFFICIENT_EVIDENCE'
    assert data['gaps'] == [[capture.PRODUCTS[0], '1m', (END - timedelta(minutes=1)).isoformat(), 'MISSING_ORIGINAL']]
    redis.index.clear()
    with pytest.raises(ValueError, match='ORIGINAL_UNPROVEN'):
        snapshot(redis)


@pytest.mark.parametrize('change,issue', [
    (dict(eligible=False), 'DELAYED_OR_INELIGIBLE'), (dict(delay=31), 'DELAYED_OR_INELIGIBLE'),
    (dict(bad_hour=True), 'HOUR_MISMATCH'),
])
def test_keep_but_block_late_ineligible_or_inconsistent_originals(change, issue):
    data = snapshot(ReadOnly(**change))
    assert data['status'] == 'INSUFFICIENT_EVIDENCE' and len(data['rows']) == 60
    assert issue in {g[-1] for g in data['gaps']}


def test_retained_late_arrival_does_not_imply_availability_at_the_modeled_clock():
    data = snapshot(ReadOnly(arrival=3))
    assert data['status'] == 'TIMING_REVIEW_REQUIRED' and not data['gaps']
    assert data['after_modeled_clock'] == [row['observation_id'] for row in data['rows']]
    assert data['metadata']['i']['evidence']['calendar'] == [[DAY.isoformat(), True]]


def test_current_rank_one_does_not_supply_the_outgoing_roll_leg(monkeypatch):
    original = Metadata.main_contracts

    def change(self, *, symbol, since, through):
        if symbol == 'i' and since < DAY:
            return (MainMapFact(symbol, since, 'I2704'),)
        return original(self, symbol=symbol, since=since, through=through)

    monkeypatch.setattr(Metadata, 'main_contracts', change)
    result = snapshot(ReadOnly())
    assert result['outgoing_legs_to_verify'] == {'i': 'I2704'}
    assert result['metadata']['i']['contract'] == 'I2705'
    assert result['status'] == 'ROLL_EVIDENCE_REQUIRED'


def test_wrong_scope_date_owner_and_unfinished_day_stop_before_stream_read(monkeypatch):
    market = Metadata()
    with pytest.raises(ValueError, match='WINDOW'):
        capture.schedule(market, date(2027, 3, 31), NOW)
    with pytest.raises(ValueError, match='NOT_CLOSED'):
        capture.schedule(market, DAY, END)
    scope = capture.schedule(market, DAY, NOW)
    scope.pop(capture.PRODUCTS[0])
    with pytest.raises(ValueError, match='SCOPE'):
        capture.collect(ObservationStream(None, kind='completed'), DAY, scope, NOW, 'a'*64)
    original = market.main_contracts
    monkeypatch.setattr(market, 'main_contracts', lambda **kw: () if kw['since'] == DAY else original(**kw))
    with pytest.raises(ValueError, match='CAPTURE_OWNER'):
        capture.schedule(market, DAY, NOW)
    monkeypatch.setattr(market, 'main_contracts', lambda **kw: ())
    with pytest.raises(ValueError, match='PREVIOUS_OWNER'):
        capture.schedule(market, DAY, NOW)


def test_duplicate_and_impossible_arrival_time_rejected():
    redis = ReadOnly()
    redis.rows.append(redis.rows[-1])
    with pytest.raises(ValueError, match='ORIGINAL'):
        snapshot(redis)
    with pytest.raises(ValueError, match='CLOCK'):
        snapshot(ReadOnly(arrival=1))


@pytest.mark.parametrize('key,value', [('market_source', 'unknown'), ('contract', 'AP2710')])
def test_matching_wire_and_index_do_not_override_the_source_or_rank_one_owner(key, value):
    redis = ReadOnly()
    uid, fields = redis.rows[0]
    event = ObservationEnvelope.from_json(fields[b'envelope'])
    event.data[key] = value
    fields[b'envelope'] = event.to_json().encode()
    redis.index[event.observation_id] = json.dumps(dict(id=uid.decode(), payload=event.to_json()))
    with pytest.raises(ValueError, match='ORIGINAL_INVALID'):
        snapshot(redis)
