from datetime import datetime, timedelta
from types import SimpleNamespace

from scripts.research import subing_original_receipts72 as study


def _state(qty, *, pending=None, structures=()):
    held = SimpleNamespace(pending=pending)
    decision = SimpleNamespace(quantity=qty,exit_state=held)
    return SimpleNamespace(position=SimpleNamespace(decision=decision),unresolved_structure=structures)


def test_prior_supervisor_and_non_s1_reductions_have_distinct_first_causes():
    at = datetime.fromisoformat('2025-02-06T11:00:00+08:00')
    old = dict(at=(at-timedelta(minutes=1)).isoformat(),reasons=[study.S1_FILL])
    new = dict(at=(at+timedelta(minutes=1)).isoformat(),reasons=['A20_MANAGING_REVERSE_CROSS_REDUCE_ONE'])
    assert study.diagnose_first(_state(3),[old],at)=='S1_FIRST_FILLED_UNDER_PREVIOUS_BASIS'
    assert study.diagnose_first(_state(3),[new],at)=='NON_S1_REDUCTION_FIRST'
    assert study.diagnose_first(_state(4,pending='unsettled'),[],at)=='EXISTING_ORDER_UNSETTLED'


def test_only_settled_keep_one_from_previous_basis_identifies_final_lot_diagnostic():
    at = datetime.fromisoformat('2025-02-06T11:00:00+08:00')
    paid = dict(at=(at-timedelta(minutes=1)).isoformat(),reasons=[study.KEEP_ONE])
    assert study.diagnose_first(_state(1),[paid],at)=='HANDED_OVER_FINAL_LOT_EMA_ONLY'
    assert study.diagnose_first(_state(2),[paid],at)!='HANDED_OVER_FINAL_LOT_EMA_ONLY'
    assert study.diagnose_first(_state(1),[dict(paid,at=at.isoformat())],at)!='HANDED_OVER_FINAL_LOT_EMA_ONLY'


def test_wait_counts_exclude_same_clock_handover_and_keep_qualified_reason_only():
    wait = dict(status='WAIT_EVIDENCE',reasons=[study.EARLIER])
    assert study.eligible(wait)
    assert not study.eligible(dict(wait,handover={'active_frequency':'60m'}))
    assert not study.eligible(dict(wait,status='EXIT_PENDING'))
    assert not study.eligible(dict(wait,reasons=['S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION']))


def test_later_golden_cross_receipt_explains_a_missing_size_but_does_not_act_as_s1():
    basis = datetime.fromisoformat('2025-02-06T11:00:00+08:00')
    opening = _state(2)
    opening.basis = ('position','JM2605','60m',basis)
    opening.opened_quantity = 4
    reductions = [dict(quantity=1,basis_since=basis,reasons=[study.S1_FILL]),
                  dict(quantity=1,basis_since=basis,reasons=['A20_MANAGING_REVERSE_CROSS_REDUCE_ONE'])]
    assert study.short_root_category(opening,['S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED'],reductions)==(
        'S1_SECOND_AFTER_NON_S1_REDUCTION')
    opening.position.decision.quantity = 1
    assert study.short_root_category(opening,[study.EARLIER],reductions)=='S1_OTHER_UNRESOLVED'
    reductions.append(dict(quantity=1,basis_since=basis,reasons=['A20_MANAGING_REVERSE_CROSS_REDUCE_ONE']))
    assert study.short_root_category(opening,[study.EARLIER],reductions)=='RECEIPTED_FINAL_LOT_EMA_ONLY'
