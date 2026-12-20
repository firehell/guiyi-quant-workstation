from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_reversal64 as testbed


def signal():
    return dict(local_slope=D('-0.1'),prior_slope=D('-0.2'),current_gap=D('-5'),
                previous_gap=D('2'),veto_slope=D('0.2'))


def decision():
    return dict(geometry='NEAR',range_reason='P17_RANGE_EXIT_CONFIRMED')


@pytest.mark.parametrize('key',['local_slope','prior_slope','current_gap','previous_gap'])
def test_all_price_and_slope_comparisons_are_strict(key):
    assert testbed.admissible(signal(),decision())
    for value in (0,-signal()[key]):
        assert not testbed.admissible(dict(signal(),**{key:value}),decision())


def test_upper_exception_never_substitutes_for_geometry_or_opening_evidence():
    for verdict in ('FAR','UNPROVEN'):
        assert not testbed.admissible(signal(),dict(decision(),geometry=verdict))
    assert not testbed.admissible(signal(),dict(decision(),range_reason='P18_UNPROVEN'))


def test_preexisting_replay_identity_unchanged_and_nonopening_actions_excluded():
    prior = testbed.pair.WIDTH
    assert testbed.TRIAL.root!=prior.root and testbed.TRIAL.plan!=prior.plan
    rows = {i:dict(action=x) for i,x in enumerate(['DO_NOT_OPEN','OBSERVE','OPEN_SHORT','WAIT_OPENING_RANGE'])}
    assert list(testbed.opened(rows))==[2]
