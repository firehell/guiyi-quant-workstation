from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from scripts.research import subing_adaptive_quartile56 as q


def _rows(count):
    start = datetime(2025, 1, 2, 1, tzinfo=timezone.utc)
    for i in range(count):
        at = start + timedelta(minutes=15 * i)
        yield dict(bar_end=at, confirmed_at=at + timedelta(microseconds=1), epoch=0, price='100',
                   quality='VERIFIED', completed=True, source=f'row-{i}', dif='6' if i % 2 else '4', dea='5')


def _cross(row, index):
    return dict(bar_end=row['bar_end'], confirmed_at=row['confirmed_at'], height='5',
                direction='LONG' if index % 2 else 'SHORT', source=row['source'],
                physical_contract='JM2505', frequency='15m')


def _tape(rows):
    return q.CrossTape(rows, contract='JM2505', frequency='15m')


def test_q75_nearest_rank_boundaries_and_insufficient_samples():
    history = [Decimal(i) for i in range(1, 21)]
    assert q.classify(Decimal('-7.5'), history)['verdict'] == 'NEAR'
    assert q.classify(Decimal('7.50001'), history)['verdict'] == 'UNPROVEN'
    assert q.classify(Decimal('-15'), history)['verdict'] == 'FAR'
    assert q.classify(Decimal('0'), history)['verdict'] == 'NEAR'
    assert q.classify(Decimal('0'), history[:-1])['reason'] == 'QUARTILE56_FEWER_THAN_20_PRIOR_CROSSES'
    assert q.classify(Decimal('0'), [Decimal(0)] * 15 + history[:5])['reason'] == 'QUARTILE56_ZERO_REFERENCE'


def test_causal_prefix_warmup_and_market_clock_checks():
    rows = list(_rows(34))
    model = _tape(rows)
    cross = _cross(rows[23], 23)
    result = model.evaluate(cross)
    assert result == _tape(rows[:24]).evaluate(cross)
    assert result['count'] == 20 and result['verdict'] == 'FAR'
    assert result['references'][0]['source'] == rows[3]['source']
    assert result['references'][-1]['source'] == rows[22]['source']
    assert result['last_reference'] < cross['bar_end']
    assert model.evaluate(cross, as_of=cross['bar_end'])['reason'] == 'QUARTILE56_TARGET_NOT_YET_CONFIRMED'
    assert model.evaluate(dict(cross, source='other'))['verdict'] == 'UNPROVEN'
    with pytest.raises(ValueError, match='TARGET_CONTRACT'):
        model.evaluate(dict(cross, physical_contract='JM2509'))


def test_bad_bar_and_late_prior_confirmation_break_reference_continuity():
    rows = list(_rows(40))
    cross = _cross(rows[25], 25)
    for bad in (dict(completed=False), dict(confirmed_at=rows[16]['bar_end']), dict(dif=None)):
        interrupted = [dict(row, **bad) if i == 15 else row for i, row in enumerate(rows)]
        result = _tape(interrupted).evaluate(cross)
        assert result['reason'] == 'QUARTILE56_FEWER_THAN_20_PRIOR_CROSSES'
        assert 0 < result['count'] < 20
        assert all(c['at'] > rows[16]['bar_end'] for c in result['references'])


def test_opened_cohort_has_fixed_geometry_volume_and_gating_results(tmp_path):
    path = q.study(tmp_path)
    raw = path.read_bytes()
    assert path.stem == sha256(raw).hexdigest()
    result = json.loads(raw)
    assert result['prefix_verified'] == 54
    assert result['scores'] == {'MATCH': 37, 'DISAGREE': 8, 'ABSTAIN': 9}
    assert result['gated']['scores']['original'] == {'MATCH': 6, 'DISAGREE': 8}
    assert result['historical_volume']['historical'] == {'MATCH': 12, 'DISAGREE': 6, 'ABSTAIN': 5}
    assert result['historical_volume']['revised'] == {'MATCH': 13, 'DISAGREE': 5, 'ABSTAIN': 5}
    a33 = next(r for r in result['cases'] if r['case_ids'] == ['A33'])
    assert a33['view']['verdict'] == 'FAR' and a33['human'] == 'NEAR'
