from collections import Counter

import pytest

from scripts.research import subing_original_alignment75 as a


@pytest.fixture(scope='module')
def report():
    pin = a.study()
    assert pin=='eb82fd762ac541aff4a741488afcf75adc86894648841da7bca30fc482314ec0'
    return a.old.read(a.OUTPUT,pin)


def test_historical_rows_do_not_gain_a_later_answer(report):
    market = a.old.read(a.gate.OUTPUT/'market',a.MARKET)
    rows = report['rows']
    assert len(rows)==1379
    assert sum(r['clear'] for r in rows)==518
    for x,r in zip(rows,market['rows'],strict=True):
        assert (x['at'],x['source'],x['side'])==(r['at'],r['source'],r['side'])
        assert a.e.AT(r['known'])<a.e.AT(report['available'])
        assert not r['lanes']['actual']['original']['action'].startswith('OPEN_')
        if not x['clear']:
            assert not x['admissions'] and not x['review']['action'].startswith('OPEN_')


def test_single_chart_dependence_and_cross_contract_support_are_different(report):
    rows = [x for x in report['rows'] if x['review']['action'].startswith('OPEN_')]
    assert Counter(x['side'] for x in rows)=={'LONG':125,'SHORT':9}
    assert Counter(y for x in rows for y in x['fragile'])=={'A33':95,'A13a':1,'A30':6,'A31':3}
    assert all(set(r['fragile'])==set(r['review']['near']) for r in rows if r['fragile'])
    assert sum(x['other']['action']=='OPEN_LONG' for x in rows)==91
    assert all(x['other']['action']!='OPEN_SHORT' for x in rows)
    assert all(x['contract']=='JM2605' and len(x['admissions'])==4 for x in rows if x['side']=='SHORT')
    assert sum('intersection' in x['admissions'] for x in rows)==62
    assert sum('median' in x['admissions'] for x in rows)==94
    assert a.summary(report['rows'])==report['summary']
