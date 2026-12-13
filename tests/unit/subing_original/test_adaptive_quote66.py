from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_adaptive_quote66 as q
from tests.unit.subing_original.test_adaptive_upper64 import _fixture


def _price_proof(**kwargs):
    tape,target = _fixture(**kwargs)
    return q.adjacent.evidence(tape,target)


def test_previous_upper_price_evidence_does_not_need_an_older_slope():
    tape,target = _fixture(earlier=98)
    tape.rows['30m'][0]['completed'] = False
    fact = q.adjacent.evidence(tape,target)
    assert fact==q.adjacent.evidence(q.upper._prefix(tape,target['at'],'15m'),target)
    assert q.upper.proof(tape,target)['prior']['pullback_slope'] is None
    assert q.decide('DO_NOT_OPEN',q.VETO,'NEAR',q.upper.P17,fact)[0]==('OPEN_SHORT','OPEN_SHORT')
    found = q.decide('DO_NOT_OPEN',q.VETO,'NEAR','P18_SCOPE_UNPROVEN',fact)
    assert found[0]==('OPEN_SHORT','WAIT_OPENING_RANGE')


@pytest.mark.parametrize('geometry', ['FAR','UNPROVEN'])
def test_rank59_near_required(geometry):
    assert q.decide('DO_NOT_OPEN',q.VETO,geometry,q.upper.P17,_price_proof())[0] is None


def test_equal_prices_nonnegative_local_slope_and_nonprior_witness_preserve_veto():
    equal = _price_proof(close=100)
    assert q.decide('DO_NOT_OPEN',q.VETO,'NEAR',q.upper.P17,equal)[0] is None
    initial = _price_proof()
    for changed in (dict(initial,slope=D(0)),dict(initial,prior=None),
                    dict(initial,prior=dict(initial['prior'],known=initial['at'])),
                    dict(initial,prior=dict(initial['prior'],known=initial['at']+timedelta(microseconds=1))),
                    dict(initial,prior=dict(initial['prior'],contract='JM2509'))):
        assert q.decide('DO_NOT_OPEN',q.VETO,'NEAR',q.upper.P17,changed)[0] is None


def test_no_symmetry_existing_orders_and_five_or_sixty_minute_veto_preserved():
    facts = _price_proof()
    for fact, action, reason in ((dict(facts,side='LONG'),'DO_NOT_OPEN',q.VETO),
                                  (facts,'OPEN_SHORT',q.VETO),
                                  (dict(facts,frequency='5m'),'DO_NOT_OPEN','A32_PRIOR_15M_CLOSE_ABOVE_EMA21'),
                                  (dict(facts,frequency='5m'),'DO_NOT_OPEN',q.VETO),
                                  (_price_proof(target_freq='60m'),'DO_NOT_OPEN',q.VETO)):
        assert q.decide(action,reason,'NEAR',q.upper.P17,fact)[0] is None


def _binding_fixture():
    original,target = _fixture()
    local = original.rows['15m']
    day = local[-1]['trading_day']
    local[0].update(dif='3',dea='2',high='105',low='95',volume='100',volume_ratio='1',ema_slope='0')
    local[1].update(dif='1',dea='2',volume='100',volume_ratio='1',ema_slope='-1')
    earlier = []
    for index in range(24):
        end = target['at']-timedelta(minutes=15*(27-index))
        earlier.append(dict(local[0],phase='PREWARM',trading_day='2025-01-01',source=f'warm-{index}',
                            bar_end=end.isoformat(),confirmed_at=(end+timedelta(microseconds=1)).isoformat(),
                            dif='3' if index%2 else '1'))
    frequencies = {f:dict(bars=rows) for f,rows in original.rows.items()}
    frequencies.update({'15m':dict(bars=earlier+local),'60m':dict(bars=[])})
    tape = q.entry.Tape(dict(product='jm',physical_contract=target['contract'],frequencies=frequencies))
    cross = dict({k:local[-1][k] for k in ('bar_end','confirmed_at','source','volume','ema','ema_slope','close')},
                 trading_day=day,product='jm',physical_contract=target['contract'],direction='SHORT',frequency='15m',
                 height='2.0',half_median=dict(verdict='UNPROVEN',reason='NO_HALF'),relative04=dict(verdict='UNPROVEN'))
    scale = q.rank.RankTape(tape.rows['15m'],contract=target['contract'],frequency='15m').evaluate(cross)
    base = q.history.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
    assert base['reason']==q.VETO and base['geometry']=='NEAR' and base['range_reason']!=q.upper.P17
    return tape,cross,base,scale


def test_quote_change_cannot_borrow_same_clock_p17_or_altered_rank59():
    tape,cross,base,scale = _binding_fixture()
    assert q.apply_rules(base,cross,tape=tape,scale=scale)['action']=='WAIT_OPENING_RANGE'
    forged = dict(base,range_reason=q.upper.P17,range_exit=base['at'])
    with pytest.raises(ValueError,match='QUOTE66_REBUILT_BASE'):
        q.apply_rules(forged,cross,tape=tape,scale=scale)
    with pytest.raises(ValueError,match='QUOTE66_RANK59_DIGEST'):
        q.apply_rules(base,cross,tape=tape,scale=dict(scale,count=scale['count']+1))


def test_quote_change_requires_completed_death_cross_even_if_shared_judge_accepts_side():
    tape,cross,base,scale = _binding_fixture()
    tape.rows['15m'][-2]['dif'],tape.rows['15m'][-1]['dif'] = '1','3'
    assert q.history.w.f.apply_rules(tape.judge(cross),cross,scale=scale)==base
    with pytest.raises(ValueError,match='QUOTE66_COMPLETED_CROSS'):
        q.apply_rules(base,cross,tape=tape,scale=scale)


def test_causal_market_seal_and_two_answer_lanes(tmp_path):
    pin = q.seal_market(tmp_path)
    assert pin.stem=='88cb16b0d907d2e8fe462a0da10f10f1a21677e6d3731ae36dd47436c417d982'
    frozen = json.loads(pin.read_bytes())
    assert len(frozen['rows'])==1379 and frozen['summary']['transitions']['DO_NOT_OPEN/OPEN_SHORT']==80
    assert frozen['summary']['transitions']['DO_NOT_OPEN/WAIT_OPENING_RANGE']==26
    assert all(row['baseline']==row['technical'] for row in frozen['rows'] if row['baseline']['action'].startswith('OPEN_'))
    assert all(row['proof']['prior']['known']<row['technical']['at'] for row in frozen['rows']
               if row['technical']['reason'].startswith('QUOTE66_'))
    answered = json.loads(q.review(pin.stem,tmp_path).read_bytes())
    new = answered['scores']['all']['original']
    assert new['actual']['scores']['quote66']['exact']==21 and new['equal']['scores']['quote66']['exact']==22
    assert [x['cases'][0] for x in new['actual']['differences']['adjacent60']['lost']]==['V02','K08']
    assert [x['cases'][0] for x in new['equal']['differences']['adjacent60']['gained']]==['V06','K08']
