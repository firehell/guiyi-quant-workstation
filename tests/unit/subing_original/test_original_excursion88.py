from datetime import datetime, timedelta, timezone
from fractions import Fraction

import pytest

from scripts.research import subing_original_excursion88 as wave


ORIGIN = datetime(2025, 9, 3, 1, tzinfo=timezone.utc)
STEP = timedelta(minutes=15)
TICK = timedelta(microseconds=1)


def _rows(levels):
    return [dict(source=f'root-{i}', bar_end=ORIGIN+i*STEP, confirmed_at=ORIGIN+i*STEP+TICK,
                 contract='JM2605', frequency='15m', quality='VERIFIED', completed=True,
                 epoch=0, dif='-90' if level == -100 else str(10+level), dea='10')
            for i, level in enumerate(levels)]


def _market(rows):
    return wave.ExcursionTape(rows, contract='JM2605', frequency='15m')


def _cross(rows, i):
    r = rows[i]
    return dict(physical_contract=r['contract'], frequency=r['frequency'], bar_end=r['bar_end'],
                confirmed_at=r['confirmed_at'], source=r['source'], direction='LONG', height='10')


def _sample(name, month, label, points, ratio):
    return wave.Sample(name, month, ('jm','15m','LONG',True), label,
                       Fraction(points), Fraction(points, 100), Fraction(ratio))


def test_latest_same_direction_and_first_opposite_exclude_later_opposite_peak():
    bars = _rows((-1, 1, -1, 0, -100, 1))
    tape = _market(bars)
    target = _cross(bars, 5)
    result = tape.evaluate(target)
    assert result['reason'] == 'VERIFIED' and Fraction(result['ratio']) == Fraction(10, 11)
    assert (result['wave']['start_source'], result['wave']['end_source'], result['wave']['peak_source']) == (
        bars[1]['source'], bars[2]['source'], bars[1]['source'])
    assert result['wave']['known_at'] < result['at']
    tape.prefix(target, result)
    assert tape.evaluate(target, as_of=bars[5]['bar_end'])['reason'] == 'TARGET_NOT_YET_CONFIRMED'


def test_unfinished_latest_same_direction_does_not_fall_back():
    bars = _rows((-1, 1, -1, 1, 0, 1))
    n = _market(bars).evaluate(_cross(bars, 5))
    assert n['reason'] == 'NO_COMPLETED_OPPOSITE_AFTER_LATEST_SAME' and n['ratio'] is None


@pytest.mark.parametrize('gap', ('epoch', 'late'))
def test_epoch_or_confirmation_gap_never_borrows_a_previous_swing(gap):
    bars = _rows((-1, 1, -1, 0, -1, 1))
    if gap == 'epoch':
        for b in bars[3:]:
            b['epoch'] = 1
    else:
        bars[2]['confirmed_at'] = bars[3]['bar_end']
    result = _market(bars).evaluate(_cross(bars, 5))
    assert result['reason'] == 'NO_PREVIOUS_SAME_DIRECTION' and result['wave'] is None


def test_partial_order_ceiling_uses_matching_and_catches_tied_labels():
    samples = [
        _sample('n1', 'A', 'NEAR', 2, 4), _sample('n2', 'A', 'NEAR', 4, 2),
        _sample('f1', 'B', 'FAR', 2, 4), _sample('f2', 'B', 'FAR', 3, 2),
    ]
    result = wave.score(samples, ('points','ratio'))
    assert result['conflicts'] == [('n1','f1'), ('n2','f2')]
    assert result['scored'] == 4 and result['resolved_ceiling'] == 2
    assert len(result['disjoint_conflicts']) == 2
    assert result['reasons'] == {'DONOR_CLASS_UNPROVEN': 4}


def test_leave_month_completely_excludes_other_examples_from_target_month():
    samples = [
        _sample('target', 'A', 'NEAR', 2, 3), _sample('a-far', 'A', 'FAR', 1, 1),
        _sample('other-near', 'B', 'NEAR', 2, 4), _sample('other-far', 'C', 'FAR', 3, 2),
    ]
    result = wave.score(samples, ('points','ratio'))
    held = result['leave_month']['target']
    assert held['reason'] == 'FORCED' and held['verdict'] == 'NEAR' and held['near'] == ['other-near']
    assert ('target','a-far') in result['conflicts']
