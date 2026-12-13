from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from scripts.research import subing_adaptive_training51 as training


AT = datetime.fromisoformat
TICK = timedelta(microseconds=1)
FIRST = AT('2024-04-01T01:00:00+00:00')
START = date(2023, 4, 1)
TRAIN = '2024-03-29'
TEST = '2024-04-01'
LATER = '2024-04-02'


def _clock():
    return training.FoldClock(2, START, FIRST.date(), date(2024, 6, 30), FIRST, frozenset({TRAIN}),
                              frozenset({TEST, LATER}))


def _point(contract, end, *, day=TEST, distance=Fraction(1), height='1'):
    return training.scale.Point('fold_2', 'jm', '15m', contract, day, end, end+TICK, 'physical:'+end.isoformat(),
                                Decimal(height), Decimal(100), Decimal(1), distance, 'LONG', None, 'UNPROVEN', None)


def _owner(contract, *, count=20, completed=AT('2024-03-29T07:00:00.000001+00:00')):
    return training.scale.Owner(contract, TRAIN, completed,
                                tuple(_point(contract, completed-timedelta(minutes=15*i+15), day=TRAIN)
                                      for i in range(count)))


def test_uses_frozen_training_donors_for_all_test_times_with_identical_boundaries():
    clock = _clock()
    owners = [_owner('JM2401'), _owner('JM2405'), _owner('JM2409')]
    near = _point('JM2405', FIRST+timedelta(minutes=15), distance=Fraction(1, 2))
    far = _point('JM2405', FIRST+timedelta(days=1, minutes=15), day=LATER, distance=Fraction(2))
    result = training._decide(clock, owners, [far, near])
    a, b = result['JM2405', '15m', near.at], result['JM2405', '15m', far.at]
    assert (a['verdict'], b['verdict']) == ('NEAR', 'FAR')
    assert a['source'] == b['source']
    assert a['reference_contracts'] == b['reference_contracts'] == ['JM2401']
    assert a['count'] == b['count'] == 20
    assert AT(a['last_reference']) < FIRST
    assert a['policy'] == training.POLICY


def test_nineteen_earlier_month_intersections_and_zero_height_abstain():
    clock = _clock()
    one = _point('JM2405', FIRST+timedelta(minutes=15), distance=Fraction(1, 4))
    zero = _point('JM2405', FIRST+timedelta(minutes=30), distance=Fraction(0), height='0')
    results = training._decide(clock, [_owner('JM2401', count=19)], [one, zero])
    assert results['JM2405', '15m', one.at]['reason'] == 'FEWER_THAN_TWENTY_EARLIER_MONTH_CROSSES'
    assert results['JM2405', '15m', zero.at]['reason'] == 'ZERO_TARGET_HEIGHT'


@pytest.mark.parametrize('member', [
    dict(rank1_retirement_observed=False, source_last_owned=TRAIN),
    dict(rank1_retirement_observed=True, source_last_owned=TEST),
])
def test_ignores_incomplete_owner_or_test_owner_without_reading_its_raw_segment(member):
    def prohibited(_):
        raise AssertionError('a test-active segment must not be read for training')

    assert training._donor_segment(member, _clock(), (), prohibited) is None


def test_donor_confirmation_equal_to_test_session_is_rejected():
    sample = dict(bar_end=(FIRST-TICK).isoformat(), confirmed_at=FIRST.isoformat(), height='1', close='100',
                  atr20='1', distances={'atr20': '1'}, source='market', direction='LONG', half_median={
                      'verdict': 'NEAR', 'ratio': '1/2'}, fold_phase='TRAIN', trading_day=TRAIN,
                  product='jm', physical_contract='JM2401', frequency='15m', volume_ratio='1')
    with pytest.raises(ValueError, match='DONOR_TRAIN_ONLY'):
        training._point(_clock(), 'JM2401', sample, training=True)
    target = _point('JM2405', FIRST+timedelta(hours=1))
    with pytest.raises(ValueError, match='TRAIN_REFERENCE_CUTOFF'):
        training._decide(_clock(), [_owner('JM2401', completed=FIRST)], [target])


def test_unauthorized_fold_is_rejected_before_input_access(monkeypatch):
    def prohibited(_):
        raise AssertionError('the reserved fold must never be read')

    monkeypatch.setattr(training.tapes, 'load_fold', prohibited)
    with pytest.raises(ValueError, match='FOLD_NUMBER'):
        training.verdicts(10)
