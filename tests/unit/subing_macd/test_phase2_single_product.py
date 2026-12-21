from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_phase2_signal_study as study
from scripts.research import subing_phase2_signals as signals
from scripts.research import subing_phase2_single_product as single
from scripts.research.subing_phase2_replay_inputs import PreparedProduct


def account(day, *, opens, close, settlement='1000020'):
    return dict(status='COMPLETE', initial=D('1000000'), net_settlement=D(settlement)-D('1000000'),
                settlement_daily={str(day): D(settlement)}, completed_rounds={'rounds': len(close)},
                max_drawdown_in_minute_equity=D(20), opens=opens, closed_nets=close)


def test_pair_requires_exact_daily_settlement_and_counts_only_identical_open_legs():
    day = date(2024, 1, 2)
    at = datetime(2024, 1, 2, 1, 1, tzinfo=UTC)
    common = [('JM2405', 'LONG', at, D(100), 2)]
    left = account(day, opens={'same': common, 'price': common, 'left': common, 'open': common},
                   close={'same': D(7), 'price': D(11)})
    right = account(day, opens={'same': common, 'price': [('JM2405', 'LONG', at, D(101), 2)], 'open': common},
                    close={'same': D(3), 'price': D(8)}, settlement='1000010')
    diff = single.paired_effect(left, right, (day,))
    assert diff['status'] == 'DESCRIPTIVE_LOW_COUNT' and diff['net_settlement_delta'] == 10
    assert diff['mean_daily_return_delta'] == D('0.00001')
    p = diff['exact_open_comparison']
    assert p['exact_open_count'] == 2 and p['closed_on_both'] == 1 and p['matched_unclosed'] == 1
    assert p['closed_delta'] == 4 and p['candidate_open_only'] == 2 and p['reference_open_only'] == 1
    assert single.paired_effect(left, right, (day, date(2024, 1, 3)))['status'] == 'PAIR_DAILY_EQUITY_UNVERIFIED'


def test_short_input_qualification_keeps_every_registered_case_without_fake_replay(monkeypatch):
    day = date(2024, 1, 2)
    tape = study.Tape('jm', study.HISTORY, (), tuple({'frequency': frequency, 'status': 'VERIFIED'}
                                                    for frequency in signals.FREQUENCIES))
    prepared = PreparedProduct('jm', (), (), 'RANK1_1M_DATA_INSUFFICIENT', (), {day: 'JM2405'}, {})
    monkeypatch.setattr(single.engine, 'replay', lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError('replay')))
    result = single.evaluate_product(tape, prepared, {}, lambda _: None)
    assert len(result['cases']) == len(signals.FREQUENCIES)*len(signals.VARIANTS)*len(single.engine.COST_TIERS)
    assert len(result['pairs']) == len(signals.FREQUENCIES)*len(single.comparison_pairs())*len(single.engine.COST_TIERS)
    assert result['unique_executed_paths'] == 0
    keys = {(row['frequency'], row['variant']): row['status'] for row in result['cases']}
    assert keys['1d', 'E_FIXED_4'] == 'NO_HIGHER_FREQUENCY'
    assert keys['1d', 'G_ATR_Q25'] == 'SAMPLE_INSUFFICIENT'
    assert keys['1d', 'A'] == 'RANK1_1M_DATA_INSUFFICIENT'


def test_entry_tape_preserves_daily_frequency_for_first_next_session_execution():
    at = datetime(2024, 1, 2, 7, tzinfo=UTC)
    event = SimpleNamespace(observed_at=at, product='jm', event_id='e1', contract='JM2405', side='LONG',
                            factor_frame=SimpleNamespace(atr14=D(14)), confirmed_close=D(1890), frequency='1d')
    saved = single.entry_timeline((event,))[at]['jm']
    assert saved.frequency == '1d' and saved.atr == 14 and saved.at == at


def test_replays_only_unique_entry_exit_cost_paths_and_preserves_registered_rows(monkeypatch):
    day = date(2024, 1, 2)
    tape = study.Tape('jm', study.HISTORY, (), ({'frequency': '30m', 'status': 'VERIFIED'},))
    prepared = PreparedProduct('jm', (), (), 'VERIFIED', (), {day: 'JM2405'}, {'night': 'proved'})
    calls = []

    def replay(tapes, **kwargs):
        calls.append(kwargs)
        return dict(status='COMPLETE', interruption=None, entries=0, initial=D('1000000'),
                    fills=[], closed_rounds=[], daily={str(day): {'settlement_equity': D('1000000')}},
                    max_drawdown=D(0), max_margin=D(104), intraday_max_margin=D(101),
                    replay_version=single.engine.REPLAY_VERSION, remaining=[], pending=[], fees=D(0), slippage=D(0),
                    rejections={}, last_trusted_at=None)

    monkeypatch.setattr(single.engine, 'replay', replay)
    runs = []
    result = single.evaluate_product(tape, prepared, {}, runs.append)
    assert len(calls) == len(runs) == result['unique_executed_paths'] == 6
    assert all(kwargs['schedules'] == {'jm': {'night': 'proved'}} for kwargs in calls)
    by_variant = {r['variant']: r for r in result['cases'] if r['frequency'] == '30m' and r['cost'] == 'baseline'}
    assert by_variant['A']['run_id'] == by_variant['F_FIXED_4']['run_id']
    assert by_variant['A']['run_id'] != by_variant['G_FIXED_4']['run_id']
    assert by_variant['G_ATR_Q25']['status'] == 'SAMPLE_INSUFFICIENT'
    assert by_variant['A']['replay_version'] == single.comparison_policy()['replay_version']
    assert by_variant['A']['max_margin'] == 104 and by_variant['A']['intraday_max_margin'] == 101
    monkeypatch.setattr(single.engine, 'REPLAY_VERSION', 'other-replay')
    with pytest.raises(single.ResearchInputError, match='SINGLE_PRODUCT_REPLAY_VERSION_MISMATCH'):
        single.execution_summary(runs[0]['result'])
    other = []
    single.evaluate_product(tape, prepared, {}, other.append)
    assert {r['run_id'] for r in runs}.isdisjoint(r['run_id'] for r in other)
