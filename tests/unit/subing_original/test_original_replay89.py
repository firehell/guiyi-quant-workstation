from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_replay89 as study


def test_protocol_and_alternative_are_separate():
    study.protocol()
    assert study.VERSION not in {study.stress.VERSION,study.prior.VERSION,study.manager.POLICY}
    assert study.OUTPUT not in {study.stress.OUTPUT,study.prior.OUTPUT}
    assert len(study.firsts(1))==9 and len(study.firsts(2))==6
    assert study.low.ANCHOR in study.firsts(1) and study.low.ANCHOR not in study.firsts(2)
    with pytest.raises(ValueError,match='COST_PIN'):
        study.compare_paths(1,study.PINS[2])


def test_focal_exclusion_is_only_a_fixed_bridge_not_a_new_run():
    key = study.low.ANCHOR
    base = dict(anchor=study.wire(key),group='MANAGEMENT_OBLIGATION_CHANGED',net='500')
    other = dict(anchor=['JM2309','LONG','t'],group='MANAGEMENT_OBLIGATION_CHANGED',net='-60.2')
    later = dict(anchor=['JM2309','SHORT','s'],group='REPLAY_ONLY:P7',net='5.2')
    bridge = dict(rows=[base,other,later],net='445')
    effect = study.effect(bridge,key)
    assert effect['common_exit_change']==D('439.8') and effect['other']==D('5.2')
    assert effect['focal']==500 and effect['without_focal']==-55
    with pytest.raises(ValueError,match='DUPLICATE'):
        study.effect(dict(bridge,rows=[base,base]),key)
    with pytest.raises(ValueError,match='DELTA'):
        study.effect(dict(bridge,net='450'),key)


def test_no_credit_without_later_receipt():
    known = study.at('2024-10-08T02:15:00.000001+00:00')
    order = dict(intent_id='r',position_id='p',confirmed_at=known.isoformat(),reasons=['test'])
    book = (None,None,{'p':[order]})
    leg = dict(fill_at='2024-10-08T02:31:00+00:00',decision_id='r',quantity=1,
               action='REDUCE',price='1526',fee='3')
    path = SimpleNamespace(position='p',entered=study.low.ANCHOR[2],quantity=lambda _:1,
                           closed=dict(exit=leg['fill_at'],net='2'),exits=[leg])
    assert study.timeline(book,path,known)['after'][0]['lots']==1
    leg['fill_at']=known.isoformat()
    with pytest.raises(ValueError,match='REMAINDER'):
        study.timeline(book,path,known)
