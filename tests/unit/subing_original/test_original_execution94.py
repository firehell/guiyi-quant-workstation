from collections import Counter
from datetime import date, datetime
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.market_data.domain import CanonicalBar, MarketSeriesResult
from scripts.research import subing_original_execution94 as execution


@pytest.fixture(scope='module')
def march_owners():
    fold=execution.execution.read_fold(execution.FOLD9)
    return {d:c for d,c in fold.rank1_by_day.items() if execution.REHEARSAL[0]<=d<=execution.REHEARSAL[1]}


def test_rehearsal_keeps_real_minute_inventory_fees_and_exact_settlement(march_owners):
    snapshot=execution.archived(march_owners)
    assert len(snapshot.minutes)==4140 and len(snapshot.calendar)==len(snapshot.settlement)==12
    assert snapshot.sources['parent_snapshot']==execution.FOLD9 and len(snapshot.turnover_gaps)==55
    assert not snapshot.sources['missing_outgoing'] and all(m.active_rank1 for m in snapshot.minutes)
    assert set(snapshot.physical_settlement)=={(c,d) for d,c in march_owners.items()}
    assert Counter(m.execution.bar.trading_day for m in snapshot.minutes)==dict.fromkeys(march_owners,345)
    assert snapshot.settlement[date(2026,3,16)]==D('1181') and snapshot.settlement[date(2026,3,31)]==D('1175.5')
    terms=snapshot.minutes[0]
    assert (terms.minimum_order,terms.maximum_order,terms.execution.facts.tick_size,terms.execution.facts.multiplier)==(1,2000,D('.5'),D(60))
    assert terms.execution.facts.fees.close_today_rate==D('.0001')


def test_archive_refuses_skipped_market_day_wrong_contract_and_out_of_scope(march_owners):
    days=list(march_owners)
    for wrong in ({days[0]:'JM2701'},{days[0]:'JM2605',days[2]:'JM2605'}):
        with pytest.raises(execution.ExecutionBlocked,match='ARCHIVED_CALENDAR_OR_RANK1'):
            execution.archived(wrong)
    with pytest.raises(execution.ExecutionBlocked,match='RESEARCH_WINDOW'):
        execution.archived({date(2026,4,1):'JM2605'})
    with pytest.raises(execution.ExecutionBlocked,match='TRADING_DAY_ORDER'):
        execution.archived(dict(reversed(list(march_owners.items()))))


def test_forward_window_never_reads_future_market_and_lists_the_outgoing_leg(monkeypatch):
    monkeypatch.setattr(execution,'_now',lambda:datetime(2026,12,14,12,tzinfo=execution.roll.SHANGHAI))
    ranks={date(2026,12,15):'JM2701',date(2026,12,16):'JM2705'}
    # None would fail immediately if the function touched any MDS operation.
    with pytest.raises(execution.ExecutionBlocked,match='TRADING_DAY_NOT_COMPLETED') as err:
        execution.build(None,ranks)
    assert [(r['contract'],r['trading_day'],r['rank1']) for r in err.value.gaps]==[
        ('JM2701','2026-12-15',True),('JM2705','2026-12-16',True),('JM2701','2026-12-16',False)]
    assert all('DAY_SETTLEMENT' in r['missing'] for r in err.value.gaps)


def test_first_trading_date_is_unavailable_until_its_last_real_session_closes(monkeypatch):
    day=date(2026,12,15)
    sh=execution.roll.SHANGHAI
    monkeypatch.setattr(execution,'_now',lambda:datetime(2026,12,15,10,tzinfo=sh))
    market=SimpleNamespace(calendar_day_facts=lambda **_:((day,True),),
                           main_contracts=lambda **_:(SimpleNamespace(trade_date=day,contract='JM2701'),),
                           session_windows=lambda **_:(SimpleNamespace(end=datetime(2026,12,15,15,tzinfo=sh)),))
    with pytest.raises(execution.ExecutionBlocked,match='TRADING_DAY_NOT_COMPLETED') as err:
        execution.build(market,{day:'JM2701'})
    assert err.value.gaps[0]['missing'][0]=='COMPLETED_SESSION_OR_END'


class OneDayMDS:
    """Adapter-shaped test double using inputs of the already verified March day only."""

    def __init__(self, reference, *, drift=False):
        self.day=next(iter(reference.rank1_by_day))
        self.contract=reference.rank1_by_day[self.day]
        self.sessions=tuple(SimpleNamespace(trading_day=s.trading_day,start=s.start,end=s.end) for
                            s in reference.calendar[0].sessions)
        self.bars=tuple(CanonicalBar(m.received_at,self.day,*(getattr(m.execution.bar,k) for k in execution.roll.FIELDS),
                      reference.turnover[m.received_at],m.execution.bar.open_interest) for m in reference.minutes)
        if drift:
            b=self.bars[0]
            assert b.high>b.low
            changed=CanonicalBar(b.bar_end,b.trading_day,b.low if b.open!=b.low else b.high,b.high,b.low,b.close,
                                 b.volume,b.turnover,b.open_interest)
            self.bars=(changed,*self.bars[1:])

    def calendar_day_facts(self,**kwargs):
        return ((self.day,True),)

    def main_contracts(self,**kwargs):
        return (SimpleNamespace(trade_date=self.day,contract=self.contract),)

    def session_windows(self,**kwargs):
        from app.market_data.aggregation import SessionWindow
        return tuple(SessionWindow(w.start,w.end) for w in self.sessions)

    def expected_contract_replay_endpoints(self,**kwargs):
        return tuple((b.bar_end,b.trading_day) for b in self.bars)

    def query(self, query):
        assert (query.symbol,query.contract,query.start,query.end)==(
            'jm',self.contract,self.sessions[0].start,self.sessions[-1].end)
        return MarketSeriesResult(dict(symbol='jm',contract=self.contract,frequency='1m',series_kind='contract'),
                                  self.bars,(self.bars[0].bar_end,self.bars[-1].bar_end),())


def test_mds_day_matches_all_physical_fields_and_drift_fails_before_replay(march_owners):
    first=next(iter(march_owners))
    rank={first:march_owners[first]}
    frozen=execution.archived(rank)
    actual=execution.build(OneDayMDS(frozen),rank)
    assert actual.sources['source']=='MDS_CANONICAL_READBACK' and actual.sources['snapshot']!=frozen.sources['snapshot']
    assert actual.settlement==frozen.settlement and len(actual.minutes)==len(frozen.minutes)
    assert all(x.execution.facts==y.execution.facts and x.execution.bar.source_identity!=y.execution.bar.source_identity
               for x,y in zip(actual.minutes,frozen.minutes,strict=True))
    with pytest.raises(execution.ExecutionBlocked,match='MDS_REHEARSAL_CANONICAL_DRIFT'):
        execution.build(OneDayMDS(frozen,drift=True),rank)
