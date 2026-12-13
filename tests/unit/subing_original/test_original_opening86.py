from datetime import date, datetime, timedelta
from types import SimpleNamespace as Obj

from scripts.research import subing_original_opening86 as opening


DAY = date(2026, 3, 2)
START = datetime.fromisoformat('2026-02-27T21:00:00+08:00')
M = timedelta(minutes=1)


def tape(closes):
    opens = (START,datetime.fromisoformat('2026-03-02T09:00:00+08:00'))
    windows = tuple(Obj(trading_day=DAY,start=s,end=s+30*M) for s in opens)
    ends = [s+n*M for s in opens for n in (15,30)]
    rows = [dict(bar_end=e.isoformat(),confirmed_at=(e+opening.TICK).isoformat(),trading_day=str(DAY),
                 source=f'physical-{i}',phase='OWNED',quality='VERIFIED',completed=True,close=str(close),
                 low=str(min(100,close)),high=str(max(104,close))) for i,(e,close) in enumerate(zip(ends,closes))]
    return Obj(product='jm',contract='JM2605',days={str(DAY):rows}),windows,rows


def cross(row):
    return dict(row, product='jm',physical_contract='JM2605',frequency='15m',direction='LONG')


def test_opening_edge_and_later_known_break_do_not_change_prior_result():
    market,windows,rows = tape((102,104,106,103))
    results = [opening.review(market,cross(r),windows) for r in rows]
    assert [r['state'] for r in results] == ['OPENING_BOX_FIRST_LINE','INSIDE_BEFORE_FIRST_EXIT',
                                           'AFTER_FIRST_EXIT_OUTSIDE','AFTER_FIRST_EXIT_BACK_INSIDE']
    assert results[1]['location']=='UPPER_EDGE' and results[1]['first_exit'] is None
    assert results[1]['effect']=='P18_PERMISSION_UNPROVEN'
    assert (results[2]['first_exit'],results[2]['first_exit_source']) == (opening.AT(rows[2]['bar_end']),rows[2]['source'])
    assert results[3]['first_exit']==results[2]['first_exit'] and all(r['intent'] is None for r in results)


def test_first_exit_and_box_survive_day_session_reopen():
    market,windows,rows = tape((101,99,101,102))
    result = opening.review(market,cross(rows[2]),windows)
    assert result['opening_source']==rows[0]['source']
    assert result['first_exit_source']==rows[1]['source']
    assert result['state']=='AFTER_FIRST_EXIT_BACK_INSIDE'
    assert result['effect']=='P17_SATISFIED_OTHER_GATES_REQUIRED'


def test_missing_earlier_completed_bucket_blocks_market_evidence():
    market,windows,rows = tape((101,99,102))
    market.days[str(DAY)] = [rows[0],rows[2]]
    result = opening.review(market,cross(rows[2]),windows)
    assert result['state']=='MARKET_PREFIX_UNPROVEN'
    assert result['effect']=='WAIT_MARKET_EVIDENCE' and result['intent'] is None
