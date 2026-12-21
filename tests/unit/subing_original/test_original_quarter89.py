from copy import copy
from dataclasses import replace

from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from guiyi_quant.subing_original_risk27 import ManagementHandover
from scripts.research import subing_original_quarter89 as candidate
from tests.unit.subing_original.test_adaptive_management47 import (
    CONTRACT, DAY, D, ONE, START, TICK, _bar, _fill, _session,
)


def at(minutes):
    return START+minutes*ONE


def transfer_proof(manager, upper, old_frequency):
    period = manager.state.period
    return ManagementHandover(HandoverApproval(
        period.handover_evidence_id,manager.state.exit_state.position_id,'jm',CONTRACT,old_frequency,
        period.active_frequency,upper.bar_end,period.active_since),upper)


def setup(quantity=4, end=720):
    manager = candidate.ManagementReplay('jm',CONTRACT,(_session(DAY,START,at(end)),))
    manager.queue(EntryIntent('entry','jm',CONTRACT,'LONG',at(15)+TICK,'15m',at(15),DAY))
    manager.receive(replace(_fill(at(16),quantity=quantity,price='100'),side='LONG'))
    previous = _bar(at(15),'108','100',low='105')
    for frequency, endpoints, target, stamp in (
        ('15m',range(30,106,15),'30m',90), ('30m',range(150,301,30),'60m',240),
    ):
        if frequency == '30m':
            previous = _bar(at(120),'108','100',low='105',frequency=frequency)
        upper = HoldingObservation('jm',CONTRACT,target,at(stamp),at(stamp)+TICK,True)
        for end_of_bar in endpoints:
            current = _bar(at(end_of_bar),'108','100',low='105',frequency=frequency)
            step = manager.completed(previous,current,gross_floating=D('1920'),
                                     upper=upper if upper.confirmed_at<current.end else None)
            previous = current
        assert step['handover'].active_frequency == target
    manager.quarter_handover = transfer_proof(manager,upper,'30m')
    return manager,_bar(at(300),'108','100',low='105',frequency='60m')


def root(mark, close='104', ema='100'):
    return _bar(at(mark),close,ema,low='102',frequency='60m')


def test_short_tail_is_first_valid_previous_low_and_quantity_moves_only_after_fill():
    manager, previous = setup(end=375)
    first = _bar(at(360),'108','100',low='105',frequency='60m')
    assert manager.completed(previous,first,gross_floating=D('1920'))['exit'] is None
    tail = root(375)
    restarted = copy(manager)
    result = manager.completed(first,tail,gross_floating=D('960'))
    assert result == restarted.completed(first,tail,gross_floating=D('960'))
    order = result['exit']
    assert order.reasons == (candidate.REDUCE,) and order.quantity == 1
    assert manager.completed_count == 1 and manager.state.sixty_sequence.observed_breaks == 1
    assert manager.quarter_review['order']['intent_id'] == order.intent_id
    assert manager.state.quantity == 4 and manager.pending == order
    assert manager.state.fill_ids == {'fill-'+at(16).isoformat()}


def test_fill_preserves_later_break_wait_and_zero_does_not_submit():
    manager,previous = setup()
    first = root(360)
    order = manager.completed(previous,first,gross_floating=D(960))['exit']
    assert manager.state.quantity == 4
    manager.receive(replace(_fill(at(361),quantity=1,decision=order.intent_id,kind='REDUCE'),side='LONG'))
    assert manager.state.quantity == 3 and manager.pending is None
    second = _bar(at(420),'101','100',low='100',frequency='60m')
    assert manager.completed(first,second,gross_floating=D(180))['reasons'] == (candidate.protection.LOW,)
    assert manager.state.sixty_sequence.observed_breaks == 2 and manager.pending is None
    assert manager.quarter_review is None
    manager,previous = setup(quantity=3)
    step = manager.completed(previous,first,gross_floating=D(720))
    assert step['status'] == 'HOLD' and step['reasons'] == (candidate.ZERO,) and step['exit'] is None
    assert manager.quarter_review['requested'] == 0 and manager.quarter_review['order'] is None
    assert manager.state.quantity == 3 and manager.pending is None


def test_missing_p9_and_conflicted_first_break_are_never_replaced_by_later_break():
    for change in ('MISSING_P9', 'EMA_EQUAL', 'DEATH'):
        manager,previous = setup()
        first = root(360)
        if change == 'MISSING_P9':
            saved = manager.quarter_handover
            manager.quarter_handover = None
        elif change == 'EMA_EQUAL':
            first = replace(first,ema=first.close)
        else:
            previous = replace(previous,dif=D('3'))
        step = manager.completed(previous,first,gross_floating=D(960))
        assert manager.quarter_review is None and manager.state.sixty_sequence.observed_breaks == 1
        if change == 'MISSING_P9':
            manager.quarter_handover = saved
        if change == 'DEATH':
            assert 'A20_ACTIVE_MACD_REVERSE_REDUCE_ONE' in step['exit'].reasons
            manager.receive(replace(_fill(at(361),quantity=1,decision=step['exit'].intent_id,kind='REDUCE'),side='LONG'))
        second = _bar(at(420),'101','100',low='100',frequency='60m')
        assert manager.completed(first,second,gross_floating=D(240))['reasons'] == (candidate.protection.LOW,)
        assert manager.state.sixty_sequence.observed_breaks == 2 and manager.quarter_review is None


def test_b19_and_same_clock_t6_keep_original_priority():
    manager,previous = setup()
    result = manager.completed(previous,root(360,ema='105'),gross_floating=D(960))
    assert result['exit'].action == 'CLEAR' and result['exit'].quantity == 4
    assert candidate.physical.rules.B19 in result['reasons'] and manager.quarter_review is None
    manager,previous = setup()
    for minutes in (360,420,480,540,600):
        bar = _bar(at(minutes),'108','95',low='105',frequency='60m')
        manager.completed(previous,bar,gross_floating=D(1920))
        previous = bar
    first = root(660,close='104',ema='95')
    result = manager.completed(previous,first,gross_floating=D(-480))
    assert result['reasons'] == (candidate.protection.LOW,) and manager.quarter_review is None
    assert manager.completed_count == 6 and manager.state.sixty_sequence.observed_breaks == 1


def test_first_order_keeps_original_pending_identity_until_received():
    manager,previous = setup()
    first = root(360)
    order = manager.completed(previous,first,gross_floating=D(960))['exit']
    following = _bar(at(420),'101','100',low='100',frequency='60m')
    result = manager.completed(first,following,gross_floating=D(240))
    assert result['status'] == 'EXIT_PENDING' and result['exit'] == order
    assert manager.state.sixty_sequence.observed_breaks == 2 and manager.state.quantity == 4
    assert manager.quarter_review is None
    manager.receive(replace(_fill(at(421),quantity=1,decision=order.intent_id,kind='REDUCE'),side='LONG'))
    assert manager.state.quantity == 3 and manager.pending is None
