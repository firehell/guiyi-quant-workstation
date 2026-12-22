"""Frozen decision parity, physical prefixes and isolated file fixtures only."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_evolve_coverage as coverage, subing_evolve_holdout as holdout
from scripts.research import subing_evolve_inputs as index, subing_evolve_near as near
from scripts.research import subing_relearn_hour as hour, subing_relearn_signals as signals
from tests.unit.subing_original.test_relearn_signals import DAY, KEY, NOW, sample


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
@pytest.mark.parametrize('freq', ('15m', '30m', '60m'))
@pytest.mark.parametrize('rank,far', [('NEAR', False), ('NEAR', True), ('FAR', False), ('UNPROVEN', False)])
def test_frozen_hour_does_not_depend_on_attention(side, freq, rank, far):
    physical, raw, points, labels = sample(side, rank=rank, frequency=freq, far=far)
    labels[DAY].update(active=False, efficiency='0.1', side='SHORT' if side == 'LONG' else 'LONG')
    raw[0]['attention'] = labels[DAY]
    original = deepcopy((physical, raw, points, labels))
    old = signals.produce(physical, raw, points, labels)
    without = holdout.derive((physical,), raw, points, None)
    assert (physical, raw, points, labels) == original
    assert set(without) == {'rules', 'resonance'}
    for arm, rows in without.items():
        expected = hour.restrict(old[arm])
        assert expected[0]['attention'] == labels[DAY]
        assert rows == [dict(e, attention=None) for e in expected]
        selected = signals.select(rows)
        assert selected == signals.select(expected)
        allowed = rank == 'NEAR' if arm == 'rules' else rank != 'UNPROVEN' and not far
        assert bool(selected) == (freq == '60m' and allowed)
        if selected:
            assert selected[NOW]['side'] == side and selected[NOW]['frequency'] == '60m'
        elif freq != '60m' and allowed:
            assert rows[0]['reason'] == 'HOUR_ONLY'


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_hour_selection_preserves_support_and_trend_rejections_without_labels(side):
    physical, raw, points, labels = sample(side, frequency='60m')
    points[KEY]['60m'][NOW]['break_side'] = None
    physical[KEY].data['60m'][-1]['volume'] = '100'
    raw[0].update(signals.base.environment(physical[KEY].data['60m'][-5:], side))
    previous = signals.produce(physical, raw, points, labels)
    current = holdout.derive((physical,), raw, points, None)
    assert current['resonance'][0]['reason'] == 'INSUFFICIENT_SUPPORT'
    assert current['resonance'][0]['facts']['n'] == 2
    assert signals.select(current['rules']) and not signals.select(current['resonance'])
    for arm, rows in current.items():
        assert rows == [dict(e, attention=None) for e in hour.restrict(previous[arm])]
    daily = physical[KEY].data['1d']
    daily[0]['ema'] = daily[1]['ema']
    tape = signals.base.Tape(physical[KEY].item)
    _, raw[0]['prior'] = signals.base.support(tape, '60m', NOW, side)
    assert holdout.derive((physical,), raw, points, None)['resonance'][0]['reason'] == 'TIMEFRAME_DISAGREEMENT'


@pytest.mark.parametrize('rank', ('NEAR', 'FAR'))
@pytest.mark.parametrize('sign', (-1, 1))
def test_near_is_symmetric_inclusive_and_requires_both_sources(rank, sign):
    assert near.classify(sign * D('0.15'), '0.30', rank) == 'NEAR'
    assert near.classify(sign * D('0.150000000000000001'), '0.30', rank) == 'FAR'
    assert near.classify(0, None, rank) == 'UNPROVEN'
    assert near.classify(0, '0.30', 'UNPROVEN') == 'UNPROVEN'


@pytest.mark.parametrize('height,width,rank', [
    (None, '2', 'NEAR'), ('NaN', '2', 'NEAR'), ('Infinity', '2', 'NEAR'), (0, '2', 'UNKNOWN'),
    (0, '0', 'NEAR'), (0, '-1', 'FAR'), (0, 'NaN', 'NEAR'), (0, 'Infinity', 'NEAR'),
])
def test_near_fails_closed_on_bad_geometry(height, width, rank):
    with pytest.raises(ValueError, match='HEIGHT|RANGE'):
        near.classify(height, width, rank)


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_near_waits_for_actual_recovery_and_pins_cross_before_later_break(side):
    args = sample(side, rank='FAR', recover=True, continuation=True)
    original = deepcopy(args)
    first, follow = near.derive(*args)
    assert args == original
    assert [first] == near.derive(*sample(side, rank='FAR', recover=True))
    assert (first['near'], first['rank_near'], first['action'], first['reason']) == (
        'NEAR', 'FAR', 'OBSERVE', 'UPPER_EMA')
    assert (follow['kind'], follow['age'], follow['action'], follow['reason']) == ('BREAK', 1, 'OPEN', 'PASS')
    assert list(signals.select([first, follow])) == [NOW + timedelta(minutes=15)]
    rows = args[0][KEY].data['15m']
    geometry = first['geometry']
    assert geometry == follow['geometry'] and first['scale'] == follow['scale']
    assert geometry['at'] == first['at'] == follow['cross_at']
    assert geometry['sources'] == [r['source'] for r in rows[19:21]]
    assert geometry['band'] == first['band'] and geometry['band'] != follow['band']
    assert geometry['band']['past'] == digest([r['source'] for r in rows[5:20]])
    assert geometry['band']['count'] == 15 and D(geometry['band']['mean_tr']) == 2
    args[1].append(dict(follow, source='stale'))
    assert near.derive(*args) == [first, follow]
    rows[5]['source'] = 'revised-physical-prefix'
    revised, _ = near.derive(*args)
    assert revised['geometry']['band']['past'] != geometry['band']['past']
    assert revised['scale'] != first['scale']


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_near_uses_intersection_and_excludes_signal_range_from_threshold(side):
    args = sample(side, continuation=True)
    rows = args[0][KEY].data['15m']
    sign = 1 if side == 'LONG' else -1
    # Both endpoints of DEA are constant, so this cross is at exactly +/- 1.25.
    for i in (19, 20):
        rows[i].update(dea=str(sign * 1.25), dif=str(sign * (0.25 if i == 19 else 1.5)))
    rows[20].update(high='130', low='70')
    row, = near.derive(*args)
    assert D(row['geometry']['height']) == sign * D('1.25')
    assert row['rank_near'] == 'NEAR' and row['reason'] == 'FAR' and row['action'] == 'SKIP'
    assert not signals.select([row])
    args[1][0]['near'] = 'UNPROVEN'
    assert near.derive(*args)[0]['reason'] == 'UNPROVEN'


@pytest.mark.parametrize('bad,reason', [('cross', 'CROSS_ID'), ('point', 'STRUCTURE_JOIN'),
                                        ('late', 'RANGE_CLOCK'), ('duplicate', 'CROSS_COUNT')])
def test_near_rejects_unpinned_or_future_inputs(bad, reason):
    args = sample()
    if bad == 'cross':
        args[1][0]['source'] = 'other-contract'
    elif bad == 'point':
        args[2][KEY]['15m'][NOW]['source'] = 'other-bar'
    elif bad == 'late':
        args[0][KEY].data['15m'][5]['confirmed_at'] = NOW.isoformat()
    else:
        args[1].append(dict(args[1][0]))
    with pytest.raises(ValueError, match=reason):
        near.derive(*args)


def handoff():
    segments = [
        dict(contract='JM2605', start='2026-01-05', end='2026-04-15'),
        dict(contract='JM2609', start='2026-04-16', end='2026-08-25'),
        dict(contract='JM2701', start='2026-08-26', end='2026-12-23'),
        dict(contract='JM2705', start='2026-12-24', end='2027-04-12'),
    ]
    starts = ('2025-05-01', '2025-09-01', '2026-01-01', '2026-05-01')
    legs = [dict(config=dict(r, warmup_start=starts[i],
                            end=segments[i+1]['start'] if i+1 < len(segments) else r['end']))
            for i, r in enumerate(segments)]
    return dict(segments=segments, rollover=dict(legs=legs))


def test_history_keeps_pinned_warmup_and_exit_day_on_the_old_contract():
    proof = handoff()
    original = deepcopy(proof)
    (first, old), (second, new) = index.plan(proof)
    assert original == proof
    assert first == dict(contract='JM2609', start=index.START, end='2026-08-25')
    assert old == dict(first, warmup_start='2025-09-01', end='2026-08-26')
    assert second == dict(contract='JM2701', start=old['end'], end=index.END)
    assert new == dict(second, warmup_start='2026-01-01')


@pytest.mark.parametrize('leg,change,reason', [
    (1, dict(contract='JM2701'), 'HISTORY_CONFIG'), (1, dict(start=index.START), 'HISTORY_CONFIG'),
    (2, dict(warmup_start='2026-08-26'), 'HISTORY_CONFIG'), (2, dict(end=index.END), 'HISTORY_CONFIG'),
    (1, dict(end='2026-08-25'), 'HISTORY_OVERLAP'), (1, dict(end='2026-08-27'), 'HISTORY_OVERLAP'),
])
def test_history_rejects_relabelled_contract_warmup_or_roll_window(leg, change, reason):
    proof = handoff()
    proof['rollover']['legs'][leg]['config'].update(change)
    with pytest.raises(ValueError, match=reason):
        index.plan(proof)


def test_history_rejects_missing_leg_and_missing_coverage():
    proof = handoff()
    proof['rollover']['legs'].pop()
    with pytest.raises(ValueError):
        index.plan(proof)
    proof = handoff()
    proof['segments'][1]['start'] = proof['rollover']['legs'][1]['config']['start'] = '2026-08-20'
    with pytest.raises(ValueError, match='HISTORY_OVERLAP'):
        index.plan(proof)


FILE = 'h5/future/JM2609.h5'
PIN = sha256(b'archived').hexdigest()


def test_restore_copies_only_an_exact_file_and_never_overwrites_an_existing_mismatch(tmp_path):
    root, old, current = (tmp_path.resolve() / n for n in ('study', 'old', 'current'))
    for folder, data in ((old, b'wrong'), (current, b'archived')):
        (folder / FILE).parent.mkdir(parents=True)
        (folder / FILE).write_bytes(data)
    with pytest.raises(ValueError, match='UNAVAILABLE_NATIVE_FILE'):
        coverage.restore(root, FILE, PIN, [old])
    dest = root / FILE
    assert not dest.exists()
    coverage.restore(root, FILE, PIN, [old, current])
    assert dest.read_bytes() == b'archived' and not dest.samefile(current / FILE)
    assert list(dest.parent.iterdir()) == [dest]
    coverage.restore(root, FILE, PIN, [])
    with pytest.raises(ValueError, match='NATIVE_FILE_PIN'):
        coverage.restore(root, FILE, sha256(b'wrong').hexdigest(), [old])
    assert dest.read_bytes() == b'archived' and (old / FILE).read_bytes() == b'wrong'
    dest.write_bytes(b'wrong')
    with pytest.raises(ValueError, match='NATIVE_FILE_PIN'):
        coverage.restore(root, FILE, PIN, [current])


def test_restore_rejects_parent_traversal_absolute_escape_and_links(tmp_path):
    path = tmp_path.resolve()
    root, source = path / 'study', path / 'source'
    root.mkdir()
    source.mkdir()
    authentic = path / 'authentic'
    authentic.write_bytes(b'archived')
    (source / 'linked').symlink_to(authentic)
    with pytest.raises(ValueError, match='UNAVAILABLE_NATIVE_FILE'):
        coverage.restore(root, 'linked', PIN, [source])
    (root / 'file').symlink_to(authentic)
    (root / 'dir').symlink_to(source, target_is_directory=True)
    for bad in ('../authentic', str(authentic), 'file', 'dir/other'):
        with pytest.raises(ValueError, match='BUNDLE_PATH'):
            coverage.restore(root, bad, PIN, [source])
    assert not (source / 'other').exists() and not (root / 'linked').exists()
    assert authentic.read_bytes() == b'archived'
