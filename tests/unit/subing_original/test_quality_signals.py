from copy import deepcopy

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_quality_signals as rules


def opening(path='TREND', **kw):
    row = dict(action='OPEN', frequency='60m', at='2024-09-04T11:00:00+08:00', trading_day='2024-09-04',
               contract='JM2501', side='LONG', path=path, light=path != 'TREND', quick=False, reason='TEST',
               facts=dict(local='ALIGNED', gap='5'), band=dict(mean_tr='5'),
               evidence=dict(space='FULL', distance='40'), turns=0, impulse=False,
               structure=dict(break_status='NONE', in_box=False))
    return {**row, **kw}


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize('distance,ok', [('39.999', False), ('40', True), ('40.001', True)])
def test_space_includes_offset_and_allows_exactly_twice(side, distance, ok):
    e = opening(side=side, evidence=dict(space='FULL', distance=distance))
    assert (rules.revise(e, 'room')['action'] == 'OPEN') is ok


def test_clear_is_unknown_not_infinite_or_zero():
    e = opening(evidence=dict(space='CLEAR', distance=None))
    assert rules.revise(e, 'room') is e
    e['evidence']['distance'] = '4'
    with pytest.raises(ValueError, match='CLEAR_DISTANCE'):
        rules.revise(e, 'room')
    e['evidence']['space'] = 'SHORT'
    with pytest.raises(ValueError, match='KNOWN_DISTANCE'):
        rules.revise(e, 'room')


@pytest.mark.parametrize('turns,box,impulse,ok', [
    (2, False, False, True), (3, False, False, False), (4, False, True, True), (2, True, True, False)])
def test_chop(turns, box, impulse, ok):
    e = opening(turns=turns, impulse=impulse)
    e['structure']['in_box'] = box
    assert (rules.revise(e, 'range')['action'] == 'OPEN') is ok


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_current_break_only(side):
    e = opening(side=side)
    e['structure'].update(break_status='OUTSIDE', bars_after_break=0, break_side=side, break_at=e['at'])
    assert rules.revise(e, 'range')['reason'] == 'RANGE_UNRESOLVED'
    assert rules.revise(dict(e, impulse=True), 'range')['action'] == 'OPEN'
    for change in (dict(bars_after_break=1), dict(break_at='earlier'), dict(break_side='OTHER')):
        x = dict(e, structure=e['structure'] | change)
        assert rules.revise(x, 'range') is x


@pytest.mark.parametrize('path', ['TREND', 'FAR', 'TACTICAL'])
def test_isolated_paths_and_invariance(path):
    e = opening(path, band=dict(mean_tr='4.999'))
    before = deepcopy(e)
    assert rules.revise(e, 'quick')['quick'] is (path == 'TACTICAL')
    assert (rules.revise(e, 'no_tactical')['action'] == 'SKIP') is (path == 'TACTICAL')
    assert rules.revise(e, 'light')['light']
    for arm in rules.EXIT_ONLY:
        assert rules.revise(e, arm) is e
    if path != 'TREND':
        assert rules.revise(e, 'light') is e
    assert e == before
    assert not rules.revise(opening(), 'light')['light']


@pytest.mark.parametrize('change', [dict(frequency='15m'), dict(facts=dict(local='COUNTER', gap='3')),
                                    dict(quick=True), dict(path='TACTICAL', light=False)])
def test_reject_unknown_parent(change):
    with pytest.raises(ValueError, match='QUALITY_PARENT'):
        rules.revise(opening(**change), 'range')


def test_only_veto_current_signal_and_verify_original_prefix():
    e = opening('TACTICAL')
    skipped = dict(e, action='SKIP', reason='PRIOR')
    cut = dict(through=e['trading_day'], contract=e['contract'], events=2, sha256=digest([e, skipped]))
    rows, seals = rules.transform([e, skipped, opening(trading_day='2024-09-05')], 'no_tactical', [cut])
    assert [r['action'] for r in rows] == ['SKIP', 'SKIP', 'OPEN']
    assert rows[1] is skipped and not rows[0]['light'] and rows[0]['rejected'] == ['SKIP_TACTICAL']
    assert seals[0]['sha256'] == digest(rows[:2]) != cut['sha256']
    with pytest.raises(ValueError, match='QUALITY_CUT'):
        rules.transform([e, skipped], 'room', seals)
    with pytest.raises(ValueError, match='QUALITY_CUTS'):
        rules.transform([e], 'harvest', [])
    with pytest.raises(ValueError, match='QUALITY_ARM'):
        rules.revise(e, 'mix')
