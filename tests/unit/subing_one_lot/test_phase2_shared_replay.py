from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionFacts, StrategyBar
from scripts.research.subing_phase2_exits import ExitFrame, choose_exit
from scripts.research.subing_phase2_replay import COST_TIERS, Entry, Minute, SharedReplay, Terms, replay
from scripts.research.subing_phase2_shared_study import reconcile


OPEN = datetime(2023, 1, 3, 1, tzinfo=UTC)


def minute(product, contract, offset, close_at, *, cutoff=OPEN, mark=100, settle=100,
           max_qty=10, previous=100, ratio='0.1', multiplier=10, fee=0, rank1=True):
    at = cutoff + timedelta(minutes=offset)
    ending = cutoff + timedelta(minutes=close_at)
    day = at.date()
    b = StrategyBar(product, contract, '1m', at, day, D(mark), D(mark + 4), D(mark - 4), D(mark),
                    D(10), None, f'{contract}:at:{at}', at, session_open_at=cutoff, session_close_at=ending)
    costs = FeeSchedule(D(0), D(fee), D(0), D(fee), D(0), D(fee), 'fixture')
    facts = ExecutionFacts(contract, day, D(1), D(multiplier), D(previous), D(ratio), D(ratio),
                           D(100000), D(1), costs, f'fixture:{contract}:{day}')
    return Minute(b, Terms(facts, D(settle), 1, max_qty, 'fixture'), rank1)


def setup_entry(m, *, frequency='30m'):
    p, c, stamp = m.bar.product, m.bar.physical_contract, m.at
    return {p: Entry(f'{c}:{stamp}', c, 'LONG', stamp, D(10), m.bar.close, frequency)}


def test_settles_only_at_latest_daily_session_mark_with_asynchronous_closes():
    jm = [minute('jm', 'JM2305', i, 3, settle=108) for i in (1, 2, 3)]
    rb = [minute('rb', 'RB2305', i, 4, settle=109) for i in (1, 2, 3, 4)]
    schedule = {p: {str(row[-1].bar.trading_day): {'day_end': row[-1].at.isoformat()}}
                for p, row in (('jm', jm), ('rb', rb))}
    account = SharedReplay(('jm', 'rb'), COST_TIERS[0], choose_exit, frozenset(), schedule)
    account.step(jm[0].at, (jm[0], rb[0]), setup_entry(jm[0]) | setup_entry(rb[0]), {}, set())
    account.step(jm[1].at, (jm[1], rb[1]), {}, {}, set())
    account.step(jm[2].at, (jm[2], rb[2]), {}, {}, set())
    assert account.cash == D(1000000)
    assert account.equity() == D(999960)
    assert not account.settlements
    account.step(rb[-1].at, (rb[-1],), {}, {}, set())
    account.settle_day()
    result = account.result()
    assert result['equity'] == result['cash'] == D(1000300)
    assert result['intraday_max_margin'] == D(400)
    assert result['max_margin'] == D(434)
    assert result['max_margin'] == result['daily']['2023-01-03']['margin']
    assert [(item['contract'], item['session_end'], item['valuation_at']) for item in result['settlements']] == [
        ('JM2305', jm[-1].at, rb[-1].at), ('RB2305', rb[-1].at, rb[-1].at),
    ]
    assert reconcile(result)['end_equity_matches_settled_cash'] is True
    with pytest.raises(ValueError, match='SHARED_MARGIN_PEAK_RECONCILIATION_FAILED'):
        reconcile(dict(result, max_margin=D(400)))
    account.interrupt(rb[-1].at, 'rb', 'VALUATION_OR_EXIT_UNVERIFIED')
    interrupted = account.result()
    assert interrupted['net'] is None and interrupted['max_margin'] == D(434)
    assert reconcile(interrupted)['end_equity_matches_settled_cash'] is None


def test_lower_settlement_does_not_erase_intraday_margin_peak():
    bars = [minute('jm', 'JM2305', i, 3, mark=103, settle=99) for i in (1, 2, 3)]
    result = replay((bars,), products=('jm',), entries={bars[0].at: setup_entry(bars[0])},
                    frames={}, outgoing_covered=set(), tier=COST_TIERS[0], choose_exit=choose_exit, enabled=frozenset())
    assert result['max_margin'] == result['intraday_max_margin'] == D(206)
    assert result['daily']['2023-01-03']['margin'] == D(200)
    assert reconcile(result)['end_equity_matches_settled_cash']


def test_shared_margin_decides_same_time_opening_in_fixed_product_order():
    params = dict(previous=20000, ratio='0.1', multiplier=100)
    jm = tuple(minute('jm', 'JM2305', i, 2, **params) for i in (1, 2))
    rb = tuple(minute('rb', 'RB2305', i, 2, **params) for i in (1, 2))
    result = replay((rb, jm), products=('jm', 'rb'), entries={jm[0].at: setup_entry(jm[0]) | setup_entry(rb[0])},
                    frames={}, outgoing_covered=set(), tier=COST_TIERS[0], choose_exit=choose_exit, enabled=frozenset())
    assert result['competing_open_batches'] == 1
    assert result['competing_open_orders'] == 2
    assert [fill['product'] for fill in result['fills']] == ['jm']
    assert result['rejections'] == {'PORTFOLIO_MARGIN_LIMIT': 1}


