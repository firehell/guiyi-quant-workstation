from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_impact69 as m


def test_single_suppression_changes_full_target_row_and_preserves_others():
    at = m.AT(m.ANTECEDENT[2])
    other = m.AT(m.TARGET[2])
    row = dict(at=at,contract='JM2601',side='SHORT',action='OPEN_SHORT',reason='RULE',evidence='a',source='clock')
    controls = {at:row,other:dict(row,at=other)}
    changed = m.suppress(controls,m.ANTECEDENT)
    assert controls[at]==row and changed[other] is controls[other]
    assert dict(changed[at],action='OPEN_SHORT',reason='RULE',evidence='a')==row
    assert changed[at]['action']==m.REMOVED and changed[at]['evidence']!='a'
    with pytest.raises(ValueError,match='SINGLE_ROW'):
        m.suppress(changed,m.ANTECEDENT)


def test_positive_contribution_leave_out_keeps_negative_legs_and_floating():
    def row(key,kind,before,after,net,cash):
        return dict(key=key,kind=kind,before=before,after=after,net=D(net),cash=D(cash),settlement_mark=D(net)-D(cash))
    a=row(('JM2409','SHORT','2024-06-19'),'UNLOCKED','P7_PRODUCT_NET_LOSS_STREAK','FILLED','12','10')
    b=row(('JM2601','SHORT','2025-09-26'),'LOST','FILLED','SAME_CLOCK_CHANGE_OR_OCCUPIED','-8','-7')
    c=row(('JM2601','LONG','2025-11-20'),'REMOVED','FILLED','NO_REQUEST','2','2')
    quarters = [dict(end=str(i),net=D(5 if i==0 else 1 if i==11 else 0)) for i in range(13)]
    result = m.concentration_table([a,b,c],quarters,D(6))
    assert result['without_best']==D(-6) and result['without_top3']==D(-8)
    assert result['monthly']['JM2601']==dict(net=D(-6),cash=D(-5),settlement_mark=D(-1),count=2,without=D(12))
    assert result['quarterly'][0]['without']==D(1)
    assert result['groups']['P7']['net']==D(12)
    assert result['groups']['OCCUPIED_OR_SAME_CLOCK']['net']==D(-8)
