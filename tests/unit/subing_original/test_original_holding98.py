"""Isolated tests using the existing synthetic 93 route fixture."""
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_holding98 as audit
from tests.unit.subing_original import test_original_route93 as fixture


def archived_round(tmp_path, stop):
    one,prepared=fixture.prepare(tmp_path)
    one.through(stop)
    execution,parts,start=prepared
    execution.minutes=execution.minutes[:stop]
    account=one.book
    commands=[c for c in account.tape if isinstance(c,(audit.shared.p9.Basis,audit.shared.SubmitOpenings))]
    basis,order=commands
    opening,*exits=(audit.single.chain.wire(asdict(f)) for f in account.fills)
    closed=dict(exit=exits[-1]['fill_at']) if not account.positions else None
    path=SimpleNamespace(signal_at=basis.bar_end.isoformat(),contract=basis.contract,
        position=opening['decision_id'],side=opening['side'],opening=opening,exits=exits,closed=closed)
    return (execution,parts,start),path,basis,order,audit.single.chain.wire(one.managed)


@pytest.mark.parametrize('stop,ending,closed',[(61,3,False),(90,0,True)])
def test_given_open_and_closed_paths_use_same_physical_receipts(tmp_path,stop,ending,closed):
    prepared,path,basis,order,rows=archived_round(tmp_path,stop)
    market=audit.Market(*prepared[:2])
    got=audit.replay_round(market,path,basis,order,1,rows)
    assert not got['stopped'] and got['first_path_gap'] is None
    assert got['verified_clocks']==got['active_clocks']
    assert got['archived_closed'] is closed
    assert got['entry_receipt_owner']==path.position and len(set(got['books'].values()))==2
    assert not any(got['archive_legs_gap'].values()) and got['archive_management_gap'] is None
    for lane in got['ending'].values():
        assert (sum(x['quantity'] for x in lane['position']['lots']) if lane['position'] else 0)==ending


def test_live_old_leg_roll_is_explicit_shared_gap_and_single_uses_old_quotes(tmp_path):
    (execution,parts,_),path,basis,order,rows=archived_round(tmp_path,61)
    old=path.contract
    new='JM2709'
    first=execution.calendar[0]
    s,=first.sessions
    one_day=timedelta(days=1)
    next_day=replace(s,trading_day=s.trading_day+one_day,start=s.start+one_day,end=s.end+one_day,
                     known_at=s.known_at+one_day,source_identity='isolated-next-day')
    execution.calendar=(*execution.calendar,replace(first,sessions=(next_day,)),
                        replace(first,contract=new,sessions=(next_day,)))
    execution.rank1_by_day[next_day.trading_day]=new
    execution.settlement[next_day.trading_day]=execution.settlement[s.trading_day]
    ex=execution.minutes[-1]

    def minute(n,contract):
        dt=next_day.start+fixture.ONE*n
        bar=replace(ex.execution.bar,physical_contract=contract,bar_end=dt,confirmed_at=dt,
                    trading_day=next_day.trading_day,session_open_at=next_day.start,session_close_at=next_day.end,
                    source_identity=f'isolated-roll:{contract}:{n}')
        facts=replace(ex.execution.facts,physical_contract=contract,trading_day=next_day.trading_day)
        return replace(ex,execution=replace(ex.execution,bar=bar,facts=facts),received_at=dt,
                       facts_known_at=next_day.known_at,active_rank1=contract==new)

    execution.minutes=(*execution.minutes,*(minute(n,k) for n in (1,2) for k in (new,old)))
    part=parts[old]
    alternate=type(part).__new__(type(part))
    item=part.item | dict(physical_contract=new)
    alternate._index(item,audit.single.chain.digest(item),{f:dict(owned_status='VERIFIED') for f in part.data})
    market=audit.Market(execution,parts | {new:alternate})
    result=audit.replay_round(market,path,basis,order,1,rows)
    assert result['stopped']['shared']['reason']=='PORTFOLIO93_OUTGOING_LEG_MANAGEMENT_UNPROVEN'
    assert result['stopped']['shared']['at']==next_day.start+fixture.ONE
    assert 'single' not in result['stopped'] and not result['first_path_gap']
    assert result['turns'][0]['remaining']==3
    assert result['replayed_legs']['single'][-1][1]==old
    assert result['replayed_legs']['single'][-1][9]==f'isolated-roll:{old}:2'
    assert result['ending']['shared']['position'] is not None
