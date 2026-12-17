from decimal import Decimal as D
from types import SimpleNamespace as NS
import pytest
from lxj_model import Plan
from lxj_management import Management, scale_out, initial_size


def create(s=1, qty=10, second=True):
    return Management(
        Plan(s, D(100 - 5 * s), D(100 + 10 * s), "LEVEL", D(100)),
        qty,
        D(100 + 20 * s) if second else None,
    )


def act(
    rule,
    lo,
    hi,
    cl,
    qty=10,
    basis=100,
    ma=105,
    prev=None,
    vol=200,
    cutoff=False,
    allow=True,
):
    forward = rule.plan.side == 1

    def p(x):
        return D(x if forward else 200 - x)

    row = NS(
        low=p(lo if forward else hi),
        high=p(hi if forward else lo),
        open=p(lo),
        close=p(cl),
        volume=vol,
    )
    return rule.action(
        row,
        p(ma),
        p(cl - 1 if prev is None else prev),
        D(100),
        D(1),
        qty,
        p(basis),
        1,
        cutoff,
        allow,
    )


@pytest.mark.parametrize("s", [1, -1])
def test_only_fills_unlock_additions_and_no_third(s):
    rule = create(s)
    assert act(rule, 108, 112, 111) == ("FIRST", 4)
    assert act(rule, 105, 108, 107) is None
    assert not rule.protected
    rule.filled("FIRST")
    assert act(rule, 105, 108, 107, 6) is None
    assert act(rule, 109, 113, 112, 6) is None
    assert act(rule, 105, 109, 108, 6) == ("ADD_1", 1)
    rule.filled("ADD_1")
    assert act(rule, 105, 109, 108, 7, 101) is None
    assert act(rule, 111, 116, 115, 7, 101) is None
    assert act(rule, 105, 111, 109, 7, 101) == ("ADD_2", 1)
    rule.filled("ADD_2")
    assert act(rule, 112, 116, 115, 8, 102) is None
    assert act(rule, 105, 111, 109, 8, 102) is None
    assert act(rule, 110, 121, 116, 8, 102) == ("SECOND", 4)
    rule.filled("SECOND")
    assert act(rule, 110, 121, 116, 4, 102) is None
    assert act(rule, 101, 121, 116, 4, 102) == ("COST_STOP", 4)


def test_no_fill_no_second_add_and_no_quantity_round_up():
    rule = create()
    rule.filled("FIRST")
    act(rule, 110, 111, 111, 6)
    assert act(rule, 105, 109, 108, 6) == ("ADD_1", 1)
    act(rule, 110, 111, 111, 6)
    assert act(rule, 105, 109, 108, 6) is None
    assert rule.additions == 0
    assert scale_out(10, 6, 1) == 4
    assert scale_out(10, 4, 1) == 4
    assert scale_out(2, 2, 1) == 1
    assert scale_out(3, 3, 2) == 3
    assert act(create(qty=1), 109, 111, 110, 1) == ("TARGET", 1)


@pytest.mark.parametrize("s", [1, -1])
def test_stop_priority_protection_and_cutoff(s):
    rule = create(s)
    assert act(rule, 94, 113, 109) == ("STOP", 10)
    assert act(rule, 106, 113, 109, cutoff=True) == ("SESSION_CLOSE", 10)
    rule.filled("FIRST")
    assert act(rule, 99, 121, 119, 6) == ("COST_STOP", 6)
    assert act(rule, 103, 111, 104, 6) == ("MA_EXIT", 6)
    assert act(rule, 108, 121, 120, 6, cutoff=True) == ("SESSION_CLOSE", 6)
    assert act(rule, 109, 112, 111, 6) is None
    assert act(rule, 105, 108, 107, 6, allow=False) is None


def test_second_requires_strong_advance_and_confirmation():
    for volume in [(100, 200), (200, 100)]:
        rule = create(second=False)
        rule.filled("FIRST")
        act(rule, 110, 111, 111, 6)
        assert act(rule, 105, 109, 108, 6) == ("ADD_1", 1)
        rule.filled("ADD_1")
        act(rule, 112, 116, 115, 7, 101, vol=volume[0])
        assert act(rule, 105, 111, 109, 7, 101, vol=volume[1]) is None


def test_integer_risk_margin_and_certified_caps():
    def lots(risk=100, cash=1000, minimum=1, cap=None, used=0):
        return initial_size(
            D(risk), D(cash), D(1000000), D(1000000), (minimum, 1, 200, cap), used
        )

    assert lots() == 10
    assert lots(risk=2100) == 4
    assert lots(cash=260000) == 3
    assert lots(minimum=5, risk=2100) == 0
    assert lots(cap=20, used=18) == 2
    assert lots(cap=20, used=20) == 0


def test_same_entry_attribution_includes_scale_and_opportunity():
    from lxj_managed_report import paired

    same = ("CF2605", "t0", 1, "t1", D(100), 10)
    smaller = (*same[:-1], 5)
    later = ("CF2605", "t2", 1, "t3", D(105), 10)
    left = {same: {"净额": D(65)}, later: {"净额": D(20)}}
    right = {same: {"净额": D(88)}, smaller: {"净额": D(-16)}}
    effects = paired(left, right)
    assert effects == dict(
        完全相同入场轮数=1, 相同入场管理差额=23, 未匹配入场差额=-36, 净额差=-13
    )


def test_repeated_retests_do_not_rearm_without_separation():
    rule = create()
    rule.filled("FIRST")
    for _ in range(4):
        assert act(rule, 105, 109, 108, 6) is None
    assert rule.tests == 0
    act(rule, 108, 110, 109, 6)
    assert act(rule, 105, 109, 108, 6) == ("ADD_1", 1)
    rule.filled("ADD_1")
    for _ in range(4):
        assert act(rule, 105, 109, 108, 7, 101) is None
    assert rule.tests == 1


def test_no_second_target_no_fabricated_exit():
    rule = create(second=False)
    rule.filled("FIRST")
    assert act(rule, 111, 140, 138, 6) is None
    assert act(rule, 120, 130, 125, 6, cutoff=True) == ("SESSION_CLOSE", 6)


def test_management_context_preserves_entry_and_freezes_next_target():
    from lxj_management import Context
    from test_lxj import ready, row
    from copy import deepcopy

    state = ready()
    state.levels.update([D(100), D(109), D(115)])
    ctx = Context(10)
    ctx.__dict__.update(deepcopy(state.__dict__))
    ctx.seconds = {}
    m = row(98, 102, 98, 101, 190)
    m.end = 123
    args = (m, D(94), D(95), D(95), D(95))
    plans = ctx.signals(*args)
    assert plans == state.signals(*args)
    assert plans[1].target == 109
    ctx.levels.add(D(110))
    assert ctx.seconds[123, 1] == 115
