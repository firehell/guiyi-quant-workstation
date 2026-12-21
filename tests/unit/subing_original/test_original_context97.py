from datetime import datetime, timedelta, timezone
from fractions import Fraction

import pytest

from scripts.research import subing_original_context97 as audit


def _bars(values):
    start = datetime(2026,3,2,1,tzinfo=timezone.utc)
    rows = []
    for i, value in enumerate(values):
        at = start + timedelta(minutes=15*i)
        rows.append(dict(bar_end=at, confirmed_at=at+timedelta(microseconds=1), epoch=0,
                         completed=True, quality='VERIFIED', factor_ready=True, source=str(i), ema=str(value)))
    return rows


def test_prior_run_is_cumulative_and_ignores_target_and_future_ema():
    bars = _bars([10, 9, 10, '11.5', 13, 20, 5])
    observed = audit.ema_run(bars,5)
    assert (observed['movement'], observed['moves'], observed['direction'], observed['stop_direction']) == ('4', 3, 1, -1)
    assert observed['start_source']=='1' and observed['end_source']=='4' and observed['stop_source']=='0'
    assert observed['roots_to_target']==6
    bars[5]['ema'] = '999'
    bars[6]['ema'] = '888'
    assert audit.ema_run(bars,5) == audit.ema_run(bars[:6],5) == observed


def test_does_not_look_past_flat_quality_gap_or_delayed_predecessor():
    assert audit.ema_run(_bars([9,8,8,7]),3)['status']=='FLAT'
    assert audit.ema_run(_bars([9,8,7,6]),3)['status']=='RUN_START_UNPROVEN'
    bars = _bars([10,9,10,11,12])
    bars[0]['quality'] = 'MISSING'
    assert audit.ema_run(bars,4)['status']=='RUN_START_UNPROVEN'
    bars[3]['confirmed_at'] = bars[4]['bar_end']
    assert audit.ema_run(bars,4)['status']=='PRIOR_LINE_UNPROVEN'


def test_leave_month_refuses_one_class_and_orders_independent_axes():
    def row(name, contract, day, axis, label, value):
        return dict(case_ids=[name], key=('jm',contract,'15m',day,'unused','LONG'),
                    axis=axis, human=label, source=name, run_ratio=value)
    target = row('target','JM2605','2026-03-31',1,'NEAR','1')
    same_month = row('alias','JM2605.DCE','2026-03-03',1,'FAR','3')
    negative = row('negative','JM2505','2025-03-03',-1,'FAR','2')
    other_near = row('near','JM2509','2025-07-03',1,'NEAR','2')
    other_far = row('far','JM2601','2025-12-03',1,'FAR','4')
    base = [target,same_month,negative,other_near]
    assert audit.leave_month(target,base,'run_ratio')['reason']=='MISSING_FAR_CLASS'
    assert audit.leave_month(target,[*base,other_far],'run_ratio')['verdict']=='NEAR'


@pytest.mark.skipif(not (audit.data.OUTPUT/'market'/f'{audit.MARKET74}.json').is_file(),
                    reason='Requires fixed local market and already answered geometry')
def test_real_54_market_cases_and_same_group_counterexample():
    result = audit.study()
    rows = {tuple(r['case_ids']):r for r in result['rows']}
    assert len(rows)==54
    a33,a29,a34 = (rows[(name,)] for name in ('A33','A29','A34'))
    assert all(r['display']['includes_run_proof'] for r in (a33,a29,a34))
    assert tuple(Fraction(r['run']['movement']) for r in (a33,a29,a34))==tuple(
        map(Fraction, ('67.575445','66.854008','74.915121')))
    assert Fraction(a34['run_ratio']) < Fraction(a33['run_ratio']) < Fraction(a29['run_ratio'])
    s = result['cohort']['run_ratio']
    assert s['same_month']['min_errors']==10 and s['same_group']['min_errors']==13
    assert s['same_month']['shared_trend_inversions']==24
    assert s['leave_month']=={'FAR/UNPROVEN':13,'NEAR/FAR':5,'NEAR/NEAR':2,'NEAR/UNPROVEN':34}
    assert rows[('A12c',)]['run']['direction']==rows[('A7b',)]['run']['direction']==-1
    assert Fraction(rows[('A12c',)]['run_ratio'])>Fraction(rows[('A7b',)]['run_ratio'])
