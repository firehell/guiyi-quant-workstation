from datetime import datetime, timedelta
import pytest
from app.simulation_center.option_controls import close_checks, examine

DAY = "2026-12-21"
C = "MA2702P3350"
AT = datetime(2026, 12, 18, 21, 17, 30)
X = dict(
    id="M1-s",
    option=C,
    p="ma",
    entry="2026-12-18T21:17:00+08:00",
    day=DAY,
    expiry="2027-01-13",
)
F = dict(编号=X["id"], 期权=C, 账户=["A", "B", "C"], 通过=1, 连续休市小时=6)
BOOK = dict(
    status="OK",
    day=DAY,
    symbol=C,
    exchange_at=AT.isoformat(),
    bv=2,
    av=5,
    bid="144",
    ask="146",
)


def run(key="A1", held=False, q=None, now=AT, f=F, x=X, **flags):
    a = dict(逐笔=[], 成交=[])
    if held:
        a["逐笔"].append(dict(编号=X["id"], 期权=C, 手数=2, 余=2, 每手=1500))
        a["成交"].append([DAY, "21:17", X["id"], "B", 2, "3011", "96989", "3000"])
    tape = dict(day=DAY, asof=AT.isoformat(), quotes={C: q or BOOK}, errors={})
    return examine(key, a, [x], [f], tape, now, "100000", **flags)


def blocks(**opts):
    return run(**opts)["entries"][X["id"]]["blocks"]


def test_read_only_even_if_passed():
    assert blocks() == []
    assert not run()["auto_order"] and not run()["broker_enabled"]
    result = run(held=True, halted=True)
    assert result["equity_bid"] == "99869" and result["premium_at_risk"] == "3000"
    assert (
        result["hold_new"] == ["MANUAL_HALT"] and result["exit_review"][C]["lots"] == 2
    )
    assert result["warnings"] == ["OPEN_PREMIUM_LOSS"]
    assert "ALREADY_HANDLED" in result["entries"][X["id"]]["blocks"]


def test_quotes_and_termination():
    for key in ("B1", "C2"):
        assert blocks(key=key, now=AT + timedelta(seconds=5)) == []
        assert blocks(key=key, now=AT + timedelta(seconds=6)) == ["STALE"]
    assert blocks(now=AT + timedelta(seconds=6)) == []
    assert "WINDOW_ELAPSED" in blocks(now=AT + timedelta(seconds=30))
    assert blocks(f=dict(F, 连续休市小时=72)) == ["HOLIDAY"]
    assert blocks(f=dict(F, 连续休市小时="")) == ["UNKNOWN_NEXT_SESSION"]
    assert blocks(reconciled=False) == ["UNRECONCILED"]
    assert blocks(q=dict(BOOK, symbol="MA2702P3500")) == ["BOOK_SCOPE"]
    assert "ONE_LOT_OVER_BUDGET" in blocks(q=dict(BOOK, ask="600"))


@pytest.mark.parametrize(
    "status", ["STALE", "LIMIT", "AMBIGUOUS_QUOTE", "INVALID_BOOK", "NO_CURRENT_QUOTE"]
)
def test_exit_not_silenced(status):
    r = run(
        held=True, q=dict(BOOK, status=status, bv=1), halted=True, x=dict(X, expiry=DAY)
    )
    assert "EXIT_REVIEW" in r["hold_new"]
    assert r["equity_bid"] is None and r["zero_premium_equity"] == "96989"
    assert set(r["exit_review"][C]["issues"]) == {
        status,
        "EXPIRY_UNRESOLVED",
        "EXIT_DEPTH",
    }


def test_close_conditions():
    a = dict(cash="1", equity="1000", premium="999", positions={C: dict(expiry=DAY)})
    r = close_checks(dict(sha="test", accounts={"C1": a}), DAY, True)
    assert set(r["accounts"]["C1"]) == {
        "MANUAL_HALT",
        "OVERNIGHT_EXPOSURE",
        "EXPIRY_UNRESOLVED",
        "PREMIUM_ABOVE_10PCT",
    }
    assert r["auto_order"] is r["broker_enabled"] is False


def test_silver_gap_separate_from_core():
    check = dict(
        day=DAY,
        asof=AT.isoformat(),
        quotes={C: BOOK},
        errors={"AG2701P10100": "NO_TICKS"},
    )
    core = examine("A1", dict(逐笔=[], 成交=[]), [X], [F], check, AT, "100000")
    silver = examine("AG1", dict(逐笔=[], 成交=[]), [X], [F], check, AT, "100000")
    assert not core["hold_new"] and silver["hold_new"] == ["DATA_GAP"]
    with pytest.raises(ValueError, match="FILTER_SET"):
        examine("A1", dict(逐笔=[], 成交=[]), [X], [], check, AT, "100000")
