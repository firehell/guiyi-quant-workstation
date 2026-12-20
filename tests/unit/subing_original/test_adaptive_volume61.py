from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_adaptive_volume61 as v


def _facts(side='LONG'):
    sign = 1 if side=='LONG' else -1
    return (dict(action='OPEN_'+side,geometry='NEAR',category='OPEN'),
            dict(side=side,frequency='30m',previous_volume=D(100),slope=D(sign),
                 close_minus_ema=D(sign),previous_close_minus_ema=D(-sign)))


def test_same_price_counterfactual_does_not_override_a23():
    for side in ('LONG','SHORT'):
        base, facts = _facts(side)
        low = v.compare(base,facts,D(70),{'minutes':[30,30]})
        equal = v.compare(base,facts,D(100),{'minutes':[30,30]})
        assert low['a23_priority']==equal['a23_priority']==base
        assert low['historical_price_volume']['action']=='OBSERVE'
        assert equal['historical_price_volume']==base


def test_equal_hand_count_can_differ_per_minute_and_no_missing_duration_inference():
    base, facts = _facts()
    facts['frequency']='60m'
    equal = v.compare(base,facts,D(100),{'minutes':[15,60]})
    assert equal['raw_ratio']=='1' and equal['minute_ratio']=='1/4'
    assert equal['historical_price_volume']['action']=='OBSERVE'
    missing = v.compare(base,facts,D(50),None)
    assert missing['minute_ratio'] is None and missing['historical_price_volume']==base
    assert missing['reason']=='MINUTE_VOLUME_UNPROVEN'


def test_existing_protective_gate_and_no_fresh_shape_remain_unchanged():
    base, facts = _facts()
    absent = dict(base,action='WAIT_OPENING_RANGE',category='WAIT')
    unchanged = v.compare(absent,facts,D(10),{'minutes':[30,30]})
    assert unchanged['historical_price_volume']==absent and unchanged['reason']=='EXISTING_TECHNICAL_GATE'
    already_above = v.compare(base,dict(facts,previous_close_minus_ema=D(1)),D(10),{'minutes':[30,30]})
    assert already_above['historical_price_volume']==base and not already_above['fresh_reclaim']


def test_all_original_pairs_box_disagreement_and_duration_receipts(tmp_path):
    receipt = v.study(tmp_path)
    body = receipt.read_bytes()
    assert sha256(body).hexdigest()==receipt.stem
    result = json.loads(body)
    assert result['durations_proven']==len(result['rows'])==35
    assert result['conflicts']['pairs']==32 and 'A12b' in [case[0] for case in result['conflicts']['different']]
    assert (result['box_a12b']['before_matching_lane'],result['box_a12b']['after_matching_lane'])==('equal','actual')
    for era in ('original','revised'):
        for volume in ('actual','equal'):
            pair = result['scores']['all'][era][volume]
            assert pair['a23_priority']==pair['historical_price_volume']
    for r in result['rows']:
        if r['cases'][0].startswith('V'):
            assert all(p['reason']=='EXISTING_TECHNICAL_GATE' for p in r['volume_model'].values())
    v03, = (r for r in result['rows'] if r['cases']==['V03'])
    assert v03['duration']['minutes']==[15,60] and v03['volume_model']['equal']['minute_ratio']=='1/4'
