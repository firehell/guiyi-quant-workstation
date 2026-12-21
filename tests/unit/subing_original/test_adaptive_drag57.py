from decimal import Decimal as D

from scripts.research import subing_adaptive_drag57 as d


def test_paid_adverse_tick_has_negative_value_for_both_sides_and_legs():
    cases = (('LONG', True, 101), ('LONG', False, 99),
             ('SHORT', True, 99), ('SHORT', False, 101))
    for side, opening, actual in cases:
        assert d.price_cash_effect(side, opening, 4, D(60), D(actual), D(100)) == D(-240)


def test_one_signal_quote_proof_requires_actual_base_fill_on_the_same_minute():
    key = ('JM2409', 'LONG', 1)
    case = dict(anchor=key, rate=D(0), slippage_realized=D(0), slippage_open_basis=D(0),
                outside_opening_quote={'same_minute_as_base': False}, base_floating=D(7), stress_floating=D(0),
                net=D(-10), cause='BASE_ONLY:PRESSURE_QUOTE_OUTSIDE_BAR_BASE_QUOTE_INSIDE')
    out = d.enrich(case, {key:[{'gross':D(4),'fee':D(1)}]}, {})
    assert out['mechanism'] == 'OUTSIDE_BAR_DIFFERENT_MINUTE'
    assert out['base_marked'] == D(10)
    data = d.summarized([out])
    assert data['by_direction']['LONG']['delta'] == D(-10)
    assert data['mechanisms'][0]['marked_pressure'] == D(0)


def test_lot_cost_bridge_keeps_float_basis_and_actual_fees_separate():
    key = ('JM2409', 'SHORT', 1)
    case = dict(anchor=key, rate=D(-2), slippage_realized=D(-3), slippage_open_basis=D(-4),
                outside_opening_quote=None, base_floating=D(15), stress_floating=D(11),
                net=D(-9), cause='SAME_PATH')
    baseline = [{'gross':D(6), 'fee':D(1)}]
    stressed = [{'gross':D(4), 'fee':D(4), 'rate_effect':D(-2),
                 'quote_cash_effect':D(-6), 'fee_notional_effect':D(-1)}]
    out = d.enrich(case, {key:baseline}, {key:stressed})
    assert out['group'] == 'SAME_LEGS' and out['base_marked'] == D(20) and out['stress_marked'] == D(11)
    d.protocol()
