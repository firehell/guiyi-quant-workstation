from datetime import datetime
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_earlier56 as earlier


def test_reference_and_candidate_must_have_the_same_prefix():
    t1 = '2023-08-28T06:16:00+00:00'
    t2 = '2023-08-28T13:01:00+00:00'
    original = dict.fromkeys(earlier.LEDGER_FIELDS, []) | {
        'run_id': 'original', 'fills': [{'fill_at': t1, 'fill_id': 'original:fill:1', 'price': '1496'}]}
    trial = dict.fromkeys(earlier.LEDGER_FIELDS, []) | {
        'run_id': 'trial', 'fills': [{'fill_at': t1, 'fill_id': 'trial:fill:1', 'price': '1496'},
                                    {'fill_at': t2, 'fill_id': 'trial:fill:2', 'price': '1490'}]}
    earlier.history_before(original, trial, datetime.fromisoformat(t2))
    with pytest.raises(ValueError, match='PREFIX_fills'):
        earlier.history_before(original, trial, None)
    trial['fills'][0]['price'] = '1495'
    with pytest.raises(ValueError, match='PREFIX_fills'):
        earlier.history_before(original, trial, datetime.fromisoformat(t2))


def test_scope_reuses_the_54_manager_and_rekeys_the_research_account(monkeypatch):
    def parent(self, window, execution, cost, arm):
        assert (window, arm, cost) == ('2023', 'ref', 'base')
        self.managers = {'JM2401': SimpleNamespace(sessions=('only verified sessions',))}
        self.book = Book('base', 'risk-policy', calendar=('original calendar',))
        self.policy = 'parent'

    class Book:
        def __init__(self, run_id, policy, *, calendar):
            self.run_id, self.policy, self.calendar = run_id, policy, calendar

    class Manager:
        def __init__(self, product, contract, sessions, *, require_p9_handover):
            self.product, self.contract, self.sessions = product, contract, sessions
            assert require_p9_handover

    monkeypatch.setattr(earlier.factorial.Trial, '__init__', parent)
    monkeypatch.setattr(earlier.short, 'ManagementReplay', Manager)
    trial = earlier.Trial('2023', object(), 'base')
    assert trial.managers['JM2401'].sessions == ('only verified sessions',)
    assert trial.book.calendar == ('original calendar',) and trial.book.policy == 'risk-policy'
    assert trial.book.run_id != 'base' and earlier.POLICY in trial.policy


def test_unauthorized_window_is_rejected_before_execution_input_access():
    with pytest.raises(ValueError, match='SCOPE'):
        earlier.replay('2024q2', None, 'base', candidate=True)
