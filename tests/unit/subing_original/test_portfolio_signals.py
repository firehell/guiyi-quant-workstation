from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json

import pytest

from guiyi_quant.subing_original.entry import EntryObservation
from guiyi_quant.subing_original_feature_review_v2 import ChartScope
from guiyi_quant.subing_original_learned_entry import fit_entry_model
from guiyi_quant import subing_original_portfolio_signals as signals
from scripts.research import subing_original_portfolio_signals as study


AT = datetime.fromisoformat('2023-11-08T10:00:00+08:00')
DAY = date(2023, 11, 8)


def event(product='jm', contract='JM2401', *, side='SHORT', time=AT):
    prefix = time - timedelta(minutes=30)
    scope = ChartScope(product, '30m', side)
    event_id = f'{product}:{contract}:30m:{time.isoformat()}'
    death = side == 'SHORT'
    o = EntryObservation(
        product, contract, '30m', DAY, time, time, event_id,
        cross='DEATH' if death else 'GOLDEN', dif=D(1 if death else 3), dea=D(2),
        previous_dif=D(3 if death else 1), previous_dea=D(2),
        previous_bar_end=prefix, previous_confirmed_at=prefix, previous_source_identity=f'{event_id}:previous',
        volume=D(100), previous_volume=D(50), close=D(120), ema21=D(122),
    )
    return signals.CrossEvent(event_id, scope, contract, DAY, time, o, D(2), D(2))


def test_actual_classifiers_and_no_account_ranking(monkeypatch):
    called = []
    strict = []
    learned = signals.evaluate_learned_entry
    short = signals.evaluate_short_entry

    def learned_spy(model, facts, **kwargs):
        called.append((facts, kwargs))
        return learned(model, facts, **kwargs)

    def short_spy(observation, **kwargs):
        strict.append((observation, kwargs))
        return short(observation, **kwargs)

    monkeypatch.setattr(signals, 'evaluate_learned_entry', learned_spy)
    monkeypatch.setattr(signals, 'evaluate_short_entry', short_spy)
    inputs = event(), event('rb', 'RB2401', side='LONG'), event('sa', 'SA401')
    model = fit_entry_model(())
    report = signals.evaluate_same_clock(model, inputs)
    assert len(called) == 3 and len(strict) == 2
    assert all(kwargs == {'as_of': AT} for _, kwargs in [*called, *strict])
    assert sorted(row.event_id for row in report.events) == [row.event_id for row in report.events]
    assert report.ranking_status == 'NOT_REACHED' and report.ranking_reason == 'NO_AUTONOMOUS_ENTRY_INTENTS_TO_RANK'
    assert all(row.account_reason == 'SCOPE_NOT_REVIEWED' and row.learned.intent is None for row in report.events)
    assert signals.evaluate_same_clock(model, inputs[::-1]) == report


def test_mixed_clocks_duplicates_and_nonphysical_codes_fail_closed():
    model = fit_entry_model(())
    raw = event()
    with pytest.raises(ValueError, match='SAME_CLOCK_IDENTITY'):
        signals.evaluate_same_clock(model, (raw, event('rb', 'RB2401', time=AT + timedelta(minutes=30))))
    with pytest.raises(ValueError, match='SAME_CLOCK_IDENTITY'):
        signals.evaluate_same_clock(model, (raw, raw))
    with pytest.raises(ValueError, match='EVENT_IDENTITY'):
        signals.evaluate_cross(model, event('jm', 'KQ.m@DCE.JM'))


def test_future_predecessor_or_changed_archived_cross_fail_closed():
    model = fit_entry_model(())
    raw = event()
    with pytest.raises(ValueError, match='MARKET_INPUT_IDENTITY'):
        signals.evaluate_cross(model, replace(raw, observation=replace(raw.observation, previous_confirmed_at=AT)))
    with pytest.raises(ValueError, match='COMPLETED_CROSS_DRIFT'):
        signals.evaluate_cross(model, replace(raw, archived_height=D(3)))


def test_missing_market_facts_leave_explicit_abstention():
    raw = replace(event(), observation=None, input_gaps=('ADJACENT_CROSS_PREFIX_UNPROVEN',))
    result = signals.evaluate_cross(fit_entry_model(()), raw)
    assert result.learned.reasons == ('COMPLETED_CROSS_UNAVAILABLE',)
    assert result.account_reason == 'COMPLETED_PHYSICAL_CROSS_UNPROVEN'
    assert result.strict_short is None and result.input_gaps == raw.input_gaps


def test_market_seal_cannot_supply_its_own_identity(tmp_path):
    (tmp_path / study.SEAL_FILE).write_text(json.dumps({'archive_sha256': '0' * 64}))
    with pytest.raises(ValueError, match='MARKET_IDENTITY'):
        study.load(tmp_path)


@pytest.mark.skipif(not (study.OUTPUT / study.SEAL_FILE).is_file(), reason='Opened first-fold market capture required')
def test_all_opened_events_run_with_unchanged_source_and_day_scope():
    report = study.replay(expected_market_sha256='4c24bd49f9919c1e685f67ff162d6d7f3486ce8e6dafe26e9ef588cccfbdf4e6')
    total = report['summary']
    assert (total['events'], total['groups'], total['same_clock_batches']) == (4692, 90, 2315)
    assert total['learned_statuses'] == {'WAIT_EVIDENCE': 4692}
    assert total['account_reasons'] == {'SCOPE_NOT_REVIEWED': 4427, 'SIGNED_NEAR_OR_FAR_BRACKET_UNPROVEN': 265}
    assert total['strict_short'] == {'WAIT_EVIDENCE': 265}
    assert not total['account_ranking_invocations'] and not total['account_orders']
    witness = report['account_preconditions']['shared_witness']
    assert not witness['intersection_with_2023_signals']
    assert witness['trading_days'] == ['2026-02-04', '2026-02-05'] and witness['minutes'] == 9810
    same = witness['intersection_with_opened_original_jm_training']
    assert same['covered_products'] == ['jm'] and same['minute_intersection']['unequal_ohlcv_minutes'] == 0


@pytest.mark.skipif(not (study.OUTPUT / study.SEAL_FILE).is_file(), reason='Opened first-fold market capture required')
def test_moved_predecessor_cannot_keep_its_old_source_identity():
    data, _ = study.load()
    event = next(row for row in data['events'] if row['product'] == 'jm' and row['frequency'] == '30m')
    shifted = {**event['previous']}
    for key in ('bar_end', 'confirmed_at'):
        shifted[key] = (datetime.fromisoformat(shifted[key]) - timedelta(minutes=30)).isoformat()
    with pytest.raises(ValueError, match='PHYSICAL_OWNER_UNPROVEN'):
        study._verify_rank1({**event, 'previous': shifted}, data['source_evidence'])
    fake_day = str(date.fromisoformat(event['trading_day']) + timedelta(days=1))
    with pytest.raises(ValueError, match='PHYSICAL_OR_DATE'):
        study._cross_event({**event, 'trading_day': fake_day})
