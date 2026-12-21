from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from guiyi_quant.subing_original.holding import HoldingObservation, HoldingPeriod
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_handover85 as audit


START = datetime.fromisoformat('2024-06-21T04:00:00+00:00')


def at(minute):
    return START+timedelta(minutes=minute)


def inputs(support=True):
    period = HoldingPeriod('15m','15m',at(1))
    mark = SimpleNamespace(end=at(120),known_at=at(120)+audit.TICK,
                           frequency='15m',product='jm',contract='JM2409')
    old = SessionProof(date(2024,6,21),START,at(120),START,'previous-session')
    later = SessionProof(date(2024,6,24),at(150),at(210),at(130),'next-session')
    upper = HoldingObservation('jm','JM2409','30m',at(90),at(90)+audit.TICK,support)
    return period,mark,upper,(old,later)


def test_upper_adverse_or_nonpositive_is_a_known_keep_even_with_late_schedule():
    period,mark,upper,sessions = inputs(False)
    result = audit.judge(period,mark,upper,Decimal('300'),sessions,safe=True)
    assert (result.disposition,result.reason,result.next_bucket)==('KEEP_CURRENT',audit.UNSUPPORTED,None)
    neutral = audit.judge(period,mark,None,Decimal(0),sessions,safe=True)
    assert (neutral.disposition,neutral.reason)==('KEEP_CURRENT',audit.NONPOSITIVE)


def test_missing_upper_same_clock_and_old_period_cannot_adopt_direction():
    period,mark,upper,sessions = inputs(False)
    assert audit.judge(period,mark,None,Decimal(80),sessions,safe=True).reason=='UPPER_INPUT_UNPROVEN'
    tied = replace(upper,bar_end=mark.end,confirmed_at=mark.known_at)
    assert audit.judge(period,mark,tied,Decimal(80),sessions,safe=True).reason=='UPPER_NOT_STRICTLY_PRIOR'
    old_basis = replace(period,active_since=upper.bar_end)
    assert audit.judge(old_basis,mark,upper,Decimal(80),sessions,safe=True).reason=='UPPER_NOT_AFTER_CURRENT_BASIS'
    with pytest.raises(ValueError,match='UPPER_IDENTITY'):
        audit.judge(period,mark,replace(upper,contract='JM2501'),Decimal(80),sessions,safe=True)


def test_certified_schedule_requires_a_separate_approval_and_preserves_exit_priority():
    period,mark,upper,sessions = inputs()
    assert audit.judge(period,mark,upper,Decimal(80),sessions,safe=True).reason=='NEXT_FULL_UPPER_CLOCK_UNPROVEN'
    known = (sessions[0],replace(sessions[1],known_at=mark.known_at))
    within = audit.judge(period,mark,upper,Decimal(80),known,safe=True)
    assert (within.reason,within.next_bucket.start)==('P9_APPROVAL_UNPROVEN',at(150))
    actual = audit.judge(period,mark,upper,Decimal(80),known,safe=True,approved=True)
    assert actual.disposition=='TRANSFERRED'
    assert audit.judge(period,mark,upper,Decimal(80),known,safe=False).reason=='SAFE_PREFIX_UNPROVEN'
    pending = audit.judge(period,mark,upper,Decimal(80),known,safe=True,outstanding=({'intent_id':'clear'},))
    assert pending.disposition=='KEEP_EXISTING_EXIT'
    with pytest.raises(ValueError,match='APPROVED_WITH_EXIT'):
        audit.judge(period,mark,upper,Decimal(80),known,safe=True,approved=True,outstanding=({'intent_id':'clear'},))


def test_60m_rule_scope_stays_unproven():
    period,mark,_,sessions = inputs()
    period = replace(period,active_frequency='60m')
    mark.frequency = '60m'
    assert audit.judge(period,mark,None,Decimal(100),sessions,safe=True).reason=='NO_REGISTERED_NEXT_PERIOD'


def test_coverage_separates_overlapping_research_vetoes_and_keeps_later_wait():
    earlier = dict(at=at(120).isoformat(),reasons=[audit.S2])
    later = dict(at=at(150).isoformat(),reasons=['LATER_EXIT_UNPROVEN'])
    paths = [
        dict(closed=True,remaining=[later],reclassified=[dict(row=earlier,vetoes=[audit.UNSUPPORTED])]),
        dict(closed=False,remaining=[],reclassified=[dict(row=earlier,vetoes=[audit.NONPOSITIVE,audit.UNSUPPORTED])]),
        dict(closed=True,remaining=[],reclassified=[dict(row=earlier,vetoes=[audit.NONPOSITIVE])]),
    ]
    one = audit.policy_coverage(paths,{audit.UNSUPPORTED})
    both = audit.policy_coverage(paths,audit.CONFIRMED_KEEP)
    assert (one['first_s2'],one['closed_clean'],one['open_clean'])==(1,0,1)
    assert (both['first_s2'],both['closed_clean'],both['open_clean'],both['closed_wait'])==(0,1,1,1)
