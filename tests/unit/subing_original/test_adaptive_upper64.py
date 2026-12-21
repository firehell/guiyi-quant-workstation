from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_adaptive_upper64 as u


def _fixture(earlier=100, close=96, target_freq='15m'):
    at = datetime(2025, 1, 2, 4, tzinfo=timezone.utc)
    higher = u.adjacent.PERIOD[target_freq]

    def bar(f, minutes, ema, last):
        end = at + timedelta(minutes=minutes)
        return dict(bar_end=end.isoformat(), confirmed_at=(end+timedelta(microseconds=1)).isoformat(),
                    phase='OWNED', trading_day='2025-01-02', completed=True, quality='VERIFIED', epoch=0,
                    source=f'{f}/{minutes}', ema=str(ema), close=str(last))

    lower = [bar(target_freq,-15,100,100),bar(target_freq,0,99,close)]
    upper = [bar(higher,-90,earlier,100),bar(higher,-60,99,89),bar(higher,-30,100,110),bar(higher,0,92,12)]
    rows = {f:dict(bars=items) for f,items in [(target_freq,lower),(higher,upper)]}
    rows.setdefault('15m',dict(bars=[]))
    target = dict(at=at,known=at+timedelta(microseconds=1),product='jm',contract='JM2505',
                  frequency=target_freq,side='SHORT',source=lower[-1]['source'])
    return u.entry.Tape(dict(product='jm',physical_contract='JM2505',frequencies=rows)),target


def test_three_strictly_prior_upper_bars_and_same_root_contradiction():
    tape,target = _fixture()
    facts = u.proof(tape,target)
    assert facts == u.proof(u._prefix(tape,target['at'],'15m'),target)
    prior = facts['prior']
    assert prior['older']['confirmed'] < prior['previous_bar_end'] <= prior['previous_known'] < prior['bar_end']
    assert prior['bar_end'] <= prior['known'] < facts['at']
    assert (prior['same_slope'],prior['pullback_slope'],prior['ema_residual']) == (D(1),D(-1),D(0))
    assert u.decide('DO_NOT_OPEN',u.VETO,'NEAR',u.P17,facts,mode='same_bar')[0] == ('OBSERVE','OBSERVE')
    assert u.decide('DO_NOT_OPEN',u.VETO,'NEAR',u.P17,facts)[0] == ('OPEN_SHORT','OPEN_SHORT')


@pytest.mark.parametrize(('geometry','opening','expected'), [
    ('NEAR','P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE',('OPEN_SHORT','WAIT_OPENING_RANGE')),
    ('FAR',u.P17,('DO_NOT_OPEN','DO_NOT_OPEN')),
    ('UNPROVEN',u.P17,('WAIT_EVIDENCE','WAIT_EVIDENCE')),
])
def test_falling_upper_retains_independent_geometry_and_opening_gate(geometry,opening,expected):
    tape,target = _fixture()
    assert u.decide('DO_NOT_OPEN',u.VETO,geometry,opening,u.proof(tape,target))[0] == expected


def test_equal_price_missing_slope_flat_slope_and_daily_preserve_boundaries():
    for earlier in (98,99):
        tape,target = _fixture(earlier=earlier)
        assert u.decide('DO_NOT_OPEN',u.VETO,'NEAR',u.P17,u.proof(tape,target))[0] == ('OBSERVE','OBSERVE')
    tape,target = _fixture(close=100)
    assert u.decide('DO_NOT_OPEN',u.VETO,'NEAR',u.P17,u.proof(tape,target)) == (None,'NO_STRICT_PRICE_RECOVERY')
    tape,target = _fixture()
    tape.rows['30m'][0]['completed'] = False
    assert u.decide('DO_NOT_OPEN',u.VETO,'NEAR',u.P17,u.proof(tape,target)) == (None,'UPPER_SLOPE_UNAVAILABLE')
    tape,target = _fixture(target_freq='60m')
    assert u.decide('DO_NOT_OPEN',u.VETO,'NEAR',u.P17,u.proof(tape,target)) == (None,'A25_DAILY_VETO_PRESERVED')


def test_chronological_market_and_review_replay(tmp_path):
    pin = u.seal_market(tmp_path)
    market = json.loads(pin.read_bytes())
    assert len(market['rows']) == 1379
    assert market['summary']['max_veto_ema_residual'] == '0.000010000000000000'
    assert market['summary']['veto_nonpositive_same_slope'] == 0
    same, pullback = (market['summary']['modes'][mode] for mode in u.MODES)
    assert same['actions']['OBSERVE'] == 126 and 'DO_NOT_OPEN/OPEN_SHORT' not in same['transitions']
    assert pullback['transitions']['DO_NOT_OPEN/OPEN_SHORT'] == 9
    assert pullback['transitions']['DO_NOT_OPEN/WAIT_OPENING_RANGE'] == 4
    result = json.loads(u.review(pin.stem,tmp_path).read_bytes())
    assert len(result['ceiling_cases']) == 11
    assert result['scores']['all']['original']['actual']['pullback']['exact'] == 22
    assert result['scores']['all']['revised']['actual']['pullback']['exact'] == 23
    assert result['scores']['all']['revised']['equal']['pullback']['exact'] == 21
