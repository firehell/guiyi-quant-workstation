from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_minutes98 as minutes


DAY = '2024-01-02'


def payload():
    sessions = [dict(start=DAY+'T01:00:00+00:00',end=DAY+'T01:02:00+00:00')]
    rows = [dict(bar_end=DAY+f'T01:0{i}:00+00:00',trading_day=DAY,
                 open='100',high='102',low='98',close='101',volume='4',turnover='401',open_interest='10')
            for i in (1,2)]
    terms = dict(facts=dict(trading_day=DAY,physical_contract='JM2405',source_id='daily-terms',
                           limit_down='85',limit_up='115',tick_size='1'),settlement='101',maximum_qty=None)
    target = dict(window='2024q1',product='jm',contract='JM2405',days=[DAY],role='rank1',
                  clock=None,reference=minutes.payload_hash(rows),count=2,source=None,
                  next_contract=None,previous_day=None)
    return dict(schema=minutes.VERSION,target=target,source=dict(contract='JM2405',frequency='1m',partitions=[1]),
                days=[dict(day=DAY,sessions=sessions,bars=rows,terms=terms)])


def manifest(body, proof, segment):
    return dict(schema=minutes.VERSION,window='2024q1',scope=minutes.WINDOWS['2024q1'],products=minutes.PRODUCTS,
                universe=minutes.inv.INDEX,roll=minutes.inv.ROLL,s05=minutes.inv.coverage.ARCHIVES['2024q1'],
                entries=[dict(target=body['target'],payload=segment,**proof)])


def test_content_addressed_restore_includes_real_minute_details_and_separates_unknown_bounds(tmp_path):
    body = payload()
    proof = minutes.validate(body)
    assert proof['status']=='CANONICAL_MATCH'
    assert proof['gaps']=={'order_maximum_unproven':[DAY]}
    segment = minutes.save(tmp_path/'segments',body,compressed=True)
    pin = minutes.save(tmp_path,manifest(body,proof,segment),compressed=False)
    day = minutes.restore_day(pin,'jm',date.fromisoformat(DAY),output=tmp_path)
    assert day['contract']=='JM2405' and day['bars'][0].turnover==D(401)
    assert len(day['sessions'])==1 and len(day['bars'])==2
    assert day['terms']['maximum_qty'] is None
    with pytest.raises(ValueError,match='DAY_NOT_VERIFIED'):
        minutes.read_day(pin,'jm',DAY,role='outgoing',output=tmp_path)


def test_bad_clock_and_changed_prices_are_not_qualified():
    body = payload()
    changed = deepcopy(body)
    changed['days'][0]['bars'][0]['high']='103'
    assert minutes.validate(changed)['status']=='REFERENCE_BAR_DRIFT'
    changed = deepcopy(body)
    changed['days'][0]['bars'].pop()
    with pytest.raises(ValueError,match='BODY_CLOCK'):
        minutes.validate(changed)
    changed = deepcopy(body)
    changed['days'][0]['terms']['facts']['physical_contract']='JM2409'
    with pytest.raises(ValueError,match='TERMS_IDENTITY'):
        minutes.validate(changed)


def test_same_old_leg_clock_allows_new_formal_minute_without_substitution():
    body = payload()
    t=body['target']
    t.update(role='outgoing',reference=None,clock=minutes.payload_hash([20240102090100,20240102090200]))
    assert minutes.validate(body)['status']=='CANONICAL_NEW_OUTGOING'
    t['clock']=minutes.payload_hash([20240102090200,20240102090300])
    with pytest.raises(ValueError,match='BODY_OUTGOING_CLOCK'):
        minutes.validate(body)


@pytest.mark.skipif(not all((minutes.OUTPUT/f'{pin}.json').is_file() for pin in minutes.PINS.values()),
                    reason='Fixed local MDS readback artifacts')
