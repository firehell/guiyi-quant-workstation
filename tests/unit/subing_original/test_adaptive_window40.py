from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_window40 as window


def test_protocol_hash_ignores_only_results(tmp_path):
    source = window.ROOT / 'docs/research/subing-adaptive-window40.md'
    original = source.read_bytes()
    copy = tmp_path / source.name
    copy.write_bytes(original + '\n复算结论。\n'.encode())
    window.check_plan(copy)
    copy.write_bytes(original.replace(b'2026-04-10', b'2026-04-13'))
    with pytest.raises(ValueError, match='WINDOW40_PROTOCOL'):
        window.check_plan(copy)


def test_calendar_requires_all_dates_with_explicit_status():
    rows = tuple((day, day.weekday() < 5) for day in window.training._date_range(window.START, window.END))
    assert window.session_days(rows)[-1] == window.END
    with pytest.raises(ValueError, match='WINDOW40_CALENDAR'):
        window.session_days(rows[:-1] + ((window.END + timedelta(days=1), True),))
    with pytest.raises(ValueError, match='WINDOW40_CALENDAR'):
        window.session_days(rows[:-1] + ((window.END, 1),))


def test_incomplete_inputs_and_relabelled_digest_are_rejected_before_use():
    frozen = dict(plan=window.PLAN, status='BLOCKED', gaps=['missing'])
    with pytest.raises(ValueError, match='WINDOW40_INCOMPLETE'):
        window.prepare(frozen, '0' * 64)
    with pytest.raises(ValueError, match='WINDOW40_INPUT_IDENTITY'):
        window.prepare(dict(frozen, status='COMPLETE', gaps=[]), '0' * 64)


def test_native_short_terms_must_match_physical_day():
    first, last = map(str, (window.START, window.END))
    native = dict(contract=window.CONTRACT, days={
        first: dict(settle='1200', terms=dict(contract=window.CONTRACT, trading_date=first,
                                             short_margin_ratio='0.14', min_order_quantity='1',
                                             max_order_quantity='2000')),
        last: dict(settle='1210', terms=dict(contract=window.CONTRACT, trading_date=last)),
    })
    execution = SimpleNamespace(bar=SimpleNamespace(trading_day=window.START),
                                facts=SimpleNamespace(short_margin_ratio=Decimal('0.13')))
    minute = SimpleNamespace(execution=execution, minimum_order=1, maximum_order=2000)
    clocks = dict.fromkeys((window.START, window.END))
    with pytest.raises(ValueError, match=f'WINDOW40_PLUS_DATED_TERMS {first}'):
        window.market(((minute,), clocks, None, None, {}), native)


def test_custom_entry_requires_explicit_rule_identity():
    with pytest.raises(ValueError, match='WINDOW40_ENTRY_POLICY_IDENTITY'):
        window.run_actions(None, None, (), key='candidate', signal_hash='none', market={})
    with pytest.raises(ValueError, match='WINDOW40_ENTRY_POLICY_IDENTITY'):
        window.run_actions(None, None, (), key='timed', signal_hash='none', market={}, entry_policy='candidate')
