from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_review02_portfolio as review


def test_select_only_same_scope_segment_and_visible_context():
    rows = []
    for index, height in enumerate(('1', '2', '4', '7', '8', '12', '18', '25')):
        volume = ('0.20', '0.51', '0.85', '1.17', '1.95', '0.49', '0.50', '1.18')[index]
        rows.append(dict(
            product='jm', frequency='30m', side='SHORT', bar_index=100 + index,
            event_id=f'j{index}', segment_id='jm:JM2401:2023-08-14',
            factor_frame=dict(crossing_height=height, volume_ratio=volume, ema21='1010', close='1000'),
        ))
    wrong_scope = [
        {**rows[0], 'side': 'LONG', 'event_id': 'wrong-side'},
        {**rows[1], 'frequency': '60m', 'event_id': 'wrong-period'},
        {**rows[2], 'product': 'sa', 'event_id': 'wrong-product'},
    ]
    pair, meta = review.select_pair(rows + wrong_scope, product='jm', frequency='30m')
    assert [row['event_id'] for row in pair] == ['j1', 'j6']
    assert meta['complete_cohort_crosses'] == 8
    assert meta['quartiles'] == {'p25': D('2'), 'p75': D('12')}

    separated = [{**row, 'segment_id': row['event_id']} for row in rows]
    with pytest.raises(ValueError, match='REVIEW02_MATCHED_CONTRAST_UNAVAILABLE'):
        review.select_pair(separated, product='jm', frequency='30m')


def test_chart_reuses_short_facts_and_ignores_later_frames():
    start = datetime(2023, 1, 4, 2, tzinfo=UTC)
    count = review.CONTEXT_BARS

    def frame(i):
        at = start + timedelta(minutes=30 * i)
        return SimpleNamespace(
            product='jm', segment_id='jm:JM2305:2023-01-03', frequency='30m', contract='JM2305',
            owned=True, bar_end=at, confirmed_at=at, trading_day=at.date(), open=D(100), high=D(108),
            low=D(90), close=D(105), ema21=D(102), volume=D(20 if i < count - 1 else 10),
            previous_high=D(108), previous_low=D(90), dif=1.0 if i < count - 1 else -3.0,
            dea=0.0, histogram=2.0, cross='DEATH' if i == count - 1 else 'NONE',
        )

    frames = [frame(i) for i in range(count + 2)]
    anchor = frames[count - 1]
    event = {
        'event_id': 'archived', 'segment_id': anchor.segment_id, 'frequency': '30m',
        'observed_at': anchor.bar_end.isoformat(),
        'factor_frame': {'crossing_height': '0.0', 'volume_ratio': '0.5'},
    }
    result = review.cutoff_chart(event, frames)
    assert result['context'][-1]['bar_end'] == anchor.bar_end
    assert result['facts']['scope']['side'] == 'SHORT'
    assert result['facts']['volume_relation'] == 'LOWER'
    assert result['short_previous_high_broken'] is False
    assert result['answer'] is None
    assert review.cutoff_chart(event, frames[:count]) == result
    with pytest.raises(ValueError, match='REVIEW02_CUTOFF_CONTEXT_UNPROVEN'):
        review.cutoff_chart(event, frames[1:])


def test_position_and_funding_policies_stay_explicit_hypotheses():
    sizes = review.position_examples()['numbers']
    assert [row['risk_sizing']['quantity'] for row in sizes] == [1, 2, 3, 5, 6, 8]
    assert [row['current_exact_quarter'] for row in sizes] == [None, None, None, None, None, 2]
    assert [row['draft_floor'] for row in sizes] == [0, 0, 0, 1, 1, 2]

    priority = review.priority_examples()
    assert priority['mode'] == 'HYPOTHETICAL_ONLY'
    assert {row['status'] for row in priority['without_peer_order']} == {'WAIT_EVIDENCE'}
    def kept(rows):
        return [row['opportunity_id'] for row in rows if row['status'] == 'FUNDS_AVAILABLE']

    assert kept(priority['peer_order_alternatives']['nearer_first']) == ['甲']
    assert kept(priority['peer_order_alternatives']['volume_and_risk_first']) == ['乙']
    assert kept(priority['unaffordable_first_with_nearer_priority']) == ['乙']
