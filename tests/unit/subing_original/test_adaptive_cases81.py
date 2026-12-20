from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_cases81 as cases


def test_price_reentry_requires_prior_strict_exit_accepts_both_edges_and_ends_on_reexit():
    origin = datetime(2025, 1, 9, 13, 15, tzinfo=timezone.utc)
    points = []
    for i, close in enumerate((100, 99, 102, 101, 100, 98, 99)):
        at = origin + timedelta(minutes=15*i)
        points.append(dict(at=at, known_at=at+timedelta(microseconds=1), close=D(close), low=D(99), high=D(101),
                           vwap=None, gap=None, last_minute_source=f'source-{i}'))
    states, _ = cases.opening.trace(points)
    day = dict(contract='JM2505', day='2025-01-10', opening=points[0])
    proved = []
    for point in points:
        signal = dict(day='2025-01-10', contract='JM2505', at=point['at'], clock=point['known_at'],
                      close=point['close'], source=point['last_minute_source'], state=states[point['at']])
        proved.append(cases.prove_reentry(signal, day))
    assert proved == [False, False, False, True, True, False, True]


def test_only_reentry_on_existing_open_can_change_and_unproven_volume_fails_closed():
    assert cases.actions('OPEN_LONG', True, cases.volume_relation(None)) == {
        'rank59': 'OPEN_LONG', 'all': 'OBSERVE', 'shrink': 'WAIT_EVIDENCE'}
    assert cases.actions('OPEN_SHORT', True, cases.volume_relation('2/3')) == {
        'rank59': 'OPEN_SHORT', 'all': 'OBSERVE', 'shrink': 'OBSERVE'}
    for ratio in ('1', '3/2'):
        assert cases.actions('OPEN_SHORT', True, cases.volume_relation(ratio))['shrink'] == 'OPEN_SHORT'
    for action in ('DO_NOT_OPEN', 'WAIT_OPENING_RANGE', 'WAIT_EVIDENCE'):
        assert set(cases.actions(action, True, 'SHRINKING').values()) == {action}
    assert set(cases.actions('OPEN_LONG', False, 'SHRINKING').values()) == {'OPEN_LONG'}


def test_same_volume_duplicate_answers_share_a_single_denominator():
    lanes = [dict(quantity=D('10'), group='actual', lane='actual', revised='OBSERVE', relation='SHRINKING',
                  actions=cases.actions('OPEN_LONG', True, 'SHRINKING')),
             dict(quantity=D('10.000'), group='legacy', lane='old:10', revised='OBSERVE', relation='SHRINKING',
                  actions=cases.actions('OPEN_LONG', True, 'SHRINKING'))]
    report = cases.score([dict(names=['case'], key=[], lanes=lanes)], 'revised', 'union', 'actions')
    assert report['counts']['n'] == report['counts']['all'] == report['counts']['shrink'] == 1
    assert len(report['differences']['shrink']) == 1


@pytest.mark.skipif(not (cases.opening.OUTPUT/(cases.OPENING80+'.json')).is_file()
                    or not (cases.old.OUTPUT/(cases.CASES79+'.json')).is_file(),
                    reason='Requires the fixed development-market and answered receipts')
def test_archived_actions_amendment_and_removing_a12b(tmp_path):
    from scripts.research import subing_adaptive_reentry81 as replay

    path = cases.study(tmp_path, bundles={name:replay.bundle(name) for name in ('all', 'shrink')})
    assert path.stem == '81e1422bf397fd955db599e482e0310f23a82c5129c4c9a2926a9869680ae506'
    report = cases.chain.read(tmp_path, path.stem)
    scores = report['scores']
    assert scores['actions']['all']['revised']['union']['counts'] == {
        'n': 80, 'rank59': 49, 'all': 38, 'shrink': 46, 'rank59_unproven': 0, 'all_unproven': 0, 'shrink_unproven': 0}
    assert scores['actions']['jm15']['revised']['union']['counts']['n'] == 39
    assert scores['oracle']['all']['revised']['union']['counts']['shrink'] == 48
    no_seed = scores['actions']['without_a12b']['revised']['union']
    assert no_seed['counts']['shrink'] == 44 and no_seed['counts']['rank59'] == 48
    assert [x['names'] for x in no_seed['differences']['shrink']] == [['A4'], ['J1'], ['J1'], ['J1']]
    assert all(x['kind'] == 'LOSS' for x in no_seed['differences']['shrink'])
