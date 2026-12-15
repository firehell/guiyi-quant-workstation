from datetime import UTC, datetime, timedelta

import pytest

from app.simulation_center.readback import ReadbackError
from simnow_pilot_projection import pending_samples


def test_pending_projection_preserves_existing_exact_native_snapshot():
    first = datetime(2026, 12, 8, 13, tzinfo=UTC)
    second = first + timedelta(seconds=3)
    samples = [(first, {"generation": 1}), (second, {"generation": 2})]
    assert pending_samples(
        {"observed_at": first, "facts": {"generation": 1}}, samples
    ) == [{"generation": 2}]
    assert (
        pending_samples({"observed_at": second, "facts": {"generation": 2}}, samples)
        == []
    )
    with pytest.raises(ReadbackError, match="SIMNOW_PROJECTION_DESTINATION_DIVERGED"):
        pending_samples({"observed_at": first, "facts": {"generation": 3}}, samples)
    with pytest.raises(ReadbackError, match="SIMNOW_PROJECTION_DESTINATION_DIVERGED"):
        pending_samples(
            {"observed_at": second + timedelta(seconds=1), "facts": {}}, samples
        )


def trade_round():
    from subing_simnow import HTDY
    at = datetime.now(UTC)
    day = at.date().isoformat()
    native = f"{day}:DCE:1:2:1"
    action = dict(native_id=native, strategy=HTDY, decision_id="opening", kind="OPEN",
                  contract="JM2701", offset="OPEN", price="100", quantity=4, side="SHORT",
                  claimed_at=(at - timedelta(seconds=2)).isoformat(),
                  attribution=dict(schema=1, strategy=HTDY, reasons=["HTDY_SELL"],
                                   trigger="STRATEGY", signal_id="H1-first"))
    common = dict(exchange="DCE", contract="JM2701", direction="SHORT", offset="OPEN", price="100")
    order = dict(common, id=native, status="0", system_id="123", quantity=4, filled=4)
    fills = [dict(common, id=f"{day}:DCE:{i}", quantity=q, order_id=native,
                  occurred_at=(at - timedelta(seconds=1)).isoformat()) for i, q in enumerate([1, 3])]
    sample = dict(observed_at=at.isoformat(), trading_day=day, generation=1,
                  positions=[], account={"equity": "1000"}, fills=fills, orders=[order])
    return at, sample, action


def test_unresolved_partial_and_unsent_preserve_native_without_fabricated_links(tmp_path):
    from subing_simnow import Ledger
    from simnow_pilot_projection import local_book, evidence_rows
    at, sample, action = trade_round()
    path = tmp_path / "private.db"
    with Ledger(path, account_key="a" * 64) as ledger:
        ledger.append("claim", action, key="claim:opening")
        ledger.append("resolution", {"unsent": "expired"}, key="resolution:opening")
        ledger.publish(sample)
    samples, traces = local_book(path, "a" * 64)
    assert samples == [(at, sample)] and not traces
    with pytest.raises(ReadbackError, match="ACCOUNT_MISMATCH"):
        local_book(path, "b" * 64)
    claims = {action["native_id"]: action}
    assert [r[0] for r in evidence_rows(samples, claims, {}, None)] == ["order"]
    sample = samples[0][1]
    sample["orders"][0].update(status="2", filled=1)
    sample["fills"].pop()
    assert evidence_rows(samples, claims, {}, None) == []


def test_isolated_pilot_to_workstation_and_journal(monkeypatch, tmp_path):
    import os
    from uuid import uuid4
    from simnow_pilot_projection import local_book, sync
    from subing_simnow import Ledger, reconcile, HTDY, SUBING
    from app.simulation_center.store import Writer, connect, read_workstation, register_account
    from app.trade_journal.sources import _simnow
    from app.services.strategy_center.htdy import bindings
    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("requires a disposable SimNow database with pilot_evidence migration")
    monkeypatch.setenv("GUIYI_SIMULATION_READER_DSN", dsn)
    alias = "pilot-" + uuid4().hex[:8]
    at, sample, action = trade_round()
    path = tmp_path / "private.db"
    with Ledger(path, account_key="a" * 64) as ledger:
        ledger.append("claim", action, key="claim:opening")
        ledger.publish(sample)
        ledger.append("resolution", {"fill": reconcile(sample, action, {})}, key="resolution:opening")
    samples, evidence = local_book(path, "a" * 64)
    assert [row[0] for row in evidence] == ["order", "fill", "fill"]
    state = dict(strategies=[HTDY, SUBING], observed_at=at.isoformat(), contract="JM2701")
    evidence.append(("checkpoint", at.isoformat(), sample, state))
    with connect(dsn) as conn:
        register_account(conn, alias, uuid4().hex * 2)
        writer = Writer(conn, alias)
        for expected in (1, 0):
            assert sync(writer, samples, follow=True, first=False, now=at, evidence=evidence) == expected
        view = read_workstation(dsn, alias, None)
        assert next(a for a in view["accounts"] if a["alias"] == alias)["pilot"]["status"] == "RUNNING"
        assert view["readback"]["orders"][0]["attribution"]["decision_id"] == "opening"
        assert [f["attribution"]["strategy"] for f in view["fills"]] == [HTDY, HTDY]
        row = _simnow(at.date(), alias, sample["fills"][0]["id"])["items"][0]
        assert row["attribution"]["signal_id"] == "H1-first"
        writer.publish(dict(sample, observed_at=(at + timedelta(milliseconds=1)).isoformat()))
        accounts = bindings()["accounts"]
        stopped = next(a for a in accounts if a["alias"] == alias)
        assert not stopped["pilot"]["current"] and stopped["pilot"]["status"] == "OBSERVING"
        with pytest.raises(ReadbackError, match="EVIDENCE_CONFLICT"):
            sync(writer, [(at + timedelta(milliseconds=1), dict(sample, observed_at=(at + timedelta(milliseconds=1)).isoformat()))],
                 follow=True, first=False, now=at, evidence=[("checkpoint", at.isoformat(), sample, {})])


