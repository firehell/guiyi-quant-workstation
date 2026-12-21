from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
import json

import pytest

from guiyi_quant import subing_original_risk14 as risk
from guiyi_quant.subing_original_sizing import TechnicalStop
from scripts.research import subing_original_risk14 as archive
from tests.unit.subing_original.test_account import START, minute


def test_units_round_to_quote_tick_and_budget_equality_halts():
    assert risk.affordable_distance(D(10000), lots=20, multiplier=D(10), tick=D(1)) == D(50)
    assert risk.affordable_distance(D(159), lots=1, multiplier=D(60), tick=D('.5')) == D('2.5')
    assert risk.daily_limit(D(1000000), D(995001)) == (D(-4999), False)
    assert risk.daily_limit(D(1000000), D(995000)) == (D(-5000), True)
    with pytest.raises(ValueError, match='DISTANCE_UNITS'):
        risk.affordable_distance(D(100), lots=0, multiplier=D(10), tick=D(1))


def test_one_lot_keeps_supplied_stop_or_rejects_before_selection():
    facts = minute(1, close='150').execution.facts
    args = dict(planned_entry=D(150), side='LONG', facts=facts, facts_known_at=START, decision_at=START,
                budget_known_at=START, slippage_ticks=1)
    stop = TechnicalStop('JM2605', '30m', 'LONG', D(140), START, START, 'known-chart-anchor')
    under = risk.review_one_lot_stop(stop=stop, **args)
    assert (under.approved_lots, under.stop, under.estimate) == (1, D(140), D(114))
    wide = risk.review_one_lot_stop(stop=replace(stop, price=D(120)), **dict(args, facts=replace(facts, multiplier=D(100))))
    assert (wide.status, wide.approved_lots, wide.stop, wide.estimate) == ('SKIP_STOP_COST_OVER_BUDGET', 0, D(120), D(3104))
    for bad in (None, replace(stop, confirmed_at=START + timedelta(seconds=1)), replace(stop, contract='JM2609'),
                replace(stop, frequency='15m'), replace(stop, side='SHORT')):
        assert risk.review_one_lot_stop(stop=bad, **args).status == 'WAIT_TECHNICAL_STOP'
    assert risk.review_one_lot_stop(stop=stop, **dict(args, facts_known_at=START + timedelta(seconds=1))).approved_lots == 0


def test_full_round_uses_net_and_fresh_signal_later_trading_day():
    assert risk.closed_round_net(side='SHORT', entry=D(100), exit=D(99), multiplier=D(10),
                                 open_fee=D(3), close_fee=D(9)) == (D(10), D(-2))
    assert risk.updated_streak(2, D(-2)) == 3
    assert risk.updated_streak(2, D(0)) == 0
    args = dict(pause_day=date(2026, 2, 4), day=date(2026, 2, 5), regime='TREND_DOWN', side='SHORT',
                pause_at=START, signal_at=START + timedelta(days=1), decision_at=START + timedelta(days=1),
                bars_after_signal=0, accepted_open=True, exit_reconciled=True)
    assert risk.resume_evidence(**args)
    for change in (dict(day=args['pause_day']), dict(regime='RANGE'), dict(side='LONG'),
                   dict(signal_at=START), dict(bars_after_signal=6), dict(accepted_open=False),
                   dict(exit_reconciled=False)):
        assert not risk.resume_evidence(**dict(args, **change))


def test_seen_local_receipt_recomputation_matches_deliverable():
    if not archive.LIBRARY.exists() or not archive.OUTPUT.exists():
        pytest.skip('local research archive missing')
    report = archive.replay()
    raw = json.dumps(report, ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    assert archive.OUTPUT.read_text() == raw
    assert {k: len(v['rounds']) for k, v in report['tapes'].items()} == {'JM2505': 5, 'JM2509': 7}
    assert all(x['rounds'][2]['streak_since_nonnegative'] == 3 and not x['day_limit_observed']
               for x in report['tapes'].values())
