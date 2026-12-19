import gzip
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest
from app.api import htdy_portfolios as api
from app.research_center import htdy_portfolios as core
from fastapi import FastAPI
from fastapi.testclient import TestClient

URL = "/api/v1/statistics-research/htdy-portfolios"
CONFIG = dict(
    capital=200000,
    slip=1,
    frequencies=dict.fromkeys(core.PRODUCTS, "60m"),
    modes=dict.fromkeys(core.PRODUCTS, "both"),
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "OUTPUT", tmp_path)
    monkeypatch.setattr(api, "_jobs", {})
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app, client=("127.0.0.1", 5173)) as http:
        yield http


def test_missing_archive_and_local_only(client):
    assert client.get(URL).json() == dict(
        items=[], unavailable=list(core.BASELINES), jobs=[], can_create=False
    )
    assert client.get(URL + "/" + "a" * 64).status_code == 404
    assert client.get(URL + "/not_registered").status_code == 422
    assert (
        client.post(
            URL, json=CONFIG, headers={"Origin": "https://other.invalid"}
        ).status_code
        == 403
    )
    assert client.post(URL, json=CONFIG).status_code == 409


@pytest.mark.parametrize(
    "changes",
    [
        dict(slip=True),
        dict(slip=4),
        dict(capital=9999),
        dict(capital="200000"),
        dict(commission="0.1"),
        dict(max_margin="1.01"),
        dict(risk_policy="other"),
        dict(delay=1),
        dict(extra=True),
        dict(modes={"zn": "both"}),
        dict(frequencies={**CONFIG["frequencies"], "zn": "1d"}),
    ],
)
def test_invalid_job(client, changes):
    assert client.post(URL, json={**CONFIG, **changes}).status_code == 422


def test_idempotent_while_running_and_errors_are_redacted(client, monkeypatch):
    release = threading.Event()

    def execute(config):
        release.wait(timeout=5)
        raise ValueError("private file")

    monkeypatch.setattr(api, "can_create", lambda: True)
    monkeypatch.setattr(api, "execute", execute)
    first = client.post(URL, json=CONFIG)
    assert first.status_code == 202
    try:
        assert (
            first.json()
            == client.post(URL, json={**CONFIG, "max_margin": "1.00"}).json()
        )
        assert client.post(URL, json={**CONFIG, "slip": 2}).status_code == 409
    finally:
        release.set()
    for thread in threading.enumerate():
        if thread.name == "htdy-plus-research":
            thread.join(timeout=5)
    jobs = client.get(URL).json()["jobs"]
    assert (
        len(jobs) == 1 and jobs[0]["status"] == "failed" and "private" not in str(jobs)
    )


def test_archive_tamper_and_links(client, tmp_path):
    p = tmp_path / core.STAGE / "reports"
    p.mkdir(parents=True)
    uid = "f" * 64
    artifact = p / (uid + ".json")
    artifact.write_text(json.dumps(dict(sha="0" * 64, report={"run_id": uid})))
    assert client.get(URL + "/" + uid).status_code == 409
    link = p / ("c" * 64 + ".json")
    link.symlink_to(artifact)
    assert client.get(URL + "/" + "c" * 64).status_code == 409
    assert uid in client.get(URL).json()["unavailable"]


def test_day_week_summary_accounts_for_beginning_equity():
    rows = [
        dict(day="2024-12-30", equity="90", pnl="-10"),
        dict(day="2025-01-02", equity="95", pnl="5"),
    ]
    weekly = list(
        core.grouped_days(
            rows, lambda v: datetime.fromisoformat(v["day"]).isocalendar()[:2]
        )
    )
    assert weekly == [
        dict(start="2024-12-30", end="2025-01-02", net="-5", drawdown="0.1")
    ]


def test_order_clock_mode_and_duplicate_fill():
    base = datetime(2025, 1, 3, 10, 0, tzinfo=timezone.utc)
    item = dict(
        contract="ZN2502",
        native_trade_id="1",
        direction="LONG",
        position_effect="OPEN",
        side="BUY",
        quantity=1,
        price="100",
        fee="1",
        trading_day="2025-01-03",
        signal_available_at=base.isoformat(),
        intent_created_at=(base + timedelta(seconds=30)).isoformat(),
        native_order_at=(base + timedelta(minutes=1)).isoformat(),
        native_fill_at=(base + timedelta(minutes=2)).isoformat(),
    )
    for changes in [
        dict(native_fill_at=item["native_order_at"]),
        dict(side="SELL"),
        dict(quantity=0),
    ]:
        with pytest.raises(core.EvidenceError):
            core.verify_trades(dict(fills=[{**item, **changes}]), CONFIG)
    with pytest.raises(core.EvidenceError):
        core.verify_trades(dict(fills=[item, item]), CONFIG)
    with pytest.raises(core.EvidenceError):
        core.verify_trades(
            dict(fills=[item]),
            {**CONFIG, "modes": dict.fromkeys(core.PRODUCTS, "short_only")},
        )


