from decimal import Decimal as D
from fractions import Fraction
from statistics import median

import pytest

from scripts.research import subing_adaptive_contrast72 as c
from tests.unit.subing_original.test_adaptive_excursion65 import _bars, _target


def test_absolute_sweep_matches_exhaustive_solves_and_keeps_exact_ties():
    histories = [
        [D(0)]*6 + [D(1)]*8 + [D(2)]*6,
        [D(x) for x in ('0.009', '0.2', '7.01234567890123456', '13.122', '55.744')]*6,
        [D('49.125')]*19 + [D('75.008854583'), D('76.8555')],
    ]
    for prior in histories:
        ordered = sorted(map(Fraction, prior))
        candidates = []
        for cut in range(2, len(ordered)-1):
            if ordered[cut-1] == ordered[cut]:
                continue
            left, right = ordered[:cut], ordered[cut:]
            loss = sum(abs(x-median(left)) for x in left) + sum(abs(x-median(right)) for x in right)
            candidates.append((loss, (ordered[cut-1]+ordered[cut])/2))
        best = min(loss for loss,_ in candidates)
        thresholds = [threshold for loss,threshold in candidates if loss == best]
        result = c.classify(D(1), tuple(reversed(prior)))
        assert Fraction(result['absolute_loss']) == best
        assert Fraction(result['lower_cutoff']) == min(thresholds)
        assert Fraction(result['upper_cutoff']) == max(thresholds)
        assert result['optimal_splits'] == len(thresholds)
    tied = histories[0]
    assert c.classify(D('0.5'), tied)['verdict'] == 'NEAR'
    assert c.classify(D('1.5'), tied)['verdict'] == 'UNPROVEN'
    assert c.classify(D('1.500001'), tied)['verdict'] == 'FAR'
    assert c.classify(D(1), tied)['scale'] is None
    assert c.classify(D(1), [D(1)]*20)['reason'] == 'CONTRAST72_NO_DISTINCT_TWO_CLUSTER_SPLIT'
    assert c.classify(D(1), tied[:19])['reason'] == 'CONTRAST72_FEWER_THAN_20_PRIOR_CROSSES'


def test_cross_tape_checks_completion_and_does_not_inherit_across_gap():
    rows = _bars(62)
    target = _target(rows, 59)
    full = c.ContrastTape(rows, contract='JM2505', frequency='15m')
    trimmed = c.ContrastTape(rows[:60], contract='JM2505', frequency='15m')
    result = full.evaluate(target)
    assert result == trimmed.evaluate(target)
    assert result['count'] > 20 and result['last_reference'] < result['bar_end']
    assert full.evaluate(target, as_of=target['bar_end'])['reason'] == 'CONTRAST72_TARGET_NOT_YET_CONFIRMED'
    assert full.evaluate(dict(target, source='different'))['reason'] == 'CONTRAST72_TARGET_SOURCE_OR_HEIGHT_MISMATCH'
    rows[52]['quality'] = 'NOT_VERIFIED'
    reset = c.ContrastTape(rows, contract='JM2505', frequency='15m').evaluate(target)
    assert reset['count'] < 20 and reset['verdict'] == 'UNPROVEN'


@pytest.mark.skipif(not (c.gate.OUTPUT/c.GATE_REVIEW).with_suffix('.json').is_file(),
                    reason='Requires the local opened market and answer archives')
def test_market_and_answered_report_rebuild(tmp_path):
    result = c.study(tmp_path)
    value = c.chain.read(result.parent, result.stem)
    assert value['signal'] == '99da658c5dc00651a21146e91ef46214e0a15dd377c61a2caaf4126d3dc74a9d'
    assert value['scale'] == '0d1d65bf47b9b4d4b33aec2f4ea93251b35838c78110d077f2e247f4151a754e'
    assert value['market'] == 'fca41db83cab86ac83ba5a48eccd946788141b6a4be99d79e22ba93df42a637e'
    assert len(value['geometry']['rows']) == 27
    assert len(value['actions']['rows']) == 35
    assert len(value['actions']['legacy']) == 23
