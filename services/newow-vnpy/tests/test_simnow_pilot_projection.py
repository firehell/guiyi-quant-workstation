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
    from app.strategy_center.htdy import bindings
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