def test_bounded_decompression(monkeypatch):
    monkeypatch.setattr(core, "MAX_BYTES", 100)
    with pytest.raises(core.EvidenceError):
        core.unpack(gzip.compress(b"a" * 101))


def test_diagnostics_does_not_truncate_time_under_water(tmp_path):
    rows = [
        dict(day=str(i), equity=str(200 - i), pnl="-1", drawdown="0.25")
        for i in range(120)
    ]
    v = core.diagnostics(
        tmp_path, dict(days=rows, origin=core.NATIVE, label="U1", run_id="a" * 64)
    )
    assert v["previous_net"] == v["net"] == "-60"
    assert v["loss_days"] == 60 and v["underwater_days"] == 120
    assert v["flags"] == ["NEGATIVE_60D", "UNRECOVERED_AT_END"] and v["paper"] is None
    rows[-1].update(equity="201", pnl="119", drawdown="0")
    v = core.diagnostics(
        tmp_path,
        dict(
            days=rows, origin=core.ARCHIVE, label="A1", run_id=core.BASELINES["A1"][0]
        ),
    )
    assert v["flags"] == [] and v["underwater_days"] == 0 and v["paper"] is None


def test_original_journal_when_local_evidence_available():
    if not (core.OUTPUT / core.STAGE / "paper/summary.json").exists():
        pytest.skip("Local HTDY evidence has not been generated")
    for label in ("A1", "A2", "B1", "B2"):
        reports, unavailable = core.reports(core.OUTPUT, core.BASELINES[label][0])
        assert not unavailable and len(reports) == 1
        report = reports[0]
        replay = report["diagnostics"]["paper"]
        assert (
            replay["restart_verified"]
            and replay["days"] == 726
            and replay["natural_days"] == 0
        )
        assert replay["fills"] == len(report["trades"]) + report["closed"]
        assert sum(core.D(row["net"]) for row in report["months"]) == core.D(
            report["net"]
        )


def test_paper_cash_divergence_is_not_verified(monkeypatch):
    path = core.OUTPUT / core.STAGE / "paper/summary.json"
    if not path.exists():
        pytest.skip("Local HTDY evidence has not been generated")
    original = core.read_result_file
    data = json.loads(original(path))
    for row in data["accounts"]:
        row["available"] = "-1"
    monkeypatch.setattr(
        core,
        "read_result_file",
        lambda item: json.dumps(data).encode() if item == path else original(item),
    )
    reports, unavailable = core.reports(core.OUTPUT, core.BASELINES["B1"][0])
    assert not unavailable and reports[0]["diagnostics"]["paper"] is None


def test_frozen_bundle_is_exact_and_never_follows_links(tmp_path, monkeypatch):
    from hashlib import sha256
    from app.backtest_center.plus_inputs import BASE_FILES

    root = tmp_path / core.STAGE / "frozen" / "bundle"
    root.mkdir(parents=True)
    for name in BASE_FILES:
        (root / name).write_bytes(name.encode())
    revision = sha256("\n".join(sha256(n.encode()).hexdigest() for n in BASE_FILES).encode()).hexdigest()
    monkeypatch.setattr(core, "BUNDLE_REVISION", revision)
    assert core.frozen_bundle(tmp_path) == root
    path = root / BASE_FILES[0]
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="HTDY_BUNDLE_DRIFT"):
        core.frozen_bundle(tmp_path)
    path.rename(tmp_path / path.name)
    path.symlink_to(tmp_path / path.name)
    with pytest.raises(ValueError, match="HTDY_BUNDLE_MISSING"):
        core.frozen_bundle(tmp_path)


