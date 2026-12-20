from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_candidate36 as candidate
from scripts.research import subing_original_opening36 as opening


@pytest.fixture(scope='module')
def samples():
    history = candidate.history
    market = history.candidate.original.risk.OpeningDisciplineReplay()
    frames = history.candidate.original.prior._inputs(market.work)
    return tuple((row, facts) for row, (facts, _) in zip(history.signals(), frames, strict=True))


def test_fixed_filter_only_removes_admissions(samples):
    source = [row for row, _ in samples]
    revised = []
    for row, facts in samples:
        result, check = candidate.align(row, facts)
        assert dict(result, candidate=row['candidate']) == row
        assert all(p['at'] <= p['confirmed_at'] < row['at'] for p in check['upper'].values())
        if result != row:
            assert row['candidate'] == 'OPEN_' + facts.side
            assert result['candidate'] == 'DO_NOT_OPEN'
        revised.append(result)
    assert candidate.payload_hash(source) == candidate.TAPE
    assert sum(r['candidate'].startswith('OPEN_') for r in revised) == 10
    assert candidate.payload_hash(revised) == 'dc55580b09aaa1f237e18bf4094570fb27d8c5bc4ee0348aae5cf384e14b4d53'


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_direction_and_evidence_boundaries(samples, side):
    row, facts = next((r, f) for r, f in samples if f.side == side
                      and candidate.align(r, f)[1]['reason'] == 'BOTH_UPPERS_ALIGNED')
    p = next(pt for pt in facts.prior if pt.bar.frequency == '30m')
    other = tuple(pt for pt in facts.prior if pt.bar.frequency != '30m')
    for points in ((), (replace(p, bar=replace(p.bar, confirmed_at=row['at'])),),
                   (replace(p, bar=replace(p.bar, contract='JM2609')),),
                   (p, replace(p, slope=-p.slope))):
        assert candidate.align(row, replace(facts, prior=other+points))[0]['candidate'] == 'WAIT_EVIDENCE'
    for slope in (D(0), -p.slope):
        assert candidate.align(row, replace(facts, prior=other+(replace(p, slope=slope),)))[0]['candidate'] == 'DO_NOT_OPEN'
    with pytest.raises(ValueError, match='IDENTITY'):
        candidate.align(dict(row, source='different'), facts)


def test_opening36_scope_parity_and_bad_turnover():
    times, frames = opening.inputs()
    assert len(times) == 6 and max(times.values()) == opening.prefix.END
    end = times['J3']
    minute = opening.timedelta(minutes=1)
    targets = tuple(end - n*minute for n in (30, 15, 0))
    prices = (D(100), D(101), D(102))
    rows, frames = [], {}
    for target, price in zip(targets, prices, strict=True):
        frame = dict(open=price, low=D(95), high=D(105), close=price, volume=D(15), trading_day=str(end.date()))
        frames[target] = frame
        for i in range(15):
            fields = dict(frame, volume=D(1), trading_day=end.date(), bar_end=target-(14-i)*minute, turnover=price)
            rows.append(SimpleNamespace(**fields, as_record=lambda values=fields: values))
    result = opening.compute(end, rows, targets, frames, D(1))
    assert result['review']['reason'] == 'VWAP_STRENGTH_RECHECK'
    rows[1].turnover = None
    bad = opening.compute(end, rows, targets, frames, D(1))
    assert bad['vwap'] is None and bad['review']['reason'] == 'WAIT_VERIFIED_VWAP'
    with pytest.raises(ValueError, match='PARITY'):
        opening.compute(end, rows, targets, {**frames, end: dict(frames[end], volume='10')}, D(1))
    with pytest.raises(ValueError, match='SESSION'):
        opening.compute(end, rows[1:], targets, frames, D(1))
    assert bad['allowed'] == {'p17_only': False, 'rising_close': True, 'rising_close_and_vwap': False}


def test_difference_tracks_account_path_even_when_admissions_are_unchanged():
    from scripts.research.subing_comparison36 import compare

    left = {'one': dict(action='OPEN_LONG', outcome='FILLED', net=D(-30)),
            'two': dict(action='OPEN_SHORT', outcome='HALTED', net=D(0))}
    right = {'one': dict(action='DO_NOT_OPEN', outcome='NO_ADMISSION', net=D(0)),
             'two': dict(action='OPEN_SHORT', outcome='FILLED', net=D(-50))}
    pair = compare(left, right)
    assert pair['impact'] == {'admission': D(30), 'account_path': D(-50)}
    assert pair['delta'] == -20
    with pytest.raises(ValueError, match='UNPAIRED'):
        compare(left, {'one': right['one']})
