"""Paired simulation integration tests. Deterministic events are never production evidence."""

from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from test_forward_host import DAY, ONE, SEC, T, Fixture

from guiyi_quant.htdy_paper import CAPITAL, SHARED_PRODUCTS, JMObservation, Observation
from scripts.research import htdy_forward as host
from scripts.research.shared_forward import SharedForward

MAPPING = {p: p.upper() + "2705" for p in SHARED_PRODUCTS}


class Seven(Fixture):
    def schedule(self, now):
        return DAY, MAPPING, {p: [T + i * ONE for i in range(12)] for p in MAPPING}

    def signal_ends(self, day, p, f):
        return [T + ONE] if p == "jm" else [T]

    def prepare(self, day):
        return {"contract": MAPPING["jm"]}

    def refresh(self, root, day, mapping, now, *, clocks):
        assert set(clocks) == set(mapping) == set(MAPPING)
        return {}

    def load_terms(self, root, day, c, now):
        terms = super().load_terms(root, day, c, now)
        if c.startswith("JM"):
            return replace(
                terms,
                tick=D(".5"),
                multiplier=D(60),
                limit_down=D(800),
                limit_up=D(1500),
                margin_rate=D(".2"),
            )
        return replace(terms, margin_rate=D(".15"))

    def event(self, p, f, t=T):
        self.queue.append(
            SimpleNamespace(
                trading_day=DAY,
                channel=f"live:bar:{p}:{f}",
                observation_id=f"{DAY}:{MAPPING[p]}:{f}:{host.stamp(t)}",
                data=dict(
                    bar_end=host.stamp(t),
                    contract=MAPPING[p],
                    trading_day=str(DAY),
                    open="1000",
                    high="20000",
                    low="990",
                    turnover=None,
                    open_interest=None,
                    volume="80",
                    close="1000" if p == "jm" else "20000",
                ),
                confirmed_at=t + 3 * SEC,
            )
        )

    def signal(self, event, g, now):
        return Observation(
            g, event.observation_id, "1" * 64, MAPPING["al"], "60m", DAY, T, event.confirmed_at, now, ("buy",)
        )

    def minute(self, e, terms, slip):
        bar = super().minute(e, terms, slip)
        return (
            replace(bar, open=D(1000), low=D(990), high=D(1010)) if terms.contract.startswith("JM") else bar
        )

    def evaluate(self, event, now, state, entries, terms):
        end = event.confirmed_at - 3 * SEC
        action = {T + ONE: "OPEN", T + 4 * ONE: "REDUCE", T + 8 * ONE: "CLOSE"}.get(end)
        if not action or (action != "OPEN" and state.group == "CAP30"):
            return None
        opening = action == "OPEN"
        return JMObservation(
            state.group,
            event.observation_id,
            "0" * 64,
            MAPPING["jm"],
            "15m",
            DAY,
            end,
            event.confirmed_at,
            now,
            ("buy" if opening else "sell",),
            reference_price=D(1000),
            action=action,
            quantity=4 if opening else 2,
            risk_stop=D(980) if opening else None,
            jm_cash=CAPITAL,
            reason="TEST_" + action,
        )

    def send(self, worker, i):
        t = T + ONE * i
        self.now = t + 5 * SEC
        # JM arrives first. At equal timestamps AL still reserves before JM.
        if not i:
            self.event("al", "60m")
        if i == 1:
            self.event("jm", "15m", t)
        for p in ("jm", "al"):
            self.event(p, "1m", t)
        worker.step()


