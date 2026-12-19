"""Isolated shared accounts, V5 orders and immutable reconstruction."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.htdy_paper import (
    CAPITAL,
    PRODUCTS,
    SHARED_LIMITS,
    SHARED_PRODUCTS,
    ExecutionMinute,
    JMObservation,
    Observation,
    frequencies,
)
from guiyi_quant.htdy_paper.execution import INDEPENDENT
from guiyi_quant.htdy_paper.local import LocalPaper, _restore, _wire
from guiyi_quant.htdy_paper.session import Account, Terms
from guiyi_quant.paper import FeeSchedule

DAY = date(2026, 12, 21)
AT = datetime(2026, 12, 21, 1, 15, tzinfo=UTC)
MIN = timedelta(minutes=1)
SEC = timedelta(seconds=1)
FEES = FeeSchedule(D(0), D(3), D(0), D(4), D(0), D(5), "fees")
JM = Terms("JM2705", DAY, AT, "jm-spec", 1, 1000, D(".5"), D(60), D(".15"), D(850), D(1300), FEES)
ZN = Terms("ZN2702", DAY, AT, "zn-spec", 1, 500, D(5), D(5), D(".2"), D(19000), D(26000), FEES)


def account(group="CAP30"):
    return Account(group, AT - MIN, SHARED_LIMITS[group], 1, execution_policy=INDEPENDENT)


def intent(action="OPEN", qty=4, at=AT, side="buy", group="CAP30"):
    stop = D(980 if side == "buy" else 1020) if action == "OPEN" else None
    return JMObservation(
        group,
        action,
        "a" * 64,
        JM.contract,
        "15m",
        at.date(),
        at,
        at + SEC,
        at + 2 * SEC,
        (side,),
        reference_price=D(1000),
        action=action,
        quantity=qty,
        risk_stop=stop,
        jm_cash=CAPITAL,
        reason="V5_" + action,
    )


def plan(signal, terms=JM, at=None):
    base = at or signal.end
    return dict(signal=signal, terms=terms, now=base + MIN + SEC, expected_end=base + 3 * MIN)


def candidate(price=1000, *, at=AT, terms=JM, qty=4):
    end = at + 3 * MIN
    return ExecutionMinute(
        terms.contract,
        terms.day,
        end,
        end + 2 * SEC,
        D(price),
        D(price),
        D(price),
        D(qty),
        terms.limit_down,
        terms.limit_up,
        terms.tick,
        1,
        terms.multiplier,
        True,
        str(end),
        terms.source_id,
    )


def test_shared_isolation_and_legacy_wire():
    assert frequencies("A") == {p: "60m" for p in PRODUCTS}
    assert all(
        frequencies(g) == {p: "15m" if p == "jm" else "60m" for p in SHARED_PRODUCTS} for g in SHARED_LIMITS
    )
    old = Observation("A", "zn", "c" * 64, ZN.contract, "60m", DAY, AT, AT, AT, ("buy",))
    assert "reference_price" not in _wire(old)[1]
    assert _restore(_wire(old)) == old
    assert _restore(_wire(intent())) == intent()
    with pytest.raises(ValueError, match="UNPROVEN"):
        replace(old, contract=JM.contract, period="15m")
    with pytest.raises(ValueError, match="UNPROVEN"):
        replace(old, group="CAP30", contract=JM.contract, period="15m")
    with pytest.raises(ValueError, match="UNPROVEN"):
        replace(intent(), group="A")
    with pytest.raises(ValueError, match="SHARED_PROFILE"):
        Account("CAP30", AT, D(".30"), 1)
    with pytest.raises(ValueError, match="SHARED_PROFILE"):
        replace(account(), margin_limit=D(1))
    with pytest.raises(ValueError, match="ENTRY_INVALID"):
        intent(qty=3)
    with pytest.raises(ValueError, match="ORDER_SIZE"):
        account().plan(**plan(intent(), replace(JM, minimum=2)))


@pytest.mark.parametrize(
    "group,price,allowed",
    [
        ("CAP30", 24000, True),
        ("CAP30", 24005, False),
        ("UNCAPPED", 24005, True),
    ],
)
def test_cap_is_estimate_with_separate_cash_reservation(group, price, allowed):
    zn = Observation(group, "z", "c" * 64, ZN.contract, "60m", DAY, AT, AT, AT, ("sell",), D(price))
    first, _ = account(group).plan(**plan(zn, ZN))
    # 26,000 margin plus 3 fee and one 25-yuan tick reserved for cash.
    assert first.frozen == 26028
    # Entry screening uses the known reference, not this upper-limit envelope.
    pending, decision = first.plan(**plan(intent(group=group)))
    assert decision.delta == (4 if allowed else 0)
    assert decision.reason == ("V5_OPEN" if allowed else "ESTIMATED_MARGIN_LIMIT")
    assert pending.frozen == first.frozen + (46932 if allowed else 0)
    with pytest.raises(ValueError, match="REFERENCE_UNPROVEN"):
        account(group).plan(**plan(replace(zn, reference_price=None), ZN))


def test_uncapped_does_not_bypass_cash_or_sleeve_policy():
    state = replace(account("UNCAPPED"), balance=D(46931))
    pending, decision = state.plan(**plan(intent(group=state.group)))
    assert decision.reason == "FREE_CASH" and not pending.pending
    for signal, bar in (
        (replace(intent(), jm_cash=D(50000)), candidate()),
        (intent(), candidate(980)),
        (intent(side="sell"), candidate(1021)),
        (intent(), candidate(qty=3)),
        (replace(intent(), risk_stop=D("850.25")), candidate()),
    ):
        pending, _ = account().plan(**plan(signal))
        state, fill = pending.execute(bar)
        assert fill is None and not state.pending and not state.positions and state.balance == CAPITAL


def test_shared_candidate_must_be_a_future_minute_and_timely():
    with pytest.raises(ValueError, match="ORDER_CLOCK"):
        account().plan(**plan(intent(), at=AT + SEC))
    pending, _ = account().plan(**plan(intent()))
    with pytest.raises(ValueError, match="ORDER_CLOCK"):
        pending.execute(candidate(), now=candidate().bar_end + 31 * SEC)


@pytest.mark.parametrize("sign", [1, -1])
def test_reduce_residual_roll_basis_fees_restart_and_retry(tmp_path, sign):
    from app.simulation_center.htdy_forward_store import summary

    path = tmp_path / "books" / "cap.sqlite"
    book = LocalPaper(path, account())
    opening, closing = ("buy", "sell") if sign == 1 else ("sell", "buy")
    book.commit("p", "plan", **plan(intent(side=opening)))
    held, _ = book.commit("f", "execute", bar=candidate())
    assert held.balance == CAPITAL - 132 and held.positions[0].signed == 4 * sign
    at = AT + 15 * MIN
    reduce = intent("REDUCE", 1, at, closing)
    with pytest.raises(ValueError, match="POSITION_DRIFT"):
        held.plan(**plan(replace(reduce, quantity=4)))
    with pytest.raises(ValueError, match="POSITION_DRIFT"):
        held.plan(**plan(replace(reduce, directions=(opening,))))
    pending, effect = book.commit("r", "plan", **plan(reduce))
    assert effect[1]["role"] == "JM_REDUCE" and effect[1]["target"] == 3 * sign
    empty = candidate(at=at, qty=0)
    with pytest.raises(ValueError, match="NEXT_CANDIDATE"):
        pending.execute(empty, retry_end=empty.bar_end + MIN)
    retry = candidate(1010, at=at + 2 * MIN)
    book.commit("miss", "execute", bar=empty, retry_end=retry.bar_end)
    reduced, fill = book.commit("reduce", "execute", bar=retry)
    assert _restore(fill)["effect"] == "close_today"
    assert summary(*book.audit())["closed"] == 0
    assert reduced.positions[0].signed == sign * 3 and not reduced.reverse
    assert reduced.balance == CAPITAL - 132 - 35 + sign * 600
    close = intent("CLOSE", 3, AT + 30 * MIN, closing)
    book.commit("c", "plan", **plan(close))
    carried, miss = book.commit("carry", "execute", bar=candidate(at=close.end, qty=2))
    assert not miss and not carried.pending and carried.deferred == (close,)
    for i in range(2):
        now = AT + timedelta(days=i)
        settled, _ = book.commit(
            f"day{i}",
            "mark",
            settlement=True,
            at=now + 60 * MIN,
            day=now.date(),
            marks={JM.contract: (D(1015), JM.margin_rate)},
            source_id="mark",
        )
        assert settled.equity == CAPITAL - 132 - 35 + sign * (600 + 3 * 15 * 60)
    tomorrow = AT + timedelta(days=2)
    terms = replace(JM, day=tomorrow.date(), known=tomorrow, source_id="new-day")
    book.commit("next", "plan", **plan(close, terms, tomorrow))
    final_bar = candidate(1005, at=tomorrow, terms=terms)
    final, receipt = book.commit("final", "execute", bar=final_bar)
    assert _restore(receipt)["effect"] == "close"
    assert not (final.positions or final.pending or final.reverse or final.deferred)
    assert final.balance == CAPITAL + sign * (600 + 3 * 5 * 60) - 132 - 35 - 3 * 34
    resumed = LocalPaper(path, account(), strict_existing=True)
    assert resumed.read() == final
    assert summary(*resumed.audit())["closed"] == 1
    assert resumed.commit("final", "execute", bar=final_bar) == (final, None)
    with pytest.raises(ValueError, match="DIVERGED"):
        LocalPaper(path, account("UNCAPPED")).read()


def test_expired_candidate_keeps_exit_without_duplicating_or_reversing():
    pending, _ = account().plan(**plan(intent()))
    held, _ = pending.execute(candidate())
    close = intent("CLOSE", 4, AT + 15 * MIN, "sell")
    pending, _ = held.plan(**plan(close))
    end = close.end + 3 * MIN
    state, _ = pending.expire(contract=JM.contract, expected_end=end, now=end + MIN, day=DAY)
    assert state.deferred == (close,) and not state.pending and state.positions == held.positions
    delayed, _ = state.plan(**plan(close, at=end + MIN))
    flat, _ = delayed.execute(candidate(at=end + MIN))
    assert not (flat.pending or flat.positions or flat.deferred or flat.reverse)


def test_jm_protection_supersedes_only_unopened_reduction():
    pending, _ = account().plan(**plan(intent()))
    held, _ = pending.execute(candidate())
    reduce = intent("REDUCE", 1, AT + 15 * MIN, "sell")
    close = intent("CLOSE", 4, reduce.end + MIN, "sell")
    pending, _ = held.plan(**plan(reduce))
    deferred, waiting = held.defer(reduce, now=reduce.seen)
    assert waiting.reason == "JM_AWAIT_CALLBACK"
    for state in pending, deferred:
        superseded, effect = state.defer(close, now=close.seen)
        assert effect.reason == "JM_SUPERSEDED_REDUCTION"
        assert superseded.deferred == (close,) and not superseded.pending
        planned, _ = superseded.plan(**plan(close))
        flat, _ = planned.execute(candidate(at=close.end))
        assert not flat.positions and not flat.reverse
    with pytest.raises(ValueError, match="DEFER_OCCUPIED"):
        pending.defer(close, now=pending.pending[0].expected_end - MIN)
