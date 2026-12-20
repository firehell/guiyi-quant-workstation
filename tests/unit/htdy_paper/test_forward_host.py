from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from guiyi_quant.htdy_paper import PRODUCTS, ExecutionMinute, Observation
from guiyi_quant.htdy_paper.session import Terms
from guiyi_quant.paper import FeeSchedule

from scripts.research import htdy_forward as h
from scripts.research import htdy_forward_terms

T = datetime(2026, 12, 16, 14, 0, tzinfo=UTC)
DAY = date(2026, 12, 17)
ONE = timedelta(minutes=1)
SEC = timedelta(seconds=1)
CONTRACTS = {p: p.upper() + "2701" for p in PRODUCTS}


class Fixture:
    now = T - 2 * ONE
    available = True

    def __init__(self):
        self.queue = []

    def schedule(self, now):
        return DAY, CONTRACTS, {p: [T + i * ONE for i in range(4)] for p in PRODUCTS}

    def signal_ends(self, day, p, f):
        return [T]

    def refresh(self, *args):
        return {}

    def load_terms(self, root, day, c, now):
        if not self.available:
            raise ValueError("PAPER_CURRENT_FEES_MISSING")
        fees = FeeSchedule(D(0), D(3), D(0), D(4), D(0), D(5), "fees")
        return Terms(
            c,
            day,
            T - ONE,
            "terms",
            1,
            20,
            D(5),
            D(5),
            D(".1"),
            D(18500),
            D(23000),
            fees,
        )

    def load_settlement_margin(self, root, day, c, now, signed):
        return D(".12")

    def fee_check(self, *args):
        return "FEE_MATCH"

    def load_settlement(self, *a):
        return D(20000)

    def event(self, p, f, t=T):
        self.queue.append(
            SimpleNamespace(
                trading_day=DAY,
                channel="live:bar:" + p + ":" + f,
                observation_id=p + f + h.stamp(t),
                data=dict(bar_end=h.stamp(t), contract=CONTRACTS[p], close="20000"),
                confirmed_at=t + 3 * SEC,
            )
        )

    def poll(self, day, after, now):
        return [e for e in self.queue if after < e.confirmed_at <= now]

    def signal(self, e, g, now):
        return Observation(
            g,
            e.observation_id,
            "a" * 64,
            e.data["contract"],
            e.channel.split(":")[-1],
            DAY,
            T,
            e.confirmed_at,
            now,
            ("buy",),
        )

    def minute(self, e, terms, slip):
        return ExecutionMinute(
            e.data["contract"],
            DAY,
            datetime.fromisoformat(e.data["bar_end"]),
            e.confirmed_at,
            D(20000),
            D(19990),
            D(20010),
            D(40),
            terms.limit_down,
            terms.limit_up,
            terms.tick,
            slip,
            terms.multiplier,
            True,
            e.observation_id,
            terms.source_id,
        )


@pytest.fixture
def sim(tmp_path, monkeypatch):
    f = Fixture()
    monkeypatch.setattr(h, "utc", lambda: f.now)
    root = tmp_path / "accounts"
    h.setup(root)
    return f, h.Forward(root, f, f, lambda: f.now)


