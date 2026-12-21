from datetime import datetime, timedelta, timezone

import pytest

from scripts.research import subing_candidate_replay102 as replay


def facts():
    start = datetime(2024, 4, 16, 2, tzinfo=timezone.utc)
    rows, witnesses = {}, {}
    for i, action in enumerate(('OPEN_LONG', 'OPEN_LONG', 'WAIT_EVIDENCE')):
        stamp = start + timedelta(minutes=15 * i)
        row = dict(contract='JM2409', side='LONG', at=stamp, source=f'source-{i}', frequency='15m',
                   action=action, geometry='NEAR', range_reason=replay.base.discipline.P17,
                   reason='rank59', evidence=f'evidence-{i}', confirmed_at=stamp + timedelta(microseconds=1))
        rows[stamp] = row
        witnesses[stamp] = {k: row[k] for k in ('contract', 'side', 'at', 'source', 'confirmed_at')}
        witnesses[stamp]['allow'] = dict(V0=True, V1=i == 1, V2=False, V3=False, V4=False)
    return rows, witnesses


def test_bound_trend_stream_only_changes_vetoed_rank59_openings():
    rows, witnesses = facts()
    replay.validate_trend(rows, witnesses)
    assert replay.filtered_rows(rows, witnesses, 'V0') == rows

    changed = replay.filtered_rows(rows, witnesses, 'V1')
    first, second, third = rows
    assert rows[first]['action'] == 'OPEN_LONG'
    assert changed[first]['action'] == 'DO_NOT_OPEN' and changed[first]['reason'] == replay.VETO
    assert changed[first]['evidence'] != rows[first]['evidence']
    for column in rows[first].keys() - {'action', 'reason', 'evidence'}:
        assert changed[first][column] == rows[first][column]
    assert changed[second] == rows[second]
    assert changed[third] == rows[third]
    prefix = replay.filtered_rows({first: rows[first]}, {first: witnesses[first]}, 'V1')
    assert prefix[first] == changed[first]
    assert replay.openings(changed.values()) == [rows[second]]


@pytest.mark.parametrize(('change', 'error'), [
    ('missing', 'TREND_SCOPE'), ('wrong_contract', 'TREND_IDENTITY'), ('wrong_source', 'TREND_IDENTITY'),
    ('wrong_confirmation', 'TREND_IDENTITY'),
    ('unproven_permission', 'TREND_PERMISSION'), ('v4_bypasses_v2', 'TREND_PERMISSION'),
])
def test_rejects_incomplete_or_unbound_trend_evidence(change, error):
    rows, witnesses = facts()
    first = next(iter(rows))
    if change == 'missing':
        del witnesses[first]
    elif change == 'wrong_contract':
        witnesses[first]['contract'] = 'JM2405'
    elif change == 'wrong_source':
        witnesses[first]['source'] = 'other'
    elif change == 'wrong_confirmation':
        witnesses[first]['confirmed_at'] = first
    elif change == 'unproven_permission':
        witnesses[first]['allow']['V1'] = None
    else:
        witnesses[first]['allow']['V4'] = True
    with pytest.raises(ValueError, match=error):
        replay.validate_trend(rows, witnesses)


def test_applications_require_the_same_approved_signal_and_confirmation():
    rows, witnesses = facts()
    changed = replay.filtered_rows(rows, witnesses, 'V1')
    admitted, = replay.openings(changed.values())
    request = {k: admitted[k] for k in ('contract', 'side', 'at', 'evidence')}
    request['known_at'] = admitted['confirmed_at']
    signals = replay.wire(list(changed.values()))
    report = dict(signal_decisions=signals, signals=replay.digest(signals), attempts=[replay.wire(request)],
                  preflight=[replay.wire(request)])
    replay.check_applications(report, changed)
    report['attempts'][0]['at'] = next(iter(rows)).isoformat()
    with pytest.raises(ValueError, match='APPLICATION_IDENTITY'):
        replay.check_applications(report, changed)
