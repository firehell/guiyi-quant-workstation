from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_clock77 as audit


AT = datetime(2025, 4, 8, 3, 0, tzinfo=timezone.utc)
CONTRACT = 'JM2505'


def signal(at):
    return dict(at=at.isoformat(), confirmed_at=(at+audit.TICK).isoformat(), contract=CONTRACT,
                side='SHORT', action='OPEN_SHORT', frequency='15m', evidence='frozen-evidence')


def test_target_stream_only_changes_two_fields_on_the_six_exact_keys():
    old = [signal(AT+timedelta(minutes=30*i)) for i in range(7)]
    selected = {(r['contract'],audit.AT(r['at']),r['side']):{'15m':r,'30m':dict(source=i),
                'confirmed_at':r['confirmed_at']} for i,r in enumerate(old[:6])}
    new = [dict(r,entry_frequency='30m',entry_evidence=audit.payload_hash(dict(source=i))) if i<6 else r
           for i,r in enumerate(old)]
    assert audit.target_stream(old,new,selected)[AT]['entry_frequency']=='30m'
    with pytest.raises(ValueError, match='ONLY_MANAGER_FIELDS'):
        audit.target_stream(old,[dict(new[0],evidence='altered'),*new[1:]],selected)
    with pytest.raises(ValueError, match='ONLY_MANAGER_FIELDS'):
        audit.target_stream(old,[*new[:6],dict(new[6],entry_frequency='30m')],selected)


def setup_p7(at, start, end):
    known, day = at+audit.TICK, at.date()
    row = dict(signal(at),entry_frequency='30m')
    session = audit.chain.base.p7.SessionProof(day,start,end,start-audit.TICK,'paper-calendar')
    bar = SimpleNamespace(physical_contract=CONTRACT,trading_day=day,session_open_at=start,
                          confirmed_at=at,source_identity='physical-minute')
    minute = SimpleNamespace(active_rank1=True,received_at=at,facts_known_at=at,
                             execution=SimpleNamespace(bar=bar))
    market = SimpleNamespace(active={at:(minute,30)},sessions={(CONTRACT,day):(session,)})
    raw = audit._wire(dict(contract=CONTRACT,day=day,bar_end=at,known_at=known,independently_qualified=True,
                    source_identity=audit.payload_hash((audit.chain.base.entry.POLICY,row,bar.source_identity)),
                    completion=asdict(audit.chain.base.recovery.Completion(CONTRACT,'30m',at,known,session))))
    return row,market,raw


def account_with_review(witness):
    return dict(projections=dict(recoveries=[dict(allowed=True,evidence=witness)]),
                ledger_commands=[dict(after=30,command=dict(kind='ReviewOpportunity',value=dict(evidence=witness)))])


def test_p7_requires_raw_30m_completion_even_when_15m_eligibility_agrees():
    row,market,raw = setup_p7(AT,AT-timedelta(minutes=30),AT+timedelta(minutes=15))
    account = account_with_review(raw)
    normalized, originals = audit.p7_adapter(account,market,{AT:row})
    assert tuple(originals.values())==(raw,)
    assert account['projections']['recoveries'][0]['evidence']['completion']['frequency']=='30m'
    assert normalized['projections']['recoveries'][0]['evidence']['completion']['frequency']=='15m'
    wrong = dict(raw,completion=dict(raw['completion'],frequency='15m'))
    with pytest.raises(ValueError, match='P7_PERIOD_RECEIPT'):
        audit.p7_adapter(account_with_review(wrong),market,{AT:row})


def test_p7_cannot_recover_after_session_close_or_at_a_15m_only_clock():
    row,market,raw = setup_p7(AT,AT-timedelta(minutes=15),AT)
    empty = dict(projections=dict(recoveries=[]),ledger_commands=[])
    assert audit.p7_adapter(empty,market,{AT:row})[1] == {}
    with pytest.raises(ValueError, match='P7_PERIOD_RECEIPT'):
        audit.p7_adapter(account_with_review(raw),market,{AT:row})
    row,market,_ = setup_p7(AT,AT-timedelta(minutes=15),AT+timedelta(minutes=30))
    with pytest.raises(ValueError, match='P7_ELIGIBILITY_DIFFERS'):
        audit.p7_adapter(empty,market,{AT:row})
