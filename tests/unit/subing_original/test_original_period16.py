from dataclasses import replace
from datetime import UTC, datetime
import json

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original_period16 import review_period_collision
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from scripts.research import subing_original_period16 as study


AT = datetime(2023, 5, 26, 7, tzinfo=UTC)
DAY = AT.date()
SEGMENT = 'jm:JM2309:example'
CURSOR = PriorityCursor('jm', 'JM2309', SEGMENT)
FLAT = DecisionState('jm', 'JM2309')


def fact(freq, role, side, *, source=None):
    return SequenceFact(PeriodFact('jm', 'JM2309', freq, AT, AT, source or f'{freq}:{role}', side, role), DAY)


def evaluate(complete, incoming=None, cursor=CURSOR):
    receipt = EndpointFinalization('jm', 'JM2309', SEGMENT, AT, DAY, AT, 'verified-catalog-time',
                                   tuple(observation(row) for row in complete))
    return review_period_collision(cursor, FLAT, segment=SEGMENT,
                                  incoming=complete if incoming is None else incoming, background=(),
                                  endpoint=AT, as_of=AT, trading_day=DAY, expected_frequency=frozenset(('30m', '1d')),
                                  prior_trading_day=None, finalization=receipt)


def cells(lower='LONG', upper='SHORT'):
    return (fact('30m', 'EMA_SIDE', lower), fact('1d', 'EMA_SIDE', upper),
            fact('30m', 'MACD_CROSS', lower), fact('1d', 'MACD_CROSS', upper))


def test_raw_period_conflict_never_creates_two_qualified_entries():
    result = evaluate(cells())
    assert result.cross_relation == 'OPPOSITE_SIDES'
    assert result.independent_relation == 'NONE'
    assert result.finalized.sequence.entry.status == 'WAIT_EVIDENCE'
    same = evaluate(cells(upper='LONG'))
    assert same.cross_relation == 'SAME_SIDE' and len(same.finalized.sequence.crosses) == 2


def test_two_independent_proofs_still_cannot_select_or_merge():
    for second, reason in [('SHORT', 'COMPETING_OPPOSITE_ENTRIES_PRIORITY_UNCONFIRMED'),
                           ('LONG', 'SAME_SIDE_DISTINCT_ENTRIES_MERGE_OR_PRIORITY_UNCONFIRMED')]:
        data = (*cells(upper=second), fact('30m', 'INDEPENDENT_ENTRY', 'LONG'),
                fact('1d', 'INDEPENDENT_ENTRY', second))
        early = evaluate(data, data[:-1])
        assert early.finalized.status == 'WAIT_INCOMPLETE_ENDPOINT' and early.cross_relation is None
        result = evaluate(data)
        assert len(result.independently_qualified) == 2 and result.finalized.sequence.entry.reasons == (reason,)
        again = evaluate(data, tuple(reversed(data)), result.finalized.cursor)
        assert again.finalized.status == 'REPLAY_NO_CHANGE' and again.independent_relation is None
        with pytest.raises(ValueError, match='EVENT_NOT_FINALIZED'):
            evaluate(data, (*data[:-1], fact('1d', 'INDEPENDENT_ENTRY', second, source='other')))


def test_scope_is_one_physical_contract_and_no_same_endpoint_is_used_as_prior():
    data = cells()
    result = evaluate(data)
    pairs = [x for x in result.finalized.sequence.comparisons if x.frequency == '1d']
    assert pairs[0].relation == 'UNPROVEN' and pairs[0].prior is None and len(pairs[0].co_completed) == 1
    substitute = (*data[:-1], replace(data[-1], fact=replace(data[-1].fact, contract='JM2401')))
    with pytest.raises(ValueError, match='EVENT_IDENTITY'):
        evaluate(data, substitute)


def test_one_shot_delivery_keeps_independent_qualification():
    data = (*cells(), fact('30m', 'INDEPENDENT_ENTRY', 'LONG'), fact('1d', 'INDEPENDENT_ENTRY', 'SHORT'))
    result = evaluate(data, iter(data))
    assert result.independent_relation == 'OPPOSITE_SIDES' and len(result.independently_qualified) == 2
    assert result.finalized.sequence.entry.status == 'WAIT_EVIDENCE'


def test_actual_conflict_archive_keeps_groups_and_no_qualification_in_distinct_roles():
    path = study.OUTPUT / 'report.json'
    report = json.loads(path.read_bytes())
    first, later = report['first_fold'], report['jm_opened_training']
    assert first['counts']['raw_crosses'] == 4692 and first['counts']['cross_endpoints'] == 4520
    assert len(first['overlaps']) == 171 and first['counts']['OPPOSITE_SIDES'] == 8
    assert later['counts']['raw_crosses'] == 138 and later['counts']['SAME_SIDE'] == 5
    joined = first['overlaps'] + later['overlaps']
    assert all(row['independent_relation'] == 'NONE' and row['entry_status'] == 'WAIT_EVIDENCE' for row in joined)
    assert report['independent_score'] is None and not report['executable']
