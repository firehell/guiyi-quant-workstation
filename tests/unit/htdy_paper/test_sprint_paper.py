"""Daily projections must follow posted fills, not the current pricing mode."""

from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

import pytest
from test_forward_host import DAY, ONE, SEC, T, Fixture

from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY
from scripts.research import sprint_paper as review

h = review.host


@pytest.fixture
def feed(tmp_path, monkeypatch):
    f = Fixture()
    monkeypatch.setattr(h, "utc", lambda: f.now)
    root = tmp_path / "accounts"
    h.setup(root)
    return f, root


def settle(f, root):
    host = h.Forward(root, f, f, lambda: f.now)
    f.event("al", "60m")
    f.event("zn", "5m")
    f.now = T + 5 * SEC
    host.step()
    for i in [1, 2, 3]:
        for p in ("al", "zn"):
            f.event(p, "1m", T + i * ONE)
        f.now = T + i * ONE + 5 * SEC
        host.step()
    f.now = T + timedelta(minutes=7)
    host.step()
    host.db.close()


def digests(root):
    return {f.name: sha256(f.read_bytes()).hexdigest() for f in root.iterdir()}


@pytest.mark.parametrize("new", [False, True])
def test_settled_attribution_both_versions_and_restart(feed, new):
    f, root = feed
    if new:
        h.execution_boundary(root, f.now + SEC, apply=True)
    settle(f, root)
    if not new:
        # Reading prior closed days must not apply the new cost model.
        h.execution_boundary(root, f.now + SEC, apply=True)
    before = digests(root)
    result = review.review(root)
    assert result == review.review(root, DAY.isoformat())
    assert digests(root) == before
    assert not result["qualified_at_close"]
    b = result["accounts"]["B"]
    assert b["policy_at_settlement"] == (INDEPENDENT if new else LEGACY)
    assert b["commission"] == 6
    assert b["execution_cost"] == (50 if new else 0)
    assert b["daily_change"] == -56
    assert b["closing_equity"] == 199944
    assert set(b["fee_alerts"]) == {"AL2701", "ZN2701"}
    assert b["products"]["zn"]["net"] == -28
    assert b["products"]["zn"]["signals"] == {"buy": 1}
    assert set(result["accounts"]) == {"A", "B"}
    assert "B_SECTOR" not in review.markdown(result)
    assert json.loads(json.dumps(result, default=str))["accounts"]["B"]["fills"] == 2


def test_no_fill_includes_why_but_no_posted_fees(feed):
    f, root = feed
    minute = f.minute
    f.minute = lambda *args: replace(minute(*args), high=D(20000))
    settle(f, root)
    result = review.review(root)["accounts"]["B"]
    assert result["fills"] == result["daily_change"] == result["commission"] == 0
    assert result["products"]["zn"]["no_fill"] == {"OUTSIDE_MINUTE_RANGE": 1}


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("DELETE FROM observations WHERE book='B'", "PAPER_OBSERVATION_MISSING"),
        ("DELETE FROM bars WHERE period='1m'", "PAPER_MINUTE_MISSING"),
        ("UPDATE observations SET status='HOLD'", "PAPER_DECISION_UNBOUND"),
        ("UPDATE observations SET status='WAIT'", "PAPER_UNRESOLVED_OBSERVATION"),
        ("UPDATE days SET qualified=1", "PAPER_QUALIFICATION_MISMATCH"),
        ("UPDATE days SET qualified=2", "PAPER_QUALIFICATION_MISMATCH"),
        ("UPDATE days SET issues='[]'", "PAPER_QUALIFICATION_MISMATCH"),
        ("UPDATE days SET issues='{}',qualified=1", "PAPER_QUALIFICATION_MISMATCH"),
        ("UPDATE days SET settled=0", "PAPER_SETTLEMENT_PENDING"),
    ],
)
def test_unbound_or_unsettled_data_is_not_a_zero_day(feed, query, error):
    f, root = feed
    settle(f, root)
    with closing(h.open_db(root, h.identity(root))) as db, db:
        db.execute(query)
    with pytest.raises(ValueError, match=error):
        review.review(root, DAY.isoformat())


@pytest.mark.parametrize("new", [False, True])
def test_published_snapshot_is_read_only_and_detached(feed, tmp_path, new):
    f, root = feed
    if new:
        h.execution_boundary(root, f.now + SEC, apply=True)
    settle(f, root)
    before = digests(root)
    output = tmp_path / "output"
    with pytest.raises(ValueError):
        review.web.review(output)
    assert not output.exists()
    info = review.publish(root, output)
    assert digests(root) == before
    snapshot = review.web.review(output)
    assert info == dict(latest=DAY.isoformat(), days=1, sha256=snapshot["sha256"])
    (day,) = snapshot["days"]
    assert not day["qualified_at_close"]
    assert day["accounts"]["B"]["daily_change"] == "-56"
    assert set(day["accounts"]) == {"A", "B"}
    assert "attempts" not in day["accounts"]["B"]["products"]["zn"]
    assert review.publish(root, output) == info
    with closing(h.open_db(root, h.identity(root))) as db, db:
        db.execute("UPDATE days SET qualified=1")
    with pytest.raises(ValueError, match="PAPER_QUALIFICATION_MISMATCH"):
        review.publish(root, output)
    assert review.web.review(output) == snapshot


