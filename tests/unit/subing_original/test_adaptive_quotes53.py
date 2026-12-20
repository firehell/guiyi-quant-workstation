from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from scripts.research import subing_adaptive_quotes53 as quotes


DAY = date(2025, 2, 14)
START = datetime(2025, 2, 14, 1, tzinfo=timezone.utc)
MICROSECOND = timedelta(microseconds=1)
CONTRACT = 'JM2505'


def minute(offset, *, high='100.5', low='99.5', volume=40, minimum=1, maximum=100,
           contract=CONTRACT, start=START, day=DAY, lower='90', upper='110', close='100'):
    at = START + offset*quotes.MINUTE
    bar = SimpleNamespace(physical_contract=contract, bar_end=at, trading_day=day, session_open_at=start,
                          close=D(close), high=D(high), low=D(low), volume=D(volume), source_identity=f'source:{offset}',
                          confirmed_at=at)
    facts = SimpleNamespace(tick_size=D('0.5'), limit_down=D(lower), limit_up=D(upper), source_id='terms')
    return SimpleNamespace(execution=SimpleNamespace(bar=bar, facts=facts), active_rank1=True,
                           minimum_order=minimum, maximum_order=maximum, facts_known_at=start-MICROSECOND)


def tape(rows, *, end=6, rollover=False):
    session = SimpleNamespace(start=START, end=START+end*quotes.MINUTE, trading_day=DAY)
    calendar = [SimpleNamespace(contract=CONTRACT, sessions=(session,))]
    owners = {DAY: CONTRACT}
    if rollover:
        next_day = DAY + timedelta(days=3)
        next_start = START + 20*quotes.MINUTE
        other = 'JM2509'
        calendar.append(SimpleNamespace(contract=other, sessions=(
            SimpleNamespace(start=next_start, end=next_start+quotes.MINUTE, trading_day=next_day),)))
        owners[next_day] = other
        rows = (*rows, minute(21, contract=other, start=next_start, day=next_day))
    return quotes.FoldMinutes(SimpleNamespace(minutes=rows, calendar=calendar, rank1_by_day=owners))


def rejection():
    return quotes.Rejection(CONTRACT, 'LONG', START, START+MICROSECOND,
                            START+quotes.MINUTE, 4, D(95), 'signal')


def test_earliest_requires_both_quote_range_and_entire_quantity():
    rows = (minute(1), minute(2, high='101.5', volume=3), minute(3, high='101.5', maximum=2),
            minute(4, high='101.5'), minute(5), minute(6))
    out = tape(rows).examine(rejection(), 2)
    assert out['rejected']['blockers'] == ('SLIPPAGE_OUTSIDE_BAR',)
    assert out['probes'][0]['blockers'] == ('INSUFFICIENT_VOLUME_FOR_OPEN',)
    assert out['probes'][1]['blockers'] == ('ORDER_VOLUME_OUT_OF_BOUNDS',)
    assert out['earliest']['offset'] == 3
    assert out['earliest']['quote'] == D('101')
    assert out['earliest']['adverse_vs_first_one_tick'] == D('0.5')
    assert len(out['probes']) == 5 and not out['truncated']


def test_no_probe_crosses_a_session_boundary_or_uses_the_next_rank1():
    market = tape((minute(1), minute(2)), end=2, rollover=True)
    result = market.examine(rejection(), 2)
    assert result['earliest'] is None
    assert result['truncated'] == ('SESSION_END', 'RANK1_ROLL')
    assert len(result['probes']) == 1
    result = tape((minute(1), minute(2)), end=2).examine(rejection(), 2)
    assert result['truncated'] == ('SESSION_END', 'FOLD_END')


def test_an_unproven_in_session_minute_blocks_cherry_picking_later_quotes():
    market = tape((minute(1), minute(3, high='101.5')))
    result = market.examine(rejection(), 2)
    assert result['earliest'] is None
    assert result['probes'] == []
    assert result['truncated'] == ('IN_SESSION_MINUTE_UNPROVEN',)


def test_quote_limits_and_missing_order_bounds_use_native_rules():
    locked = minute(2, close='110', high='110', low='110')
    assert quotes.point(locked, rejection(), 2, 1)['blockers'] == ('LOCKED_LIMIT',)
    beyond = minute(2, close='109.5', high='110', low='109')
    assert quotes.point(beyond, rejection(), 2, 1)['blockers'] == ('EXCHANGE_LIMIT',)
    missing = minute(2, high='101.5', close='100', maximum=None)
    assert quotes.point(missing, rejection(), 2, 1)['blockers'] == ('ORDER_BOUNDS_UNPROVEN',)
    quotes.protocol()
