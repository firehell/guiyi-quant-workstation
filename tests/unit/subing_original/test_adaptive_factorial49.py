from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_factorial49 as f


def inputs():
    at = datetime(2024, 2, 5, 1, 45, tzinfo=timezone.utc)
    known = at+timedelta(microseconds=1)
    ref = dict(at=at, confirmed_at=known, source='bar', evidence='evidence', contract='JM2405', side='LONG',
               aligned=True, reason='MIDDLE', geometry='UNPROVEN', range_reason='P18_UNPROVEN',
               before_range='WAIT_EVIDENCE', action='WAIT_EVIDENCE')
    cross = dict(bar_end=at.isoformat(), confirmed_at=known.isoformat(), source='bar', physical_contract='JM2405',
                 direction='LONG', trading_day='2024-02-05', half_median=dict(reason='MIDDLE'))
    scale = dict(known_at=known, target_source='bar', source='old_contracts', last_reference=at-timedelta(days=5),
                 verdict='NEAR', reason='NEAR_BY_PRIOR_ATR', count=20)
    opening = dict(contract='JM2405', side='LONG', trading_day='2024-02-05', known_at=known, allow=True,
                   source='range', p17_reason='P18_UNPROVEN', reason='VWAP_STRENGTH_RECHECK')
    return ref, cross, scale, opening


def test_joint_change_requires_two_distinct_gates():
    ref, cross, scales, op = inputs()
    assert f.apply_rules(ref, cross) == ref
    assert f.apply_rules(ref, cross, scale=scales)['action'] == 'WAIT_OPENING_RANGE'
    assert f.apply_rules(ref, cross, opening=op)['action'] == 'WAIT_EVIDENCE'
    assert f.apply_rules(ref, cross, scale=scales, opening=op)['action'] == 'OPEN_LONG'
    assert ref['action'] == 'WAIT_EVIDENCE'
    for reason in ('A16_OPPOSITE_30M_AND_60M_AVERAGES', 'LOCAL_AVERAGE_NOT_WITH_TRADE'):
        blocked = dict(ref, reason=reason, action='DO_NOT_OPEN', before_range='DO_NOT_OPEN')
        assert f.apply_rules(blocked, cross, scale=scales, opening=op)['action'] == 'DO_NOT_OPEN'


def test_unproven_cross_month_scale_waits_without_fallback():
    ref, cross, scale, _ = inputs()
    ref.update(geometry='NEAR', before_range='OPEN_LONG', action='OPEN_LONG', range_reason='P17_RANGE_EXIT_CONFIRMED')
    scale.update(reason='MISSING', verdict='UNPROVEN', last_reference=None, count=0)
    assert f.apply_rules(ref, cross, scale=scale)['action'] == 'WAIT_EVIDENCE'


def test_rejects_contamination_and_relaxing_an_unreviewed_direction():
    ref, cross, scale, op = inputs()
    for changed in [dict(last_reference=ref['at']), dict(count=19), dict(target_source='other')]:
        with pytest.raises(ValueError, match='SCALE'):
            f.apply_rules(ref, cross, scale=dict(scale, **changed))
    with pytest.raises(ValueError, match='RANGE'):
        f.apply_rules(dict(ref, side='SHORT'), dict(cross, direction='SHORT'), opening=dict(op, side='SHORT'))
    with pytest.raises(ValueError, match='RANGE'):
        f.apply_rules(ref, cross, opening=dict(op, contract='JM2305'))


def test_exact_all_order_effects_handle_nonadditive_payoffs():
    nets = {k:D(10) for k in f.ARMS}
    nets['ABC'] += D('0.03')
    nets['AB'] += D(6)
    assert f.decompose(nets) == {'A':D('1.01'), 'B':D('1.01'), 'C':D('-1.99')}
    del nets['A']
    with pytest.raises(ValueError, match='INCOMPLETE_CUBE'):
        f.decompose(nets)
    with pytest.raises(ValueError, match='ACCOUNT_MATRIX'):
        f.evaluate({})
