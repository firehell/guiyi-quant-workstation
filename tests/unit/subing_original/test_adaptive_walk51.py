from decimal import Decimal as D
from datetime import datetime
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_walk51 as w


def test_frozen_matrix_and_minimum_counts_are_separate_from_flat_inventory():
    w.protocol()
    assert set(w.FOLDS)==set(w.TERMS)==set(range(2,10))
    with pytest.raises(ValueError, match='MATRIX'):
        w.evaluate({})
    with pytest.raises(ValueError, match='NUMBER'):
        w.prepare(10)
    assert w.blockers(dict(complete=True, days=59, closed={'closed':29}))==['DAYS_BELOW_60','CLOSED_BELOW_30']
    assert w.blockers(dict(complete=False, days=60, closed={'closed':30}))==['POSITION_OR_ORDER_AT_END']
    assert w.blockers(dict(complete=True, days=60, closed={'closed':30}))==[]


def test_terminal_marks_preserve_partial_round_and_never_assume_close():
    at = datetime.fromisoformat('2025-03-31T07:00:00+00:00')
    bar = SimpleNamespace(physical_contract='JM2505', close=D(99), bar_end=at, trading_day=at.date())
    end = SimpleNamespace(active_rank1=True, execution=SimpleNamespace(bar=bar,facts=SimpleNamespace(multiplier=D(60))))
    mark = dict(day=str(at.date()),at=at.isoformat(),settlement='101',equity='999818',cash='999998',
                open_quantity=3,close_equity='1000178')
    position = dict(contract='JM2505',side='SHORT',lots=[dict(quantity=3,price='100')])
    r = dict(daily=[mark],positions=[position],pending_orders=0,pending=[],ending_lots=3,
             settled_net='-182',gross='0',fees='2',closed=[],fills=[dict(fill_id='entry',gross='0',fee='2')],
             projections=dict(open_round_fills={'JM2505':['entry']},recoveries=[]),minute_drawdown='182',
             attempts=[],withheld=[],switches=[],management=[])
    metrics = w.inspect(r,end)
    assert not metrics['complete'] and metrics['closed']['closed']==0
    assert (metrics['net'],metrics['close'],metrics['open_realized'])==(-182,178,-2)
    with pytest.raises(ValueError, match='PHYSICAL'):
        w.inspect(dict(r,positions=[dict(position,contract='JM2509')]),end)
    with pytest.raises(ValueError, match='MARKS'):
        w.inspect(dict(r,settled_net='178'),end)
    with pytest.raises(ValueError, match='OPEN_ROUND'):
        w.inspect(dict(r,fills=[]),end)


def test_signals_require_the_full_test_universe():
    with pytest.raises(ValueError,match='SCALE_SET'):
        w.signals({}, {}, {('JM2309','15m',1):{}}, 'policy','A')
