from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute

import pytest

from scripts.research import subing_adaptive_account47 as a


def minute(contract, rate, rank1=True):
    at = datetime(2023, 4, 14, 1, 1, tzinfo=timezone.utc)
    fee = FeeSchedule(rate, D(0), rate, D(0), rate*3, D(0), 'fees')
    facts = ExecutionFacts(contract, at.date(), D('0.5'), D(60), D(100), D('0.1'), D('0.1'),
                           D(120), D(80), fee, 'terms')
    bar = StrategyBar('jm', contract, '1m', at, at.date(), D(100), D(101), D('99.5'), D(100), D(10),
                      None, 'source', at, session_open_at=at-timedelta(minutes=1),
                      session_close_at=at+timedelta(minutes=14))
    return ExecutionMinute(ExecutionBar(bar, facts), at, at-timedelta(hours=1), rank1, 1, 50)


def test_two_physical_legs_at_same_minute_keep_distinct_terms():
    first, second = minute('JM2309', D('.0001')), minute('JM2305', D('.0002'), False)
    new, old = a.costed([first, second], D('1.5'))
    assert new.active_rank1 and not old.active_rank1
    assert old.execution.facts.fees.close_today_rate == D('.0009')
    assert new.execution.facts.fees.close_today_rate == D('.00045')
    assert old.execution.bar == second.execution.bar
    with pytest.raises(ValueError, match='SCHEDULE_DRIFT'):
        list(a.costed([first, second, minute('JM2309', D('.001'))], D(1)))


@pytest.mark.skipif(not (a.inputs.OUTPUT/'jm'/f'{a.TERMS}.json').exists(), reason='Offline local JM snapshot required')
def test_q1_ledger_restore_after_fee_and_budget_recheck():
    data = a.inputs.read_jm(a.TERMS)
    replay = a.Replay(dict(window='2024q1'), data, 'base', 'budget48', require_p9_handover=True).drive()
    proof = a.audit(replay)
    assert len(proof['daily']) == 58 and proof['minute_count'] == 19770
    assert (len(proof['attempts']), len(proof['closed']), proof['settled_net']) == (17, 2, D('-4408.416'))
    assert [item['estimated_loss'] for item in proof['budget_checks']] == [D('4844.1'), D('4363.884'), D('5198.376')]
    assert proof['budget_checks'][-1]['reason'] == 'P48_FILL_RISK_EXCEEDS_BUDGET'
    replay.book.fills[-1] = replace(replay.book.fills[-1], gross=D(123))
    with pytest.raises(ValueError, match='LEDGER_REPLAY'):
        a.audit(replay)
