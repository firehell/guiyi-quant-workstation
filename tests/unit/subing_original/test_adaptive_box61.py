from copy import copy
from dataclasses import replace

import pytest

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_box61 as study


@pytest.fixture(scope='module')
def prepared():
    return study.history.prepare()


def test_entire_historical_market_reproduces_the_exact_late_witness(prepared):
    report = study.report(prepared)
    rows, waits = report['targets'], report['waits']
    assert len(rows)==1379
    assert sum(report['early'].values())==573 and sum(report['late'].values())==806
    assert report['early'][study.box.WAIT]==32 and report['late'][study.box.WAIT]==17
    assert study.waits(prepared)==waits
    assert payload_hash(waits)=='59a49c4c9b281702dceaad5ddcda087894a131d8a4295e45245ee2219cc4a452'
    for row in rows:
        assert (row['at'] in waits)==(row['verdict']==study.box.WAIT)
        if row['at'] in waits:
            assert row['prior_30']['known_at']<row['at']<row['confirmed_at']


def test_early_wait_uses_only_the_available_physical_prefix(prepared):
    _, physical, _ = prepared
    at = study.box.AT('2023-03-07T14:15:00+00:00')
    witness = study._scan(prepared)[at]
    tape = physical[witness['contract']]
    before = [r for r in tape.data['30m'] if study.box.AT(r['confirmed_at'])<at]
    frame = study.box.replay_native(witness['contract'],before)[-1]
    assert witness['prior_30']==study.box.describe(frame)
    assert study.box.evaluate_box(frame,witness['close'])==study.box.WAIT
    assert study._waits({at:witness})[at]=='e549c9d3647564b46c55eb62958a3b2132f5d759fb16461693363e603409ecb0'


def test_incomplete_calendar_stops_before_using_any_witness(prepared):
    execution, physical, seam = prepared
    with pytest.raises(ValueError, match='BOX61_DAYS_OR_SEAM'):
        study.waits((replace(execution,calendar=execution.calendar[1:]),physical,seam))


def test_gap_and_missing_cross_do_not_pass_even_with_modified_content_hash(prepared):
    execution, physical, seam = prepared
    old = physical['JM2305']
    changed = copy(old)
    band = old.item['frequencies']['30m']
    first = next(i for i,r in enumerate(band['bars']) if r['phase']=='OWNED')
    shorter = band['bars'][:first]+band['bars'][first+1:]
    changed.item = dict(old.item,frequencies=dict(old.item['frequencies'],**{'30m':dict(band,bars=shorter)}))
    changed.data = dict(old.data,**{'30m':shorter})
    changed.identity = payload_hash(changed.item)
    with pytest.raises(ValueError, match='BOX61_OWNED_COVERAGE_30m'):
        study.waits((execution,dict(physical,JM2305=changed),seam))

    changed = copy(old)
    crosses = old.item['crossings']
    changed.item = dict(old.item,crossings=dict(crosses,**{'15m':crosses['15m'][1:]}))
    changed.identity = payload_hash(changed.item)
    with pytest.raises(ValueError, match='BOX61_CROSS_COVERAGE'):
        study.waits((execution,dict(physical,JM2305=changed),seam))

    changed = copy(old)
    assert first>0
    shorter = band['bars'][1:]
    changed.item = dict(old.item,frequencies=dict(old.item['frequencies'],**{'30m':dict(band,bars=shorter)}))
    changed.data = dict(old.data,**{'30m':shorter})
    changed.identity = payload_hash(changed.item)
    with pytest.raises(ValueError, match='BOX61_PHYSICAL_SET'):
        study.waits((execution,dict(physical,JM2305=changed),seam))
