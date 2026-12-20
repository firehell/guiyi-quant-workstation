from copy import deepcopy
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_entry23 as entry


@pytest.fixture(scope='module')
def model():
    return entry.freeze_model()


@pytest.fixture(scope='module')
def events():
    return entry.archive.load(expected_sha256=entry.comparison.ARCHIVE)['events']


def _example(model, key):
    return next(item for item in model['examples'] if item['id'] == key)


def test_opened_archive_day_holdout_does_not_leak_target_or_counterfactual(model, events):
    target = _example(model, 'K02')
    event = events[target['event_id']]
    decision = entry.predict(event, model=json.loads(entry.comparison.encoded(model)))
    assert decision == entry.predict(event, model=model)
    assert decision['strict']['actual']['status'] == decision['strict']['equal']['status'] == 'WAIT_EVIDENCE'
    assert decision['research']['actual']['status'] == 'WAIT_EVIDENCE'
    assert decision['research']['equal']['counterfactual'] is True and decision['intent'] is None
    assert set(decision['eligible_donors']).isdisjoint(
        row['id'] for row in model['examples'] if row['trading_day'] == target['trading_day']
    )
    another_same_day = dict(target, id='SYNTHETIC_OTHER_CHART', event_id='other-endpoint')
    assert another_same_day not in entry._matching_donors(target, [another_same_day])
    assert _example(model, 'C3-A')['actions'] == {} and _example(model, 'C3-A')['given_actions']['equal'] == 'OPEN_SHORT'


def test_tampered_model_and_wrong_prefix_are_rejected(model, events):
    event = events[_example(model, 'K02')['event_id']]
    tampered = deepcopy(model)
    tampered['examples'][0]['geometry'] = 'FAR'
    with pytest.raises(ValueError, match='ENTRY23_MODEL_DIGEST'):
        entry.predict(event, model=tampered)
    bad = deepcopy(event)
    bad['context'][-2]['segment_id'] = 'another-physical-segment'
    with pytest.raises(ValueError, match='SHORT_INPUT_ROW_SCOPE_OR_CLOCK'):
        entry.predict(bad, model=model)
    bad = deepcopy(event)
    bad['higher']['1d'][-1]['confirmed_at'] = bad['observed_at']
    with pytest.raises(ValueError, match='SHORT09_PREFIX_CLOCK_OR_CONTRACT'):
        entry.predict(bad, model=model)


def test_actual_open_requires_actual_same_scope_expansion_anchor_and_two_near_geometries(model):
    k01, k02 = (_example(model, key) for key in ('K01', 'K02'))
    o = SimpleNamespace(volume=Decimal(20), previous_volume=Decimal(10))
    facts = dict(k02, height='-0.5', ratio='2')
    guess = entry._decision(o, facts, 'NEAR', (k01, k02), ('K01', 'K02'), lane='actual', strict=False)
    assert guess['status'] == 'OPEN_SHORT' and guess['donors'] == ('K02',) and guess['intent'] is None
    few = entry._decision(o, facts, 'NEAR', (k01, k02), ('K02',), lane='actual', strict=False)
    assert few['reasons'] == ('SHORT22_TWO_INDEPENDENT_NEAR_GEOMETRIES_REQUIRED',)
    too_much = entry._decision(o, dict(facts, ratio='9'), 'NEAR', (k01, k02), ('K01', 'K02'), lane='actual', strict=False)
    assert too_much['status'] == 'WAIT_EVIDENCE'
    at_equal = entry._decision(o, dict(facts, ratio='1'), 'NEAR', (k01, k02), ('K01', 'K02'), lane='actual', strict=False)
    assert at_equal['status'] == 'WAIT_EVIDENCE'
    alone = entry._decision(o, facts, 'NEAR', (k01,), ('K01', 'C4-A'), lane='actual', strict=False)
    assert alone['status'] == 'WAIT_EVIDENCE'
    assert entry._decision(o, facts, 'NEAR', (k01,), ('K01',), lane='equal', strict=False)['status'] == 'OPEN_SHORT'


def test_equal_disagreement_abstains_even_when_one_donor_is_closer(model):
    k07, k08 = (_example(model, key) for key in ('K07', 'K08'))
    o = SimpleNamespace(volume=Decimal(20), previous_volume=Decimal(10))
    facts = dict(k07, height='0.1', ratio='2')
    decision = entry._decision(o, facts, 'NEAR', (k07, k08), ('K07', 'K08'), lane='equal', strict=False)
    assert decision['status'] == 'WAIT_EVIDENCE' and decision['reasons'] == ('EQUAL_LANE_ACTION_CONFLICT',)
    assert decision['evaluated_volume'] == Decimal(10) and decision['actual_volume'] == Decimal(20)
