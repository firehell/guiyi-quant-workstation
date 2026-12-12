from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_boundary import SCOPE, chart_key, evaluate_boundary
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from guiyi_quant.subing_original_learned_entry import EntryFactors, ReviewedEntryExample, ReviewedVolumeAction
from scripts.research import subing_original_boundary as audit


AT = datetime(2026, 1, 30, 13, 30, tzinfo=UTC)


def factors(*, height='1.2', minutes=0, price='1300', volume='900', scope=SCOPE, regime='SUPPORTIVE_LOCAL_RISING'):
    at = AT + timedelta(minutes=minutes)
    cross = CrossChartFacts(scope, 'JM2605', at, at, f'source:{at.isoformat()}', f'previous:{at.isoformat()}',
                            D(height), D(price), D(height)/D(price), D(volume)/1000, 'LOWER', D(10))
    return EntryFactors(cross, str(at.date()), D(volume), D(1000), 'SUPPORTIVE', 'ESTABLISHED', regime)


def example(market, *, label='NEAR', votes=()):
    return ReviewedEntryExample(market, f'review:{market.cross.bar_end}', label, tuple(
        ReviewedVolumeAction(D(quantity), hypothetical, action) for quantity, hypothetical, action in votes
    ))


def infer(target, *donors, **mode):
    return evaluate_boundary(target, donors, as_of=AT, **mode)


def test_entire_chart_and_time_zone_alias_are_excluded_from_all_votes():
    target = factors(volume='990')
    alias_clock = AT.astimezone(timezone(timedelta(hours=8)))
    alias = replace(target, cross=replace(target.cross, bar_end=alias_clock, confirmed_at=alias_clock,
                                         signal_source='another-export:target'))
    labels = (example(target, votes=[('990', False, 'OPEN'), ('970', True, 'OBSERVE')]),
              example(alias, votes=[('950', True, 'OBSERVE'), ('1000', True, 'OPEN')]))
    donors = (example(factors(height='2', minutes=-15), votes=[('990', True, 'OPEN')]),
              example(factors(height='3', minutes=-30), votes=[('970', True, 'OBSERVE')]))
    for quantity in (None, D(970), D(990), D(1000)):
        without = infer(target, *donors, counterfactual_volume=quantity)
        with_aliases = infer(target, *donors, *labels, counterfactual_volume=quantity)
        assert with_aliases == without and without.status == 'WAIT_EVIDENCE'
        assert without.candidates_in_scope == 2 and without.intent is None


def test_duplicate_donors_are_one_independent_chart_even_with_multiple_quantities():
    target = factors(volume='890')
    evidence = factors(height='2', minutes=-30)
    a = example(evidence, votes=[('910', True, 'OBSERVE')])
    b = example(evidence, votes=[('970', True, 'OBSERVE')])
    good = example(factors(height='3', minutes=-15))
    result = infer(target, a, b, good)
    assert result.geometry == 'NEAR' and result.volume_probe == 'UNCONFIRMED'
    assert {v.chart for v in result.volume_witnesses} == {chart_key(evidence)}


def test_signed_points_and_relative_distance_cannot_be_substituted():
    target = factors(height='2', price='1000')
    one = example(factors(height='3', minutes=-15, price='1300'))
    incompatible_scale = example(factors(height='4', minutes=-30, price='4000'))
    wrong_sign = example(factors(height='-5', minutes=-60, price='1000'))
    wrong_period = example(factors(height='8', minutes=-45, scope=ChartScope('jm', '30m', 'LONG')))
    r = infer(target, one, incompatible_scale, wrong_sign, wrong_period)
    assert r.geometry == 'UNCONFIRMED' and r.near_witnesses == (chart_key(one.factors),)
    agree = example(factors(height='3.2', minutes=-20, price='1300'))
    assert infer(target, one, agree).geometry == 'NEAR'
    far = (example(factors(height='-8', minutes=-32), label='FAR'),
           example(factors(height='-9', minutes=-47), label='FAR'))
    assert infer(factors(height='-10'), *far).status == 'DO_NOT_OPEN'
    assert infer(factors(height='10'), *far).geometry == 'UNCONFIRMED'