@pytest.mark.parametrize(
    "tamper", ["digest", "equity", "rollup", "group", "day", "policy", "wait", "symbol"]
)
def test_corrupt_publication_is_not_served(feed, tmp_path, tamper):
    f, root = feed
    settle(f, root)
    review.publish(root, tmp_path)
    path = tmp_path / review.web.FILE
    snapshot = json.loads(path.read_bytes())
    (day,) = snapshot["days"]
    b = day["accounts"]["B"]
    row = b["products"]["zn"]
    if tamper == "digest":
        snapshot["sha256"] = "0" * 64
    elif tamper == "equity":
        b["closing_equity"] = "NaN"
    elif tamper == "rollup":
        row["net"] = "0"
    elif tamper == "group":
        del day["accounts"]["A"]
    elif tamper == "day":
        day["qualified_at_close"] = True
    elif tamper == "policy":
        b["policy_at_settlement"] = INDEPENDENT
    elif tamper == "wait":
        row["observations"]["WAIT"] = 1
    elif tamper == "symbol":
        row["contract"] = "AL2701"
    if tamper != "digest":
        snapshot["sha256"] = review.digest(snapshot["days"])
    path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match="PAPER_REVIEW_INTEGRITY"):
        review.web.review(tmp_path)


def test_api_reads_only_the_verified_local_file(feed, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import statistics_research

    f, root = feed
    settle(f, root)
    output = tmp_path / "output"
    monkeypatch.setattr(statistics_research, "artifact_root", lambda: output)
    app = FastAPI()
    app.include_router(statistics_research.router)
    endpoint = "/api/v1/statistics-research/product-matrix/paper"
    client = TestClient(app)
    assert client.get(endpoint).status_code == 422
    assert not output.exists()
    info = review.publish(root, output)
    path = output / review.web.FILE
    raw = path.read_bytes()
    before = digests(root)
    with monkeypatch.context() as patch:
        patch.setattr(
            review, "review", lambda *_: pytest.fail("GET cannot access journals")
        )
        response = client.get(endpoint)
    assert response.status_code == 200
    assert response.json()["source_sha256"] == info["sha256"]
    assert response.json()["sha256"] == review.digest(response.json()["days"])
    assert "pair" in response.json()["days"][0]
    assert set(response.json()["days"][0]["accounts"]) == {"A", "B"}
    assert client.post(endpoint).status_code == 405
    assert path.read_bytes() == raw and digests(root) == before
    path.write_bytes(raw.replace(b"htdy_range_v1", b"stale"))
    assert client.get(endpoint).status_code == 422
    other = tmp_path / "other.json"
    other.write_bytes(raw)
    path.unlink()
    path.symlink_to(other)
    assert client.get(endpoint).status_code == 422
    with pytest.raises(ValueError, match="PAPER_UNSAFE_SNAPSHOT"):
        review.publish(root, output)
    assert other.read_bytes() == raw


@pytest.mark.parametrize("tamper", ["relabeled", "diverged", "naive", "missing_cost"])
def test_execution_change_requires_one_proven_boundary(feed, tmp_path, tamper):
    f, root = feed
    if tamper != "relabeled":
        h.execution_boundary(root, f.now + SEC, apply=True)
    settle(f, root)
    review.publish(root, tmp_path)
    path = tmp_path / review.web.FILE
    snapshot = json.loads(path.read_bytes())
    accounts = snapshot["days"][0]["accounts"]
    for group, account in accounts.items():
        if tamper == "relabeled":
            account["policy_at_settlement"] = INDEPENDENT
        elif tamper == "diverged" and group == "B":
            account["execution_boundary"] = (T + 2 * SEC).isoformat()
        elif tamper == "naive":
            account["execution_boundary"] = T.replace(tzinfo=None).isoformat()
        elif tamper == "missing_cost":
            account["execution_cost"] = "0"
            for row in account["products"].values():
                row["execution_cost"] = "0"
    snapshot["sha256"] = review.digest(snapshot["days"])
    path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match="PAPER_REVIEW_INTEGRITY"):
        review.web.review(tmp_path)

@pytest.mark.parametrize("new", [False, True])
def test_active_refresh_preserves_archive_and_checks_settlement_identity(feed, tmp_path, new):
    f, root = feed
    if new:
        h.execution_boundary(root, f.now + SEC, apply=True)
    settle(f, root)
    before = digests(root)
    output = tmp_path / "output"
    review.publish(root, output)
    archive = review.web.review(output)
    first = review.publish_active(root, output)
    assert first["pair"]["consecutive"] == 0
    assert not first["pair"]["sample_ready"]
    assert review.publish_active(root, output) == first
    active = review.web.active_review(output)
    assert active["days"][0]["accounts"]["A"]["streak_closed"] == 0
    assert review.web.review(output) == archive and digests(root) == before
    path = output / review.web.ACTIVE_FILE
    data = json.loads(path.read_bytes())
    data["days"][0]["accounts"]["A"]["settlement_digest"] = "a" * 64
    data["sha256"] = review.digest(data["days"])
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="PAPER_SNAPSHOT_FORK"):
        review.publish_active(root, output)
    assert json.loads(path.read_bytes()) == data
    assert review.web.review(output) == archive and digests(root) == before


def test_active_refresh_requires_same_previous_market_day(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from scripts.research import htdy_forward_feed as source

    def available(p, day):
        return day - timedelta(days=3 if p != "zn" else 4)

    market = SimpleNamespace(previous_trading_day=available)
    feed = SimpleNamespace(_market=lambda: nullcontext((market, None)), close=lambda: None)
    monkeypatch.setattr(source, "Feed", lambda: feed)
    days = [
        dict(trading_day="2026-12-21", accounts={"A": dict(policy_at_settlement=INDEPENDENT)}),
        dict(trading_day="2026-12-18", accounts={"A": dict(policy_at_settlement=LEGACY)}),
    ]
    with pytest.raises(ValueError, match="PAPER_CALENDAR_MISMATCH"):
        review.bind_calendar(days)
    market.previous_trading_day = lambda p, day: day - timedelta(days=3)
    review.bind_calendar(days)
    assert days[0]["previous_market_day"] == "2026-12-18"
