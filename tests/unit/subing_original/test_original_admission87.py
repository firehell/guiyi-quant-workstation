from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant.subing_original_entry28 import GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from scripts.research import subing_original_admission87 as admission


START = datetime(2026, 2, 4, 1, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
DAY = START.date()
TICK = admission.opening.TICK


def _line(at, source, close, ema, dif=-2):
    return dict(bar_end=at.isoformat(), confirmed_at=(at+TICK).isoformat(), trading_day=str(at.date()),
                source=source, phase='OWNED', quality='VERIFIED', completed=True, factor_ready=True,
                volume='50', low='119', high='130', close=str(close), ema=str(ema), ema_slope='1',
                dif=str(dif), dea='-2', epoch=0)


def _input(close=133):
    before = START-timedelta(days=1)
    higher = [
        _line(before-60*MINUTE, 'early', 120, 121),
        _line(before, 'prior', 124, 122),
        _line(START+30*MINUTE, 'same-end-upper', 110, 110),
    ]
    current = _line(START+30*MINUTE, 'cross', close, 123, -1)
    local = [
        _line(START+15*MINUTE, 'opening', 122, 122, -3),
        current,
        _line(START+45*MINUTE, 'after', 150, 124),
    ]
    segment = dict(product='jm', physical_contract='JM2605',
                   frequencies={'15m': dict(bars=local), '30m': dict(bars=higher), '60m': dict(bars=higher)})
    cross = dict(current, product='jm', physical_contract='JM2605', frequency='15m',
                 direction='LONG', height='-2')
    windows = (SimpleNamespace(trading_day=DAY, start=START, end=START+60*MINUTE,
                               known_at=START-TICK, source_identity='calendar'),)
    return admission.TAPE(segment), cross, windows


def _review(facts, replace_clock):
    m = facts.market
    yesterday = timedelta(days=1)
    a = replace(m, bar_end=m.bar_end-yesterday, confirmed_at=m.confirmed_at-yesterday,
                previous_end=m.previous_end-yesterday, previous_confirmed_at=m.previous_confirmed_at-yesterday,
                trading_day=m.trading_day-yesterday, height=D('-8'), source='donor', previous_source='prev-donor')
    return ReviewedGeometry(GeometryAnchor('old-near', a, 'LONG', 'NEAR'), replace_clock, 'owner-proof')


def test_eligibility_uses_signal_confirmation_and_market_prefix():
    tape, cross, windows = _input()
    base = admission._signal(tape, cross, windows, ())
    assert base == admission._signal(admission.entry_input.cropped(tape, cross), cross, windows, ())
    row = admission._row(base)
    assert row['aligned'] and row['action'] == 'WAIT_EVIDENCE' and row['geometry'] == 'UNPROVEN'
    assert row['range_exit'] == row['at'] and row['intent'] is None
    assert all(v['source'] == 'prior' and v['known'] < row['at'] for v in row['upper_evidence'].values())
    just_late = _review(base[0], row['confirmed_at'])
    assert admission._signal(tape, cross, windows, (just_late,)) == base
    prior = _review(base[0], row['confirmed_at']-TICK)
    admitted = admission._row(admission._signal(tape, cross, windows, (prior,)))
    assert admitted['action'] == 'OPEN_LONG' and admitted['geometry'] == 'NEAR' and admitted['intent'] is None


def test_inside_opening_box_blocks_an_otherwise_qualified_signal():
    tape, cross, windows = _input(close=125)
    base = admission._signal(tape, cross, windows, ())
    donor = _review(base[0], base[0].market.bar_end)
    row = admission._row(admission._signal(tape, cross, windows, (donor,)))
    assert row['geometry'] == 'NEAR' and row['before_range'] == 'OPEN_LONG'
    assert row['range_reason'] == 'P18_UNPROVEN' and row['action'] == 'WAIT_OPENING_RANGE'


@pytest.mark.parametrize(('field','value','error'), [
    ('height', '9', 'CROSS_FACTORS'), ('direction', 'SHORT', 'CROSS_FACTORS'),
    ('source', 'different', 'CROSS_SOURCE'), ('confirmed_at', START.isoformat(), 'SCOPE_OR_COMPLETION'),
    ('physical_contract', 'JM2609', 'SCOPE_OR_COMPLETION'),
])
def test_physical_signal_conflicts_fail_closed(field, value, error):
    tape, cross, windows = _input()
    with pytest.raises(ValueError, match=error):
        admission._signal(tape, cross | {field: value}, windows, ())


def test_detached_calendar_fails_closed():
    tape, cross, windows = _input()
    windows[0].start += MINUTE
    with pytest.raises(ValueError, match='OPENING_PREFIX'):
        admission._signal(tape, cross, windows, ())
