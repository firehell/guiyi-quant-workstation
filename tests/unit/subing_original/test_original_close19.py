from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from guiyi_quant import subing_original_close19 as rule
from guiyi_quant.subing_original.account import MinuteBatch, OriginalAccount, ResearchPolicy, SubmitOpenings
from scripts.research import subing_original_close19 as run
from tests.unit.subing_original.test_account import START, clear, minute, open_request

CLOSE = START + timedelta(hours=6)


def row(n, **kw):
    original = minute(1, **kw)
    shift = timedelta(minutes=n - 1)
    end = START + timedelta(minutes=n)
    execution = replace(original.execution, bar=replace(original.execution.bar, bar_end=end,
                        confirmed_at=end, session_close_at=CLOSE))
    return replace(original, execution=execution, received_at=original.received_at + shift,
                   facts_known_at=original.facts_known_at + shift)


def position(n=358, *, short=True, price="100", reduce=False):
    account = OriginalAccount("audit", ResearchPolicy(("jm",)))
    opening = row(n - 2)
    account.apply(MinuteBatch((opening,)))
    request = open_request(opening)
    if short:
        request = replace(request, side="SHORT", risk_stop=Decimal(102))
    account.apply(SubmitOpenings(opening.received_at, (request,)))
    account.apply(MinuteBatch((row(n - 1),)))
    if reduce:
        account.apply(clear(account, account.last_at, action="REDUCE", quantity=1))
    account.apply(MinuteBatch((row(n, close=price),)))
    return account


def check(account, **kw):
    return rule.assess(account, end=account.last_at, day_close=CLOSE, **{"given_short": True, "unresolved": False, **kw})


@pytest.mark.parametrize("n", [355, 358])
def test_same_prefix_yields_same_decision_but_fills_depend_on_following_minutes(n):
    account = position(n)
    base = run.journal.projection(account)
    state, intent = check(account)
    assert state["status"] == "LOSS" and intent.quantity == 4
    assert intent.confirmed_at > account.last_at
    for volume in [0, 1, 9]:
        path = run.experiment(account, intent, [row(i, volume=volume) for i in range(n + 1, 361)], CLOSE)
        expected = max(0, 4 - (360 - n) * volume)
        assert path["quantity_left"] == expected
        assert bool(path["pending"]) == bool(expected)
        assert all(f["fill_at"] > intent.confirmed_at for f in path["fills"])
        assert run.journal.projection(account) == base and check(account) == (state, intent)


def test_no_synthetic_overrides_or_double_counting():
    assert check(position(350))[1] is None
    assert check(position(short=False), given_short=False)[1] is None
    assert check(position(), unresolved=True)[1] is None
    account = position()
    account.apply(clear(account, account.last_at))
    state, intent = check(account)
    assert state["status"] == "PENDING" and intent is None
    state, intent = check(position(reduce=True))
    assert state["after_open_fee"] is None and state["quantity"] == intent.quantity == 3


def test_entry_fee_is_not_a_silent_gross_loss():
    state, intent = check(position(price="99"))
    assert state["status"] == "EVEN" and state["gross"] == 0 and state["after_open_fee"] < 0
    assert intent is None
    assert check(position(price="98"))[0]["status"] == "GAIN"


def test_reject_incorrect_day_late_marks_side_and_missing_suffix():
    with pytest.raises(ValueError, match="CLOCK"):
        check(position(357))
    with pytest.raises(ValueError, match="SIDE"):
        check(position(short=False))
    account = position()
    _, intent = check(account)
    with pytest.raises(ValueError, match="SUFFIX"):
        run.experiment(account, intent, [row(360)], CLOSE)
    with pytest.raises(ValueError, match="PARITY"):
        run.experiment(account, intent, [row(359)], CLOSE)
    with pytest.raises(ValueError, match="CLOCK"):
        rule.assess(account, end=account.last_at, day_close=CLOSE + timedelta(days=1),
                    unresolved=False, given_short=True)
    account.marks[rule.CONTRACT] = row(358, lag=1)
    with pytest.raises(ValueError, match="MARK"):
        check(account)


def test_reject_missing_denominator():
    with pytest.raises(ValueError, match="DENOMINATOR"):
        run.summary([], [CLOSE.date()])
