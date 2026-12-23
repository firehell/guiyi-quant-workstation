"""Round-trip synthetic dispatch evidence, then tamper with each independent source."""
from datetime import timezone
import json

import pytest

from app.backtest_center.codec import digest
from scripts.research.subing_breakout_audit import verify
from scripts.research.subing_breakout_evidence import observe
from tests.unit.subing_original.test_breakout_evidence import AT, KEY, MIN, scenario


def sealed(part, minutes, e):
    pin = '8' * 64
    for (_, at), m in minutes.items():
        m.execution.bar.source_identity = pin + ':' + at.astimezone(timezone.utc).isoformat()
    key = {k: e[k] for k in ('contract', 'source', 'at', 'side', 'trading_day')}
    proof = dict(key, facts=observe(part, minutes, e))
    rows = [dict(e, action='SKIP', reason='BLOCK'), e]
    meta = dict(count=len(minutes), missing=sum(m.execution.bar.open_interest is None for m in minutes.values()))
    snap = dict(arm='far_before', ticks=1, entry=['60m'], files=[[KEY, pin, 'fee', 'cost']], factors={KEY: 'factor'},
                product='jm', physical_contracts=[KEY], interest=meta, filters=digest(rows))
    series = {f: dict(bars=bars, owned_status='VERIFIED') for f, bars in part.data.items()}
    parts = {KEY: dict(product='jm', physical_contract=KEY, frequencies=series)}
    return json.loads(json.dumps([parts, snap, rows, [proof]]))


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_verified_both_sides_and_nonstrict_simultaneous_bar_ignored(side):
    part, minutes, e = scenario(side)
    part.data['30m'][-1]['close'] = '100'
    data = sealed(part, minutes, e)
    verify(*data)
    assert data[3][0]['facts']['lower'] is True


@pytest.mark.parametrize('flag', ['turn', 'inner', 'swing', 'day', 'clock', 'lower', 'interest'])
@pytest.mark.parametrize('change', [lambda value: not value, int])
def test_flags_must_be_exact_booleans(flag, change):
    data = sealed(*scenario())
    facts = data[3][0]['facts']
    facts[flag] = change(facts[flag])
    with pytest.raises(ValueError, match='AUDIT_FLAGS'):
        verify(*data)


@pytest.mark.parametrize(('path', 'value'), [
    (('hour', 0, 'ema'), '100.1'), (('boundary', 3, 'source'), 'wrong'), (('edge',), '103'),
    (('clock', 'sample', 4, 'volume'), '999'), (('clock', 'median'), '69'),
    (('interest', 1, 'known'), (AT + MIN).isoformat()), (('interest', 0, 'value'), '-1'),
    (('interest', 1, 'source'), 'other'), (('interest', 0, 'value'), '1001'),
    (('interest',), dict(reason='OI_MISSING')), (('interest',), dict(reason='MINUTE_UNVERIFIED')),
    (('inner', 'first', 'at'), (AT - 15 * MIN).isoformat()), (('inner', 'previous', 'volume'), '1'),
    (('inner', 'start'), (AT - 45 * MIN).isoformat()), (('lower', 'at'), AT.isoformat()),
    (('day', 'dif'), '8'), (('swing', 'confirmed_by'), 'other'),
])
def test_reject_edited_trace(path, value):
    data = sealed(*scenario())
    where = data[3][0]['facts']['trace']
    for key in path[:-1]:
        where = where[key]
    where[path[-1]] = value
    with pytest.raises(ValueError, match='AUDIT_'):
        verify(*data)


@pytest.mark.parametrize(('freq', 'i', 'change'), [
    ('60m', -1, dict(source='other')), ('60m', -2, dict(epoch=2)), ('60m', -3, dict(completed=False)),
    ('60m', 1, dict(high='103')), ('60m', 0, dict(phase='NON_DOMINANT')),
    ('15m', 1, dict(physical_contract='JM2509')), ('15m', 3, dict(volume='1')),
    ('15m', 1, dict(close='103')), ('15m', 3, dict(trading_day='2025-01-09')),
    ('30m', -2, dict(confirmed_at=AT.isoformat())), ('1d', -1, dict(confirmed_at=AT.isoformat())),
])
def test_reject_inconsistent_physical_factor(freq, i, change):
    data = sealed(*scenario())
    data[0][KEY]['frequencies'][freq]['bars'][i].update(change)
    with pytest.raises(ValueError, match='AUDIT_'):
        verify(*data)


def test_missing_values_cannot_be_counted_as_negative():
    part, minutes, e = scenario()
    part.data['60m'][0]['phase'] = 'NON_DOMINANT'
    part.data['30m'][-2]['factor_ready'] = False
    part.data['15m'][1].update(high='103', close='103')
    part.data['15m'][0]['trading_day'] = '2025-01-09'
    minutes[KEY, AT].execution.bar.open_interest = None
    data = sealed(part, minutes, e)
    verify(*data)
    facts = data[3][0]['facts']
    for k in ('inner', 'interest', 'clock', 'lower'):
        assert facts[k] is None
        facts[k] = False
        with pytest.raises(ValueError, match='AUDIT_FLAGS'):
            verify(*data)
        facts[k] = None


def test_session_tail_and_previous_non_owned():
    part, minutes, e = scenario()
    part.data['60m'][-2]['phase'] = 'NON_DOMINANT'
    del minutes[KEY, AT - 60 * MIN]
    minutes[KEY, AT].execution.bar.session_open_at = AT - 15 * MIN
    del part.data['30m'][1], part.ends['30m'][1]
    del part.data['15m'][1:-1], part.ends['15m'][1:-1]
    part.data['15m'][-1]['volume'] = '73'
    part.data['15m'][0]['phase'] = 'NON_DOMINANT'
    data = sealed(part, minutes, e)
    verify(*data)
    facts = data[3][0]['facts']
    assert facts['interest'] is None and facts['inner'] is None and facts['lower'] is True


def test_complete_parent_stream_and_exact_join():
    parts, snap, rows, proofs = sealed(*scenario())
    for records in ([], proofs * 2, [dict(proofs[0], side='SHORT')]):
        with pytest.raises(ValueError, match='AUDIT_'):
            verify(parts, snap, rows, records)
    with pytest.raises(ValueError, match='AUDIT_CONTROL'):
        verify(parts, snap, rows[1:], proofs)
    with pytest.raises(ValueError, match='AUDIT_CONTROL'):
        verify(parts, dict(snap, ticks=2), rows, proofs)


def test_strict_equalities_except_inclusive_first_break_volume():
    part, minutes, event = scenario()
    part.data['60m'][2]['volume'] = '73'  # Same clock median equals the current hour's volume.
    part.data['60m'][-3]['ema'] = '99'  # Previous slope was already positive.
    part.data['30m'][-2]['close'] = '100'
    part.data['1d'][-1]['dif'] = 0.0
    minutes[KEY, AT].execution.bar.open_interest = minutes[KEY, AT - 60 * MIN].execution.bar.open_interest
    small = part.data['15m']
    small[2]['volume'], small[-1]['volume'] = '15', '41'
    data = sealed(part, minutes, event)
    verify(*data)
    facts = data[3][0]['facts']
    assert facts['inner'] is True
    assert all(facts[k] is False for k in ('clock', 'lower', 'day', 'interest', 'turn'))
