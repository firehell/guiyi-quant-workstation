"""Transfer eligibility, dated cap and lineage tests, without touching a production service."""
from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from app.backtest_center.codec import digest, encode
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import _sessions, session_windows
from scripts.research import subing_entrylab_transfer as transfer


def intervals():
    segments = [
        dict(contract='SI2506', start='2025-01-06', end='2025-05-15'),
        dict(contract='SI2507', start='2025-05-16', end='2025-05-19'),
        dict(contract='SI2506', start='2025-05-20', end='2025-05-20'),
        dict(contract='SI2507', start='2025-05-21', end='2026-04-09'),
    ]
    legs = [dict(config=dict(s, warmup_start='2025-01-02',
                             end=segments[i+1]['start'] if i < 3 else s['end'])) for i, s in enumerate(segments)]
    return dict(segments=segments, rollover=dict(legs=legs))


def test_plan_preserves_outgoing_exit_day_and_returning_leg():
    proof = intervals()
    before = deepcopy(proof)
    plan = transfer.plan(proof)
    assert proof == before
    assert [(s['contract'], s['start'], s['end'], c['end']) for s, c in plan] == [
        ('SI2506', transfer.START, '2025-05-15', '2025-05-16'),
        ('SI2507', '2025-05-16', '2025-05-19', '2025-05-20'),
        ('SI2506', '2025-05-20', '2025-05-20', '2025-05-21'),
        ('SI2507', '2025-05-21', transfer.END, transfer.END),
    ]
    assert all(c['warmup_start'] == '2025-01-02' for _, c in plan)


@pytest.mark.parametrize('key,value', [
    ('contract', 'SI2511'), ('end', '2025-05-19'), ('end', '2025-05-21'),
    ('start', '2025-05-17'), ('warmup_start', '2025-05-16'),
])
def test_plan_rejects_wrong_segment_or_missing_coverage(key, value):
    proof = intervals()
    proof['rollover']['legs'][1]['config'][key] = value
    with pytest.raises(ValueError, match='LEG_DRIFT|LEG_COVERAGE'):
        transfer.plan(proof)


def test_identity_requires_exact_physical_rank_intervals():
    proof = intervals()
    snap = dict(input_sha256='origin', data_files={})
    rank = [dict(contract=s['contract'], trading_day=d) for s, _ in transfer.plan(proof)
            for d in sorted({s['start'], s['end']})]
    inputs = rank, proof, snap, {}
    pin = transfer.identity(inputs, {})
    assert pin != transfer.identity(inputs, {'2025-05-20': []})
    rank.remove(dict(contract='SI2506', trading_day='2025-05-20'))
    with pytest.raises(ValueError, match='CONTRACT_LIST'):
        transfer.identity(inputs, {})


@pytest.mark.parametrize('contract,cap', [('PS2506', None), ('LC2505', 10000), ('SH2505', None)])
def test_reviewed_terms_bind_same_day_money_and_order_caps(contract, cap):
    day = date.fromisoformat(transfer.START)
    cfg = SimpleNamespace(contract=contract, product=contract[:-4].lower(), signal_frequency='15m')
    packet = SimpleNamespace(days={day: None}, sessions=_sessions(day, date(2025, 1, 7), session_windows(contract)))
    native = DatedCosts.load(None, contract, packet.days, signal_frequency='15m',
                             minimum_order_size=True, verified_sessions=packet.sessions)
    profile = native.snapshot()
    terms = transfer.terms(cfg, packet, profile)
    assert terms.rows == native.rows and terms.minimum_market_bounds == native.minimum_market_bounds
    assert terms.artifact_sha256 == profile['cost_artifact_sha256']
    assert terms.quantity_limits[day][2] == cap
    lo, close, hi = terms.minimum_market_bounds[day]
    assert terms.order_quantity_admitted(day, lo, opening=True, opened_today=(cap or lo) - lo)
    assert not terms.order_quantity_admitted(day, hi + 1, opening=True, opened_today=0)
    assert terms.order_quantity_admitted(day, close, opening=False, opened_today=cap or 0)
    if cap:
        assert not terms.order_quantity_admitted(day, lo, opening=True, opened_today=cap)
    with pytest.raises(ValueError, match='COST_'):
        transfer.terms(cfg, packet, dict(profile, cost_artifact_sha256='stale'))


def test_lock_requires_all_failures_and_verified_members(monkeypatch, tmp_path):
    data = tmp_path.resolve()
    lock = data / 'cohort.json'
    monkeypatch.setattr(transfer, 'DATA', data)
    monkeypatch.setattr(transfer, 'LOCK', lock)
    valid = dict(sources=dict.fromkeys(transfer.PRODUCTS), manifests=dict.fromkeys(('ps', 'lc', 'sh')),
                 verified=dict.fromkeys(('ps', 'lc', 'sh')), missing=dict.fromkeys(('sm', 'si')))
    lock.write_text(encode(valid))
    assert transfer.locked(digest(valid)) == valid
    with pytest.raises(ValueError, match='TRANSFER_LOCK'):
        transfer.locked('stale')
    for field in valid:
        lost = deepcopy(valid)
        lost[field].popitem()
        lock.write_text(encode(lost))
        with pytest.raises(ValueError, match='TRANSFER_LOCK'):
            transfer.locked(digest(lost))


def test_outside_file_and_symlink_are_rejected(tmp_path, monkeypatch):
    data = tmp_path.resolve() / 'data'
    data.mkdir()
    monkeypatch.setattr(transfer, 'DATA', data)
    other = data.parent / 'other.json'
    other.write_text('{}')
    link = data / 'link.json'
    link.symlink_to(other)
    for path in (other, link):
        with pytest.raises(ValueError, match='PATH'):
            transfer.read(path)
