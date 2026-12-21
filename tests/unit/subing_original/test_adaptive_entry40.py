from copy import deepcopy
from datetime import date, datetime

import pytest

from scripts.research.subing_adaptive_entry40 import build_entry_evidence, evidence_as_of, summarize


AT = '2026-02-06T01:15:00+00:00'
CONFIRMED = '2026-02-06T01:15:00.000001+00:00'
NEXT = '2026-02-06T01:16:00+00:00'
DAY = '2026-02-06'
REQUEST = f'run:SIGNAL:{AT}'


def _fixture():
    signal = dict(at=AT, side='LONG', source=f'market:15m:{AT}', ratio='3/4', crossing='0.5',
                  last_reference='2026-02-05T06:00:00+00:00', range_reason='P17_RANGE_EXIT_CONFIRMED',
                  base='WAIT_EVIDENCE', base_reason='BACKGROUND_INSIDE_MEDIAN_BAND',
                  candidate='OPEN_LONG', aligned='DO_NOT_OPEN')
    before = '2026-02-06T01:00:00+00:00'
    signal['proof'] = dict(at=AT, side='LONG', before='OPEN_LONG', after='DO_NOT_OPEN', reason='UPPER_NOT_ALIGNED',
                           upper={frequency: dict(at=before, confirmed_at=before, source=f'data:{frequency}:{before}',
                                                  slope=slope)
                                  for frequency, slope in [('30m', '1'), ('60m', '-1')]})
    candidate = dict(at=AT, side='LONG', source=signal['source'], last_reference=signal['last_reference'],
                     range_reason=signal['range_reason'], action='OPEN_LONG', trading_day=DAY, confirmed_at=CONFIRMED,
                     result='RESEARCH_OPEN_QUEUED', request_id=REQUEST, submission_events=1, prior_side=None,
                     prior_pending_side=None, prior_exit_id=None, prior_position_id=None, held_side=None,
                     held_quantity=0, pending_side=None, pending_exit_id=None)
    events = [dict(decision_id=REQUEST, contract='JM2605', at=at, status=status, reason=reason)
              for at, status, reason in [(CONFIRMED, 'PENDING', 'AFTER_CONFIRMATION_ONLY'),
                                         (NEXT, 'REJECTED', 'SLIPPAGE_OUTSIDE_BAR')]]
    return dict(key='candidate', run_id='run', study_only=True, restart_reconciled=True,
                candidates=[candidate], fills=[], pauses=[], account={'account': dict(last_command_at=NEXT, fills=[],
                                                                                       order_events=events)},
                summary=dict(requests=1, autonomous_entries=0, opens_by_side={}, terminal_pending_open=False)), signal


def _build(run, *signals):
    return build_entry_evidence(run, signals, window=37, contract='JM2605', frequency='15m',
                                first_day=date.fromisoformat(DAY), last_day=date.fromisoformat(DAY))


def test_future_rejection_is_invisible_until_minute_completion():
    run, signal = _fixture()
    rows = _build(run, signal)
    assert evidence_as_of(rows, datetime.fromisoformat(AT)) == []
    pending = evidence_as_of(rows, datetime.fromisoformat(CONFIRMED))[0]
    assert pending['signal']['reason'] == 'BACKGROUND_AT_MOST_ONE_MEDIAN'
    assert pending['execution']['terminal'] is None
    assert len(pending['execution']['events']) == 1
    assert summarize([pending])['counts']['pending'] == 1
    assert summarize(evidence_as_of(rows, datetime.fromisoformat(NEXT)))['execution_reasons'] == {
        'SLIPPAGE_OUTSIDE_BAR': 1,
    }


def test_independent_alignment_uses_completed_uppers_and_reports_first_gate():
    run, signal = _fixture()
    run['key'] = 'aligned'
    order = run['candidates'][0]
    del order['request_id']
    order.update(action='DO_NOT_OPEN', result='NO_ADMISSION', submission_events=0)
    run['account']['account']['order_events'] = []
    run['summary']['requests'] = 0
    assert summarize(_build(run, signal))['market_reasons'] == {'UPPER_NOT_ALIGNED': 1}
    signal['proof']['upper']['60m']['confirmed_at'] = AT
    with pytest.raises(ValueError, match='UPPER_CLOCK'):
        _build(run, signal)


def test_account_hold_and_pre_submission_block_do_not_become_rejections():
    run, signal = _fixture()
    order = run['candidates'][0]
    del order['request_id']
    order.update(result='EXISTING_POSITION_OR_OBLIGATION', submission_events=0, held_side='SHORT', held_quantity=4)
    run['account']['account']['order_events'] = []
    run['summary']['requests'] = 0
    counts = summarize(_build(run, signal))['counts']
    assert counts == {'crosses': 1, 'admitted': 1, 'account_state': 1}


def test_duplicate_identity_and_unowned_request_are_rejected():
    run, signal = _fixture()
    with pytest.raises(ValueError, match='DUPLICATE_IDENTITY'):
        _build(run, signal, deepcopy(signal))
    events = run['account']['account']['order_events']
    events.append(dict(events[0], decision_id='another-run:unknown'))
    with pytest.raises(ValueError, match='LEDGER_PROJECTION'):
        _build(run, signal)
