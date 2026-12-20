from copy import deepcopy

import pytest

from scripts.research import subing_adaptive_roll47 as roll


def native_fixture():
    target = dict(contract='JM2405', day='2024-03-25', expected=[20240325090100],
                  tick='.5', daily=['900', '1500', '1100', '1150', '1075'])
    native = dict(status='READABLE', contract='JM2405', day='2024-03-25', native_tick='.5',
                  daily=dict(limit_down='900', limit_up='1500', settlement='1100', prev_settlement='1150', close='1075'),
                  rows=[[20240325090100, 20240325, '1075', '1076', '1075', '1075.5', '10', '645000', '211.0']])
    return target, native


def test_valid_old_leg_native_can_verify_structure_without_canonical():
    target, native = native_fixture()
    result = roll.verify_native(target, native)
    assert result == dict(status='VERIFIED_NATIVE_STRUCTURE', reasons={}, rows=1, native_tick='.5')


def test_native_clock_volume_tick_limit_and_terms_gaps_are_explicit():
    target, native = native_fixture()
    native['daily']['prev_settlement'] = '1400'
    native['rows'][0][0] += 100
    native['rows'][0][3] = '1500.1'
    native['rows'][0][6] = '10.5'
    assert roll.verify_native(target, native)['reasons'] == {
        'NATIVE_DAILY_ARCHIVE_DISAGREEMENT': 1, 'WRONG_TRADING_CLOCK': 1,
        'FRACTIONAL_VOLUME_OR_INTEREST': 1, 'OFF_TICK_GRID': 1, 'OUTSIDE_DATED_LIMITS': 1,
    }
    native['contract'] = 'JM2409'
    with pytest.raises(ValueError, match='ROLL47_NATIVE_SCOPE'):
        roll.verify_native(target, native)


def test_overlap_checks_clock_ohlcv_and_additional_fields_separately():
    _, native = native_fixture()
    rows = native['rows']
    bar = dict(bar_end='2024-03-25T01:01:00+00:00', trading_day='2024-03-25',
               open='1075.0', high='1076', low='1075', close='1075.5', volume='10',
               turnover='645000', open_interest='211')
    assert roll.compare_overlap([bar], rows) == dict(ohlcv_matches=True, difference_counts={})
    changed = deepcopy(bar)
    changed['turnover'] = '645010'
    assert roll.compare_overlap([changed], rows) == dict(ohlcv_matches=True, difference_counts={'turnover': 1})
    changed['bar_end'] = '2024-03-25T01:02:00+00:00'
    assert roll.compare_overlap([changed], rows) == dict(
        ohlcv_matches=False, difference_counts={'trading_clock': 1, 'turnover': 1})


def test_snapshot_loader_rejects_non_digest_and_changed_file(tmp_path, monkeypatch):
    monkeypatch.setattr(roll, 'OUTPUT', tmp_path)
    with pytest.raises(ValueError, match='ROLL47_JM_SNAPSHOT_IDENTITY'):
        roll.read_jm('../jm')
    (tmp_path / 'jm').mkdir()
    (tmp_path / 'jm' / ('1' * 64 + '.json')).write_text('{}')
    with pytest.raises(ValueError, match='ROLL47_JM_SNAPSHOT_DRIFT'):
        roll.read_jm('1' * 64)


def test_frozen_plan_cannot_be_replaced_with_alternate_window(tmp_path):
    original = roll.ROOT / 'docs/research/subing-adaptive-roll47.md'
    amended = tmp_path / original.name
    amended.write_bytes(original.read_bytes() + '\n结果段可重新读回。\n'.encode())
    roll.check_plan(amended)
    amended.write_bytes(original.read_bytes().replace(b'2024Q1', b'2024Q2'))
    with pytest.raises(ValueError, match='ROLL47_PLAN'):
        roll.check_plan(amended)
