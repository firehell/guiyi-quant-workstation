from dataclasses import asdict
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_stress77 as s
from tests.unit.subing_original.test_account import clear
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


def seeded(entry,exit_,session_end=25):
    native,request = book_and_request(session_end)
    policy = s.legs.Policy(**dict(asdict(native.policy),slippage_ticks=entry,exit_ticks=exit_))
    mixed = s.SplitAccount('stress77-fixture',policy,calendar=native.calendar)
    for event in native.tape:
        mixed.apply(event)
    return mixed,request


@pytest.mark.parametrize(('entry','exit_'),s.MIXED)
def test_original_p9_mixed_prices_and_restart(entry,exit_):
    book,request = seeded(entry,exit_)
    _,plan = book.plans[request.decision_id]
    assert plan.formula_price==D('85.25') and plan.exit_with_slippage==D(85)-exit_
    first = timed_row(16)
    book.apply(s.legs.MinuteBatch((first,)))
    [opened] = book.fills
    assert opened.price==D(100)+entry
    book.apply(clear(book,first.received_at+s.chain.base.p9.TICK))
    book.apply(s.legs.MinuteBatch((timed_row(17,close=101),)))
    assert book.fills[-1].price==D(101)-exit_ and not book.positions
    assert (book.policy.slippage_ticks,book.policy.exit_ticks)==(entry,exit_)
    restarted = s.SplitAccount(book.run_id,book.policy,calendar=book.calendar)
    for command in book.tape:
        restarted.apply(command)
    assert restarted.fills==book.fills and restarted.order_events==book.order_events
    assert s.chain.base.journal.projection(restarted)==s.chain.base.journal.projection(book)


def test_does_not_inherit_the_extra_boundary61_opening_restriction():
    book,_ = seeded(1,2,session_end=16)
    first = timed_row(16,session_end=16)
    book.apply(s.legs.MinuteBatch((first,)))
    assert len(book.fills)==1 and book.fills[0].fill_at==first.received_at
    assert s.SplitAccount._fill_open is s.chain.base.p9.Account._fill_open


def test_component_and_quarter_identities():
    data = {}
    for coords,net in zip(s.CORNERS,(10,1,5,-1),strict=True):
        data[s.legs.name(coords)] = dict(net=D(net),realized=D(net)-3,floating=D(3),fees=D(5),
                                       quarters=[dict(net=D(net),end='2024-03-29')])
    result = s.factorial(data)
    assert result['net']==dict(open_only=D(-9),exit_only=D(-5),interaction=D(3),
                              open_allocated=D('-7.5'),exit_allocated=D('-3.5'),combined=D(-11))
    assert result['quarters'][0]==dict(result['net'],end='2024-03-29')


@pytest.mark.skipif(not (s.OUTPUT/(s.SUMMARY+'.json')).is_file(),reason='Requires the sealed 77 audit')
def test_actual_mixed_receipt_coordinates_and_advantage_reconcile():
    report = s.read(s.OUTPUT,s.SUMMARY)
    assert report['protocol']==s.PLAN
    for arm in s.ARMS:
        for coords in s.MIXED:
            cell = report['accounts'][arm][s.legs.name(coords)]
            pin = s.MIXED_PINS[arm,coords]
            book = s.read(s.OUTPUT/'accounts',pin)
            assert (book['entry_ticks'],book['exit_ticks'])==coords
            assert book['minute_count']==270720 and cell['account']==pin
            assert cell['filled']==cell['first_executable']['FILLED']
    edges = [report['advantage'][s.legs.name(coords)] for coords in s.CORNERS]
    assert [D(x['net']) for x in edges]==[D(v) for v in ('71179.8636','67783.1784','72920.4588','69373.0098')]
    assert all(D(x['without_best'])>0 and D(x['without_best_quarter'])>0 for x in edges)
    assert D(report['advantage_cost_effects']['net']['combined'])==D('-1806.8538')
