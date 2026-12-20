from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from scripts.research import subing_adaptive_cost52 as costs


def test_cost_bridge_is_exact_with_realized_and_retained_inventory():
    base = costs.Episode(realized=D(110), settled=D(20), marked=D(25),
                         normalized_realized=D(110), normalized_settled=D(20))
    pressure = costs.Episode(realized=D(47), settled=D(4), marked=D(15),
                             normalized_realized=D(85), normalized_settled=D(13), fee_rate_effect=D(-14))
    terms = costs.components(base, pressure, common=True)
    assert terms == {
        'rate': D(-14), 'slippage_realized': D(-24), 'slippage_open_basis': D(-9),
        'common_path_realized': D(-25), 'one_side_realized': D(0),
        'ending_inventory_at_base_cost': D(-7), 'net': D(-79),
    }


def test_an_absent_stress_round_keeps_the_baselines_floating_separate():
    base = costs.Episode(realized=D(-10), settled=D(30), marked=D(20),
                         normalized_realized=D(-10), normalized_settled=D(30))
    terms = costs.components(base, costs.Episode(), common=False)
    assert terms['one_side_realized'] == D(10)
    assert terms['ending_inventory_at_base_cost'] == D(-30)
    assert terms['net'] == D(-20)
    assert terms['rate'] == terms['slippage_realized'] == D(0)


def test_quote_miss_requires_price_inside_at_base_and_outside_at_pressure():
    row = SimpleNamespace(execution=SimpleNamespace(
        bar=SimpleNamespace(close=D(100), low=D(99), high=D(101), volume=25),
        facts=SimpleNamespace(tick_size=D('0.5'))))
    for side in ('LONG', 'SHORT'):
        for opening in (True, False):
            assert costs.broken_quote(row, side, opening, 1, 3)
            assert not costs.broken_quote(row, side, opening, 1, 2)
            assert not costs.broken_quote(row, side, opening, 3, 4)


def test_missing_attempt_and_observed_streak_are_kept_separate():
    anchor = 'JM2505', 'SHORT', datetime(2025, 1, 2, 2, tzinfo=timezone.utc)
    assert costs.missing_reason(anchor, ({}, {}, {}, {}), {}, 2) == 'MISSING_ATTEMPT'
    attempt = {'status': 'P7_PRODUCT_NET_LOSS_STREAK'}
    assert costs.missing_reason(anchor, ({}, {anchor: attempt}, {}, {}), {}, 2) == attempt['status']
    costs.check_plan()


def test_common_path_detects_delay_reduction_and_retained_inventory_independently():
    base = costs.Episode(path=((1, 'OPEN', 4), (2, 'REDUCE', 1), (4, 'CLEAR', 3)))
    stress = costs.Episode(path=((1, 'OPEN', 4), (3, 'REDUCE', 2)), residual=2)
    assert costs.changed_aspects(base, stress) == ('EXIT_CLOCKS', 'LEG_ACTION_OR_QUANTITY', 'ENDING_QUANTITY')