def _flat(at, *, full):
    account = dict(equity="1000", available="1000", margin="0", deposits="0", withdrawals="0", currency="CNY")
    if full:
        account.update(frozen_margin="0", frozen_fee="0", previous_balance="1000")
    return dict(observed_at=at.isoformat(), trading_day=str(at.date()), account=account, orders=[], positions=[], fills=[])


def test_handover_missing_common_sample_and_nonflat_evidence_fail_closed():
    from simnow_pilot_projection import flat_interval
    at = datetime.now(UTC)
    common = _flat(at, full=True)
    tail = at + timedelta(seconds=1)
    rows = [dict(observed_at=at, facts=common), dict(observed_at=tail, facts=_flat(tail, full=False))]
    assert flat_interval([(at, common)], rows, 1000)["count"] == 2
    with pytest.raises(ReadbackError, match="COMMON_SAMPLE_MISSING"):
        flat_interval([(at, common)], rows[1:], 1000)
    for change in (dict(orders=[{}]), dict(fills=[{}]), dict(positions=[{}]),
                   dict(account=dict(rows[1]["facts"]["account"], withdrawals="20"))):
        with pytest.raises(ReadbackError, match="ACCOUNT_CHANGED"):
            flat_interval([(at, common)], [rows[0], dict(observed_at=tail, facts=dict(rows[1]["facts"], **change))], 1000)


@pytest.mark.parametrize("crash", ["local", "published", None])
def test_exact_observer_transfer_keeps_legacy_facts_out_of_book(tmp_path, crash):
    from decimal import Decimal
    import os
    from uuid import uuid4
    from types import SimpleNamespace
    from subing_simnow import Ledger
    from simnow_pilot_projection import PilotProjection
    from app.simulation_center.store import Writer, connect, register_account
    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("requires disposable simulation schema")
    key = uuid4().hex * 2
    alias = "handoff-" + uuid4().hex[:8]
    at = datetime.now(UTC).replace(hour=8, minute=0, second=0)
    samples = [_flat(at + timedelta(seconds=i), full=i != 1) for i in range(4)]
    pilot = SimpleNamespace(resume_flat_from="old", target_identity={"code": "new"})
    book = tmp_path / "book.db"
    with Ledger(book, account_key=key) as ledger, connect(dsn) as conn:
        register_account(conn, alias, key)
        writer = Writer(conn, alias)
        writer.publish(*samples[:2])
        ledger.publish(samples[0])
        projection = PilotProjection(writer, ledger, book, key, pilot, 1000)
        ledger.publish(*samples[2:])
        if crash != "local":
            projection.flush()
        if crash:
            for start in (4, 6):
                projection = PilotProjection(writer, ledger, book, key, pilot, Decimal(1000))
                samples.extend(_flat(at + timedelta(seconds=i), full=True) for i in (start, start + 1))
                ledger.publish(*samples[-2:])
        projection.flush()
        assert list(ledger.samples()) == [samples[0], *samples[2:]]
        assert [r["facts"] for r in conn.execute(
            "SELECT facts FROM guiyi_simulation.readbacks WHERE alias=%s ORDER BY observed_at", (alias,)
        )] == samples


