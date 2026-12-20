from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_concentration59 as c


def round_path(contract, signal, cash, *, closed=True):
    opening = dict(quantity=4,gross='0',fee='3')
    exits = (dict(quantity=4,gross=str(cash+5),fee='2'),) if closed else ()
    return SimpleNamespace(contract=contract,signal_at=signal,side='LONG',opening=opening,exits=exits,
                           closed=dict(net=str(cash)) if closed else None)


def test_maximum_realized_closed_excludes_open_and_ties_use_earliest_signal():
    near = '2024-09-01T06:00:00+00:00'
    later = '2024-10-01T06:00:00+00:00'
    result = c.biggest_closed([round_path('JM2501',later,100),
                               round_path('JM2409',near,100),
                               round_path('JM2409',near,10000,closed=False)])
    assert result['anchor']==('JM2409','LONG',near)
    assert (result['net'],result['gross'],result['fee'])==(D(100),D(105),D(5))


def test_only_original_signal_is_suppressed_in_an_existing_entry_tape():
    at=datetime(2024,9,26,6,tzinfo=timezone.utc)
    sibling = datetime(2024,9,26,7,tzinfo=timezone.utc)
    record = dict(contract='JM2501',side='LONG',action='OPEN_LONG',evidence='original')
    unchanged = dict(record,action='DO_NOT_OPEN')
    rows = {at:record,sibling:unchanged}
    removed = c.suppress(rows,('JM2501','LONG',at.isoformat()))
    assert removed is record and rows[sibling] is unchanged
    assert rows[at]['action']=='WAIT_EX_POST59' and rows[at]['evidence']!='original'
    with pytest.raises(ValueError,match='EXACT_SIGNAL'):
        c.suppress(rows,('JM2501','LONG',at.isoformat()))


def test_recovery_prefix_excludes_the_exact_suppression_clock():
    clock = datetime.fromisoformat('2024-09-26T06:00:00.000001+00:00')
    past = dict(evidence={'known_at':'2024-09-26T06:00:00+00:00'},allowed=True)
    equal = dict(evidence={'known_at':clock.isoformat()},allowed=True)
    assert c.prior({'projections':{'recoveries':[past,equal]}},'recoveries',clock)==[past]
    c.protocol()


@pytest.mark.parametrize('field,value', [
    ('confirmed_at','2024-09-26T06:00:00.000002+00:00'),
    ('source','different-physical-source'),
    ('range_reason','DIFFERENT_ENTRY_CONTEXT'),
])
def test_suppressed_row_readback_requires_the_full_original_context(field,value):
    target = ('JM2501','LONG','2024-09-26T06:00:00+00:00')
    original = dict(contract=target[0],side=target[1],at=target[2],action='OPEN_LONG',evidence='original',
                    source='physical-source',confirmed_at='2024-09-26T06:00:00.000001+00:00',
                    range_reason='CONFIRMED')
    parent = dict(signal_decisions=[original])
    at = c.AT(target[2])
    rows = {at:original}
    c.suppress(rows,target,plan=c.RANK_PLAN)
    report = dict(omitted_technical_signal=original,signal_decisions=[rows[at]],
                  signals=c.continuous.w.payload_hash([rows[at]]))
    c.validate_signal_tape(parent,report,target,plan=c.RANK_PLAN,require_open=False)
    modified = dict(rows[at],**{field:value})
    report.update(signal_decisions=[modified],signals=c.continuous.w.payload_hash([modified]))
    with pytest.raises(ValueError,match='ONE_SIGNAL'):
        c.validate_signal_tape(parent,report,target,plan=c.RANK_PLAN,require_open=False)


def test_already_waiting_signal_remains_unchanged_and_has_no_attempt(monkeypatch):
    target = ('JM2501','LONG','2024-09-26T06:00:00+00:00')
    row = dict(contract=target[0],side=target[1],at=target[2],action='WAIT_EVIDENCE',evidence='original')
    parent = dict(signal_decisions=[row])
    report = dict(omitted_technical_signal=row,signal_decisions=[row],
                  signals=c.continuous.w.payload_hash([row]))
    c.validate_signal_tape(parent,report,target,plan=c.RANK_PLAN,require_open=False)
    altered = dict(row,action='WAIT_EX_POST59')
    with pytest.raises(ValueError,match='ONE_SIGNAL'):
        c.validate_signal_tape(parent,dict(report,signal_decisions=[altered],
            signals=c.continuous.w.payload_hash([altered])),target,plan=c.RANK_PLAN,require_open=False)
    snapshot = dict(run_id='empty',settled_net='0',fills=[],order_events=[],attempts=[],daily=[],
                    management=[],switches=[],projections=dict(recoveries=[],day_loss_triggers=[]))
    monkeypatch.setattr(c.cost52,'trace',lambda *_: ({},{},{},{}))
    monkeypatch.setattr(c.continuous,'compare_paths',lambda *_: [])
    monkeypatch.setattr(c.continuous.w,'inspect',lambda *_: dict(net=D(0),realized=D(0),close=D(0)))
    proof = c.reconcile(snapshot,snapshot,(target[0],target[1],c.AT(target[2])),None,None,D(0))
    assert proof['selected_attempt'] is None and proof['selected_events']==()
    assert proof['settled_difference']==D(0)
