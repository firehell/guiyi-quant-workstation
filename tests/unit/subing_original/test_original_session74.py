from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_session74 as audit


DT = audit.tape.DT


@pytest.fixture(scope='module')
def archive():
    if not (audit.tape.inputs.MARKET.is_file() and audit.tape.REPORT.is_file()):
        pytest.skip('Requires local opened five21 archive')
    data = audit.tape.load()
    block, = (x for x in data['segments'] if x['contract']=='JM2309')
    return data, block, audit.entry.batch27._jm_clock()


def test_first_night_is_owned_by_new_month_without_borrowing_outgoing_price(archive):
    data, block, calendar = archive
    at = DT('2023-04-13T21:05:00+08:00')
    day = date(2023,4,14)
    assert calendar[0][str(at.date())]=='JM2305' and calendar[0][str(day)]=='JM2309'
    history = audit.entry.A32History(block,calendar)
    witness, info = history.for_end(at,day)
    assert witness.witness.expected_end==DT('2023-04-13T15:00:00+08:00')
    assert witness.witness.average.bar.contract=='JM2309'
    assert (info['close'],info['ema21'])==(D(1538),D('1546.646949'))
    local = SimpleNamespace(product='jm',contract='JM2309',frequency='5m',bar_end=at,trading_day=day)
    assert audit.entry._upper15(data,calendar,local)==(witness,info)
    with pytest.raises(ValueError,match='5M_IDENTITY'):
        history.for_end(at,at.date())
    with pytest.raises(ValueError,match='5M_IDENTITY'):
        history.for_end(at-timedelta(minutes=1),day)
    local.contract = 'JM2305'
    with pytest.raises(ValueError,match='5M_IDENTITY'):
        history.prior(local)


def test_same_end_is_never_used_even_after_advancing_the_cached_kernel(archive):
    _,block,calendar = archive
    history = audit.entry.A32History(block,calendar)
    at = DT('2023-04-13T21:15:00+08:00')
    day = date(2023,4,14)
    later, _ = history.for_end(at+timedelta(minutes=5),day)
    assert later.witness.expected_end==at
    before = history.for_end(at,day)
    assert before[0].witness.expected_end==DT('2023-04-13T15:00:00+08:00')
    fast, slow = block['series']
    prefix = dict(slow,rows=[r for r in slow['rows'] if DT(r[0])<at])
    assert audit.entry.A32History(dict(block,series=[fast,prefix]),calendar).for_end(at,day)==before


def test_incomplete_session_or_prior_must_not_skip_back(archive):
    data,block,calendar = archive
    at = DT('2023-04-13T21:05:00+08:00')
    fast,slow = block['series']
    prefix = [r for r in slow['rows'] if DT(r[0])<at]
    for rows in (prefix[:-1],prefix[:-2]+prefix[-1:],
                 prefix[:-1]+[[prefix[-1][0],'2023-04-14',*prefix[-1][2:]]]):
        history = audit.entry.A32History(dict(block,series=[fast,dict(slow,rows=rows)]),calendar)
        with pytest.raises(ValueError,match='EMA_ADJACENCY'):
            history.for_end(at,date(2023,4,14))
    with pytest.raises(ValueError,match='5M_OWNER_CLOCK'):
        audit.entry.A32History(dict(block,series=[dict(fast,rows=fast['rows'][:-1]),slow]),calendar)
    with pytest.raises(ValueError,match='RANK1'):
        audit.entry.A32History(block,({**calendar[0],block['since']:'JM2305'},calendar[1]))
    first = audit.entry.A32History(data['segments'][0],calendar)
    with pytest.raises(ValueError,match='EMA_ADJACENCY'):
        first.for_end(DT('2023-01-03T09:05:00+08:00'),date(2023,1,3))


def test_compare_all_actual_signals_and_preserve_unobserved_decisions(archive):
    report = audit.study()
    assert report['counts']['old_missing']==216 and report['counts']['uses_warmup']==54
    assert report['counts']['verified']==49701 and report['counts']['missing_calendar']==6
    rows = [e for group in report['segments'] for e in group['events']]
    assert len(rows)==1972 and all(r['upper']<r['at'] for r in rows)
    changed, = [r for r in rows if r['old_missing'] and r['before']!=r['after']]
    assert (changed['contract'],changed['at'],changed['after'])==(
        'JM2409',DT('2024-04-10T21:15:00+08:00'),'DO_NOT_OPEN')
    assert changed['same_end_diff'] and changed['sma_veto_diff']
    assert report['groups']['all']['changes']['WAIT_EVIDENCE_DO_NOT_OPEN']==283
    assert report['groups']['all']['changes']['OBSERVE_DO_NOT_OPEN']==20
    supplemental = audit.calibration(report)
    a = supplemental['actions']
    assert a['as_of']['near']==a['as_of']['OPEN_SHORT']==0
    assert [a[x]['OPEN_SHORT'] for x in ('earlier','other_contract','omit_K1','omit_K2','omit_K3')]==[96,68,90,57,96]
    examples = {x['example']:x['lanes'] for x in supplemental['rows'] if x['example']}
    assert examples['K3']['earlier']==dict(near=['K2'],action='OPEN_SHORT')
    assert examples['K3']['other_contract']['action']=='WAIT_EVIDENCE'
    for key in ('A32-1','A32-2'):
        assert all(row['action']=='DO_NOT_OPEN' for row in examples[key].values())
