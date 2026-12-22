from datetime import datetime, timedelta, timezone

import pytest

from scripts.research import subing_atr_validation as study


def sample(side='LONG'):
    t = datetime(2024, 1, 5, 2, 0, tzinfo=timezone.utc)
    state = 'TREND_UP' if side == 'LONG' else 'TREND_DOWN'
    signal = dict(side=side, at=t.isoformat(), known60=(t-timedelta(minutes=30)).isoformat(),
                  state30=state, state60=state)
    prefix = []
    for i in range(5):
        end = t - timedelta(minutes=15*(4-i))
        prefix.append(dict(bar_end=end.isoformat(), confirmed_at=(end+timedelta(seconds=1)).isoformat(),
                           source=str(i), completed=True, quality='VERIFIED', phase='OWNED', epoch=0,
                           high='101', low='99', volume='1000', close='100'))
    last = '102' if side == 'LONG' else '98'
    prefix[-1].update(volume='1001', high='103', low='97', close=last)
    return signal, prefix


@pytest.mark.parametrize('side,edge', [('LONG', '101'), ('SHORT', '99')])
def test_prior_extremes_strict_and_volume_independent(side, edge):
    signal, bars = sample(side)
    facts = study.classify(signal, bars)
    assert all(study.allow(facts, gate) for gate in ['base', 'A', 'B', 'AB'])
    weak = study.classify(dict(signal, state30='RANGE'), bars)
    assert [study.allow(weak, gate) for gate in ['base', 'A', 'B', 'AB']] == [True, False, True, False]
    for change in (dict(close=edge), dict(volume='1000')):
        facts = study.classify(signal, [*bars[:-1], dict(bars[-1], **change)])
        assert [study.allow(facts, gate) for gate in ['base', 'A', 'B', 'AB']] == [True, True, False, False]


@pytest.mark.parametrize('issue', ['short', 'unfinished', 'gap', 'late', 'upper', 'future'])
def test_prefix_proof_failure(issue):
    signal, bars = sample()
    if issue == 'short':
        bars = bars[1:]
    elif issue == 'unfinished':
        bars[-1]['completed'] = False
    elif issue == 'gap':
        bars[1]['epoch'] = 4
    elif issue == 'late':
        bars[2]['confirmed_at'] = signal['at']
    elif issue == 'upper':
        signal['known60'] = signal['at']
    elif issue == 'future':
        bars[-1]['confirmed_at'] = '2024-01-05T02:00:03+00:00'
    with pytest.raises(ValueError, match='ATR_REVIEW_'):
        study.classify(signal, bars)


def test_native_identity_is_not_economic_parity():
    fields = ('trading_day contract signal_bar_end native_order_at modeled_fill_at native_fill_at direction '
              'side role position_effect price quantity fee')
    fill = dict.fromkeys(fields.split(), '1')

    def result(**diff):
        return dict(equity=[1], report=dict(applications=[], native_fills=[dict(fill, **diff)]))
    study.verify_baseline(result(native_trade_id='a'), result(native_trade_id='b'))
    with pytest.raises(ValueError, match='REPRODUCTION'):
        study.verify_baseline(result(fee='2'), result())
