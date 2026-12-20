from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitObligation, ExitState
from guiyi_quant.subing_original.holding import JM_LONG_15M_HANDOVER, HoldingPeriod
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import JM_SCOPE, SequenceFact, StandingEvidence, evaluate_period_sequence
from scripts.research import subing_original_period_sequence as witness


DAY = date(2026, 1, 5)
PRIOR = date(2026, 1, 2)
AT = datetime(2026, 1, 5, 2, 0, tzinfo=UTC)
UPDATE = AT + timedelta(microseconds=1)
STALE = datetime(2026, 1, 2, 7, 0, tzinfo=UTC)
FLAT = DecisionState('jm', 'JM2605')


def fact(freq, role, side='LONG', *, at=AT, day=DAY, known=None, identity=None):
    source = identity or f'given:{freq}:{at.isoformat()}:{role}'
    return SequenceFact(PeriodFact('jm', 'JM2605', freq, at, known or at+timedelta(microseconds=1),
                                   source, side, role), day)


def review(*facts, state=FLAT, scope=JM_SCOPE, as_of=UPDATE, **kwargs):
    return evaluate_period_sequence(state, facts, as_of=as_of, trading_day=DAY,
                                    prior_trading_day=PRIOR, scope=scope, **kwargs)


def held(evidence=JM_LONG_15M_HANDOVER, exit=None):
    earlier = AT - timedelta(hours=1)
    period = HoldingPeriod('15m', '30m', earlier, evidence)
    risk = ExitState('given-position', 'jm', 'JM2605', 'LONG', '30m', earlier, pending=exit)
    return replace(FLAT, quantity=4, period=period, exit_state=risk)


def test_reviewed_course_pair_rejects_only_actual_direction_facts():
    local = fact('5m', 'INDEPENDENT_ENTRY')
    short = fact('15m', 'REVIEWED_DIRECTION', 'SHORT')
    long = fact('5m', 'REVIEWED_DIRECTION')
    result = review(local, long, short, scope='COURSE_5M_15M_RESONANCE')
    assert result.entry.status == 'NO_NEW_ENTRY'
    assert result.entry.reasons == ('COURSE_5M_15M_DIRECTIONS_CONFLICT',)
    result = review(local, long, fact('15m', 'EMA_SIDE', 'SHORT'), scope='COURSE_5M_15M_RESONANCE')
    assert result.entry.status == 'WAIT_EVIDENCE'


def test_raw_crosses_never_supply_an_independent_entry_or_choose_a_period():
    local = fact('15m', 'MACD_CROSS')
    same = review(local, fact('30m', 'MACD_CROSS'))
    assert same.entry.status == 'WAIT_EVIDENCE' and same.entry.entry_for_review is None
    assert 'CO_COMPLETED_CROSS_SAME_SIDE' in same.conflicts
    two = review(local, fact('30m', 'MACD_CROSS', 'SHORT'))
    assert 'CO_COMPLETED_CROSS_OPPOSITE_SIDES' in two.conflicts
    assert len(two.crosses) == 2 and 'MACD_CROSS_WITHOUT_INDEPENDENT_ENTRY' in two.conflicts
    both = review(fact('15m', 'INDEPENDENT_ENTRY'), fact('30m', 'INDEPENDENT_ENTRY', 'SHORT'))
    assert both.entry.status == 'WAIT_EVIDENCE' and both.entry.entry_for_review is None
    assert 'INDEPENDENT_ENTRY_OPPOSITE_SIDES' in both.conflicts
    same_side_entries = review(fact('15m', 'INDEPENDENT_ENTRY'), fact('60m', 'INDEPENDENT_ENTRY'))
    assert same_side_entries.entry.status == 'WAIT_EVIDENCE'
    assert 'INDEPENDENT_ENTRY_SAME_SIDE' in same_side_entries.conflicts


