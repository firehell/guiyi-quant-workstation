from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json

import pytest

from scripts.research import subing_adaptive_percentile63 as model


def _fixture():
    start = datetime(2025, 1, 2, tzinfo=timezone.utc)
    bars = []
    for i in range(43):
        end = start + i * timedelta(minutes=15)
        bars.append(dict(bar_end=end, confirmed_at=end + timedelta(microseconds=1), epoch=0,
                         completed=True, quality='VERIFIED', source=f'bar-{i}',
                         dif='6' if i % 2 else '4', dea='5'))
    return bars


def _cross(bars, i):
    row = bars[i]
    return dict(physical_contract='JM2505', frequency='15m', bar_end=row['bar_end'],
                confirmed_at=row['confirmed_at'], height='5', source=row['source'],
                direction='LONG' if i % 2 else 'SHORT')


def _tape(bars):
    return model.PercentileTape(bars, contract='JM2505', frequency='15m')


def test_nearest_rank_uses_all_prior_and_inclusive_ties():
    heights = [D(-i) for i in range(1, 22)]
    assert model.classify(D('16'), reversed(heights)) == ('NEAR', 'AT_OR_BELOW_NEAREST_RANK75', D('16'))
    assert model.classify(D('16.001'), heights) == ('FAR', 'ABOVE_NEAREST_RANK75', D('16'))
    assert model.classify(D('15'), heights[:20])[2] == 15
    assert model.classify(D('1'), heights[:19]) == ('UNPROVEN', 'FEWER_THAN_20_PRIOR_CROSSES', None)
    zero_reference = [D(0)] * 15 + heights[:5]
    assert model.classify(D('0'), zero_reference)[0] == 'NEAR'
    assert model.classify(D('.0001'), zero_reference)[0] == 'FAR'
    with pytest.raises(ValueError, match='HEIGHT'):
        model.classify(D(1), [D('NaN')])


def test_target_identity_and_no_further_crosses_used():
    bars = _fixture()
    tape, cross = _tape(bars), _cross(bars, 29)
    sealed = tape.evaluate(cross)
    assert sealed == _tape(bars[:30]).evaluate(cross)
    assert sealed['scale'] == 5 and sealed['verdict'] == 'NEAR' and sealed['count'] == 28
    assert sealed['last_reference'] == bars[28]['confirmed_at'] < cross['bar_end']
    assert sealed['first_reference_at'] == bars[1]['bar_end']
    assert sealed['source'] and sealed['target_source'] == cross['source']
    assert tape.evaluate(cross, as_of=cross['bar_end'])['reason'] == 'PERCENTILE63_TARGET_NOT_YET_CONFIRMED'
    assert tape.evaluate(dict(cross, source='other'))['reason'] == 'PERCENTILE63_TARGET_SOURCE_OR_HEIGHT_MISMATCH'
    with pytest.raises(ValueError, match='TARGET_CONTRACT'):
        tape.evaluate(dict(cross, physical_contract='JM2509'))


@pytest.mark.parametrize('reason', ['quality', 'epoch', 'clock'])
def test_quality_discontinuities_only_use_the_new_segment(reason):
    bars = _fixture()
    if reason == 'quality':
        bars[24]['completed'] = False
    elif reason == 'epoch':
        for bar in bars[25:]:
            bar['epoch'] = 1
    else:
        bars[24]['confirmed_at'] = bars[25]['bar_end']
    answer = _tape(bars).evaluate(_cross(bars, 42))
    assert answer['count'] == 16 and answer['first_reference_at'] == bars[26]['bar_end']
    assert answer['verdict'] == 'UNPROVEN'


def test_sealed_market_before_answer_review_and_action_parity(tmp_path):
    market_pin = model.seal_market(tmp_path)
    market = json.loads(market_pin.read_bytes())
    assert sha256(market_pin.read_bytes()).hexdigest() == market_pin.stem
    assert market['summary']['geometry'] == {'FAR': 347, 'NEAR': 1032}
    assert market['summary']['newly_open_p17_blocked'] == 28
    assert sum(n for a, n in market['summary']['action'].items() if a.startswith('OPEN_')) == 446
    assert len(market['cuts']) == 30
    assert all('human' not in x and x['scale']['last_reference'] < x['technical']['at'] for x in market['rows'])
    reviewed = json.loads(model.review(market_pin.stem, tmp_path).read_bytes())
    assert reviewed['market'] == market_pin.stem and reviewed['independent_score'] is None
    assert reviewed['geometry']['jm15']['percentile63'] == {'FAR/FAR': 5, 'NEAR/FAR': 9, 'NEAR/NEAR': 13}
    assert all(x['rank59']['action'] == x['percentile63']['action'] for x in reviewed['actions']['rows'])
    cases = {name: x for x in reviewed['actions']['rows'] for name in x['cases']}
    assert cases['A12b']['answers']['original'] == {'actual': 'OBSERVE', 'equal': 'OPEN_LONG'}
    assert cases['A12b']['percentile63']['action'] == 'OPEN_LONG'
    assert reviewed['historical_volume']['revised'] == {'DISAGREE': 5, 'MATCH': 18}
