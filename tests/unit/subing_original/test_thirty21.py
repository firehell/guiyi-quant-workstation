from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_thirty21 as study
from scripts.research import subing_original_thirty21_inputs as inputs


def bar(stamp, day, *, close=90, high=100, average=100, dif=3.0, dea=2.0, volume=10,
        previous=None, frequency='30m'):
    t = datetime.fromisoformat(stamp + '+08:00')
    return study.rule.Bar('jm', 'JM2405', 'JM2405:2024-01-04', frequency, 'archive', t, t,
                          date.fromisoformat(day), previous.end if previous else None,
                          D(close), D(high), D(volume), D(average), dif, dea)


def sample():
    day = '2024-01-08'
    start = bar('2024-01-05T23:00', day, high=100)
    middle = bar('2024-01-08T09:30', day, high=110, previous=start)
    right = bar('2024-01-08T10:00', day, high=106, previous=middle)
    current = bar('2024-01-08T10:15', day, high=103, dif=1.0, previous=right)
    before = bar('2024-01-04T15:00', '2024-01-04', average=112, dif=1.0, frequency='1d')
    prior = bar('2024-01-05T15:00', '2024-01-05', average=111, dif=1.0, frequency='1d', previous=before)
    upper = bar('2024-01-08T10:15', day, average=110, dif=1.0, frequency='1d', previous=prior)
    days = {current.trading_day: prior.trading_day}
    return (start, middle, right, current), (before, prior, upper), days


def evaluate(fast, daily, days, *, charts=(), pending=()):
    return tuple(study.decisions(tuple((b, i == len(fast) - 1) for i, b in enumerate(fast)),
                                 tuple((b, True) for b in daily), days, charts, pending))


def test_prior_trading_day_excludes_same_endpoint_and_keeps_night_in_pivot():
    fast, daily, days = sample()
    event, = evaluate(fast, daily, days)
    assert event['verdict']['research'] == 'OPEN_SHORT'
    assert event['verdict']['strict'] == 'WAIT_EVIDENCE'
    assert event['market']['upper']['end'] == daily[1].end
    assert event['verdict']['prior_high'] == D(110)
    assert event['verdict']['prior_high_known'] == fast[2].end
    assert evaluate(fast, daily[:-1], days) == (event,)


@pytest.mark.parametrize('problem', ['wrong day', 'wrong contract', 'wrong segment', 'missing'])
def test_upper_missing_or_wrong_never_opens(problem):
    fast, daily, days = sample()
    before, prior, upper = daily
    if problem == 'wrong day':
        prior = replace(prior, trading_day=before.trading_day)
    if problem == 'wrong contract':
        prior = replace(prior, contract='JM2409')
    if problem == 'wrong segment':
        prior = replace(prior, segment='OLD')
    if problem == 'missing':
        daily = ()
    else:
        daily = before, prior, upper
    event, = evaluate(fast, daily, days)
    assert event['verdict']['reason'] == 'STRICT_BEFORE_UPPER_PREFIX_UNPROVEN'


@pytest.mark.parametrize('problem', ['touch', 'same-confirmation', 'wrong-day'])
def test_prior_pivot_touch_same_bar_confirmation_and_other_day_abstain(problem):
    fast, daily, days = sample()
    start, middle, right, current = fast
    if problem == 'touch':
        fast = start, middle, right, replace(current, high=middle.high)
    if problem == 'same-confirmation':
        fast = start, middle, replace(current, previous_end=middle.end)
    if problem == 'wrong-day':
        fast = replace(start, trading_day=daily[1].trading_day), middle, right, current
    event, = evaluate(fast, daily, days)
    assert event['verdict']['reason'] == 'PRIOR_HIGH_PROTECTION_UNPROVEN'


def test_pending_05_and_full_c3_context_never_call_policy_for_the_target(monkeypatch):
    fast, daily, days = sample()
    current = fast[-1]

    def forbidden(*args, **kwargs):
        pytest.fail('excluded line entered the decision evaluator')

    monkeypatch.setattr(study.rule, 'evaluate', forbidden)
    pending, = evaluate(fast, daily, days, pending={(current.contract, current.end)})
    assert pending['exclusion'] == 'PUBLIC_05_UNANSWERED'
    assert pending['identity'] is None and 'market' not in pending and 'verdict' not in pending
    c3, = evaluate(fast, daily, days, charts=((current.contract, fast[1].end, current.end),))
    assert c3['exclusion'] == 'C3_FULL_SOURCE_CONTEXT'
    assert 'verdict' not in c3


def test_segments_do_not_merge_a_returning_contract():
    a, b, c = date(2024, 1, 8), date(2024, 1, 9), date(2024, 1, 10)
    runs = tuple(study._segments(((a, 'JM2405'), (b, 'JM2409'), (c, 'JM2405'))))
    assert [run[2] for run in runs] == [{a}, {b}, {c}]
    assert runs[0][0] != runs[2][0]


@pytest.mark.skipif(not inputs.MARKET.is_file(), reason='local read-only MDS archive required')
def test_all_opened_history_recomputes_same_report_and_five_research_candidates():
    report = study.replay()
    assert inputs.encode(report) == study.REPORT.read_bytes()
    assert report['gaps'] == []
    total = report['total']
    assert (total['trading_days'], total['completed_30m'], total['death_crosses']) == (727, 8648, 335)
    assert total['independent_death_crosses'] == 325
    assert total['excluded'] == {'C3_FULL_SOURCE_CONTEXT': 6, 'JM2405_COURSE_TRADING_DAY': 1,
                                 'PUBLIC_05_UNANSWERED': 3}
    assert report['old_overlap']['same_independent_verdicts'] == 99
    assert 'OPEN_SHORT' not in total['strict']
    assert total['research']['OPEN_SHORT'] == 5
    targets = [event for event in report['death_events'] if event.get('verdict', {}).get('research') == 'OPEN_SHORT']
    checks = {tuple(record['identity']) for record in report['prefix_checks']}
    assert len(checks) == 11
    for event in targets:
        current = event['market']['current']
        upper = event['market']['upper']
        assert (current['contract'], current['segment']) == (upper['contract'], upper['segment'])
        assert (upper['trading_day'], current['end'] > upper['known']) == (event['market']['prior_trading_day'], True)
        assert D(current['volume']) >= D(event['market']['previous']['volume']) > 0
        assert event['verdict']['prior_high_known'] < current['end']
        assert tuple(event['identity']) in checks
    assert len(report['death_events']) == 332
    assert not report['orders'] and report['score'] is None
