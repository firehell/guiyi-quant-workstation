from datetime import datetime, timedelta

import pytest

from scripts.research import subing_adaptive_context67 as context


def test_strict_at_target_even_if_its_completion_precedes_decision():
    target = datetime.fromisoformat('2026-02-04T10:00:00+08:00')
    row = dict(stage='UNCHANGED_NONWAIT', view=dict(
        at=target.isoformat(), known=(target+context.TICK).isoformat(), support=None))
    with pytest.raises(ValueError, match='STRICT_30M'):
        context.validate_clock(row, target)
    end = target-timedelta(minutes=30)
    row['view'].update(at=end.isoformat(), known=(end+context.TICK).isoformat())
    context.validate_clock(row, target)


@pytest.mark.parametrize(('side','first_exit'), [('LONG','DOWN'), ('SHORT','UP')])
def test_p17_exit_can_be_opposite_the_candidate_direction(side, first_exit):
    start = datetime.fromisoformat('2026-02-04T09:15:00+08:00')
    day = str(start.date())

    def row(i, close):
        end = start + timedelta(minutes=i*15)
        return dict(bar_end=end.isoformat(), confirmed_at=(end+context.TICK).isoformat(),
                    trading_day=day, low='99', high='101', close=str(close),
                    source=f'monthly-{i}', phase='OWNED', completed=True, quality='VERIFIED')

    rows = [row(0,100), row(1,98 if first_exit=='DOWN' else 102), row(2,100), row(3,104)]
    tape = context.entry.Tape(dict(product='jm',physical_contract='JM2605',
                                   frequencies={'15m':{'bars':rows}}))
    expected = tuple(context.AT(x['bar_end']) for x in rows[:3])
    proof = context.opening_proof(tape,rows[2],side,expected)
    assert proof['reason'] == context.RANGE_EXIT
    assert proof['first_exit']['side'] == first_exit
    assert proof['first_exit']['bar_end'] == expected[1].isoformat()
    assert proof['completed_15m'] == 3
    with pytest.raises(ValueError, match='P17_PREFIX'):
        context.opening_proof(tape,rows[2],side,expected[1:])


def test_wait_disagreement_does_not_depend_on_original_admission():
    row = dict(stage='WAIT_KEPT',original='DO_NOT_OPEN')
    assert context.owner_context(row,{'human':'OPEN'}) == 'CONFLICT_WITH_CONFIRMED_OPEN'
    assert context.owner_context(row,{'human':'WAIT'}) == 'SAME_ACTION_CAUSE_UNPROVEN'
    assert context.owner_context(row,{'human':'ABANDON'}) == 'DISTINCT_ABANDON_ACTION'
    row['stage'] = 'WAIT_TO_BACKGROUND'
    assert context.owner_context(row,{'human':'WAIT'}) == 'KEEP_ORIGINAL_WAIT_OR_ABANDON'


def test_public_entry_rejects_a_partial_source():
    with pytest.raises(ValueError, match='SOURCE'):
        context.decisions({'targets':[]})
