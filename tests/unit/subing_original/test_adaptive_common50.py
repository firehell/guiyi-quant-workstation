from datetime import datetime, timedelta, timezone

import pytest

from scripts.research import subing_adaptive_common50 as m


def data():
    at = datetime(2023, 7, 13, 2, tzinfo=timezone.utc)
    row = dict(contract='JM2309', side='LONG', at=at, confirmed_at=at+timedelta(microseconds=1),
               source='market', action='OPEN_LONG', evidence='old')
    s = dict(contract='JM2309', direction='LONG', bar_end=at, known_at=row['confirmed_at'],
             target_source='market', policy=m.scale.POLICY, frequency='15m', source='training', height='7',
             atr20='18', reference_contracts=['JM2305'], last_reference=at-timedelta(days=90),
             count=20, reference_median='1/3', distance='7/18', verdict='UNPROVEN')
    return row, s


def test_common_eligibility_retains_classification_abstentions():
    row, s = data()
    assert m.restrict(row, s) is row
    for change in [dict(count=19), dict(atr20=None), dict(height='0'), dict(reference_median='0')]:
        altered = dict(s, **change)
        blocked = m.restrict(row, altered)
        assert blocked['action'] == 'WAIT_COMMON_HISTORY' and blocked['evidence'] != row['evidence']
        wait = dict(row, action='WAIT_EVIDENCE')
        assert m.restrict(wait, altered) is wait
    assert row['action'] == 'OPEN_LONG'


def test_checks_strict_history_on_either_arm():
    row, s = data()
    for change in [dict(last_reference=row['at']), dict(reference_contracts=['JM2309']),
                   dict(reference_contracts=['JM2401']), dict(target_source='other'),
                   dict(known_at=row['at']), dict(direction='SHORT'), dict(last_reference=None)]:
        with pytest.raises(ValueError, match='COMMON50'):
            m.eligible(row, dict(s, **change))
    key = ('JM2309', '15m', row['at'])
    scales = {key: dict(s, count=0, reference_contracts=[], last_reference=None, reference_median=None)}
    with pytest.raises(ValueError, match='SCALE_DRIFT'):
        m.gate([row], [dict(row, scale_source='other', geometry='UNPROVEN')], scales)
    row.update(scale_source='training', geometry='UNPROVEN')
    with pytest.raises(ValueError, match='UNQUALIFIED_A'):
        m.gate([row], [row], scales)
    rows, missing = m.gate([row], [dict(row, action='WAIT_EVIDENCE')], scales)
    assert missing == {'JM2309':1} and rows[0]['action'] == 'WAIT_COMMON_HISTORY'
    with pytest.raises(ValueError, match='MATRIX'):
        m.evaluate({})


def test_incomplete_round_cannot_be_counted():
    with pytest.raises(ValueError, match='INCOMPLETE_ACCOUNT'):
        m.compare(dict(ending_lots=1), {}, {})