def test_strict_prior_uses_prior_trading_day_and_never_same_close_or_late_release():
    current = fact('15m', 'INDEPENDENT_ENTRY')
    early = fact('30m', 'EMA_SIDE', 'SHORT', at=AT-timedelta(minutes=30))
    same = fact('30m', 'EMA_SIDE', 'LONG')
    late = fact('60m', 'EMA_SIDE', 'LONG', at=AT-timedelta(hours=1), known=AT)
    yesterday = fact('1d', 'EMA_SIDE', 'LONG', at=STALE, day=PRIOR)
    r = review(current, early, same, late, yesterday,
               prior_endpoints=((AT, '30m', early.fact.bar_end), (AT, '60m', late.fact.bar_end)))
    checks = {c.frequency: c for c in r.comparisons}
    assert checks['30m'].prior == early.fact and checks['30m'].co_completed == (same.fact,)
    assert checks['30m'].relation == 'OPPOSES' and checks['60m'].prior is None
    assert checks['1d'].prior == yesterday.fact
    assert r.entry.status == 'WAIT_EVIDENCE'
    wrong_day = replace(yesterday, trading_day=date(2025, 12, 31))
    assert review(current, wrong_day).entry.reasons[-1] == 'JM_PRIOR_TRADING_DAY_DIRECTION_UNPROVEN'


def test_incompatible_reviewed_and_ema_background_preserves_both_sources():
    current = fact('15m', 'INDEPENDENT_ENTRY')
    daily = fact('1d', 'EMA_SIDE', at=STALE, day=PRIOR)
    elif_ema = fact('30m', 'EMA_SIDE', at=AT-timedelta(minutes=30))
    reviewed = fact('30m', 'REVIEWED_DIRECTION', 'SHORT', at=AT-timedelta(minutes=30))
    result = review(current, daily, elif_ema, reviewed,
                    prior_endpoints=((AT, '30m', elif_ema.fact.bar_end),))
    check = next(c for c in result.comparisons if c.frequency == '30m')
    assert check.prior is None
    assert set(check.disagreed_sources) == {elif_ema.fact, reviewed.fact}
    assert result.entry.status == 'WAIT_EVIDENCE'
    assert 'REVIEWED_DIRECTION_AND_EMA_SIDE_DISAGREE' in result.conflicts


def test_jm_weak_daily_uses_only_timely_explicit_standing_evidence():
    current = fact('15m', 'INDEPENDENT_ENTRY')
    weak = fact('1d', 'EMA_SIDE', 'SHORT', at=STALE, day=PRIOR)
    standing = StandingEvidence('jm', 'JM2605', '15m', AT, UPDATE, 'review-proof', 'ESTABLISHED_ABOVE_RISING_EMA')
    assert review(current, weak).entry.reasons[-1] == 'JM_WEAK_DAILY_REQUIRES_INDEPENDENT_STANDING_EVIDENCE'
    result = review(current, weak, standing=standing)
    assert result.entry.status == 'RECHECK_ENTRY' and result.entry.entry_for_review == current.fact
    assert result.entry.exit_obligation is None
    just = replace(standing, finding='JUST_RECLAIMED')
    assert review(current, weak, standing=just).entry.reasons[-1] == 'JM_JUST_RECLAIMED_WAIT_FOR_CONFIRMATION'
    for invalid in (replace(standing, confirmed_at=UPDATE+timedelta(days=1)),
                    replace(standing, contract='JM2701'), replace(standing, frequency='30m'),
                    replace(standing, source_identity=current.fact.source_identity)):
        assert review(current, weak, standing=invalid).entry.status == 'WAIT_EVIDENCE'