def test_independent_reservations_restart_and_first_intent_minute(sim):
    f, host = sim
    f.event("al", "60m")
    f.event("zn", "5m")
    f.now = T + 5 * SEC
    host.step()
    f.now = T + ONE
    host.step()
    assert not any(s.pending for s in host.states.values())
    for p in ("al", "zn"):
        f.event(p, "1m", T + ONE)
    f.now += 4 * SEC
    host.step()
    assert [len(s.pending) for s in host.states.values()] == [1, 2]
    assert set(host.states) == {"A", "B"}
    assert not (host.root / "B_SECTOR.sqlite").exists()
    assert host.states["B"].pending[1].expected_end == T + 3 * ONE
    host.db.close()
    host = h.Forward(host.root, f, f, lambda: f.now)
    for i in [2, 3]:
        for p in ("al", "zn"):
            f.event(p, "1m", T + i * ONE)
        f.now = T + i * ONE + 5 * SEC
        host.step()
    host.step()
    r = h.report(host.root)
    assert [s["fills"] for s in r["accounts"].values()] == [1, 2]
    assert r["accounts"]["B"]["positions"] == {"ZN2701": 1, "AL2701": 1}
    f.now = T + timedelta(minutes=7)
    host.step()
    host.step()
    r = h.report(host.root)
    assert D(r["accounts"]["B"]["margin"]) == D("24000")
    assert r["day"]["settled"] == 1 and r["paired_days"] == 0
    assert D(r["accounts"]["B"]["equity"]) == D("199944")
    assert all(s["settled"] == str(DAY) for s in r["accounts"].values())
    with pytest.raises(ValueError, match="ALREADY_EXISTS"):
        h.setup(host.root)
    host.db.close()


def test_missing_fees_not_retroactive_or_shared(sim):
    f, host = sim
    f.available = False
    f.event("zn", "5m")
    f.now = T + 5 * SEC
    host.step()
    f.event("zn", "1m", T + ONE)
    f.now += ONE
    host.step()
    f.available = True
    f.now += ONE
    host.step()
    r = h.report(host.root)
    assert not r["accounts"]["A"]["observations"]
    assert r["active_groups"] == ["A", "B"]
    assert r["accounts"]["B"]["observations"] == {"BLOCKED:PAPER_CURRENT_FEES_MISSING": 1}
    assert r["accounts"]["B"]["ledger_entries"] == 0
    host.db.close()


def test_late_receipt_and_missing_intent_block(sim):
    f, host = sim
    f.event("zn", "5m")
    f.now = T + 5 * SEC
    host.step()
    f.event("al", "60m")
    f.queue[-1].confirmed_at = T + ONE + 3 * SEC
    f.now = T + ONE + timedelta(seconds=45)
    host.step()
    r = h.report(host.root)
    assert r["accounts"]["B"]["observations"] == {
        "BLOCKED:MISSED_INTENT": 1,
        "BLOCKED:FORWARD_LATE_RECEIPT": 1,
    }
    host.db.close()


def test_partial_setup_and_repeated_schedule_failure(sim):
    f, host = sim
    f.now = T + 4 * SEC
    f.signal_ends = lambda *args: []
    for _ in range(2):
        with pytest.raises(ValueError, match="SCHEDULE_UNPROVEN"):
            host.step()
    host.db.close()
    (host.root / "A.sqlite").rename(host.root / "gone")
    with pytest.raises((ValueError, FileNotFoundError)):
        h.Forward(host.root, f, f, lambda: f.now)
    assert not (host.root / "A.sqlite").exists()


def test_retired_host_refuses_all_writers_even_with_correct_pins(tmp_path, monkeypatch):
    root = tmp_path / "accounts"
    profile = h.setup(root, "1" * 40)
    monkeypatch.setattr(h, "ROOT", root)
    monkeypatch.setattr(h, "BASE", tmp_path)
    monkeypatch.setattr(h.os, "umask", lambda *_: 0o077)
    monkeypatch.setattr(h, "run", lambda *_: pytest.fail("retired writer"))
    before = {p: p.read_bytes() for p in root.iterdir()}
    for cmd in [("run",), ("init",), ("preview-execution",), ("run", profile["id"], "1" * 40, "2" * 40)]:
        with pytest.raises(ValueError, match="LEGACY_FORWARD_RETIRED"):
            h.main(*cmd)
    assert not (tmp_path / "owner.lock").exists()
    assert before == {p: p.read_bytes() for p in root.iterdir()}
    assert h.identity(root) == profile


