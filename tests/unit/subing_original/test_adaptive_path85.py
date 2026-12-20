from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_path85 as study


DAY = datetime(2025, 9, 26, 6, tzinfo=timezone.utc)


def observation(index, net, rejected, *, closed=True, match=study.MATCHED):
    pnl = D(net)
    return dict(anchor=('JM2601','SHORT',DAY+timedelta(minutes=index)), quote_only=rejected,
                match=match, entry_quarter='2025Q3',
                one=dict(closed=closed,net=pnl,cash=pnl if closed else D(-5),
                         mark=D(0) if closed else pnl+D(5)))


def test_right_tail_keeps_closed_only_and_breaks_ties_at_fixed_anchor():
    rows = [observation(0,20,True),observation(1,20,False),observation(2,-3,True),
            observation(3,1000,True,closed=False), observation(4,500,False,match='ONLY_LOW_ISSUED')]
    result = study.tail(rows)
    assert result['closed_rate'] == {'count':2,'total':3,'rate':D(2)/3}
    assert result['upper_decile_rate'] == {'count':1,'total':1,'rate':D(1)}
    assert result['upper_decile'] == [dict(anchor=rows[0]['anchor'],net=D(20),rejected=True)]
    assert result['rejected']['positions'] == 1
    assert result['rejected']['cash'] == D(12) and result['rejected']['mark'] == D(1005)
    assert result['rejected']['closed_net_without_top'][1] == D(-3)
    assert result['strata']['entry_quarter']['2025Q3']['closed_net_without_group'] == 0


def pair_row(anchor, direct, *, bar_source='minute'):
    return dict(anchor=anchor,one_status='OPEN',two_status='SLIPPAGE_OUTSIDE_BAR',match=study.MATCHED,
                quote_only=direct,one=dict(open={'fill_at':DAY},net=D(1)),
                geometry=dict(at=DAY,quantity=4,bar_source=bar_source,terms_source='terms',day=DAY.date(),
                              open=D(1),high=D(2),low=D(0),close=D(1),volume=8))


def test_cross_model_absence_does_not_turn_into_market_rejection_or_counterfactual():
    first = ('JM2601','SHORT',DAY)
    other = ('JM2601','LONG',DAY+timedelta(minutes=15))
    same = study.cross_models([pair_row(first,True),pair_row(other,True)], [pair_row(first,True)])
    assert same['ref_59'] == {'SAME_DIRECT_QUOTE':1,'NO_TECHNICAL_APPLICATION':1}
    assert same['rows'][0]['market'] == 'SAME_MINUTE_AND_SIZE'
    assert same['rows'][1]['local'] is None


def test_same_contract_minute_must_have_identical_market_source():
    anchor = ('JM2601','SHORT',DAY)
    with pytest.raises(ValueError,match='CROSS_MODEL_SAME_MINUTE_IDENTITY'):
        study.cross_models([pair_row(anchor,True)], [pair_row(anchor,True,bar_source='different')])