def test_shared_pair_restart_partial_and_full_exit(tmp_path, monkeypatch):
    from app.simulation_center import htdy_paper
    from app.api.simulation_center import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    f = Seven()
    monkeypatch.setattr(htdy_paper, "runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(host, "utc", lambda: f.now)
    root = tmp_path / "shared-forward" / "accounts"
    root.parent.mkdir(mode=0o700)
    pair = host.setup(root, "a" * 40, shared=True)
    with pytest.raises(ValueError, match="FORWARD_PROFILE_MISMATCH"):
        host.Forward(root, f, f, lambda: f.now)
    with pytest.raises(ValueError, match="ALREADY_EXISTS"):
        host.setup(root, shared=True)
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, base_url="http://testserver/api/v1/simulations/htdy-paper/")
    assert client.get("A").status_code == 404
    assert client.post("CAP30").status_code == 405
    for retired in ("B_SECTOR", "CAP30", "UNCAPPED"):
        assert client.get(retired).status_code == 422
    assert not (tmp_path / "htdy-forward").exists()
    worker = SharedForward(root, f, f, lambda: f.now, jm=f)
    for i in range(12):
        f.send(worker, i)
        if i == 1:
            assert [len(s.pending) for s in worker.states.values()] == [1, 2]
            worker.db.close()
            worker = SharedForward(root, f, f, lambda: f.now, jm=f)
            worker.step()
        if i in (3, 6, 10):
            cap, free = [htdy_paper.read_paper(g) for g in ("CAP30", "UNCAPPED")]
            assert free["source"] == cap["source"] == "SHARED_LOCAL_PAPER"
            assert free["run_id"] == cap["run_id"] == pair["id"]
            assert cap["margin_cap"] == "0.30" and free["margin_cap"] is None
            assert cap["margin_rejections"] == 1 and free["margin_rejections"] == 0
            assert cap["fill_count"] == 1 and cap["positions"][0]["contract"] == "AL2705"
            assert free["fill_count"] == {3: 2, 6: 3, 10: 4}[i]
            assert free["closed"] == int(i == 10)
            assert sum(x["signed_quantity"] for x in free["positions"]) == {3: 5, 6: 3, 10: 1}[i]
    assert worker.db.execute("SELECT count(*) FROM jm_inputs").fetchone()[0] == 13
    with pytest.raises(ValueError, match="ORIGINAL_DRIFT"):
        worker.verify_input(DAY, "1m", T, "0" * 64)
    f.now = T + 15 * ONE
    worker.step()
    worker.db.close()
    result = host.report(root, shared=True)
    assert result["paired_days"] == 0
    assert result["day"]["settled"] and "COVERAGE_GAP" in result["day"]["issues"]
    assert result["accounts"]["UNCAPPED"]["positions"] == {"AL2705": 1}
    assert D(result["accounts"]["UNCAPPED"]["execution_cost"]) == 265
    assert D(result["accounts"]["CAP30"]["execution_cost"]) == 25
    assert htdy_paper.read_paper("UNCAPPED")["settlements"][0]["qualified"] is False
    assert not (tmp_path / "htdy-forward").exists()


def test_warmup_restart_drift_blocks_only_jm(tmp_path, monkeypatch):
    f = Seven()
    monkeypatch.setattr(host, "utc", lambda: f.now)
    root = tmp_path / "accounts"
    host.setup(root, shared=True)
    first = SharedForward(root, f, f, lambda: f.now, jm=f)
    f.now = T - ONE
    first.step()
    first.db.close()
    monkeypatch.setattr(f, "prepare", lambda day: {"contract": MAPPING["jm"], "digest": "changed"})
    worker = SharedForward(root, f, f, lambda: f.now, jm=f)
    f.send(worker, 0)
    f.send(worker, 1)
    assert worker.latest["jm_warmup"] == "PAPER_JM_WARMUP_DRIFT"
    assert worker.status() == "WAITING_JM_WARMUP"
    assert all([x.terms.contract for x in state.pending] == ["AL2705"] for state in worker.states.values())
    assert all(any(g + ":jm:" in issue for issue in worker.issues) for g in worker.states)
    worker.db.close()


def test_persistent_exit_missed_callback_and_restart(tmp_path, monkeypatch):
    f = Seven()
    monkeypatch.setattr(host, "utc", lambda: f.now)
    root = tmp_path / "accounts"
    host.setup(root, shared=True)
    worker = SharedForward(root, f, f, lambda: f.now, jm=f)
    for i in range(5):
        f.send(worker, i)
    assert worker.states["UNCAPPED"].pending[0].decision.role == "JM_REDUCE"
    worker.db.close()
    f.now = T + 6 * ONE + 40 * SEC
    worker = SharedForward(root, f, f, lambda: f.now, jm=f)
    worker.step()
    assert not worker.states["UNCAPPED"].pending
    f.send(worker, 7)
    (order,) = worker.states["UNCAPPED"].pending
    assert order.decision.role == "JM_REDUCE"
    assert order.expected_end == T + 9 * ONE
    worker.db.close()


def test_htdy_limit_uses_last_physical_minute_before_submission(tmp_path, monkeypatch):
    f = Seven()
    monkeypatch.setattr(host, "utc", lambda: f.now)
    root = tmp_path / "accounts"
    host.setup(root, shared=True)
    worker = SharedForward(root, f, f, lambda: f.now, jm=f)
    f.send(worker, 0)
    f.now = T + ONE + 5 * SEC
    f.event("al", "1m", T + ONE)
    f.queue[-1].data["close"] = "19990"
    worker.step()
    for book in worker.books.values():
        state, data = book.audit()
        assert state.pending[0].decision.observation.reference_price == D("19990")
        assert host._restore(data[0][1]["facts"]["signal"]).reference_price == D("20000")
    worker.db.close()
