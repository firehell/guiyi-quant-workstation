from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from scripts.research import subing_adaptive_regime59 as model


START = datetime(2024,11,20,1,tzinfo=timezone.utc)


def bar(i, close, *, high='102', low='98', ema='100', volume='10', epoch=1, ready=True):
    at = START+timedelta(minutes=15*i)
    return model.Bar(at,at+model.TICK,f's|{i}',epoch,D(high),D(low),D(close),D(ema),
                     None if volume is None else D(volume),ready)


def seed():
    return [bar(i,'99' if i%2 else '101') for i in range(20)]


def test_uses_full_window_repetition_and_overlapping_ranges():
    state, rows = model.scan(seed())
    assert rows[-2]['kind'] == 'UNKNOWN_PREFIX'
    assert rows[-1]['kind'] == 'RANGE'
    assert rows[-1]['flips20'] == rows[-1]['overlap20'] == 19
    assert (state.box.lower,state.box.upper) == (D('98'),D('102'))
    separated = [bar(i,10*i+100,low=10*i+99,high=10*i+101,ema=10*i+100-(1 if i%2 else -1)) for i in range(20)]
    _, n = model.scan(separated)
    assert n[-1]['flips20'] == 19 and n[-1]['overlap20'] == 0
    assert n[-1]['kind'] == 'NO_COMBINED_RANGE_EVIDENCE'


def test_three_subsequent_strict_closes_and_frozen_boundary():
    after = [bar(20,'103',high='107',volume='12'),bar(21,'104',high='108'),
             bar(22,'105',high='109'),bar(23,'106',high='110')]
    _, path = model.scan([*seed(),*after])
    assert [r['kind'] for r in path[-4:]] == ['BREAK_PENDING']*3 + ['RECOVERY_RECHECK']
    assert [r['count'] for r in path[-4:]] == [1,2,3,4]
    assert all(r['box']['upper'] == D('102') and r['b0'] == after[0].known for r in path[-4:])
    assert model.scan([*seed(),after[0],bar(21,'102',high='110')])[1][-1]['kind'] == 'BREAK_FAILED'


def test_missing_volume_is_not_backfilled_and_epoch_reset_forbids_recovery():
    _, trail = model.scan([*seed(),bar(20,'104',high='105',volume=None),
                           bar(21,'104',high='105',volume='50'),bar(22,'104',high='105',volume='51'),
                           bar(23,'104',high='105',volume='55',epoch=2)])
    assert [r['kind'] for r in trail[-4:]] == ['VOLUME_UNPROVEN','VOLUME_UNPROVEN','BREAK_PENDING','UNKNOWN_PREFIX']


def test_prefix_and_other_entry_gates_are_preserved():
    bars = [*seed(),bar(20,'104',high='105',volume='15'),bar(21,'104',high='105')]
    _, trace = model.scan(bars)
    model.checkpoints(bars,trace,(5,19,21))
    assert trace[:20] == model.scan(bars[:20])[1]
    assert model.diagnostic('WAIT_OPENING_RANGE','RECOVERY_RECHECK') == 'WAIT_OPENING_RANGE'
    assert model.diagnostic('DO_NOT_OPEN','RANGE') == 'DO_NOT_OPEN'
    assert model.diagnostic('OPEN_LONG','BREAK_PENDING') == 'WAIT_R5_RANGE'
    assert model.diagnostic('OPEN_SHORT','RECOVERY_RECHECK') == 'OPEN_SHORT'
