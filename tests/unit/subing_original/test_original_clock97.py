"""Synthetic A26 endpoints. No unsealed market data or simulated orders."""
from datetime import date,datetime,time,timedelta

import pytest

from scripts.research import subing_original_clock97 as m
from tests.unit.subing_original.test_original_forward93 import BJT,CONTRACT,MINUTE,_bar


def example(day=date(2026,12,15)):
    start = datetime.combine(day,time(9),BJT)
    prior = day-timedelta(days=1)
    yesterday = datetime.combine(prior,time(15),BJT)
    sessions = (m.shared.Session(day,start,start+75*MINUTE),)
    when = start+60*MINUTE
    rows = {
        '15m':[_bar(start+15*MINUTE,1278,1282,'0',low=1265),
               _bar(start+30*MINUTE,1270,1280,'0',low=1267),
               _bar(start+45*MINUTE,1268,1278,'0',low=1267),
               _bar(when,1258,1276,'-2')],
        '30m':[_bar(yesterday,1274,1283,'2','1'),
               _bar(start+30*MINUTE,1270,1281,'2','1'),
               _bar(when,1258,1279,'0','1')],
        '60m':[_bar(yesterday-60*MINUTE,1279,1286,'-2'),
               _bar(yesterday,1274,1284,'-2'),
               _bar(when,1258,1282,'-2')],
        '1d':[],
    }
    return rows,when,prior,sessions,m.PriorityCursor('jm',CONTRACT,'test-97')


def run(rows,when,prior,sessions,cursor,previous=None):
    tape = m.periods.adm.TAPE(dict(product='jm',physical_contract=CONTRACT,
                              frequencies={f:dict(bars=r) for f,r in rows.items()}))
    return m.same_close(tape,when,prior,sessions,cursor,previous)


def test_a26_requires_two_real_qualifications_and_is_idempotent():
    rows,when,prior,sessions,cursor = example()
    for f in ('30m','60m'):
        rows[f][-1]['source'] = rows['15m'][-1]['source']
    result,updated = run(rows,when,prior,sessions,cursor)
    assert [r['action'] for r in result['signals']]==['OPEN_SHORT','OPEN_SHORT']
    assert result['qualified']==('15m','30m') and result['manager']=='30m'
    assert result['review']=='A26_OPEN_ONCE_MANAGED_BY_LARGEST'
    repeat,unchanged = run(rows,when,prior,sessions,updated,when)
    assert repeat['review']=='REPLAY_NO_CHANGE' and unchanged==updated and repeat['manager'] is None
    rows['60m'][-1]['source'] = '9'*64
    with pytest.raises(ValueError,match='PRIORITY14'):
        run(rows,when,prior,sessions,updated,when)


def test_no_backdating_or_raw_cross_as_qualification():
    early,_ = run(*example(date(2026,12,10)))
    assert early['relation']=='SAME_SIDE' and not early['qualified'] and not early['manager']
    assert all(s['geometry']=='UNPROVEN' for s in early['signals'])


@pytest.mark.parametrize('index',[-1,-2])
def test_warming_period_does_not_become_absence_of_cross(index):
    rows,when,prior,sessions,cursor = example()
    rows['60m'][index]['factor_ready'] = False
    incomplete,updated = run(rows,when,prior,sessions,cursor)
    assert updated==cursor and incomplete['review']=='WAIT_INCOMPLETE_ENDPOINT'
    assert incomplete['unavailable']==['60m'] and incomplete['manager'] is None


def test_conflicting_raw_cross_blocks_simultaneous_pair():
    rows,when,prior,sessions,cursor = example()
    rows['60m'][-1]['dif'] = '0'
    result,_ = run(rows,when,prior,sessions,cursor)
    assert result['relation']=='OPPOSITE_SIDES' and result['qualified']==('15m','30m')
    assert result['review']=='WAIT_OPPOSITE_PERIOD_CROSSES' and result['manager'] is None


@pytest.mark.parametrize('bad',['missing','day','clock','previous','contract','future'])
def test_endpoint_binding_and_prefix(bad):
    rows,when,prior,sessions,cursor = example()
    before,_ = run(rows,when,prior,sessions,cursor)
    if bad=='missing':
        rows['60m'].pop()
    if bad=='day':
        rows['60m'][-1]['trading_day'] = str(prior)
    if bad=='clock':
        rows['30m'][-1]['confirmed_at'] = when.isoformat()
    if bad=='contract':
        cursor = m.PriorityCursor('jm','JM2709','test-97')
    if bad=='future':
        rows['15m'].append(_bar(when+15*MINUTE,1500,1350,'20'))
        assert before==run(rows,when,prior,sessions,cursor)[0]
        return
    with pytest.raises(ValueError,match='CLOCK97|PRIORITY14'):
        run(rows,when,prior,sessions,cursor,when-MINUTE if bad=='previous' else None)


def test_missing_last_upper_is_not_silently_replaced_by_an_older_bar():
    rows,when,prior,sessions,cursor = example()
    rows['30m'].pop(-2)
    with pytest.raises(ValueError,match='CLOCK97_PREFIX_30m'):
        run(rows,when,prior,sessions,cursor)


def test_strict_upper_and_no_silent_requalification_at_same_close():
    rows,when,prior,sessions,cursor = example()
    rows['30m'][-2]['ema'] = '1260'
    rows['30m'][-1]['ema_slope'] = '19'
    rows['30m'][-1]['dif'] = '2'
    event,_ = run(rows,when,prior,sessions,cursor)
    signal, = event['signals']
    assert signal['reason']=='A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
    assert signal['upper']['30m']['source']==rows['30m'][-2]['source']
    assert not event['qualified']


@pytest.mark.skipif(not (m.OUTPUT/f'{m.RESULT}.json').exists(),reason='local sealed inputs required')
def test_shared_market_readback_and_diagnostics():
    result = m.chain.read(m.OUTPUT,m.RESULT)
    summary = result['summary']
    assert summary['signals']==12734 and summary['jm_parity']==1010
    assert summary['complete_relations']==dict(SINGLE=11565,SAME_SIDE=539,OPPOSITE_SIDES=26)
    assert summary['reviews']['WAIT_INCOMPLETE_ENDPOINT']==18
    assert summary['portfolio']['batches']==10924
    assert not any(e['manager'] or e['qualified'] for e in result['records'])
    path = m.explain()
    assert path.stem=='ec6f7fd4b5e36bf5f860be9078e883d034352bb8f4cee1e16783e258c8b8d66f'
    groups = m.chain.read(path.parent,path.stem)['cases']
    gaps = [e for e in groups if e['geometry_only']]
    assert len(groups)==13 and len(gaps)==3
    assert all(e['signals'][1]['EXCLUDE_DAY']['donors']==0 for e in gaps)
    both = [e for e in groups if all(s['EXCLUDE_DAY']['geometry']=='NEAR' for s in e['signals'])]
    assert len(both)==1 and both[0]['contract']=='JM2405'
    assert both[0]['signals'][0]['reason']=='A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