def test_handover_warning_preserves_basis_and_known_exit_even_with_other_signals():
    lower = fact('15m', 'MACD_CROSS', 'SHORT')
    opp = fact('15m', 'INDEPENDENT_ENTRY', 'SHORT')
    protect = fact('30m', 'EXIT_ONLY')
    r = review(lower, opp, state=held())
    assert (r.entry_frequency, r.active_frequency) == ('15m', '30m')
    assert r.management == 'LOWER_PERIOD_WARNING_ONLY' and r.lower_period_warnings == (lower.fact,)
    assert r.entry.status == 'NO_NEW_ENTRY' and r.entry.exit_obligation is None
    assert review(lower, state=held(evidence='unverified')).lower_period_warnings == ()
    assert review(lower, protect, state=held()).management == 'ACTIVE_BASIS_PROTECTION_FOR_REVIEW'
    exit = ExitObligation('given-clear', 'given-position', 'JM2605', 'CLEAR', 4, 4, UPDATE, ('reason',), ('proof',))
    r = review(lower, opp, protect, state=held(exit=exit))
    assert r.management == 'PRESERVE_EXIT_UNTIL_FILL' and r.entry.exit_obligation is exit
    flat = review(protect)
    assert flat.entry.status == 'NO_NEW_ENTRY'
    assert flat.entry.reasons == ('PROTECTION_IS_NOT_AN_INDEPENDENT_REVERSAL_ENTRY',)


def test_duplicate_is_idempotent_and_prior_signal_never_reopens():
    entry = fact('15m', 'INDEPENDENT_ENTRY')
    day = fact('1d', 'EMA_SIDE', at=STALE, day=PRIOR)
    fresh = review(entry, day, entry)
    assert fresh.entry.status == 'RECHECK_ENTRY' and fresh.repeated_observations == 1
    old = review(entry, day, state=replace(FLAT, as_of=UPDATE), as_of=UPDATE+timedelta(minutes=1))
    assert old.entry.status == 'WAIT_EVIDENCE' and old.entry.entry_for_review is None
    incomplete = replace(entry, fact=replace(entry.fact, completed=False))
    next_time = replace(entry, fact=replace(entry.fact, confirmed_at=UPDATE+timedelta(minutes=1)))
    assert review(incomplete, day, next_time).entry.status == 'WAIT_EVIDENCE'
    with pytest.raises(ValueError, match='FACT_CONFLICT'):
        review(entry, replace(entry, fact=replace(entry.fact, side='SHORT')))
    different = replace(entry, fact=replace(entry.fact, contract='JM2701'))
    with pytest.raises(ValueError, match='FACT_IDENTITY'):
        review(different)


@pytest.mark.skipif(not (witness.previous.ROOT / 'report.json').is_file(), reason='Open training archive unavailable')
def test_real_window_replays_observations_without_new_orders():
    report = witness.replay()
    assert report['covered_bars'] == {'15m': 981, '30m': 512, '60m': 299, '1d': 43}
    assert (str(report['since']), str(report['through'])) == ('2025-12-05', '2026-02-05')
    assert sum(report['raw_cross_counts'].values()) == 138
    assert report['conflict_group_counts']['CO_COMPLETED_CROSS_SAME_SIDE'] == 5
    assert report['conflict_group_counts']['CO_COMPLETED_CROSS_OPPOSITE_SIDES'] == 0
    assert report['reviewed_candidate_counts']['OPEN'] == 11
    assert report['management_counts']['PRESERVE_EXIT_UNTIL_FILL'] == 13
    assert report['lower_warning_count'] == 1
    one = next(row for row in report['trace'] if row['period_after_recorded_handover'])
    assert one['review']['active_frequency'] == '15m'
    assert one['period_after_recorded_handover']['active_frequency'] == '30m'


def test_stale_upper_bar_does_not_replace_a_missing_session_predecessor():
    signal = fact('15m', 'INDEPENDENT_ENTRY')
    daily = fact('1d', 'EMA_SIDE', at=STALE, day=PRIOR)
    stale = fact('30m', 'EMA_SIDE', 'SHORT', at=STALE, day=PRIOR)
    newer_missing = AT-timedelta(minutes=30)
    result = review(signal, daily, stale, prior_endpoints=((AT, '30m', newer_missing),))
    thirty = next(c for c in result.comparisons if c.frequency == '30m')
    assert thirty.relation == 'UNPROVEN' and thirty.prior is None
    assert 'STRICT_PRIOR_UPPER_SIDE_OPPOSES' not in result.conflicts
    assert result.entry.status == 'RECHECK_ENTRY'  # Daily support, no inferred multi-period veto.
