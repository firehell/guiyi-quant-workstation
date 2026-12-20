"""Protect the separation of exits, retrospective labels and research-only entries."""
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import gzip
import json

import pytest

from guiyi_quant.subing_original_short17 import Bar
from scripts.research import subing_original_lesson21 as lesson
from scripts.research import subing_original_protection21 as audit


@pytest.fixture(scope='module')
def report():
    return audit.replay()


def test_entire_joint_market_and_all_eight_probe_paths(report):
    assert json.loads(audit.REPORT.read_bytes()) == report
    assert report['checks'] == {'5m': 49707, '15m': 16569, '30m': 8648} and report['days'] == 727
    assert report['counts'] == {'5m': 1972, '30m': 325}
    assert report['live_pivots'] == {'5m': 1441, '30m': 160}
    assert Counter(p['frequency'] for p in report['paths']) == {'5m': 3, '30m': 5}
    assert sum(n for group, n in report['groups'].items() if '+' in group) == 51
    assert sum(len(p['trace']['rows']) for p in report['paths']) == 124
    assert not report['orders'] and report['independent_score'] is None
    for path in report['paths']:
        assert path['local_known'] < path['signal'] and D(path['local_high']) <= D(path['day_high'])
        trace = path['trace']
        if not trace['rows']:
            assert trace['status'] == 'NO_LATER_BAR' and path['signal'].endswith('T07:00:00+00:00')
        for k in ('adjacent', 'day', 'local', 'average'):
            first = next((row['end'] for row in trace['rows'] if D(row['close']) > D(row['levels'][k])), None)
            assert trace['first'].get(k) == first


def test_original_c05_does_not_supply_an_entry_answer(report):
    c = report['c05']
    assert c['old_scenario_at'] > c['signal'] and c['matching_bars'] == 64 and c['owner']['action'] == '申请全清'
    assert c['independent_score'] is None and c['entry_confirmed'] is False
    a, b = c['comparison']
    assert set(a['states'].values()) == {'BELOW'}
    assert b['end'] == c['reviewed_at'] and b['states'] == {
        'adjacent': 'ABOVE', 'average': 'ABOVE', 'local': 'ABOVE_THEN_BELOW', 'day': 'BELOW'}
    assert D(b['levels']['local']) == D('1062.5') and D(b['levels']['day']) == 1070


def _bars(*highs):
    start = datetime.fromisoformat('2025-01-01T09:00:00+08:00')
    result = []
    for i, high in enumerate(highs):
        at = start + timedelta(minutes=(1+i)*5)
        result.append(Bar('jm', 'JM2505', 'sealed', '5m', 'test', at, at, date(2025,1,1),
                          result[-1].end if result else None, D(high)-1, D(high), D(50), D(9), 0., 0.))
    return result


def test_pivot_must_be_known_before_signal_and_not_be_revived():
    bars = _bars(8, 15, 9, 11, 8, 11)
    assert audit._snapshot(bars[:3], bars[1])['local_high'] is None
    assert audit._snapshot(bars[:4], bars[2])['local_high'] == 15
    assert audit._snapshot(bars[:5], bars[3])['local_high'] == 15
    result = audit._snapshot(bars, bars[-2])
    assert result['local_high'] is None and result['day_high'] == 15 and result['previous_high'] == 8


def test_same_high_is_not_a_break_and_wrong_leg_stops():
    bars = _bars(8, 15, 9, 11, 12)
    snap = audit._snapshot(bars[:4], bars[2])
    assert audit._trace(snap, bars[3], bars[4:])['rows'][0]['states']['adjacent'] == 'EQUAL'
    with pytest.raises(ValueError, match='TAPE'):
        audit._trace(snap, bars[3], [replace(bars[-1], contract='JM2509')])


def test_minute_screen_alignment_and_no_retroactive_fills():
    evidence = lesson.replay()
    assert evidence == json.loads(lesson.REPORT.read_bytes())
    assert evidence['minute_count'] == 345 and len(evidence['rows']) == 69
    assert [r['bar_end'] for r in evidence['cursor_alignment']] == ['1124 10:07', '1124 14:15']
    assert evidence['chart']['over_previous_high'] and evidence['chart']['above_sma']
    assert D(evidence['morning_high']) == 2033 and evidence['first_pm_close_over_morning_high'] == '1124 14:20'
    assert evidence['actual_fills'] is evidence['reduction_at'] is evidence['clearance_at'] is None
    assert not evidence['orders'] and evidence['independent_score'] is None


def test_daily_alignment_checks_each_minute_and_volume():
    m, f = json.loads(gzip.decompress(lesson.MARKET.read_bytes()))
    first = m['rows'][:5]
    audit._reconcile(first, f['rows'][-69:-68])
    with pytest.raises(ValueError, match='ENDPOINT'):
        audit._reconcile(first[:-1], f['rows'][-69:-68])
    first[0][-1] = '991234'
    with pytest.raises(ValueError, match='OHLCV'):
        audit._reconcile(first, f['rows'][-69:-68])
    with pytest.raises(ValueError, match='AGGREGATION'):
        lesson._match_day(m['rows'], f['rows'])


@pytest.mark.parametrize('module', [audit.five, audit.thirty])
def test_changing_a_signal_to_wait_cannot_remove_a_path(module, tmp_path, monkeypatch):
    source = module.REPORT.read_bytes()
    replacement = tmp_path / 'unverified.json'
    assert b'OPEN_SHORT' in source
    replacement.write_bytes(source.replace(b'"OPEN_SHORT"', b'"WAIT_EVIDENCE"'))
    monkeypatch.setattr(module, 'REPORT', replacement)
    with pytest.raises(ValueError, match='ARCHIVE_DRIFT'):
        audit._reports()


def test_rehashed_thirty_archive_is_not_the_fixed_market(monkeypatch, tmp_path):
    replacement = tmp_path / 'changed.gz'
    sample = {'complete': False}
    replacement.write_bytes(gzip.compress(audit.thirty.capture.encode(sample)))
    monkeypatch.setattr(audit.thirty.capture, 'MARKET', replacement)
    with pytest.raises(ValueError, match='ARCHIVE_DRIFT'):
        audit.thirty.capture.load()
    with pytest.raises(ValueError, match='ARCHIVE_DIGEST'):
        audit.thirty.replay(sample, audit.thirty.capture.digest(sample))


def test_price_history_kept_without_evaluating_a_held_out_bar():
    bars = _bars(10, 11, 12, 13)
    masked = audit.five._prediction_input([(bars[0], False), *((b, True) for b in bars[1:])],
                                         {(bars[2].contract, bars[2].end)})
    assert [b for b, _ in masked] == bars
    assert [owned for _, owned in masked] == [False, True, False, True]
