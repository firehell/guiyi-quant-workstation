"""Integrity checks for Backtest Center attribution only."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_carry_report as report


PREV = dict(confirmed_at='2025-01-10T09:30:01+08:00', low='99', high='101')
END = '2025-01-10T09:45:00+08:00'
RULES = report.policy


def closing(reason, close, **more):
    row = dict(side='LONG', status='CLEAR', handover=None, reasons=[reason], at=END, quantity=1, breaks=0,
               previous_breach=False, gross=str(D(close)-100), basis_bars=3)
    row.update(more)
    return row, dict(close=str(close), bar_end=END)


@pytest.mark.parametrize('change', [dict(status='HOLD'), dict(quantity=2), dict(basis_bars=4),
                                    dict(gross='1'), dict(side='SHORT'), dict(at=PREV['confirmed_at'])])
def test_stop_requires_complete_current_bar_and_actual_nonpositive_mark(change):
    row, bar = closing(RULES.SHORT_STOP, 99)
    report.intervention('short_time', 'TACTICAL', row, PREV, bar, 1, D(100))
    with pytest.raises(ValueError):
        report.intervention('short_time', 'TACTICAL', dict(row, **change), PREV, bar, 1, D(100))


@pytest.mark.parametrize('arm,path', [('short_time', 'TACTICAL'), ('trend_time', 'FAR'), ('trend_early', 'TREND')])
def test_stops_are_not_interchangeable(arm, path):
    row, bar = closing(RULES.TREND_STOP, 100, basis_bars=5)
    report.intervention('trend_time', 'TREND', row, PREV, bar, 1, D(100))
    with pytest.raises(ValueError, match='INTERVENTION_PATH'):
        report.intervention(arm, path, row, PREV, bar, 1, D(100))


@pytest.mark.parametrize('side,close,edge', [('LONG', 98, 99), ('SHORT', 102, 101)])
def test_warning_must_strictly_cross_first_extreme(side, close, edge):
    row, bar = closing(RULES.WARNING, close, side=side, breaks=1, previous_breach=True)
    report.intervention('short_warn', 'TACTICAL', row, PREV, bar, 1, D(100))
    with pytest.raises(ValueError, match='WARN'):
        report.intervention('short_warn', 'TACTICAL', row, PREV, dict(bar, close=str(edge)), 1, D(100))


def test_only_identical_actual_openings_pair_and_negative_deltas_survive_pool():
    before = {k: ('TREND', 1, D(100), END, D(11)) for k in range(7)}
    after = {**before, 8: before[0]}
    after.pop(6)
    after[0] = (*before[0][:-1], D('-9.02'))
    for k, value in enumerate(['FAR', 2, D(101), PREV['confirmed_at']]):
        new = list(before[k+1])
        new[k] = value
        after[k+1] = tuple(new)
    part = report.paired(before, after)
    assert part['all'] == dict(count=2, changed=1, fixed=0, lost=1, net='-20.02',
                               removed=1, added=1, different=4)
    assert part['TREND']['lost'] == report.paired(after, before)['TREND']['fixed'] == 1
    assert not part['TACTICAL']['count'] and not part['FAR']['count']
    assert report.merge_pairs([dict(matched=part)]*2)['all']['net'] == '-40.04'


def test_missing_comparable_position_is_never_agreement():
    cards = [dict(case=f'D{i:02}', arm=arm, tick=t) for arm in report.ARMS for t in report.TICKS for i in range(1, 13)]
    groups = dict(holding=[dict(card=dict(case=c), owner=dict(action='HOLD')) for c in ('H01', 'H02')])
    result = report.calibration(cards, groups)
    absent = [c for c in result if c['case'].startswith('H')]
    assert len(result) == 196 and len(absent) == 28
    assert all(e['prediction'] is None and e['reason'] == 'NO_COMPARABLE_POSITION' for e in absent)
    with pytest.raises(ValueError, match='HOLDING_DUPLICATE'):
        report.calibration([*result, absent[0]], groups)


def test_render_empty_and_delayed_marks_separately():
    from scripts.research import subing_carry_view as view
    from tests.unit.subing_original.test_carry_causes import measure
    assert tuple(view.NAMES) == report.ARMS
    empty = view.outcomes(dict(causes=report.causes.combine([])))
    assert '已平交易共 0 轮' in empty and '守住与否只作事后归因' in empty
    pooled = report.causes.combine([measure(end=46), measure(end=44)])
    page = view.outcomes(dict(causes=pooled))
    assert '第三根收完仍持仓 1 轮' in page and '净亏 2 轮' in page and '收盘触及移动保护' in page
    assert '缺少可比收盘' in page and '此前或同刻已平' in page and '浮亏' in page


@pytest.mark.parametrize('arm,path,n,close', [('short_warn', 'TACTICAL', 1, 98), ('short_time', 'TACTICAL', 3, 100),
                                              ('trend_time', 'TREND', 5, 99)])
def test_omitted_action_and_lower_priority_reduction_are_detected(arm, path, n, close):
    row, bar = closing('', close, status='HOLD', reasons=[], basis_bars=n,
                       breaks=int(close < 99), previous_breach=close < 99)
    with pytest.raises(ValueError, match='MISSED_INTERVENTION'):
        report.required(arm, path, row, PREV, bar, False, False, 0)
    with pytest.raises(ValueError, match='MISSED_INTERVENTION'):
        report.required(arm, path, dict(row, status='REDUCE', reasons=['reduce']), PREV, bar, False, False, 0)
    priority = dict(row, status='CLEAR', reasons=[RULES.parent.holding.base.b19.B19])
    report.required(arm, path, priority, PREV, bar, False, False, 0)
    report.required(arm, path, row, PREV, bar, True, False, 0)
    report.required(arm, path, row, PREV, bar, False, True, 0)


def test_partially_filled_reduction_remains_pending_at_fifth_close():
    from tests.unit.subing_original.test_carry_holding import signal
    from tests.unit.subing_original.test_carry_causes import clock

    opening = dict(signal('TREND', light=False), at=clock(0), status='QUEUED')
    key = opening['contract']
    fills = [dict(contract=key, quantity=4, price='100', position_effect='OPEN', signal_bar_end=clock(0),
                  native_fill_at=clock(2), role='OPEN', native_order_id='a'),
             dict(contract=key, quantity=1, position_effect='CLOSE_TODAY', native_fill_at=clock(63),
                  role='REDUCE', native_order_id='b')]
    child = dict(native_order_id='b', filled=1, quantity=2, status='CANCELLED')
    attempts = [dict(signal_id='entry', role='OPEN', contract=key, orders=[
        dict(native_order_id='a', filled=4, quantity=4, status='FILLED')]),
        dict(signal_id='reduction', role='REDUCE', contract=key, orders=[child])]
    rows, bars = [], {}
    for i in range(1, 6):
        at = clock(15*i)
        row, bar = closing('', 100, at=at, quantity=3 if i == 5 else 4, basis_bars=i,
                           status='REDUCE' if i >= 4 else 'HOLD', reasons=['prior'] if i >= 4 else [],
                           safe=0, contract=key, frequency='15m')
        rows.append(row)
        bars[key, '15m', report.AT(at)] = PREV, dict(bar, bar_end=at, completed=True, quality='VERIFIED')
    body = dict(native_fills=fills, filters=[opening], applications=[opening], attempts=attempts, management=rows)
    assert report.review(body, 'trend_time', bars, 'jm') == {}
    rows[-1].update(status='HOLD', reasons=[])
    with pytest.raises(ValueError, match='REDUCTION_LOST'):
        report.review(body, 'trend_time', bars, 'jm')
    child.update(quantity=1, status='FILLED')
    with pytest.raises(ValueError, match='MISSED_INTERVENTION'):
        report.review(body, 'trend_time', bars, 'jm')


def test_pure_hour_snapshot_requires_original_arm_and_unchanged_signals():
    from scripts.research import subing_carry_hour as hour
    from app.backtest_center.codec import digest
    selected = {report.AT(END): dict(frequency='60m', at=END)}
    rows = [dict(frequency='60m')]
    frozen = dict(study=hour.reference.VERSION, study_protocol='before', arm=hour.reference.ARM,
                  holding=hour.lab.VERSION + '_management', parent='earlier', parent_input='from_hour',
                  modules={}, entry=['60m'], filters=digest(rows), input_sha256='original')
    source = dict(hour.study.old.snapshot(frozen, 'daily', 1, selected),
                  position_policy='light_or_original', decision_policy=hour.reference.VERSION)
    snap = hour.snapshot(source, rows, selected, 1, digest(source))
    assert snap['entry'] == ['60m'] and snap['parent_input'] == source['input_sha256']
    assert snap['selected'] == source['selected'] and snap['arm'] == 'trend_local'
    for other in (dict(source, arm='probe'), dict(source, ticks=2), dict(source, entry=['15m']),
                  dict(source, holding='lock'), dict(source, filters='changed')):
        with pytest.raises(ValueError, match='PLAIN60'):
            hour.snapshot(other, rows, selected, 1, digest(other))
    with pytest.raises(ValueError, match='HOUR_ONLY'):
        hour.snapshot(source, rows, {}, 1, digest(source))
    with pytest.raises(ValueError, match='PLAIN60'):
        hour.snapshot(source, rows, selected, 1, 'other')


def test_hour_supplement_cannot_relabel_parent_or_reuse_an_untrusted_path():
    from scripts.research import subing_carry_view as viewer
    from scripts.research import subing_carry_hour as hour
    for pin, second in [('a'*64, 'b'*64), (hour.OBSERVATION, '../abc')]:
        with pytest.raises(ValueError, match='HOUR_PIN'):
            viewer.supplement(pin, second, {})
    assert not viewer.hour_detail(None, 'forward', '1')
