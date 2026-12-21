from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant.subing_original_entry28 import GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from scripts.research import subing_original_periods90 as p

START = datetime(2025, 1, 7, 1, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
TICK = p.shared.TICK


def line(at, source, dif, close=109, ema=111):
    return dict(bar_end=at.isoformat(), confirmed_at=(at+TICK).isoformat(), trading_day=str(at.date()),
                source=source, phase='OWNED', epoch=1, completed=True, factor_ready=True, quality='VERIFIED',
                low='108', high='116', close=str(close), ema=str(ema), ema_slope='-1', dif=str(dif),
                dea='2', volume='50')


def sample(freq='60m'):
    end = START + 60*MINUTE
    before = START - DAY
    local = [dict(line(before, 'previous', 3, ema=112), phase='LISTING_PREFIX'),
             line(end, 'current', 1, close=105)]
    upper = [line(before-DAY, 'warm', 0), line(before, 'prior', 0), line(end, 'common', 0, close=130)]
    opens = [line(START+i*MINUTE, str(i), 0, close=105 if i > 15 else 109) for i in (15, 30, 45, 60)]
    bars = {'15m': opens, '1d': upper, '60m': upper, freq: local}
    item = dict(product='jm', physical_contract='JM2505', frequencies={k: dict(bars=v) for k,v in bars.items()})
    x = dict(local[-1], physical_contract='JM2505', product='jm', frequency=freq, direction='SHORT', height='2')
    calendar = (SimpleNamespace(start=START, end=end, trading_day=START.date()),)
    return p.adm.TAPE(item), x, calendar


@pytest.mark.parametrize('freq', ['30m', '60m', '1d'])
def test_prefix_same_endpoint_exclusion_and_daily_scope(freq):
    tape, x, sessions = sample(freq)
    args = x, sessions, START.date()-DAY, ()
    row, facts = p.assess(tape, *args)
    assert (row, facts) == p.assess(p.prefix(tape, x), *args)
    assert row['action'] == 'WAIT_EVIDENCE'
    if freq == '1d':
        assert row['gap'] == 'SCOPE' and not row['upper'] and facts is None
    else:
        assert row['gap'] == 'D3' and next(iter(row['upper'].values()))['source'] == 'prior'


def test_future_review_not_used_and_no_donor_across_periods():
    tape, x, sessions = sample()
    args = tape, x, sessions, START.date()-DAY
    row, _ = p.assess(*args, ())
    from dataclasses import replace
    m = p.assess(*args, ())[1].market
    other = replace(m, source='other', previous_source='other-earlier', trading_day=m.trading_day-DAY,
                    bar_end=m.bar_end-DAY, previous_end=m.previous_end-DAY, height=D(4),
                    confirmed_at=m.confirmed_at-DAY, previous_confirmed_at=m.previous_confirmed_at-DAY)
    donor = ReviewedGeometry(GeometryAnchor('manual', other, 'SHORT', 'NEAR'), m.confirmed_at, 'review')
    assert p.assess(*args, (donor,))[0] == row
    early = replace(donor, known_by=m.confirmed_at-TICK)
    mismatch = replace(early, anchor=replace(early.anchor, market=replace(other, frequency='30m')))
    assert p.assess(*args, (mismatch,))[0] == row
    accepted = p.assess(*args, (early,))[0]
    assert accepted['action'] == 'OPEN_SHORT' and accepted['intent'] is None


def test_daily_gap_cannot_borrow_stale_upper():
    tape, x, sessions = sample()
    with pytest.raises(ValueError, match='PRIOR_DAILY'):
        p.assess(tape, x, sessions, START.date()-2*DAY, ())


def test_physical_cross_coverage_and_clock():
    tape, x, sessions = sample()
    part = SimpleNamespace(contract=tape.contract, data=tape.rows, item={'crossings': {'60m': [x]}})
    windows = {(tape.contract, START.date()): sessions}
    assert p.verify_crosses(part, '60m', windows) == [x]
    with pytest.raises(ValueError, match='ENDPOINT'):
        p.verify_crosses(part, '60m', {})
    x['height'] = '0'
    with pytest.raises(ValueError, match='PHYSICAL_CROSS'):
        p.verify_crosses(part, '60m', windows)


def test_opposite_sides_same_clock_do_not_duplicate_opportunity():
    row = dict(contract='JM2505', confirmed_at=START, frequency='15m', side='LONG')
    same = dict(row, frequency='30m', side='SHORT')
    other = dict(row, contract='JM2509')
    result = p.simultaneous([row, same, other])
    assert result['clocks'] == 2 and result['opposite'] == result['multiple'] == 1
    with pytest.raises(ValueError, match='DUPLICATE_FREQUENCY'):
        p.simultaneous([row, row])


def test_preheat_requires_all_four_endpoints_and_expected_count():
    streams = {f: dict(prefix_expected=1, prefix_failure=None,
                       bars=[dict(line(START-DAY, f, 2), phase='LISTING_PREFIX')]) for f in p.COUNTS}
    part = SimpleNamespace(item={'frequencies': streams})
    assert p.preheat_day(part) == START.date()-DAY
    streams['1d']['bars'][0]['bar_end'] = (START-2*DAY).isoformat()
    with pytest.raises(ValueError, match='PREHEAT_END'):
        p.preheat_day(part)
    streams['1d']['prefix_expected'] += 1
    with pytest.raises(ValueError, match='PREHEAT'):
        p.preheat_day(part)


def test_shared_height_mismatch_and_missing_identity_fail_closed():
    tape, x, sessions = sample()
    row, _ = p.assess(tape, x, sessions, START.date()-DAY, ())
    other = p.chain.wire(dict(row, product='jm', trading_day=row['day'], bar_end=row['at'],
                              actual_volume=row['volume'], local_slope=row['slope']))
    assert p.align([row], [other])['count'] == 1
    with pytest.raises(ValueError, match='SHARED_HEIGHT'):
        p.align([row], [dict(other, height='2.000000000000001')])
    with pytest.raises(ValueError, match='OVERLAP'):
        p.align([row], [dict(other, contract='JM2509')])
