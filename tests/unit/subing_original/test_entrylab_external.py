"""Transfer scope, decision parity and fail-closed receipt checks on isolated fixtures."""
from copy import deepcopy

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_external as external
from tests.unit.subing_original.test_relearn_signals import KEY, NOW, sample


def scenario(side, frequency):
    physical, raw, points, _ = sample(side, frequency=frequency)
    point = points[KEY][frequency][NOW]
    level = 'high' if side == 'LONG' else 'low'
    point['recent_' + level] = '100'
    point[level + '_known_at'] = point['confirmed_at']
    part = physical.pop(KEY)
    part.product = part.item['product'] = 'ps'
    part.contract = part.item['physical_contract'] = raw[0]['contract'] = 'PS2506'
    return (None, None, None, {}, {part.contract: part}), raw, {part.contract: points[KEY]}


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
@pytest.mark.parametrize('frequency', ('15m', '30m', '60m'))
def test_no_development_labels_and_the_same_control_for_every_arm(side, frequency):
    args = scenario(side, frequency)
    original = deepcopy(args)
    streams = external.derive(*args, None)
    assert original == args
    assert tuple(streams) == ('rules', *external.replay.ARMS)
    control = streams.pop('rules')
    assert control[0]['attention'] is None and control[0]['action'] == 'OPEN'
    assert streams == external.replay.derive(*args, None)
    assert streams['flow'][0]['reason'] == 'OI_UNKNOWN'
    assert streams['force'] == streams['trail']
    for rows in streams.values():
        assert [external.replay.original(e) for e in rows] == control
    with pytest.raises(ValueError, match='TRANSFER_LABELS'):
        external.derive(*args, {})


def freeze(arm):
    base = dict(window='transfer', product='ps', start='2025-01-08', end='2026-04-08',
                modules={}, preopen=digest(None))
    rows = external.derive(*scenario('LONG', '15m'), None)[arm]
    chosen = external.study.rules.select(rows)
    return external.freeze(base, arm, rows, [], chosen), rows, chosen


@pytest.mark.parametrize('arm', external.ARMS)
def test_two_costs_share_the_same_scope_but_have_distinct_runs(arm):
    frozen, rows, chosen = freeze(arm)
    first, second = (external.snapshot(frozen, rows, chosen, arm, t) for t in (1, 2))
    assert first['input_sha256'] == second['input_sha256']
    assert first['selected'] == second['selected']
    assert digest(first) != digest(second)
    assert first['receipt_policy'] == external.holding.settle.VERSION
    assert (first['holding'] == external.holding.VERSION) is (arm == 'trail')
    with pytest.raises(ValueError, match='TRANSFER_INPUT'):
        external.snapshot(frozen, rows, chosen, arm, 0)


@pytest.mark.parametrize('key,value', [
    ('window', 'forward'), ('product', 'jm'), ('start', '2025-01-09'), ('end', '2026-04-09'),
    ('holding', 'stale'), ('cohort', 'x'), ('preopen', digest({})), ('prior', 'different'),
    ('receipt_policy', 'stale'), ('arm', 'trail'), ('control_filters', digest([])),
])
def test_rehashed_but_out_of_scope_snapshot_is_rejected(key, value):
    frozen, rows, chosen = freeze('rules')
    frozen[key] = value
    frozen.pop('input_sha256')
    frozen['input_sha256'] = digest(frozen)
    with pytest.raises(ValueError, match='TRANSFER_INPUT'):
        external.snapshot(frozen, rows, chosen, 'rules', 1)


def test_transfer_must_reproduce_both_locked_minutes_and_open_interest():
    verified = dict(minutes=dict(active=4, sha256='minutes'), interest=dict(count=4, missing=0))
    base = dict(risk_minutes=verified['minutes'], interest=verified['interest'])
    external._minutes(base, verified)
    for key, value in [('risk_minutes', dict(active=4, sha256='other')), ('interest', dict(count=4, missing=1))]:
        with pytest.raises(ValueError, match='TRANSFER_MINUTES'):
            external._minutes({**base, key: value}, verified)


def test_reader_requires_distinct_runs_and_exactly_two_costs_for_every_arm(tmp_path):
    """Only the receipt envelope is synthesized. No native execution or model returns."""
    from scripts.research.subing_relearn_report import FIELDS

    folder = tmp_path.resolve()
    seal = external.study.old.original.seal
    manifest = dict(rank='rank', pins={'PS2506': 'physical'})
    runs = []
    for arm in external.ARMS:
        frozen, rows, chosen = freeze(arm)
        frozen.pop('input_sha256')
        for field in FIELDS:
            frozen.setdefault(field, field)
        frozen.update(reference_input='same', interest={}, factors=manifest['pins'],
                      prefixes=[dict(contract='PS2506', through=str(NOW.date()), events=len(rows), sha256=digest(rows))])
        frozen['input_sha256'] = digest(frozen)
        apps = [dict(row, status='NOT_EXECUTED') for row in chosen.values()]
        result = dict(report=dict(applications=apps, filters=rows, native_fills=[]))
        for ticks in external.TICKS:
            snap = external.snapshot(frozen, rows, chosen, arm, ticks)
            uid = digest(snap)
            item = dict(run_id=uid, result_sha256=digest(result))
            stats = dict(item, audit_pins=external.study.old.audit_pins(), days=300, fills=0)
            seal(folder / (uid + '.json'), dict(item, snapshot=snap, result=result))
            seal(folder / (uid + '-' + digest(stats) + '.audit'), stats)
            runs.append(dict(item, audit_sha256=digest(stats)))
    assert [(a, t) for a, t, *_ in external._checked_runs(folder, 'ps', manifest, runs)] == [
        (a, t) for a in external.ARMS for t in (1, 2)]
    for incomplete in (runs[:-1], [runs[1], *runs[1:]]):
        with pytest.raises(ValueError, match='TRANSFER_COUNT'):
            list(external._checked_runs(folder, 'ps', manifest, incomplete))
    with pytest.raises(ValueError, match='TRANSFER_RECEIPT'):
        list(external._checked_runs(folder, 'ps', manifest, [runs[1], runs[0], *runs[2:]]))
    with pytest.raises(ValueError, match='TRANSFER_RECEIPT'):
        list(external._checked_runs(folder, 'ps', dict(manifest, rank='other'), runs))
