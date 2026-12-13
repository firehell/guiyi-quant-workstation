from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_anchors86 as anchors


END = datetime(2025, 12, 8, 5, 45, tzinfo=timezone.utc)
ACTIVATED = datetime(2026, 12, 13, 20, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)
KEY = ('jm', 'JM2605', '15m', '2025-12-08', END.isoformat(), 'LONG')


def _pair():
    base = dict(epoch=0, completed=True, quality='VERIFIED', dea=-2, ema='123', close='125',
                volume='50', trading_day='2025-12-08')
    before = END-timedelta(minutes=15)
    return (
        dict(base, bar_end=before.isoformat(), confirmed_at=(before+TICK).isoformat(), source='a'*64, dif=-3),
        dict(base, bar_end=END.isoformat(), confirmed_at=(END+TICK).isoformat(), source='b'*64, dif=-1),
    )


def _record():
    prior, current = _pair()
    evidence = dict(source=current['source'], decision=dict(known_at=current['confirmed_at'],
                                                             previous_source=prior['source'], height='-2'))
    return evidence, prior, current


def _payload():
    market = anchors.physical(KEY, *_record())
    row = dict(case='A1', geometry='FAR', side='LONG', market=asdict(market), market_sha256='c'*64,
               answer=dict(sha256='d'*64, pointer='A1', answer='偏远', historical_recorded_at=None),
               point_distance='2', relative_distance='2/125')
    exclusions = [{'case': name, 'reason': reason} for name, reason in anchors.EXCLUDED.items()]
    exclusions.extend(dict(case=name, reason='PHYSICAL_SOURCE_UNAVAILABLE') for name in anchors.APPROVED - {'A1'})
    return dict(protocol=anchors.PLAN, policy=anchors.POLICY, cohort=anchors.COHORT,
                activation_at=ACTIVATED, rows=[row], exclusions=exclusions)


def test_load_reads_only_seal_and_availability_never_backdates(tmp_path, monkeypatch):
    raw = anchors._encode(_payload())
    pin = sha256(raw).hexdigest()
    artifact = tmp_path / (pin+'.json')
    artifact.write_bytes(raw)
    monkeypatch.setattr(anchors, 'build', lambda: pytest.fail('load must never reopen source inputs'))
    item, = anchors.load(pin, output=tmp_path)
    assert item.anchor.identity == 'A1'
    assert item.anchor.market.confirmed_at == END+TICK
    assert item.known_by == ACTIVATED
    assert item.answer_source == 'd'*64+':A1'
    assert anchors.available(pin, as_of=END+TICK, output=tmp_path) == ()
    assert anchors.available(pin, as_of=ACTIVATED-TICK, output=tmp_path) == ()
    assert anchors.available(pin, as_of=ACTIVATED, output=tmp_path) == (item,)
    artifact.write_bytes(raw.replace(b'FAR', b'NEAR'))
    with pytest.raises(ValueError, match='HASH'):
        anchors.load(pin, output=tmp_path)


@pytest.mark.parametrize(('patch','problem'), [
    ({'completed': False}, 'COMPLETE_PAIR'), ({'epoch': 1}, 'COMPLETE_PAIR'),
    ({'confirmed_at': END.isoformat()}, 'MARKET_CLOCK'),
])
def test_physical_requires_same_epoch_and_strictly_prior_completion(patch, problem):
    evidence, prior, current = _record()
    with pytest.raises(ValueError, match=problem):
        anchors.physical(KEY, evidence, prior | patch, current)


def test_direction_must_match_completed_values():
    with pytest.raises(ValueError, match='RECOMPUTED_CROSS'):
        anchors.physical((*KEY[:-1], 'SHORT'), *_record())


@pytest.mark.parametrize(('case','problem'), [('A1','DUPLICATE_OR_UNAPPROVED'), ('K01','DUPLICATE_OR_UNAPPROVED'),
                                              ('A5','DUPLICATE_OR_UNAPPROVED')])
def test_no_physical_duplicates_or_blind_labels(case, problem):
    payload = _payload()
    duplicate = deepcopy(payload['rows'][0])
    duplicate['case'] = case
    payload['rows'].append(duplicate)
    with pytest.raises(ValueError, match=problem):
        anchors._reviewed(json.loads(anchors._encode(payload)))


def test_declared_receipt_cannot_be_after_activation():
    payload = _payload()
    payload['rows'][0]['answer']['historical_recorded_at'] = ACTIVATED+TICK
    with pytest.raises(ValueError, match='ANSWER_CLOCK'):
        anchors._reviewed(json.loads(anchors._encode(payload)))
