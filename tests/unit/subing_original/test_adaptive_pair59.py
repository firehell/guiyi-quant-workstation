from decimal import Decimal as D

from scripts.research import subing_adaptive_pair59 as p

SUMMARY = '9945474c811bceefea283ca8e2109a558fa019ad5f349e6cb6e5f6cb5f7a4010'


def test_two_selected_exclusively_from_unmodified_full_book():
    result = p.c.holding.read(p.OUTPUT,SUMMARY)
    assert result['source']==p.SOURCE and result['protocol']==p.PLAN
    first = p.c.holding.read(p.c.OUTPUT/'rank59',p.SOURCE)
    parent = p.c.holding.read(p.a.OUTPUT/'accounts',first['parent'])
    assert p.c.WIRE(p.winners(parent))==[result['first'],result['second']]
    assert result['first']['anchor']!=result['second']['anchor']
    two = p.c.holding.read(p.OUTPUT/'accounts',result['account'])
    different = [(x['contract'],x['side'],x['at']) for x,y in zip(
        parent['signal_decisions'],two['signal_decisions'],strict=True) if x!=y]
    assert len(different)==2 and set(different)=={tuple(result[k]['anchor']) for k in ('first','second')}
    assert not set(different).intersection(p.a.c.rounds(two))


def test_released_capacity_reconciles_actual_replay_not_just_subtraction():
    result = p.c.holding.read(p.OUTPUT,SUMMARY)
    two = p.c.holding.read(p.OUTPUT/'accounts',result['account'])
    extra = [D(x['cash_delta']) for x in result['paths'] if x['kind']=='ADDED']
    assert len(extra)==2 and sum(extra)==D('3910.323')==D(result['difference_from_subtraction'])
    assert sum(D(x['net']) for x in two['closed'])==D('-1173.489')
    assert sum(D(x['gross'])-D(x['fee']) for x in two['fills'])==D('-1090.272')
    assert D(two['settled_net'])==D('8089.728')==D(result['replay_net'])
