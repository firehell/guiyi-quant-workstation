from datetime import datetime, timedelta

import pytest

from scripts.research import subing_adaptive_stall68 as stall


def line(at, *, quality='VERIFIED'):
    return dict(bar_end=at.isoformat(), confirmed_at=(at+stall.TICK).isoformat(), low='99',high='101',
                source='physical',completed=True,quality=quality)


def test_latest_complete_bar_must_precede_target_and_no_fallback():
    at = datetime.fromisoformat('2026-01-14T10:00:00+08:00')
    ends = [at-timedelta(hours=1), at-timedelta(minutes=30), at]
    rows = [line(ends[0]), line(ends[1],quality='UNVERIFIED'), line(ends[2])]
    prior = stall.last_line(rows, [x+stall.TICK for x in ends], at)
    assert prior['bar_end'] == ends[1].isoformat()
    assert stall.classify(True,prior,stall.D(100),'LONG') == 'PRIOR_30M_UNPROVEN'


@pytest.mark.parametrize('side', ('LONG','SHORT'))
def test_inclusive_inside_boundary_and_strict_outside_directions(side):
    prior = dict(valid=True, high='101',low='99')
    for close in ('99','100','101'):
        assert stall.classify(True,prior,stall.D(close),side) == stall.IN_RANGE
        assert stall.classify(False,prior,stall.D(close),side) == 'NO_66_WAIT'
    assert stall.classify(True,prior,stall.D('101.5'),side) == (
        'DIRECTIONAL_BREAK' if side == 'LONG' else 'OPPOSITE_BREAK')
    assert stall.classify(True,prior,stall.D('98.5'),side) == (
        'OPPOSITE_BREAK' if side == 'LONG' else 'DIRECTIONAL_BREAK')


def test_blocked_clock_set_is_read_from_full_market():
    result = stall.archive.read(stall.OUTPUT,stall.MARKET)
    assert len(result['targets']) == 1379
    assert all(not ({'original','p17','label','account'} & row.keys()) for row in result['targets'])
    assert stall.blocked() == {stall.AT(row['at']) for row in result['targets'] if row['result']==stall.IN_RANGE}
    assert all(at.utcoffset() is not None for at in stall.blocked())
