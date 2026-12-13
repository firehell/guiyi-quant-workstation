from datetime import date, datetime, timedelta, timezone

import pytest

from scripts.research import subing_original_universe97 as u

DAY = date(2024,1,2)
END = datetime(2024,1,2,7,tzinfo=timezone.utc)


def row(stamp=END):
    return dict(bar_end=stamp.isoformat(),confirmed_at=(stamp+u.TICK).isoformat(),source='fixture')


def statement(contract, end):
    return dict(contract=contract,day_close=end,periods={
        '15m':[row(end-timedelta(minutes=15)),row(end)],
        '30m':[row(end)], '60m':[row(end)], '1d':[row(end)],
    })


def test_shared_clock_holds_faster_close_until_all_active_products_finish():
    proof = dict(days={('jm',DAY):statement('JM2405',END),
                       ('lc',DAY):statement('LC2407',END-timedelta(minutes=15))})
    batch, settle = u.shared_clock(proof,DAY)
    assert settle==END
    assert list(at for at,_ in batch)==[END+i*timedelta(minutes=15)+u.TICK for i in (-2,-1,0)]
    assert [mark[:3] for mark in batch[1][1]]==[('jm','JM2405','15m'),
          ('lc','LC2407','15m'),('lc','LC2407','30m'),('lc','LC2407','60m'),('lc','LC2407','1d')]
    with pytest.raises(ValueError,match='SETTLEMENT_CLOCK'):
        u.shared_clock(proof,DAY-timedelta(days=1))


def test_window_is_not_widened_and_equal_price_does_not_hide_contract_change(monkeypatch):
    with pytest.raises(ValueError,match='UNIVERSE97_WINDOW'):
        u.read_window('2026q2')
    monkeypatch.setattr(u,'PRODUCTS',('jm',))
    tomorrow = DAY+timedelta(days=1)
    a = dict(days={('jm',DAY):statement('JM2405',END)},prefixes={})
    b = dict(days={('jm',tomorrow):statement('JM2409',END+timedelta(days=1))},prefixes={})
    assert u.seam(a,b)['switches']==[dict(product='jm',previous='JM2405',next='JM2409',
                                          needs_previous_contract_day=tomorrow,
                                          status='CROSS_WINDOW_OLD_LEG_UNPROVEN')]


@pytest.mark.skipif(not (u.ROOT/'output/subing-adaptive-47/universe/index.json').is_file(),
                    reason='Fixed local multiyear research archives')
def test_full_frozen_windows_and_jm_native_tape():
    result = u.study()
    a,b = (result['windows'][w] for w in ('2023','2024q1'))
    assert (a['trading_days'],a['rank_days'],a['segments'],a['rank_minutes_fingerprinted'])==(242,3174,61,1055070)
    assert (b['trading_days'],b['rank_days'],b['segments'],b['rank_minutes_fingerprinted'])==(58,870,21,281430)
    assert (a['old_legs'],a['old_legs_missing'],a['days_missing_generic_maximum'])==(46,40,2272)
    assert (b['old_legs'],b['old_legs_missing'],b['days_missing_generic_maximum'])==(6,6,58)
    assert (a['native']['minutes'], b['native']['minutes'])==(83805,19770)
    assert a['lc_separate_market_order_days']==86 and b['lc_separate_market_order_days']==0
    assert tuple(sum(d['complete_batches'] for d in w['day_clocks']) for w in (a,b))==(8822,2102)
    assert result['seam']==dict(previous='2023-12-29',next_day='2024-01-02',switches=[],prefix_checks=60)
    assert set(a['products'])==set(b['products'])==set(u.PRODUCTS)
    assert all(not w['joint_native_ready'] for w in (a,b))