def test_resume_requires_exact_profile_and_revisions(tmp_path):
    root = tmp_path / "accounts"
    original, running = "a" * 40, "b" * 40
    profile = h.setup(root, original)
    activation = profile["id"]
    h.check_run_binding(profile, original, ())
    h.check_run_binding(profile, running, (activation, original, running))
    for pins in (
        (),
        (activation, original),
        ("e" * 32, original, running),
        (activation, running, running),
        (activation, original, original),
        (activation, original, running, "extra"),
    ):
        with pytest.raises(ValueError, match="FORWARD_REVISION_MISMATCH"):
            h.check_run_binding(profile, running, pins)
    f = Fixture()
    host = h.Forward(root, f, f, revision=running)
    host.heartbeat("RUNNING")
    host.db.close()
    assert h.identity(root) == profile
    report = h.report(root)
    for entry in (report, report["heartbeat"]):
        assert entry["id"] == activation
        assert entry["revision"] == running
        assert entry["activated_revision"] == original
    assert all(not account["ledger_entries"] for account in report["accounts"].values())


@pytest.mark.parametrize(
    "outcome", ["LIMIT_MATCH", "LIMIT_DIFFERENCE", "LIMIT_PENDING"]
)
def test_flat_books_wait_for_limits_before_final_pairing(sim, monkeypatch, outcome):
    f, host = sim
    monkeypatch.setitem(CONTRACTS, "pk", "PK2703")
    monkeypatch.setitem(CONTRACTS, "ur", "UR2703")
    status = {"PK2703": "LIMIT_DIRECT", "UR2703": "LIMIT_PENDING"}
    checked = set()

    def check(root, day, contract, now):
        checked.add(contract)
        if status[contract] == "LIMIT_PENDING":
            raise ValueError("CORRUPT_EVIDENCE")
        return status[contract]

    f.limit_check = check
    monkeypatch.setattr(htdy_forward_terms, "limit_check", check, raising=False)
    f.signal = lambda *args: replace(Fixture.signal(f, *args), directions=())
    for p in PRODUCTS:
        f.event(p, "60m")
    f.event("zn", "5m")
    for i in range(4):
        for p in PRODUCTS:
            f.event(p, "1m", T + i * ONE)
        f.now = T + i * ONE + 4 * SEC
        host.step()
    f.now = datetime(2026, 12, 17, 7, 5, tzinfo=UTC)
    host.step()
    host.heartbeat(host.status())
    assert not host.settled
    assert checked == set(status)
    assert h.report(host.root)["heartbeat"]["limit_checks"] == {
        "pk": "LIMIT_DIRECT",
        "ur": "LIMIT_PENDING",
    }
    status["UR2703"] = outcome
    f.now = datetime(2026, 12, 17, 10, 35, tzinfo=UTC)
    host.step()
    assert host.settled
    r = h.report(host.root)
    assert r["paired_days"] == r["day"]["qualified"] == int(outcome == "LIMIT_MATCH")
    if outcome != "LIMIT_MATCH":
        assert "ur:" + outcome in r["day"]["issues"]
    # A later correction cannot promote an incomplete day or erase a settlement.
    status["UR2703"] = "LIMIT_MATCH"
    host.step()
    assert h.report(host.root)["day"] == r["day"]
    status["UR2703"] = "LIMIT_PENDING"
    assert h.report(host.root)["paired_days"] == 0
    host.db.close()
    status["UR2703"] = "LIMIT_MATCH"
    h.execution_boundary(host.root, f.now + SEC, apply=True)
    after = h.report(host.root)
    assert after["paired_days"] == 0 and after["day"] == r["day"]
    assert after["execution_started"] == h.stamp(f.now + SEC)