def test_independent_execution_cost_per_side_is_not_double_counted():
    base = datetime(2025, 1, 3, 10, 0, tzinfo=timezone.utc)

    def fill(i, opening, price):
        at = base + timedelta(minutes=3*i)
        return dict(
            contract="ZN2502", direction="LONG", native_trade_id=str(i), quantity=2,
            position_effect="OPEN" if opening else "CLOSE_TODAY", side="BUY" if opening else "SELL",
            trading_day="2025-01-03", price=price, reference_open=price, fee="56",
            commission="6", execution_cost="50", signal_available_at=at.isoformat(),
            intent_created_at=at.isoformat(), native_order_at=(at + timedelta(minutes=1)).isoformat(),
            modeled_fill_at=(at + timedelta(minutes=1)).isoformat(),
            native_fill_at=(at + timedelta(minutes=2)).isoformat(), role="REVERSE_CLOSE",
        )

    entry, close = fill(1, True, "20000"), fill(2, False, "20020")
    trade = dict(
        status="CLOSED", native_entry_id="1", native_exit_id="2", contract="ZN2502",
        direction="LONG", quantity=2, entry_price="20000", exit_price="20020", fees="112",
        entry_at=entry["modeled_fill_at"], exit_at=close["modeled_fill_at"], net_pnl="88",
    )
    result = dict(fills=[entry, close], trades=[trade])
    report, _, _ = core.verify_trades(result, CONFIG, independent=True)
    for row in (report, report["trades"][0]):
        assert row["commission"] == 12 and row["execution_cost"] == 100
        assert row["fees"] == 112 and row["net"] == 88
    with pytest.raises(core.EvidenceError):
        core.verify_trades(result, CONFIG)
    for changes in (dict(price="20025"), dict(reference_open="20025"),
                    dict(execution_cost="25", commission="31"), dict(fee="106"), dict(commission="-6")):
        with pytest.raises(core.EvidenceError):
            core.verify_trades(dict(result, fills=[entry, close | changes]), CONFIG, independent=True)


def test_old_result_not_accepted_as_new_job(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "project", lambda *_: dict(config=CONFIG, execution_policy=core.LEGACY))
    with pytest.raises(core.EvidenceError):
        core.publish(tmp_path, "U1", "a"*64, core.NATIVE, CONFIG)


def test_paper_mixed_execution_summary():
    from guiyi_quant.htdy_paper.local import _wire
    from guiyi_quant.htdy_paper.session import Account
    from app.simulation_center.htdy_forward_store import summary

    at = datetime(2025, 1, 3, 10, 0, tzinfo=timezone.utc)
    initial = Account("A", at, core.D(1), 1)
    switched, effect = initial.switch_execution(now=at, policy=core.INDEPENDENT)
    events = [
        ("old", dict(operation="execute", effect=_wire(dict(fee=core.D(3), effect="open")))),
        ("switch", dict(operation="switch_execution", effect=_wire(effect))),
        ("new", dict(operation="execute", effect=_wire(dict(
            fee=core.D(28), effect="close", execution_policy=core.INDEPENDENT,
            commission=core.D(3), execution_cost=core.D(25))))),
    ]
    row = summary(switched, events)
    assert row["execution_policy"] == core.INDEPENDENT
    assert (row["commission"], row["execution_cost"], row["fees"]) == ("6", "25", "31")


@pytest.mark.parametrize("independent", [False, True])
def test_native_projection_bound_to_original_policy(tmp_path, monkeypatch, independent):
    from hashlib import sha256

    snapshot = dict(policy=core.NATIVE_POLICY if independent else core.LEGACY_NATIVE_POLICY)
    uid = core.digest(snapshot)
    raw = gzip.compress(json.dumps(dict(snapshot=snapshot, run_id=uid)).encode())
    monkeypatch.setattr(core, "source_bytes", lambda *_: (raw, b"minutes"))
    path = tmp_path / (uid + ".json")

    def write_report(new):
        report = dict(
            version=core.COST_REPORT if new else core.VERSION, run_id=uid, origin=core.NATIVE,
            label="U1", sha=sha256(raw).hexdigest(), minute_sha=sha256(b"minutes").hexdigest(),
            fees="28", trades=[],
        )
        if new:
            report.update(execution_policy=core.INDEPENDENT, execution_cost="25", commission="3")
        checksum = sha256(json.dumps(report, separators=(",", ":")).encode()).hexdigest()
        path.write_text(json.dumps(dict(report=report, sha=checksum)))

    write_report(independent)
    row = core.read_verified(tmp_path, path)
    assert row["commission"] == ("3" if independent else "28")
    assert row["execution_cost"] == ("25" if independent else "0")
    write_report(not independent)
    with pytest.raises(core.EvidenceError):
        core.read_verified(tmp_path, path)
