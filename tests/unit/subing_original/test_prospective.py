"""Admissible evidence and read boundaries, without running research or loading the study inputs."""
import json
from pathlib import Path
import sys

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_prospective as plan, subing_prospective_pilot as pilot


def test_lower_level_signal_change_breaks_the_lock(monkeypatch, tmp_path):
    # Simulate an otherwise unchanged checkout whose original signal dependency was edited.
    locked = plan.protocol()
    target = tmp_path / 'registered.json'
    target.write_text(json.dumps(locked))
    monkeypatch.setattr(plan, 'REGISTER', target)
    assert plan.verify() == digest(locked)
    read = Path.read_bytes
    monkeypatch.setattr(Path, 'read_bytes',
                        lambda p: read(p) + (b'# changed' if p.name == 'subing_course_signals.py' else b''))
    with pytest.raises(ValueError, match='PROSPECTIVE_DRIFT'):
        plan.verify()


def test_locked_protocol_and_descriptive_check_do_not_open_accounts(monkeypatch, capsys):
    # Later unrelated API builds cannot be expected to reproduce this checkout's execution hash.
    lock = json.loads(plan.REGISTER.read_bytes())
    monkeypatch.setattr(plan, 'identity', lambda: lock['code'])
    assert plan.verify() == digest(lock)
    assert lock['products'] == 'ap c cf cj fg i j jm lh m ma oi p pk pp sa sr ta ur v'.split()
    assert (lock['control'], lock['candidate']) == ('far_before', 'skip_surge')
    assert lock['trading_days'] == ['2027-04-01', '2027-09-30']
    assert lock['search_budget'] == 0 and lock['primary_ticks'] == 1 and lock['stress_ticks'] == 2
    assert lock['inference']['min_closed_each'] == 30 and lock['inference']['min_paired_days'] == 60
    monkeypatch.setattr(plan, 'archive', lambda: pytest.fail('archive access'))
    monkeypatch.setattr(sys, 'argv', ['prospective', 'check'])
    plan.main()
    assert capsys.readouterr().out.strip() == 'RESERVED_NOT_RUN ' + digest(lock)


@pytest.mark.parametrize('delta', [dict(primary_ticks=True), dict(stress_ticks=1), dict(holding='other'),
                                   dict(candidate='brief_surge'), dict(products=['lh']), dict(code={}),
                                   dict(trading_days=['2027-01-01', '2027-03-31']), dict(search_budget=1)])
def test_identity_drift_stops_before_history(delta, monkeypatch):
    locked = json.loads(plan.REGISTER.read_bytes())
    monkeypatch.setattr(plan, 'protocol', lambda: dict(locked, **delta))
    monkeypatch.setattr(plan, 'archive', lambda: pytest.fail('archive access'))
    monkeypatch.setattr(sys, 'argv', ['prospective', 'history'])
    with pytest.raises(ValueError, match='PROSPECTIVE_DRIFT'):
        plan.main()


@pytest.mark.parametrize('case', [('2027-04-01', 'i', 'far_before', 1), ('transfer', 'i', 'far_before', 1),
                                  ('forward', 'unknown', 'far_before', 1), ('universe', 'jm', 'other', 1),
                                  ('universe', 'jm', 'skip_surge', 3), ('forward', 'i', 'far_before', True)])
def test_archive_scope_precedes_any_lookup(case):
    with pytest.raises(ValueError, match='REHEARSAL_ONLY'):
        plan.read({}, *case)


@pytest.mark.parametrize('w,p', [('prospective', 'i'), ('universe', 'i'), ('forward', 'lh')])
def test_pilot_cannot_use_another_date_or_product(w, p):
    with pytest.raises(ValueError, match='PILOT_SCOPE'):
        pilot.dispatch(w, p, None, False)


def test_duplicated_or_changed_decision_does_not_match_snapshot():
    row = dict(at='2024-08-12T02:00:00Z', frequency='60m')
    snap = dict(selected=digest([row]))
    assert list(plan.applications(dict(applications=[dict(row, status='FILLED')]), snap).values()) == [row]
    for applications in ([row, row], [dict(row, frequency='15m')], []):
        with pytest.raises(ValueError, match='REHEARSAL_ORDERS'):
            plan.applications(dict(applications=applications), snap)


def test_fill_comparison_includes_real_clock_fees_and_price():
    row = dict(price='100', fee='2', native_order_id='1', native_fill_at='2024-08-12T10:02:00+08:00')
    before = pilot.fills(dict(native_fills=[row]))
    assert before == pilot.fills(dict(native_fills=[dict(row, native_order_id='2')]))
    for change in [dict(price='99'), dict(fee='0'), dict(native_fill_at='2024-08-12T10:01:00+08:00')]:
        assert before != pilot.fills(dict(native_fills=[dict(row, **change)]))