def test_unknown_order_max_is_observed_for_intents_and_does_not_remove_product():
    jm = tuple(minute('jm', 'JM2305', i, 2) for i in (1, 2))
    rb = tuple(minute('rb', 'RB2305', i, 2, max_qty=None) for i in (1, 2))
    result = replay((jm, rb), products=('jm', 'rb'), entries={jm[0].at: setup_entry(jm[0]) | setup_entry(rb[0])},
                    frames={}, outgoing_covered=set(), tier=COST_TIERS[0], choose_exit=choose_exit, enabled=frozenset())
    assert result['status'] == 'COMPLETE'
    assert tuple(result['products']) == ('jm', 'rb')
    assert [fill['product'] for fill in result['fills']] == ['jm']
    assert result['product_rejections'] == [dict(product='rb', reason='ORDER_BOUNDS_UNPROVEN', count=1)]


def test_held_rollover_without_old_minutes_keeps_obligation_without_full_window_net():
    old = tuple(minute('jm', 'JM2305', i, 2) for i in (1, 2))
    new = tuple(minute('jm', 'JM2309', i, 2, cutoff=OPEN + timedelta(days=1)) for i in (1, 2))
    result = replay((old + new,), products=('jm',), entries={old[0].at: setup_entry(old[0])},
                    frames={}, outgoing_covered=set(), tier=COST_TIERS[0], choose_exit=choose_exit, enabled=frozenset())
    assert result['status'] == 'VALUATION_OR_EXIT_UNVERIFIED'
    assert result['interruption']['reason'] == 'OUTGOING_PHYSICAL_1M_UNAVAILABLE'
    assert result['last_trusted_at'] == old[-1].at and result['net'] is None
    assert result['pending'][0]['contract'] == 'JM2305' and result['pending'][0]['action'] == 'CLEAR'
    assert len(result['fills']) == 1


def test_rollover_exit_executes_only_on_strictly_later_old_contract_minute():
    old = tuple(minute('jm', 'JM2305', i, 2) for i in (1, 2))
    next_open = OPEN + timedelta(days=1)
    new = tuple(minute('jm', 'JM2309', i, 2, cutoff=next_open, mark=200) for i in (1, 2))
    outgoing = tuple(minute('jm', 'JM2305', i, 2, cutoff=next_open, rank1=False) for i in (1, 2))
    result = replay((old + new, outgoing), products=('jm',), entries={old[0].at: setup_entry(old[0])},
                    frames={}, outgoing_covered={('JM2305', new[0].at.date())}, tier=COST_TIERS[0],
                    choose_exit=choose_exit, enabled=frozenset())
    assert result['status'] == 'COMPLETE'
    assert [(fill['action'], fill['contract']) for fill in result['fills']] == [('OPEN', 'JM2305'), ('CLEAR', 'JM2305')]
    assert result['fills'][1]['decision_at'] == new[0].at
    assert result['fills'][1]['fill_at'] == outgoing[1].at
    assert result['fills'][1]['price'] == D(99)


def test_daily_next_official_open_and_intraday_order_expiry():
    day = minute('jm', 'JM2305', 1, 1)
    following = OPEN + timedelta(days=1)
    second = minute('jm', 'JM2305', 1, 1, cutoff=following)
    schedule = {'jm': {str(day.at.date()): dict(day_end=day.at.isoformat(), next_open=following.isoformat()),
                       str(second.at.date()): dict(day_end=second.at.isoformat())}}
    kwargs = dict(products=('jm',), frames={}, outgoing_covered=set(), tier=COST_TIERS[0],
                  choose_exit=choose_exit, enabled=frozenset(), schedules=schedule)
    result = replay(((day, second),), entries={day.at: setup_entry(day, frequency='1d')}, **kwargs)
    assert result['fills'][0]['fill_at'] == second.at
    ordinary = replay(((day, second),), entries={day.at: setup_entry(day)}, **kwargs)
    assert not ordinary['fills'] and ordinary['rejections'] == {'SESSION_ENTRY_EXPIRED': 1}


def test_slippage_fee_stress_and_exact_one_lot_partial_reduction():
    rows = tuple(minute('jm', 'JM2305', i, 4, mark=(95 if i == 3 else 100), fee=2) for i in range(1, 5))
    frame = ExitFrame('JM2305', rows[2].at, rows[2].at, rows[2].bar.close, previous_high=D(105), previous_low=D(98))
    kwargs = dict(products=('jm',), entries={rows[0].at: setup_entry(rows[0])}, frames={frame.confirmed_at: {'JM2305': frame}},
                  outgoing_covered=set(), choose_exit=choose_exit, enabled=frozenset({'PREVIOUS_BAR'}))
    results = [replay((rows,), tier=tier, **kwargs) for tier in COST_TIERS]
    assert [result['fees'] for result in results] == [D(6), D(9), D(12)]
    assert [result['slippage'] for result in results] == [D(30), D(60), D(90)]
    assert all([fill['quantity'] for fill in result['fills']] == [2, 1] for result in results)
    assert all(result['remaining'][0]['quantity'] == 1 for result in results)
    assert all(reconcile(result)['end_equity_matches_settled_cash'] for result in results)


def test_late_intraday_expiry_preserves_pending_until_actual_later_minute():
    day = minute('jm', 'JM2305', 1, 1)
    moved_end = OPEN + timedelta(hours=1)
    later = minute('jm', 'JM2305', 1, 1, cutoff=moved_end)
    first = replace(day, bar=replace(day.bar, session_close_at=later.at))
    result = replay(((first, later),), products=('jm',), entries={first.at: setup_entry(first)}, frames={},
                    outgoing_covered=set(), tier=COST_TIERS[0], choose_exit=choose_exit, enabled=frozenset())
    assert result['transitions'][0]['at'] == later.at
    assert result['rejections'] == {'SESSION_ENTRY_EXPIRED': 1}
