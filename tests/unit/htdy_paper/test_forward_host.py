from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from guiyi_quant.htdy_paper import PRODUCTS, ExecutionMinute, Observation
from guiyi_quant.htdy_paper.session import Terms
from guiyi_quant.paper import FeeSchedule

from scripts.research import htdy_forward as h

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
    assert [len(s.pending) for s in host.states.values()] == [1, 2, 1]
    assert host.states["B_SECTOR"].pending[0].terms.contract == "AL2701"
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
    assert [s["fills"] for s in r["accounts"].values()] == [1, 2, 1]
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
    for g in ("B", "B_SECTOR"):
        assert r["accounts"][g]["observations"] == {
            "BLOCKED:PAPER_CURRENT_FEES_MISSING": 1
        }
        assert r["accounts"][g]["ledger_entries"] == 0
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