@pytest.mark.parametrize("drift", [False, True])
def test_interrupted_flat_handover_requires_exact_hold_and_durable_proof(tmp_path, drift):
    import os
    from uuid import uuid4
    from decimal import Decimal
    from subing_simnow import EXECUTION_PROFILE, Ledger, Pilot
    from simnow_pilot_projection import PilotProjection
    from app.simulation_center.store import Writer, connect, register_account
    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("requires disposable simulation schema")
    key, alias = uuid4().hex * 2, "handoff-" + uuid4().hex[:8]
    at = datetime.now(UTC).replace(hour=8, minute=0, second=0)
    sample = _flat(at, full=True)
    book = tmp_path / "book.db"
    old = dict(code="old", contract="JM2701", day=str(at.date()), balance="1000",
               execution_profile=EXECUTION_PROFILE)
    target = dict(old, code="corrected")
    with Ledger(book, account_key=key) as ledger, connect(dsn) as conn:
        register_account(conn, alias, key)
        writer = Writer(conn, alias)
        writer.publish(sample)
        ledger.publish(sample)
        ledger.append("baseline", dict(identity=old, sample=sample))
        pilot = Pilot(ledger, dict(old, code="interrupted"), resume_flat_from="old")
        PilotProjection(writer, ledger, book, key, pilot, Decimal(1000))
        pilot.record("connection", dict(phase="MANUAL_REQUIRED", hold="incident"))
        before = ledger.db.execute("SELECT proof FROM observer_handover").fetchall()
        pilot = Pilot(ledger, target, resume_flat_from="old")
        if drift:
            writer.publish(_flat(at + timedelta(seconds=1), full=True))
            with pytest.raises(ReadbackError, match="PROOF_CONFLICT"):
                PilotProjection(writer, ledger, book, key, pilot, Decimal(1000), acknowledgement="incident")
            assert ledger.db.execute("SELECT proof FROM observer_handover").fetchall() == before
            assert not any(k == "handover_revision" for k, _ in ledger.events())
            return
        for ack in (None, "wrong"):
            with pytest.raises(ReadbackError, match="PROOF_CONFLICT"):
                PilotProjection(writer, ledger, book, key, pilot, Decimal(1000), acknowledgement=ack)
        for _ in range(2):
            pilot = Pilot(ledger, target, resume_flat_from="old")
            PilotProjection(writer, ledger, book, key, pilot, Decimal(1000), acknowledgement="incident")
        assert pilot.recovery["hold"] == "incident"
        assert ledger.db.execute("SELECT proof FROM observer_handover").fetchall() == before
        assert sum(k == "handover_revision" for k, _ in ledger.events()) == 1
        pilot.record("connection", dict(phase="RECONCILING", hold=None))
        ledger.publish(*[_flat(at + timedelta(seconds=i), full=True) for i in (1, 2)])
        pilot = Pilot(ledger, target, resume_flat_from="old")
        PilotProjection(writer, ledger, book, key, pilot, Decimal(1000))
        assert conn.execute("SELECT count(*) AS n FROM guiyi_simulation.readbacks WHERE alias=%s",
                            (alias,)).fetchone()["n"] == 3


@pytest.mark.parametrize("published", [0, 1, 2, 4, "diverged", "odd_local"])
def test_interrupted_repeated_readback_pairs_require_exact_prefix(tmp_path, published):
    from decimal import Decimal
    import os
    from types import SimpleNamespace
    from uuid import uuid4
    from app.simulation_center.store import Writer, connect, register_account
    from simnow_pilot_projection import PilotProjection
    from subing_simnow import Ledger

    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("requires disposable simulation schema")
    at = datetime.now(UTC).replace(hour=8, minute=0, second=0)
    rows = [dict(_flat(at + timedelta(seconds=i), full=True), generation=1, watermark=1) for i in range(5)]
    key, alias = uuid4().hex * 2, "handoff-" + uuid4().hex[:8]
    book = tmp_path / "book.db"
    pilot = SimpleNamespace(resume_flat_from="old", target_identity={"code": "new"})
    with Ledger(book, account_key=key) as ledger, connect(dsn) as conn:
        register_account(conn, alias, key)
        writer = Writer(conn, alias)
        writer.publish(rows[0])
        ledger.publish(rows[0])
        PilotProjection(writer, ledger, book, key, pilot, Decimal(1000))
        ledger.publish(*rows[1:4 if published == "odd_local" else 5])
        if published == "diverged":
            writer.publish(rows[1], dict(rows[2], watermark=7))
        elif published and published != "odd_local":
            writer.publish(*rows[1:published + 1])
        if published in (1, "diverged", "odd_local"):
            with pytest.raises(ReadbackError, match="DESTINATION_DIVERGED|TWO_ROUNDS_REQUIRED"):
                PilotProjection(writer, ledger, book, key, pilot, Decimal(1000))
            return
        for _ in range(2):
            PilotProjection(writer, ledger, book, key, pilot, Decimal(1000))
        assert [r["facts"] for r in conn.execute(
            "SELECT facts FROM guiyi_simulation.readbacks WHERE alias=%s ORDER BY observed_at", (alias,)
        )] == rows
