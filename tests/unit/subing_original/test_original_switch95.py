from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_switch95 as s


def no_order(status):
    return dict(attempt=dict(status=status), issued=False, request=None, terminal=None)


def test_native_quote_rejection_requires_the_same_executable_request():
    one = dict(terminal=dict(status='FILLED', reason='OPEN'))
    two = dict(issued=True, terminal=dict(status='REJECTED', reason=s.cohort.OUTSIDE))
    minute = dict(shape='ONE_ONLY', size_compatible=True)
    assert s.reason(one,two,'PAIRED_FIRST',1,minute,{}) == s.DIRECT
    assert s.reason(one,two,'REQUEST_MISMATCH',1,minute,{}) == 'OTHER_SUBMITTED:SLIPPAGE_OUTSIDE_BAR'
    with pytest.raises(ValueError, match='DIRECT_QUOTE'):
        s.reason(one,two,'PAIRED_FIRST',1,dict(minute,shape='BOTH'),{})


def test_pre_submission_requires_independent_witness_and_preserves_precedence():
    halted = no_order(s.pause.STREAK)
    witness = dict(pause=dict(scenario='SAME_TRADING_DAY', losses=[1,2,3]),
                   held=[], pending=[], clock_events=[], clock_fills=[])
    assert s.reason({},halted,'ONLY_LOW_ISSUED',1,None,witness) == s.P7
    with pytest.raises(ValueError, match='P7_WITNESS'):
        s.reason({},halted,'ONLY_LOW_ISSUED',1,None,dict(witness,held=[1]))
    occupied = no_order(s.pause.OCCUPIED)
    assert s.reason(occupied,{},'ONLY_HIGH_ISSUED',2,None,dict(witness,held=[1])) == 'CARRIED_POSITION'
    assert s.reason(occupied,{},'ONLY_HIGH_ISSUED',2,None,dict(witness,pending=[1])) == 'WORKING_ORDER'
    assert s.reason(occupied,{},'ONLY_HIGH_ISSUED',2,None,
                    dict(witness,held=[1],pending=[2],clock_events=[3])) == 'SAME_CLOCK_CHANGE'
    with pytest.raises(ValueError, match='OCCUPIED_WITNESS'):
        s.reason(occupied,{},'ONLY_HIGH_ISSUED',2,None,witness)


def test_preceding_path_ignores_future_exit_and_status():
    when = datetime(2025, 9, 26, 6, tzinfo=timezone.utc)
    later = when + timedelta(minutes=1)
    key = ('JM2601', 'SHORT', when-timedelta(minutes=15))
    opening = dict(action='OPEN', fill_at=key[2].isoformat(), quantity=4, gross='0', fee='2')
    close = dict(action='CLEAR', fill_at=later.isoformat(), quantity=4, gross='10', fee='2')
    entry = dict(known_at=key[2].isoformat(), request_id='req')
    events = [dict(at=key[2].isoformat(),status='PENDING'),dict(at=later.isoformat(),status='CANCELLED')]
    book = dict(snapshot=[{key:entry}], logs={'req':events}, rounds={key:SimpleNamespace(legs=[opening,close])})
    assert s.prior_path(book,key,when) == dict(attempt=entry,events=events[:1],legs=[opening],lots=4,closed_net=None)
    assert s.prior_path(book,key,later)['closed_net'] == D(6)


EXPECTED = {
    '89': (341, 168, [235,191], '-96516.4074', {
        (1,'FIRST_MINUTE_QUOTE'): (59,'-93319.6224'),
        (1,'P7_STREAK'): (8,'14328.5952'),
        (2,'CARRIED_POSITION'): (12,'-9888.9612'),
        (2,'P7_STREAK'): (6,'1100.2380'),
        (2,'SAME_CLOCK_CHANGE'): (5,'-8736.6570'),
    }),
    '92': (407, 198, [272,224], '-55996.7064', {
        (1,'FIRST_MINUTE_QUOTE'): (67,'-59350.1874'),
        (1,'P7_STREAK'): (7,'19543.6092'),
        (2,'CARRIED_POSITION'): (15,'-4833.8502'),
        (2,'P7_STREAK'): (6,'-2619.6210'),
        (2,'SAME_CLOCK_CHANGE'): (5,'-8736.6570'),
    }),
}


@pytest.mark.skipif(not all((m.OUTPUT/'accounts'/f'{pin}.json').is_file()
                            for m in (s.old,s.new) for pin in m.PINS.values()), reason='Local fixed input accounts')
def test_fixed_accounts_non_common_cause_bridge():
    study = s.study()
    for label,result in study.items():
        n, common, counts, net, groups = EXPECTED[label]
        assert result['accounts'] == list((s.old if label=='89' else s.new).PINS.values())
        assert (result['opportunities'],result['common_count'],result['count_by_cost']) == (n,common,counts)
        assert D(result['noncommon']['net']) == D(net)
        assert D(result['common_net_check']) + D(net) == D(result['account_delta'])
        assert D(result['noncommon']['mark']) == 0
        assert {(r['owner'],r['reason']):(r['count'],D(r['net'])) for r in result['by_cause']} == {
            k:(v[0],D(v[1])) for k,v in groups.items()
        }
        for r in result['rows']:
            if r['category']==s.DIRECT:
                assert [o['issued'] for o in r['orders']] == [True,True]
                assert r['first_quote']['shape']=='ONE_ONLY'
            else:
                assert not r['orders'][2-r['owner']]['issued']
                assert r['prior_paths']
