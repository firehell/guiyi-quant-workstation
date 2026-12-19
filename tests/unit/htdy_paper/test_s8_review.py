"""Five independent local books in isolated test roots, never in user accounts."""

from contextlib import closing
from decimal import Decimal
import json

import pytest
from test_shared_host import Seven, SharedForward, DAY, T, ONE
from test_sprint_paper import digests, settle, Fixture
from scripts.research import sprint_paper as paper
from app.research_center import sprint_paper as web


def roots(tmp_path, monkeypatch, *, settled=True):
    f = Fixture()
    monkeypatch.setattr(paper.host, "utc", lambda: f.now)
    base, shared = tmp_path / "base", tmp_path / "shared"
    paper.host.setup(base)
    settle(f, base)
    f = Seven()
    paper.host.setup(shared, "a" * 40, shared=True)
    worker = SharedForward(shared, f, f, lambda: f.now, jm=f)
    for i in range(12):
        f.send(worker, i)
        if i == 4:
            worker.db.close()
            worker = SharedForward(shared, f, f, lambda: f.now, jm=f)
    if settled:
        f.now = T + 15 * ONE
        worker.step()
    worker.db.close()
    return base, shared


@pytest.mark.parametrize("settled", [False, True])
def test_five_book_review_preserves_originals(tmp_path, monkeypatch, settled):
    base, shared = roots(tmp_path, monkeypatch, settled=settled)
    before = digests(base), digests(shared)
    out = tmp_path / "review"
    paper.publish(base, out, shared_root=shared)
    result = web.review(out)
    assert result["version"] == web.FIVE
    assert set(result["days"][0]["accounts"]) == {"A", "B", "B_SECTOR"}
    assert before == (digests(base), digests(shared))
    if not settled:
        assert result["shared"]["days"] == []
        with pytest.raises(ValueError, match="SETTLEMENT_PENDING"):
            paper.review(shared, DAY.isoformat(), shared=True)
        return
    (day,) = result["shared"]["days"]
    cap, free = (day["accounts"][g] for g in ("CAP30", "UNCAPPED"))
    assert day["pair"]["limited"] == day["pair"]["free_filled"] == 1
    assert day["pair"]["consecutive"] == day["pair"]["cumulative"] == 0
    assert cap["fills"] == 1 and free["fills"] == 4
    assert (
        cap["strategy_net"]["JM"] == "0"
        and Decimal(day["pair"]["by_strategy"]["HT"]) == 0
    )
    assert day["pair"]["delta"] == day["pair"]["by_strategy"]["JM"]
    detail = paper.review(shared, shared=True)["accounts"]["UNCAPPED"]
    attempts = detail["products"]["jm"]["attempts"]
    assert [a["role"] for a in attempts] == ["SIGNAL_OPEN", "JM_REDUCE", "JM_CLOSE"]
    assert all(
        a["received"] <= a["created"] < a["submitted"] < a["endpoint"] <= a["known"]
        for a in attempts
    )
    assert before == (digests(base), digests(shared))


@pytest.mark.parametrize(
    "damage", ["group", "commission", "profile", "hold", "evidence"]
)
def test_crossed_or_stale_shared_snapshot_rejected(tmp_path, monkeypatch, damage):
    base, shared = roots(tmp_path, monkeypatch)
    paper.publish(base, tmp_path, shared_root=shared)
    path = tmp_path / web.FILE
    saved = path.read_bytes()
    data = json.loads(saved)
    shared_data = data["shared"]
    row = shared_data["days"][0]
    if damage == "group":
        row["accounts"]["A"] = row["accounts"].pop("CAP30")
    elif damage == "commission":
        row["accounts"]["UNCAPPED"]["commission"] = "10000"
    elif damage == "profile":
        shared_data["profile"] = data["days"][0]["profile"]
    elif damage == "hold":
        row["accounts"]["CAP30"]["products"]["jm"]["positions"] = {"AL2701": 1}
    else:
        with (
            closing(paper.open_db(shared, paper.identity(shared, shared=True))) as db,
            db,
        ):
            db.execute("DELETE FROM observations WHERE book='CAP30'")
        with pytest.raises(ValueError, match="PAPER_OBSERVATION_MISSING"):
            paper.publish(base, tmp_path, shared_root=shared)
        assert path.read_bytes() == saved
        return
    data["sha256"] = paper.digest(dict(days=data["days"], shared=shared_data))
    with pytest.raises(ValueError, match="REVIEW_INTEGRITY"):
        web.validate(data)


def test_jm_protection_is_not_an_entry_and_exact_binding(tmp_path, monkeypatch):
    _, shared = roots(tmp_path, monkeypatch)
    books = paper.review(shared, shared=True)["accounts"]
    jm = books["UNCAPPED"]["products"]["jm"]
    assert jm["signals"] == {"buy": 1}
    assert paper.limit_pairs(books)[0]["outcome"] == "FILLED"
    jm["attempts"][0]["fill"] = None
    assert paper.limit_pairs(books)[0]["outcome"] == "UNFILLED"
    jm["attempts"].pop(0)
    assert paper.limit_pairs(books)[0]["outcome"] == "NO_ATTEMPT"
    for plan in books["UNCAPPED"]["plans"]:
        plan["source"] = "different"
    assert paper.limit_pairs(books)[0]["outcome"] == "NO_MATCHING_OPEN"


def test_flat_to_flat_excludes_carry_and_partial():
    inventory, eligible = {}, set()

    def step(valid, moves, balance):
        c = "JM2705"
        row = dict(
            moves=[[c, q] for q in moves],
            fills=len(moves),
            positions={c: balance} if balance else {},
        )
        return web.closed_today(dict(products={"jm": row}), inventory, eligible, valid)

    assert step(False, [4], 4) == 0
    assert step(True, [-4, -4], -4) == 0
    assert step(True, [2], -2) == 0
    assert step(True, [2], 0) == 1
    assert step(True, [4], 4) == 0
    assert step(False, [-2], 2) == 0
    assert step(True, [-2], 0) == 0
    with pytest.raises(ValueError, match="INTEGRITY"):
        step(True, [4, -6], -2)


def test_day_quality_breaks_streak_and_closure_target(tmp_path, monkeypatch):
    from copy import deepcopy

    base, shared = roots(tmp_path, monkeypatch)
    paper.publish(base, tmp_path, shared_root=shared)
    day = web.review(tmp_path)["shared"]["days"][0]
    day.update(qualified_at_close=True, issues=[], limit_checks={"pk": "LIMIT_MATCH"})
    for account in day["accounts"].values():
        account["fee_alerts"] = {}
        for key, row in account["products"].items():
            row.update(
                moves=[[row["contract"], q] for q in (1, -1)] if key == "al" else [],
                positions={},
            )
            row["fills"] = len(row["moves"])
    series = [deepcopy(day) for _ in range(60)]
    web.compare(series)
    assert series[0]["pair"]["sample_ready"]
    series[3]["accounts"]["UNCAPPED"]["fee_alerts"] = {"AL2701": "FEE_DIFFERENCE"}
    series[6]["limit_checks"]["pk"] = "LIMIT_PENDING"
    web.compare(series)
    assert series[0]["pair"]["consecutive"] == 3
    assert series[0]["pair"]["cumulative"] == 58
    assert not series[0]["pair"]["sample_ready"]
    assert series[0]["accounts"]["CAP30"]["streak_closed"] == 3