@pytest.fixture
def paper_api(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.simulation_center import router
    from app.simulation_center import htdy_paper

    monkeypatch.setattr(htdy_paper, "runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(htdy_paper, "PAGE_SIZE", 1)
    monkeypatch.delenv("GUIYI_SIMULATION_READER_DSN", raising=False)
    app = FastAPI()
    app.include_router(router)
    root = tmp_path / "htdy-forward" / "accounts"
    with TestClient(app, base_url="http://testserver/api/v1/simulations/htdy-paper/") as client:
        yield client, root


def test_paper_api_does_not_create_or_repair_accounts(paper_api, monkeypatch):
    client, root = paper_api
    root = root.parent.with_name("htdy-four-forward") / "accounts"
    for group in ("A", "B", "B_SECTOR", "CAP30", "UNCAPPED", "unknown"):
        assert client.get(group).status_code == 422
    assert client.get("FOUR644").status_code == 404
    assert client.get("FOUR644?before=0").status_code == 422
    assert client.post("FOUR644").status_code == 405
    assert not root.parent.exists()
    root.parent.mkdir()
    from app.simulation_center.htdy_forward_store import FOUR_PROFILE
    monkeypatch.setattr(h, "PROFILE", FOUR_PROFILE)
    monkeypatch.setattr(h, "GROUPS", ("FOUR644",))
    h.setup(root, "a"*40)
    assert client.get("FOUR644").json()["valuation"] == "INITIAL"
    book = root / "FOUR644.sqlite"
    book.write_bytes(b"broken")
    assert client.get("FOUR644").status_code == 503
    assert book.read_bytes() == b"broken"
    book.rename(root / "old.sqlite")
    assert client.get("FOUR644").status_code == 404
    assert not book.exists()


def test_archived_replay_separates_minutes_from_settlement(paper_api, monkeypatch):
    from app.simulation_center.htdy_paper import read_paper

    client, root = paper_api
    f = Fixture()
    monkeypatch.setattr(h, "utc", lambda: f.now)
    root.parent.mkdir()
    profile = h.setup(root)
    host = h.Forward(root, f, f, lambda: f.now)
    f.event("al", "60m")
    f.event("zn", "5m")
    f.now = T + 5 * SEC
    host.step()
    for i in range(1, 4):
        for p in ("al", "zn"):
            f.event(p, "1m", T + i * ONE)
        f.now = T + i * ONE + 5 * SEC
        host.step()
    files = {p: p.read_bytes() for p in root.iterdir()}
    a, b = [read_paper(g) for g in h.GROUPS]
    assert "example" not in b
    assert read_paper("B", include_example=True)["example"] is None
    assert [x["fill_count"] for x in (a, b)] == [1, 2]
    assert b["source"] == "HTDY_LOCAL_PAPER" and b["run_id"] == profile["id"]
    assert b["account"] == "B" and b["valuation"] == "MINUTE"
    assert len(b["positions"]) == 2 and b["settlements"] == []
    assert D(b["metrics"]["equity"]) == D("199944")
    assert D(b["metrics"]["net"]) == -56 and D(b["metrics"]["return_pct"]) == D("-0.028")
    assert D(b["metrics"]["floating"]) == -50 and D(b["fees"]) == 6
    assert len(b["fills"]) == 1 and b["fills"][0]["trading_day"] == str(DAY)
    assert b["fills"][0]["fill_at"] == h.stamp(T + 3 * ONE)
    earlier = read_paper("B", before=b["next_before"])
    assert earlier["next_before"] is None
    assert {b["fills"][0]["contract"], earlier["fills"][0]["contract"]} == {"AL2701", "ZN2701"}
    assert files == {p: p.read_bytes() for p in root.iterdir()}
    f.now = T + 7 * ONE
    host.step()
    result = read_paper("B")
    assert result["valuation"] == "SETTLEMENT"
    assert D(result["metrics"]["floating"]) == 0
    assert result["settlements"][0]["net"] == result["metrics"]["net"]
    assert not result["settlements"][0]["qualified"]
    host.db.close()
    (root / "B.sqlite").write_bytes(files[root / "B.sqlite"])
    assert client.get("B").status_code == 422
    with pytest.raises(ValueError):
        read_paper("B")


@pytest.mark.parametrize("direction", [1, -1])
def test_intraday_chart_uses_exact_legs_and_bound_minutes(direction):
    from contextlib import closing
    import json
    import sqlite3

    from app.simulation_center.htdy_paper import _intraday_example
    from guiyi_quant.htdy_paper.local import _wire

    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE days(day,scope)")
        db.execute("CREATE TABLE bars(day,symbol,period,endpoint,source,price)")
        f = Fixture()
        entries, fills = [], []
        stamps = [h.stamp(T+i*ONE) for i in range(4)]
        scope = dict(contracts=CONTRACTS, sessions={"zn": stamps})
        db.execute("INSERT INTO days VALUES(?,?)", (str(DAY), json.dumps(scope)))
        for i, effect, quantity, price in [(0, "open", direction, "20000"), (2, "close_today", -direction, "20010")]:
            f.event("zn", "1m", T+i*ONE)
            event = f.queue[-1]
            bar = f.minute(event, f.load_terms(None, DAY, CONTRACTS["zn"], T), 1)
            entries.append((str(i), dict(effect={"source": bar.source_id}, facts={"bar": _wire(bar)})))
            fills.append(dict(contract=bar.contract, sequence=len(entries), signed_quantity=quantity, effect=effect,
                              fill_at=stamps[i], trading_day=str(DAY), price=price, fee="3"))
            db.execute("INSERT INTO bars VALUES(?,?,?,?,?,?)", (str(DAY), "zn", "1m", stamps[i], bar.source_id, price))
        assert _intraday_example(db, entries, fills[:1]) is None
        result = _intraday_example(db, entries, fills)
        assert result["entry"] == fills[0] and result["exit"] == fills[1]
        assert D(result["net"]) == 50 * direction - 6
        assert [p["at"] for p in result["points"]] == [stamps[0], stamps[2]]
        db.execute("UPDATE bars SET source='unbound' WHERE endpoint=?", (stamps[0],))
        with pytest.raises(ValueError, match="FORWARD_SOURCE_PENDING"):
            _intraday_example(db, entries, fills)


def test_original_profile_resumes_only_ab_and_preserves_archive(tmp_path, monkeypatch):
    from app.simulation_center import htdy_forward_store as store

    root = tmp_path / "accounts"
    f = Fixture()
    monkeypatch.setattr(h, "utc", lambda: f.now)
    with monkeypatch.context() as old:
        old.setattr(store, "GROUPS", store.ORIGINAL_GROUPS)
        old.setattr(h, "GROUPS", store.ORIGINAL_GROUPS)
        old.setattr(h, "PROFILE", store.ORIGINAL_PROFILE)
        original = h.setup(root)
        prior = h.Forward(root, f, f, lambda: f.now)
        f.event("zn", "5m")
        f.now = T + 5 * SEC
        prior.step()
        assert prior.db.execute("SELECT count(*) FROM observations WHERE status='WAIT'").fetchone()[0] == 2
        prior.db.close()
    with pytest.raises(ValueError, match="INACTIVE_FORWARD_GROUP_PENDING"):
        h.Forward(root, f, f, lambda: f.now)
    f.event("zn", "1m", T + ONE)
    f.now += ONE
    with monkeypatch.context() as old:
        old.setattr(store, "GROUPS", store.ORIGINAL_GROUPS)
        old.setattr(h, "GROUPS", store.ORIGINAL_GROUPS)
        prior = h.Forward(root, f, f, lambda: f.now)
        prior.step()
        for i in (2, 3):
            f.event("zn", "1m", T + i * ONE)
            f.now = T + i * ONE + 5 * SEC
            prior.step()
        assert prior.states["B_SECTOR"].positions
        prior.db.close()
    saved = {p: p.read_bytes() for p in (root / "profile.json", root / "B_SECTOR.sqlite")}
    host = h.Forward(root, f, f, lambda: f.now)
    assert host.profile == original and set(host.states) == {"A", "B"}
    assert host.states["B"].positions
    f.now = T + 7 * ONE
    host.step()
    host.db.close()
    after = h.report(root)
    assert after["active_groups"] == ["A", "B"] and after["day"]["settled"]
    assert after["accounts"]["B"]["fills"] == 1
    assert all(p.read_bytes() == raw for p, raw in saved.items())
