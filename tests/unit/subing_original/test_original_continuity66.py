import pytest

from scripts.research import subing_original_continuity66 as s


def test_unproven_is_not_relabelled_as_a_rejection_or_an_open():
    row = dict(action='WAIT_EVIDENCE',reason='A24_SIGNED_GEOMETRY_UNPROVEN',
               range_reason='P17_RANGE_EXIT_CONFIRMED')
    assert s.comparison(row)=='GEOMETRY_ONLY'
    assert s.comparison(dict(row,range_reason='P18_UNPROVEN'))=='GEOMETRY_AND_P18_UNPROVEN'
    assert s.comparison(dict(row,action='DO_NOT_OPEN',reason='A16'))=='A16'
    with pytest.raises(ValueError,match='UNKNOWN_RULE'):
        s.comparison(dict(row,action='OPEN_LONG'))


def test_economic_equivalence_never_implies_source_equivalence():
    row = dict(bar_end='2026-01-02T02:00:00+00:00',fill_at='2026-01-02T02:01:00+00:00',
               contract=s.CONTRACT,side='LONG',action='OPEN',trading_day='2026-01-02',
               quantity=4,price='1000',fee='1',fee_kind='OPEN',gross='0',
               decision_id='D',fill_id='F',bar_source='x')
    other = dict(row,decision_id='D2',fill_id='F2',fill_at='2026-01-02T10:01:00+08:00')
    assert s.normalized([row])==s.normalized([other])
    other['bar_source']='y'
    assert s.normalized([row])!=s.normalized([other])
    def value(r):
        return s.normalized([r],economics_only=True)
    assert value(row)==value(other)
    for change in (dict(side='SHORT'),dict(contract='JM2609'),dict(quantity=3),dict(fee='0'),
                   dict(trading_day='2026-01-05'),dict(fill_at=row['bar_end'])):
        assert value(row)!=value(dict(other,**change))


def test_pinned_shared_ledger_duplicates_one_training_round():
    if not (s.ROOT/'output/subing-original-allocation-13/report.json').is_file():
        pytest.skip('Local batch 13 evidence unavailable')
    data = s.archive('shared')
    report = s.archive('training')['report']
    opened, = [x for x in data['decisions'] if x['status']=='OPEN']
    at = s.AT(opened['bar_end'])
    case, = [x for x in report['candidates'] if s.AT(x['bar_end'])==at]
    assert case['signal']['status']=='OPEN'
    prefix = report['run_id']+':SIMULATION_ONLY:'+at.isoformat()
    legs = [x for x in report['fills'] if x['decision_id'].startswith(prefix)]
    assert [x['quantity'] for x in legs]==[4,1,3]
    assert s.normalized(legs)==s.normalized(data['account']['fills'])
