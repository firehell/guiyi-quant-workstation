from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_adaptive_visible70 as a
from tests.unit.subing_original.test_adaptive_excursion65 import _bars,_target


def test_only_complete_displayed_endpoint_pairs_and_target_exclusion():
    rows = _bars(42)
    at = rows[29]['bar_end']
    known = rows[29]['confirmed_at']
    target = _target(rows,29)
    chart = dict(width=5,rows=None,first=rows[25]['bar_end'],source='test',label='test')
    result = a.visible(rows,'JM2505',at,known,D(target['height']),target['direction'],chart)
    assert result==a.visible(rows[:30],'JM2505',at,known,D(target['height']),target['direction'],chart)
    assert result['metrics']['all']['count']==3
    assert result['metrics']['same']['count']==1 and result['metrics']['opposite']['count']==2
    assert all(v['reference']['at']<at and v['reference']['at']>chart['first'] for v in result['metrics'].values())
    assert all(v['ratio']=='1' for v in result['metrics'].values())
    rows[28]['confirmed_at'] = at
    with pytest.raises(ValueError,match='VISIBLE70_VISIBLE_PREFIX'):
        a.visible(rows,'JM2505',at,known,D(target['height']),target['direction'],chart)


def _example(name, label, contract, first, second):
    return dict(name=name,human=label,contract=contract,direction='LONG',sign=1,absolute=first,rank_ratio=first,
                key=('jm',contract,'15m','2025-01-02','2025-01-02T03:00:00+00:00','LONG'),
                visible=dict(metrics={'same':{'ratio':first},'opposite':{'ratio':second},'all':{'ratio':first}}))


def test_inverse_pairs_collision_disjoint_certificate_and_contract_scope():
    objects = [_example('N1','NEAR','JM2501','2','3'),_example('N2','NEAR','JM2501','4','1'),
               _example('F1','FAR','JM2501','1','2'),_example('F2','FAR','JM2501','3','1'),
               _example('F3','FAR','JM2505','2','3')]
    one = a.upper(objects,'all',same_month=True)
    assert one['supported']==5 and one['min_errors']==2 and one['max_correct']==3
    two = a.upper(objects,'both',same_month=False)
    assert two['min_errors']==2 and any(x['near']=='N1' and x['far']=='F3' and x['tie'] for x in two['conflicts'])
    assert all(x['far']!='F3' for x in a.upper(objects,'both',same_month=True)['conflicts'])
    assert a._matching({'N1':['F1','F2'],'N2':['F1']})==[('N1','F2'),('N2','F1')]


def test_frozen_displayed_market_and_answered_bounds(tmp_path):
    pin = a.market(tmp_path)
    assert pin.stem=='6068c86ee426e276b401bb6a721662a0b52fbb23d6007741d6a5759fac42ed9d'
    market = json.loads(pin.read_bytes())
    assert len(market['rows'])==27 and sum(x['visible']['width']==32 for x in market['rows'])==6
    assert all('human' not in row for row in market['rows'])
    report = a.review(pin.stem,tmp_path)
    assert report.stem=='8ff4b289d0afedad90aea39a06f10c26540a7c90686e33e40b15826342347ffb'
    scored = json.loads(report.read_bytes())
    assert len(scored['mistaken'])==11
    assert scored['bounds']['rank_ratio']['pooled_months']['min_errors']==0
    assert scored['bounds']['both']['physical_month']['disjoint']==[['A12c','A7b']]
    assert scored['bounds']['both']['pooled_months']['disjoint']==[['A12c','A7b'],['A33','A29']]