def test_interval_needs_distinct_chart_endpoints_and_no_conflicting_action_vote():
    target = factors(volume='900')
    left = example(factors(height='2', minutes=-15), votes=[('600', True, 'OBSERVE')])
    right = example(factors(height='3', minutes=-30), votes=[('970', True, 'OBSERVE')])
    result = infer(target, left, right)
    assert result.status == 'OBSERVE' and result.volume_basis == 'OBSERVED_INTERVAL'
    assert len({v.chart for v in result.volume_witnesses}) == 2
    inconsistent = example(factors(height='3', minutes=-35), votes=[('960', True, 'OPEN')])
    assert infer(target, left, right, inconsistent).status == 'WAIT_EVIDENCE'
    outside = replace(target, actual_volume=D(980))
    assert infer(outside, left, right).status == 'WAIT_EVIDENCE'


def test_same_regime_and_no_historical_availability_claim():
    target = factors(volume='560')
    later = example(factors(height='3', minutes=15), votes=[('950', True, 'OBSERVE')])
    earlier = example(factors(height='2', minutes=-15), votes=[('900', True, 'OBSERVE')])
    assert infer(target, later, earlier).status == 'OBSERVE'
    assert infer(target, later, earlier, earlier_charts_only=True).status == 'WAIT_EVIDENCE'
    bad_context = example(factors(height='2', minutes=-30, regime='WEAK_STANDING'), votes=[('950', True, 'OBSERVE')])
    assert infer(target, earlier, bad_context).status == 'WAIT_EVIDENCE'
    assert infer(replace(target, actual_volume=None), later, earlier, counterfactual_volume=D(999)).ratio is None
    assert infer(factors(minutes=1), later, earlier).reasons == ('UNPROVEN_COMPLETED_JM_15M_LONG_MARKET',)


@pytest.mark.skipif(not (audit.prior.OWNER / '03/replay.json').is_file(), reason='Already answered archive unavailable')
def test_open_archive_replay_keeps_a9_variants_and_diagnostics_separate():
    report = audit.replay()
    assert not report['eligible_for_independent_scoring'] and not report['executable']
    assert report['sample'] == {'independent_chart_endpoints': 21, 'geometry': 18,
                                'actual_actions': 12, 'counterfactual_actions': 16}
    assert {k: len(v) for k, v in report['signed_geometry'].items()} == {
        'negative_near': 8, 'negative_far': 4, 'positive_near': 6, 'positive_far': 0,
    }
    folds = report['leave_out']
    target = folds['A9']
    assert target['other_charts'] == 20 and target['excluded_variants_including_actual'] == 5
    for mode in ('whole_chart_out', 'earlier_market_charts_only'):
        rows = target['comparisons'][mode]['scenarios']
        assert [s['proposal']['status'] for s in rows] == ['OPEN', 'OPEN', 'WAIT_EVIDENCE', 'WAIT_EVIDENCE', 'WAIT_EVIDENCE']
        assert all(s['proposal']['intent'] is None for s in rows)
        assert all(v['chart'] != target['physical_chart'] for s in rows for v in s['proposal']['volume_witnesses'])
    actual = folds['A2']['comparisons']['whole_chart_out']['scenarios'][0]
    assert actual['proposal']['status'] == 'OBSERVE' and not actual['proposal']['counterfactual']
    old = folds['A2']['comparisons']['earlier_market_charts_only']['scenarios'][0]
    assert old['proposal']['status'] == 'WAIT_EVIDENCE'
    assert folds['ZERO-B']['comparisons']['whole_chart_out']['geometry']['proposal'] == 'UNCONFIRMED'


def test_earlier_market_donor_must_also_be_confirmed_before_the_target():
    target = factors(volume='560')
    early = factors(height='2', minutes=-30)
    delayed = replace(early, cross=replace(early.cross, confirmed_at=AT+timedelta(days=2)))
    delayed_vote = example(delayed, votes=[('900', True, 'OBSERVE')])
    known = example(factors(height='3', minutes=-15), votes=[('960', True, 'OBSERVE')])
    assert infer(target, delayed_vote, known).geometry == 'NEAR'
    result = infer(target, delayed_vote, known, earlier_charts_only=True)
    assert result.status == 'WAIT_EVIDENCE' and result.candidates_in_scope == 1


def test_one_physical_chart_cannot_supply_conflicting_geometry_or_volume_labels():
    chart = factors(height='2', minutes=-15)
    target = factors()
    with pytest.raises(ValueError, match='CONFLICTING_CHART_GEOMETRY'):
        infer(target, example(chart), example(chart, label='FAR'))
    with pytest.raises(ValueError, match='CONFLICTING_CHART_ACTION'):
        infer(target, example(chart, votes=[('970', True, 'OBSERVE')]),
              example(chart, votes=[('970', True, 'OPEN')]))
