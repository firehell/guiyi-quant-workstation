from dataclasses import replace

import pytest

from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.holding import HoldingObservation
from scripts.research import subing_original_holding93 as audit
from tests.unit.subing_original.test_adaptive_management47 import (
    CONTRACT, DAY, D, ONE, START, TICK, _bar, _fill, _session,
)


def at(minute):
    return START+minute*ONE


def setup(manager_type, frequency, *, opened=4):
    m = manager_type('jm',CONTRACT,(_session(DAY,START,at(720)),),require_p9_handover=True)
    m.queue(EntryIntent('entry','jm',CONTRACT,'LONG',at(15)+TICK,'15m',at(15),DAY))
    m.receive(replace(_fill(at(16),price='100',quantity=opened),side='LONG'))
    old = _bar(at(15),'108','100',low='103')
    if frequency=='15m':
        return m,old,at(30)
    for at_minute in range(30,106,15):
        current = _bar(at(at_minute),'108','100',low='103')
        upper = HoldingObservation('jm',CONTRACT,'30m',at(90),at(90)+TICK,True) if at_minute==105 else None
        result = m.completed(old,current,gross_floating=D(1000),upper=upper)
        old = current
    assert result['handover'].active_frequency=='30m'
    old = _bar(at(120),'108','100',low='103',frequency='30m')
    if frequency=='30m':
        return m,old,at(150)
    for at_minute in range(150,301,30):
        current = _bar(at(at_minute),'108','100',low='103',frequency='30m')
        upper = HoldingObservation('jm',CONTRACT,'60m',at(240),at(240)+TICK,True) if at_minute==300 else None
        result = m.completed(old,current,gross_floating=D(1000),upper=upper)
        old = current
    assert result['handover'].active_frequency=='60m'
    return m,_bar(at(300),'108','100',low='103',frequency='60m'),at(360)


@pytest.mark.parametrize('frequency',['30m','60m'])
def test_confirmed_b17_changes_only_identity_and_evidence_and_waits_for_fill(frequency):
    base,previous,at_ = setup(audit.previous.ManagementReplay,frequency)
    revised,_,_ = setup(audit.ManagementReplay,frequency)
    previous = replace(previous,dif=D(3))
    current = _bar(at_,'104','100',low='103',frequency=frequency)
    old = base.completed(previous,current,gross_floating=D(960))['exit']
    new = revised.completed(previous,current,gross_floating=D(960))['exit']
    assert old.reasons==(audit.LEGACY,) and new.reasons==(audit.b17.DEATH_REDUCE,)
    assert audit.b17.OWNER_SHA in new.evidence_ids
    assert replace(new,intent_id=old.intent_id,reasons=old.reasons,evidence_ids=old.evidence_ids)==old
    assert revised.state.quantity==4 and revised.pending==new
    assert revised.b17_reclassification['order']['intent_id']==new.intent_id
    for m,order in ((base,old),(revised,new)):
        m.receive(replace(_fill(at_+ONE,quantity=1,decision=order.intent_id,kind='REDUCE'),side='LONG'))
        assert m.state.quantity==3 and m.pending is None
    assert base.state==revised.state


def test_original_15m_b17_and_strict_b19_take_priority_unchanged():
    for frequency in ('15m','30m','60m'):
        base,previous,at_ = setup(audit.previous.ManagementReplay,frequency)
        revised,_,_ = setup(audit.ManagementReplay,frequency)
        previous = replace(previous,dif=D(3))
        close = '104' if frequency=='15m' else '99'
        mark = _bar(at_,close,'100',low='97',frequency=frequency)
        new = revised.completed(previous,mark,gross_floating=D(960))
        assert new==base.completed(previous,mark,gross_floating=D(960))
        assert new['exit'].quantity==(1 if frequency=='15m' else 4)
        assert revised.b17_reclassification is None


def test_no_new_obligation_when_only_last_lot_remains():
    for frequency in ('30m','60m'):
        base,previous,when = setup(audit.previous.ManagementReplay,frequency,opened=1)
        revised,_,_ = setup(audit.ManagementReplay,frequency,opened=1)
        previous = replace(previous,dif=D(3))
        current = _bar(when,'104','100',low='103',frequency=frequency)
        result = revised.completed(previous,current,gross_floating=D(240))
        assert result==base.completed(previous,current,gross_floating=D(240))
        assert result['exit'] is None and revised.b17_reclassification is None


def test_existing_legacy_exit_is_never_renamed_when_it_is_still_pending():
    base,previous,when = setup(audit.previous.ManagementReplay,'30m')
    revised,_,_ = setup(audit.ManagementReplay,'30m')
    current = _bar(when,'104','100',low='103',frequency='30m')
    pending = base.completed(replace(previous,dif=D(3)),current,gross_floating=D(960))['exit']
    revised.state, revised.last_endpoint = base.state, base.last_endpoint
    revised.completed_count, revised.managed = base.completed_count, base.managed
    following = _bar(when+30*ONE,'104','100',low='103',frequency='30m')
    result = revised.completed(current,following,gross_floating=D(960))
    assert result==base.completed(current,following,gross_floating=D(960))
    assert result['exit']==pending and revised.b17_reclassification is None
