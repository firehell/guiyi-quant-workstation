from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_levers52 as l


def test_marginal_order_average_is_exact_even_if_behavior_changes():
    delta = l.split(D('1.12'), D('0.81'), D('-3.25'), D('2.22'))
    assert delta['interaction']==D('5.78')
    assert delta['fee_effect']==D('2.58') and delta['tick_effect']==D('-1.48')
    assert delta['fee_effect'] + delta['tick_effect']==delta['change']==D('1.10')


def test_path_measures_trade_changes_independently_of_price_and_fee():
    row = dict(contract='JM2405',side='SHORT',action='OPEN',fill_at='2024-02-28T01:31:00+00:00',quantity=4)
    original = l.path(dict(fills=[row]))
    assert original == l.path(dict(fills=[dict(row,price='1231',fee='7')]))
    for change in [dict(contract='JM2409'),dict(quantity=3),dict(side='LONG'),dict(action='REDUCE'),
                   dict(fill_at='2024-02-28T01:32:00+00:00')]:
        assert original != l.path(dict(fills=[dict(row,**change)]))


def test_all_folds_and_both_cost_dimensions_are_required():
    with pytest.raises(ValueError,match='MATRIX'):
        l.evaluate({})
    assert l.w.base.Replay.cost_profiles==l.w.base.costs.PROFILES
    assert l.Single.cost_profiles.keys().isdisjoint(l.w.base.Replay.cost_profiles)
