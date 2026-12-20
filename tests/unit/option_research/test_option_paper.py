import sqlite3
import pytest

from app.simulation_center.option_paper import OptionAccount, ACCOUNTS, commit

DAY = "2026-12-21"
ORDER = dict(
    id="M1-s",
    p="ma",
    strike="3350",
    cp="P",
    u="MA2702",
    option="MA2702P3350",
    signal="2026-12-18T21:15:00+08:00",
    entry="2026-12-18T21:17:00+08:00",
    day=DAY,
    expiry="2027-01-13",
    group="M1-s",
    requested=2,
)
BUY = dict(
    id="M1-s",
    side="B",
    day=DAY,
    at="2026-12-18 21:17:00.500",
    price="150",
    lots=2,
    depth=2,
    cash="96989",
    used="3000",
    amount="3011",
)
SELL = dict(
    id="M1-s",
    side="S",
    day=DAY,
    at="2026-12-18 21:18:01",
    price="155",
    lots=1,
    depth=1,
    cash="98534",
    used="1500",
    amount="1545",
)


def test_partial_and_overnight():
    a = OptionAccount("A1")
    a.order(ORDER)
    a.fill(BUY)
    a.fill(SELL)
    mark = a.summary({"MA2702P3350": "152"})
    assert mark["closed_groups"] == 0 and mark["equity"] == "100054.0"
    a.fill(
        dict(
            SELL,
            at="2026-12-21 21:00:01",
            day="2026-12-22",
            cash="100078.5",
            amount="1544.5",
            used="0",
        )
    )
    r = a.summary({})
    assert r["closed_groups"] == 1 and r["realized"] == "78.5" and r["fees"] == "1.5"
    assert not r["positions"]


@pytest.mark.parametrize(
    "bad,code",
    [
        (dict(at=ORDER["entry"]), "CLOCK"),
        (dict(at="2026-12-18 21:18:01"), "WINDOW"),
        (dict(price="150.1"), "PRICE"),
        (dict(cash="1"), "CASH"),
        (dict(side="S"), "OVERSELL"),
        (dict(lots=3, depth=3), "ALLOCATION"),
    ],
)
def test_invalid_account_events(bad, code):
    a = OptionAccount("A1")
    a.order(ORDER)
    with pytest.raises(ValueError, match=code):
        a.fill(dict(BUY, **bad))


def test_no_double_spend():
    a = OptionAccount("B1")
    a.order(ORDER)
    a.fill(BUY)
    a.order(dict(ORDER, id="M2-s"))
    with pytest.raises(ValueError, match="SHARED_DEPTH"):
        a.fill(dict(BUY, id="M2-s"))
    with pytest.raises(ValueError, match="SCOPE"):
        OptionAccount("AG1").order(ORDER)


def test_restart_corruption_and_stale_input(tmp_path):
    path = tmp_path / "private" / "paper.sqlite"
    identity = dict(auto_order=False, start="2026-12-12 18:00:00")
    events = [("profile", identity)]
    refs = {
        k: dict(权益="100000", 平仓净额=0, 完整组=0, 未平手数=0, 逐笔=[], 盘中回撤="0")
        for k in ACCOUNTS
    }
    first = commit(path, identity, events, refs)
    assert first == commit(path, identity, events, refs)
    data = dict(
        day=DAY, marks={}, accounts={k: dict(orders=[], fills=[]) for k in ACCOUNTS}
    )
    events.append((DAY, data))
    refs["A1"]["权益"] = "1"
    with pytest.raises(ValueError, match="STATEMENT"):
        commit(path, identity, events, refs)
    refs["A1"]["权益"] = "100000"
    assert first == commit(path, identity, events[:1], refs)
    commit(path, identity, events, refs)
    with pytest.raises(ValueError, match="TRUNCATED"):
        commit(path, identity, events[:1], refs)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE events SET body='{}' WHERE seq=2")
    with pytest.raises(ValueError, match="DIVERGED"):
        commit(path, identity, events, refs)
