from datetime import datetime,timedelta,timezone
from decimal import Decimal as D
from itertools import product

import pytest

from scripts.research import subing_original_replay98 as m


def facts():
    at = datetime(2025,1,6,3,tzinfo=timezone.utc)
    known = at+timedelta(microseconds=1)
    earlier = at-timedelta(minutes=15)
    common = dict(contract='JM2505',source='physical',side='LONG',day='2025-01-06',
                  range_reason=m.base.discipline.P17,gap='D3',height='1.2')
    original = dict(common,at=at,confirmed_at=known)
    median = dict(contract='JM2505',direction='LONG',target_source='physical',height=D('1.2'),
                  frequency='15m',bar_end=at,known_at=known,last_reference=earlier,
                  count=27,verdict='NEAR',source='market')
    return original,median,*(dict(common,at=at.isoformat(),confirmed_at=known.isoformat(),
              decision=dict(last=earlier.isoformat(),verdict='FAR',height='1.2',count=21)) for _ in range(2))


def test_different_source_method_retains_own_count_no_pooling():
    original,a,b,c = facts()
    for x,y,z in product(('NEAR','FAR','UNPROVEN'),repeat=3):
        a['verdict'],b['decision']['verdict'],c['decision']['verdict'] = x,y,z
        proof,scale = m.bind(original,a,b,c)
        expected = x if x!='UNPROVEN' and x in (y,z) else y if y==z else 'UNPROVEN'
        assert proof['verdict']==scale['verdict']==expected
        assert scale['count']==(27 if x==expected else 21)


@pytest.mark.parametrize('problem',['contract','time','identity','height','same_close','missing','unknown'])
def test_shared_market_fails_closed(problem):
    original,a,b,c = facts()
    if problem=='contract':
        b['contract'] = 'JM2509'
    if problem=='time':
        c['confirmed_at'] = c['at']
    if problem=='identity':
        a['target_source'] = 'other'
    if problem=='height':
        b['decision']['height'] = '1.1'
    if problem=='same_close':
        c['decision']['last'] = c['at']
    if problem=='missing':
        a['last_reference'] = None
    if problem=='unknown':
        c['decision']['verdict'] = 'OPEN_LONG'
    with pytest.raises(ValueError,match='REPLAY98'):
        m.bind(original,a,b,c)


def test_preflight_and_fills_are_different_denominators():
    keys = [('JM2505','SHORT',str(i)) for i in range(5)]
    a,b,c,d,e = keys
    result = m.compare({a:D('-2'),b:None,c:D(3),d:None},{b:D(0),c:D(3),d:None,e:D(5)})
    assert result['common']==3
    assert [r['identity'] for r in result['records']]==[a,b,e]
    assert result['differing']['REMOVED']['net_delta']==2
    assert result['differing']['SHARED']==dict(n=1,net_delta=0)


def test_replay_cannot_reuse_original_or_fill_label_as_a_vote():
    assert set(m.Replay.probes)=={m.ARM} and m.ARM not in (m.chain.PROBE,m.chain.STRICT)
    with pytest.raises(ValueError,match='INDEPENDENT_VOTES'):
        m.confirm({1:{'votes':{'rank59':'NEAR'}}},{1:{'votes':{'rank59':'FAR'}}})


@pytest.mark.skipif(not (m.OUTPUT/'signals'/f'{m.SIGNALS}.json').exists(), reason='frozen market unavailable')
def test_revalidate_all_sealed_books_and_reconcile_to_actual_execution():
    from scripts.research import subing_original_vote98 as independent
    votes = independent.load_market(m.VOTES)
    keys = ('at','confirmed_at','contract','side','source','height','votes','verdict')
    assert m.ref.digest([{k:r[k] for k in keys} for r in votes.values()])==m.MARKET
    for t,pin in m.PINS.items():
        book = m.ref.read(m.OUTPUT/'accounts',pin)
        baseline = m.ref.read(m.ref.OUTPUT/'accounts',m.ref.PINS[t])
        m.check_inputs(book,votes,'vote',baseline,t)
        assert book['ending_lots']==3 and not book['pending_orders']
        stamp = '2024-07-29T07:00:00+00:00'
        assert next(r for r in book['preflight'] if r['at']==stamp)['verdict']=='P7_SAME_TRADING_DAY'
        assert next(r for r in baseline['attempts'] if r['at']==stamp)['status']=='QUEUED'
        bad = dict(book,signals=baseline['signals'])
        with pytest.raises(ValueError,match='TIMELINE'):
            m.check_inputs(bad,votes,'vote',baseline,t)


@pytest.mark.skipif(not (m.OUTPUT/'accounts'/f'{m.PINS[1]}.json').exists(), reason='frozen market unavailable')
def test_report_uses_both_cost_profiles_and_resolvable_evidence():
    from html.parser import HTMLParser

    from scripts.research import subing_original_compare98 as report

    class Check(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows = []
            self.links = []

        def handle_starttag(self,tag,attrs):
            if tag=='table':
                self.rows.append(0)
            if tag=='tr':
                self.rows[-1] += 1
            if tag=='a':
                self.links.append(dict(attrs)['href'])

    result = report.write()
    html = result.read_text()
    check = Check()
    check.feed(html)
    assert check.rows==[5,8,14,5,9,14]
    assert len(check.links)==5
    for link in check.links:
        if link.startswith('#'):
            assert f'id="{link[1:]}"' in html
        else:
            assert (result.parent/link).is_file()
    assert '19,090.02' in html and '−129,595.66' in html.replace('-','−') and '连亏暂停' in html
