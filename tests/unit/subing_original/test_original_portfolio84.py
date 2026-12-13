from copy import deepcopy

import pytest

from scripts.research import subing_original_portfolio84 as portfolio
from scripts.research import subing_original_shared84 as strict


@pytest.fixture(scope='module')
def frozen():
    market = strict.load_market()
    decisions = strict.build(market)
    return market, decisions


def test_all_physical_minutes_roll_forward_and_rebuild_zero_order_account(frozen):
    market, decisions = frozen
    result = portfolio.replay(market, decisions)
    assert result['commands'] == {'MinuteBatch': 1110}
    assert sum(sum(counts.values()) for counts in result['coverage'].values()) == 9810
    assert all(len(counts) == 15 for counts in result['coverage'].values())
    assert result['actions'] == {'DO_NOT_OPEN': 4, 'WAIT_EVIDENCE': 79}
    assert result['account_results'] == {'NO_ORIGINAL_ENTRY': 83}
    assert result['restart']['clocks'] == 555 and result['restart']['suffix_matches']
    for day in result['days'].values():
        assert day['cash'] == day['settlement_equity'] == '1000000'
        assert day['fills'] == day['positions'] == 0 and day['fees'] == day['margin'] == '0'
        assert len(day['final_marks']) == 15
    assert result['e8'] == 'NO_AUTONOMOUS_SHARED_EXECUTION_PROVEN'


def test_all_crosses_need_strict_current_and_previous_market_source(frozen):
    market, decisions = frozen
    crosses = portfolio.independent_crosses(market)
    rows = deepcopy(decisions['rows'])
    with pytest.raises(ValueError, match='OMITTED_CROSS'):
        portfolio.bind_signals(rows[1:], crosses)
    rows[0]['confirmed_at'] = rows[0]['bar_end']
    with pytest.raises(ValueError, match='SIGNAL_CLOCK_OR_IDENTITY'):
        portfolio.bind_signals(rows, crosses)
    rows[0] = decisions['rows'][0] | {'previous_source': 'wrong'}
    with pytest.raises(ValueError, match='INDICATOR_PREFIX_SOURCE'):
        portfolio.bind_signals(rows, crosses)


def test_old_night_first_completed_line_cannot_bypass_p17(frozen):
    market, decisions = frozen
    row = next(r for r in decisions['rows'] if r['event_id'] == 'jm:JM2605:15m:2026-02-03T13:15:00+00:00')
    assert row['reason'] == 'A24_SIGNED_GEOMETRY_UNPROVEN'
    assert row['range_reason'] == 'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'
    candidate = row | {'action': 'OPEN_LONG'}
    assert portfolio.open_gate(None, candidate, None)['result'] == 'P17_NOT_PROVEN'
    with pytest.raises(ValueError, match='P17_REPLAY'):
        portfolio.bind_ranges(market, portfolio.previous._calendar(market),
                              [row | {'range_reason': 'P17_RANGE_EXIT_CONFIRMED'}])