def test_frozen_day_reads_distinguish_rank_and_outgoing_contracts():
    pin = minutes.PINS['2023']
    earlier = minutes.restore_day(pin,'ta',date(2023,4,11),role='outgoing')
    active = minutes.restore_day(pin,'ta',date(2023,4,11))
    assert (earlier['contract'],active['contract'])==('TA2305','TA2309')
    assert len(earlier['bars'])==len(active['bars'])==345
    assert earlier['sessions']==active['sessions']
    assert earlier['bars'][0].bar_end==active['bars'][0].bar_end
    oil = minutes.restore_day(minutes.PINS['2024q1'],'sc',date(2024,3,29))
    assert oil['contract']=='SC2405' and oil['terms']['maximum_qty'] is None
    with pytest.raises(ValueError,match='DAY_NOT_VERIFIED'):
        minutes.read_day(minutes.PINS['2024q1'],'ec',date(2024,3,25),role='outgoing')


@pytest.mark.skipif(not (minutes.OUTPUT/f"{minutes.PINS['2023']}.json").is_file(),
                    reason='The local 2023 Canonical source snapshot is required')
def test_rollover_witness_exactly_matches_authoritative_old_and_new_physical_minutes():
    from scripts.research.subing_original_roll98 import MinuteBatch, witness_commands

    cases = {
        ('JM2305',date(2023,4,13),'rank1'): (
            'd8bdea65f9c8aac5ed54ae65e9f7f647956776f7b5ffa83d2f8726681651975f',
            '2181d104a3ab6e1c81f39543f0a99e161bec683c261404a8e56e6ddbcb89711a'),
        ('JM2309',date(2023,4,14),'rank1'): (
            '0ab4ca57b12f2e0fe636aa3c76b54858b9450239344c4656f3c061459a249df3',
            '17947df941422a875bc91a39b3149a9503cd1f68ddd085416a6bb5375c25fd68'),
        ('JM2305',date(2023,4,14),'outgoing'): (
            'fc2382046c0913b01e9122cdff6fee6b1a7a4c29742b4f6452fe49e70775817b',
            'eca13c4cdbeebd26ed7ae1d9f6e4a8eb5c9a13b057f4b5750db084694eebe2ca'),
    }
    observations = defaultdict(list)
    for command in witness_commands():
        if isinstance(command,MinuteBatch):
            for item in command.rows:
                bar = item.execution.bar
                assert bar.product=='jm' and bar.frequency=='1m'
                role = 'rank1' if item.active_rank1 else 'outgoing'
                observations[bar.physical_contract,bar.trading_day,role].append(item)
    assert observations.keys()==cases.keys()
    assert sum(map(len,observations.values()))==1035

    fields = ('bar_end','trading_day','open','high','low','close','volume','open_interest')
    for (contract,day,role),(bar_source,fact_source) in cases.items():
        frozen = minutes.restore_day(minutes.PINS['2023'],'jm',day,role=role)
        assert frozen['contract']==contract and frozen['source_sha256'] and len(frozen['sessions'])==4
        archived_terms = dict(frozen['terms']['facts'])
        archived_fees = dict(archived_terms.pop('fees'))
        assert archived_terms.pop('source_id')==archived_fees.pop('source_id')
        for canonical,item in zip(frozen['bars'],observations[contract,day,role],strict=True):
            bar, facts = item.execution.bar,item.execution.facts
            assert tuple(getattr(canonical,k) for k in fields)==tuple(getattr(bar,k) for k in fields)
            assert item.received_at==bar.confirmed_at==bar.bar_end
            session, = (s for s in frozen['sessions'] if s.start<bar.bar_end<=s.end)
            assert bar.session_open_at==session.start and bar.session_close_at==frozen['sessions'][-1].end
            assert bar.source_identity==f'{bar_source}:{bar.bar_end.isoformat()}'
            assert (item.minimum_order,item.maximum_order)==(frozen['terms']['minimum_qty'],frozen['terms']['maximum_qty'])
            actual = asdict(facts)
            fees = actual.pop('fees')
            assert actual.pop('source_id')==fees.pop('source_id')==fact_source
            assert minutes._wire(actual)==archived_terms and minutes._wire(fees)==archived_fees
