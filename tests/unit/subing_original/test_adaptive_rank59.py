from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from statistics import median

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_rank59 as rank


def _rows(levels):
    start = datetime(2025, 1, 2, 1, tzinfo=timezone.utc)
    for i, level in enumerate(levels):
        at = start + timedelta(minutes=15 * i)
        yield dict(bar_end=at, confirmed_at=at + timedelta(microseconds=1), epoch=0,
                   quality='VERIFIED', completed=True, source=f'row-{i}',
                   dif=str(level + (1 if i % 2 else -1)), dea=str(level))


def _raw_crosses(rows):
    for a, b in zip(rows, rows[1:]):
        point = cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea']))
        yield Decimal(str(point.height))


def _cross(rows, index):
    row = rows[index]
    return dict(bar_end=row['bar_end'], confirmed_at=row['confirmed_at'], height=str(list(_raw_crosses(rows[:index+1]))[-1]),
                direction='LONG' if index % 2 else 'SHORT', source=row['source'],
                physical_contract='JM2505', frequency='15m')


def _model(rows):
    return rank.RankTape(rows, contract='JM2505', frequency='15m')


def test_median_numbers_and_inclusive_single_boundary():
    assert rank._median([]) is None
    assert rank._median(list(map(Decimal, [1, 4, 9]))) == 4
    assert rank._median(list(map(Decimal, [1, 4, 6, 9]))) == 5
    rows = list(_rows([5] * 32))
    result = _model(rows).evaluate(_cross(rows, 25))
    assert result['height'] == result['scale'] == 5 and result['verdict'] == 'NEAR'
    result = _model(list(_rows([0] * 32))).evaluate(_cross(list(_rows([0] * 32)), 25))
    assert result['verdict'] == 'UNPROVEN' and result['reason'] == 'RANK59_ZERO_REFERENCE_MEDIAN'


def test_all_preceding_crossings_and_crop_invariance():
    rows = list(_rows([3] * 26 + [15] * 16 + [20] * 6))
    cross = _cross(rows, 39)
    new, q75 = _model(rows).compare(cross)
    expected = median(abs(h) for h in _raw_crosses(rows[:39]))
    assert new['scale'] == expected == 3
    assert new['count'] == 38 and q75['count'] == 20
    assert new['last_reference'] < cross['bar_end']
    assert new == _model(rows[:40]).evaluate(cross)
    assert new['verdict'] == 'FAR'
    initial = _model(rows).evaluate(_cross(rows, 20))
    assert initial['scale'] is None and initial['reason'] == 'RANK59_FEWER_THAN_20_PRIOR_CROSSES'
    not_known = _model(rows).evaluate(cross, as_of=cross['bar_end'])
    assert not_known['reason'] == 'RANK59_TARGET_NOT_YET_CONFIRMED'


def test_quality_discontinuity_restarts_empirical_distribution():
    rows = list(_rows([7] * 25 + [17] * 22))
    rows[25] = dict(rows[25], completed=False, quality='UNKNOWN')
    after = _model(rows).evaluate(_cross(rows, 44))
    assert after['verdict'] == 'UNPROVEN' and after['count'] == 17
    assert after['first_reference_at'] == rows[27]['bar_end']
    assert after['reason'] == 'RANK59_FEWER_THAN_20_PRIOR_CROSSES'
    assert _model(rows).evaluate(_cross(rows, 46))['count'] == 19


def test_opened_cohort_and_eight_folds_reproduce(tmp_path):
    path = rank.study(tmp_path)
    raw = path.read_bytes()
    assert path.stem == sha256(raw).hexdigest()
    result = json.loads(raw)
    assert result['prefix_verified'] == 54 and result['independent_score'] is None
    assert len(result['gated']['cases']) == 14 and len(result['historical_volume']['lanes']) == 23
    assert result['walk']['overview']['count'] == 806
    assert result['walk']['overview']['q75_geometry'] == {'NEAR': 324, 'FAR': 242, 'UNPROVEN': 240}
    a33 = result['a33']
    assert a33['contract'] == 'JM2401' and a33['prior_at_least_70'] == []
    assert a33['target']['verdict'] == 'FAR' and a33['target']['count'] == a33['active_quality_prior_count']
