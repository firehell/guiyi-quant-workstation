from collections import Counter
from decimal import Decimal as D
from itertools import product
import pytest

from scripts.research import subing_original_blocks94 as b


def test_wrap_and_partial_tail_keep_multiplicity():
    values = (D('1.1'),D('-4.2'),D('2.1'),D('1.1'),D('0.3'))
    explicit = Counter(values[i]+values[(i+1)%5]+values[j]+values[(j+1)%5]+values[k]
                       for i,j,k in product(range(5),repeat=3))
    assert b.distribution(values,2)==explicit
    ranks = sorted(explicit.elements())
    report = b.summary(values,2)
    assert [report['p5'],report['p50'],report['p95']]==[ranks[6],ranks[62],ranks[118]]
    assert report['negative']+report['zero']+report['positive']==125


def test_perfect_paired_match_gives_zero_in_all_scenarios():
    for width,n in ((3,371293),(4,28561)):
        assert b.summary((D(0),)*13,width)==dict(total=n,negative=0,zero=n,positive=0,p5=0,p50=0,p95=0)


def test_equity_moves_preserve_marks_and_reject_missing_or_misaligned_rows():
    days = [dict(day=f'{2023+i//4}-{(i%4)*3+1:02}-03',equity=str(b.INITIAL+i+1),cash='0') for i in range(13)]
    assert b.changes(days,D(13))==(D(1),)*13
    for bad in (days[1:],days[::-1],days+days[-1:]):
        with pytest.raises(ValueError):
            b.changes(bad,D(13))
    with pytest.raises(ValueError,match='SETTLED_PNL'):
        b.changes(days,D(14))
