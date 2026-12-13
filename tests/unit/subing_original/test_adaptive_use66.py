from dataclasses import replace
from decimal import Decimal as D

from scripts.research import subing_adaptive_use66 as use
from tests.unit.subing_original.test_adaptive_merge64 import START, STEP, bar


def candle(i, close):
    return dict(bar(i,close),ema='100')


def test_equal_close_does_not_cross_and_price_outside_prevents_pairing():
    prices = (99,100,101,104,99,101,99)
    lines = tuple(use.Line.read(candle(i,price)) for i,price in enumerate(prices))
    events = use.crossings(lines,D(98),D(102))
    assert [(x['direction'],x['before']['source'],x['after']['source']) for x in events]==[
        ('UP','0','2'),('UP','4','5'),('DOWN','5','6')]
    broken = (*lines[:3],replace(lines[3],valid=False),*lines[4:])
    assert use.crossings(broken,D(98),D(102)) is None
    across_epoch = (*lines[:3],replace(lines[3],epoch=1),*lines[4:])
    assert use.crossings(across_epoch,D(98),D(102)) is None


def context(prices, pending=(), retired=None):
    rows = [candle(i,price) for i,price in enumerate(prices)]
    confirmed = START+2*STEP
    known = confirmed+use.box.TICK
    root = use.merge.structure.Pivot('LOW',D(98),START,confirmed)
    interval = use.merge.Range('JM2501',known,D(98),D(102),(root,),(),())
    trace = []
    running = []
    for i,raw in enumerate(rows):
        at,available = use.AT(raw['bar_end']),use.AT(raw['confirmed_at'])
        line = use.merge.Point(at,available,D(raw['close']),str(i),True,'RANGE_FORMED')
        if i>=2:
            line = replace(line,active=interval)
        if i in pending or i==retired:
            running.append(use.merge.old.earlier.Close(at,available,D(raw['close']),str(i)))
            if i==retired:
                line = replace(line,reason=use.merge.B3,active=None,previous=interval,
                               side='SHORT',closes=tuple(running))
            else:
                line = replace(line,reason=use.merge.PENDING,side='SHORT',closes=tuple(running))
        trace.append((line,None))
    return use.Context(rows,trace)


def test_same_end_signal_does_not_inherit_newly_visible_box_and_dual_crossing():
    ctx = context((99,101,99,101))
    end = START+2*STEP
    assert use.box.clock_scope(ctx.known,end)==1
    assert ctx.view(1,D(99))['after']!=use.RANGE_WAIT
    confirmed = end+use.box.TICK
    assert use.box.clock_scope(ctx.known,confirmed+use.box.TICK)==2
    at_close = ctx.view(2,D(99))
    assert at_close['after']==use.RANGE_WAIT
    assert at_close['support']['counts']=={'UP':1,'DOWN':1}
    assert ctx.view(2,D(104))['after']=='SIGNAL_CLOSE_OUTSIDE_SWING_RANGE'


def test_pending_only_inherits_earlier_support_and_b3_retires_it():
    ctx = context((99,101,99,101,95,94,93,92),pending=(4,5,6),retired=7)
    for i in (4,5,6):
        view = ctx.view(i,D(94))
        assert view['after']==use.BREAK_WAIT and view['support']['end']==START+3*STEP
    assert ctx.view(7,D(92))['after']==use.merge.B3 and ctx.view(7,D(92))['support'] is None
    old = context((99,101,101,101,95,94,93,92),pending=(4,5,6),retired=7)
    assert old.view(6,D(94))['after']=='BREAK_BOX_BACKGROUND'
    assert old.view(6,D(94))['support']['counts']=={'UP':1}
