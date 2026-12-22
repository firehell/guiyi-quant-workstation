from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
import importlib.util
from pathlib import Path
from threading import Barrier
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api import trade_journal
from app.db.session import get_db

BASE = "/api/v1/trade-journal"
DAY = "2026-11-30"
API_ROOT = Path(__file__).resolve().parents[2]


def _migration():
    path = API_ROOT / "alembic/versions/20261128_0057_trade_journal.py"
    spec = importlib.util.spec_from_file_location("journal_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def owner(isolated_postgres_engine):
    engine = isolated_postgres_engine
    schema = "journal_test_" + uuid4().hex
    migration = _migration()
    with engine.begin() as conn:
        conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        conn.exec_driver_sql("CREATE TABLE existing_facts (id integer PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO existing_facts VALUES (42)")
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
    try:
        yield engine, schema
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')


@pytest.fixture
def client(owner):
    engine, schema = owner
    app = FastAPI()
    app.include_router(trade_journal.router)

    def session():
        # Every request owns a separate database session and transaction.
        with engine.connect() as conn:
            conn.exec_driver_sql(f'SET search_path TO "{schema}"')
            conn.commit()
            try:
                with Session(conn) as db:
                    yield db
            finally:
                conn.exec_driver_sql("RESET search_path")
                conn.commit()

    app.dependency_overrides[get_db] = session
    with TestClient(app) as connection:
        yield connection


def put(client, path, body, key=None, **headers):
    return client.put(BASE + path, json=body, headers={"Idempotency-Key": str(key or uuid4()), **headers})


def create(client, *, id=None, **fields):
    id = id or str(uuid4())
    case = {"title": "破位后等待回抽", "trading_day": DAY, "contract": "RB2701", "product": "RB", "direction": "LONG"}
    assert put(client, f"/cases/{id}/create", case | fields).status_code == 200
    return id


def case(client, id):
    response = client.get(BASE + f"/cases/{id}")
    assert response.status_code == 200, response.json()
    return response.json()


def link(client, case_id, native_id, scope="demo", source="SIMNOW", **fields):
    return put(client, f"/cases/{case_id}/links/{uuid4()}",
               {"source": source, "scope": scope, "native_id": native_id, "trading_day": DAY} | fields)


@pytest.mark.isolated_postgresql
def test_migration_is_additive_and_only_empty_journal_can_downgrade(owner):
    engine, schema = owner
    migration = _migration()
    assert migration.down_revision == "20261124_0056"
    assert "trade_journal_fill_assignment" in {
        index["name"] for index in inspect(engine).get_indexes("trade_journal_events", schema=schema)
    }
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        migration.op = Operations(MigrationContext.configure(conn))
        migration.downgrade()
        assert conn.scalar(text("SELECT id FROM existing_facts")) == 42
        migration.upgrade()
        conn.execute(text("INSERT INTO trade_journal_mutations (id,fingerprint) VALUES (:id,'used')"), {"id": uuid4()})
        with pytest.raises(DBAPIError, match="TRADE_JOURNAL_NOT_EMPTY"), conn.begin_nested():
            migration.downgrade()


@pytest.mark.isolated_postgresql
def test_plan_version_snapshot_night_note_review_summary_and_retry(client):
    plan = str(uuid4())
    initial = {"expected_version": 0, "trading_day": DAY, "product": "RB", "title": "等到回抽",
               "direction": "LONG", "entry": "等待回抽到区间上沿"}
    key = uuid4()
    saved = put(client, f"/plans/{plan}", initial, key)
    assert saved.status_code == 200 and saved.json()["component_version"] == "0.2.7"
    id = create(client, plan_id=plan, plan_version=1)
    revision = initial | {"expected_version": 1, "entry": "次日版本"}
    assert put(client, f"/plans/{plan}", revision).json()["version"] == 2
    assert put(client, f"/plans/{plan}", initial, key).json() == saved.json()
    assert put(client, f"/plans/{plan}", revision, key).json()["detail"]["code"] == "JOURNAL_REQUEST_CONFLICT"
    assert put(client, f"/plans/{plan}", revision).status_code == 409
    assert case(client, id)["plan"]["content"]["entry"] == initial["entry"]

    note = {"kind": "OPEN", "trading_day": DAY, "occurred_at": "2026-11-27T21:30:00+08:00",
            "price": "3000.0200", "quantity": 2, "note": "手工补记"}
    event_id = uuid4()
    put_response = put(client, f"/cases/{id}/events/{event_id}", note)
    assert put_response.status_code == 200, put_response.json()
    row = case(client, id)["timeline"][0]
    assert row["trading_day"] == DAY and row["occurred_at"].startswith("2026-11-27T13:30")
    assert row["manual"]["price"] == "3000.0200" and row["recorded_at"] != row["occurred_at"]

    review = {"expected_version": 1, "title": "案例", "closed": True,
              "review": {"dimensions": {"entry": {"rating": "MISSED", "tags": ["提前入场"], "note": "没等回抽"}},
                         "next_action": "等回抽之后再开"}}
    assert put(client, f"/cases/{id}", review, Origin="https://outside.invalid").status_code == 403
    assert put(client, f"/cases/{id}", review, Origin="http://outside.invalid", Host="outside.invalid").status_code == 403
    assert put(client, f"/cases/{id}", review).status_code == 200
    assert put(client, f"/cases/{id}", review).status_code == 409
    filtered = client.get(BASE, params={"period": "week", "anchor": DAY, "tag": "提前入场", "product": "RB"})
    assert filtered.status_code == 200, filtered.json()
    assert [row["id"] for row in filtered.json()["cases"]] == [id]

    summary = {"expected_version": 0, "missed": "没有等到完整回抽", "case_ids": [id]}
    assert put(client, f"/summaries/week/{DAY}", summary).status_code == 200
    assert put(client, "/summaries/day/2026-12-01", summary | {"case_ids": []}).status_code == 200
    assert put(client, "/summaries/day/2026-12-01", summary | {"expected_version": 1}).status_code == 409
    assert client.get(BASE, params={"anchor": "2026-12-01"}).json()["summary"]["content"]["missed"] == summary["missed"]


@pytest.mark.isolated_postgresql
def test_overview_matches_source_and_scope_before_pagination(client, owner):
    engine, schema = owner
    at = datetime(2026, 11, 30, 1, tzinfo=UTC)
    # The oldest matching case began last month with an active fill on DAY.
    rows = [dict(id=uuid4(), event=uuid4(), day=DAY if i else "2026-10-30", at=at + timedelta(seconds=i),
                 source="SUBING_PAPER" if i < 101 else "SIMNOW", scope="target" if i < 51 or i == 101 else "other",
                 native_id=str(i), trade_day=DAY) for i in range(102)]
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        conn.execute(text("""
            INSERT INTO trade_journal_cases (id, trading_day, product, contract, direction, title, recorded_at)
            VALUES (:id, :day, 'RB', 'RB2701', 'LONG', '复盘', :at)
        """), rows)
        conn.execute(text("""
            INSERT INTO trade_journal_events (id, case_id, kind, trading_day, occurred_at, source, scope, native_id)
            VALUES (:event, :id, 'FILL', :trade_day, :at, :source, :scope, :native_id)
        """), rows)
    params = {"anchor": DAY, "source": "SUBING_PAPER", "scope": "target"}
    assert client.get(BASE, params={"anchor": DAY, "scope": "target"}).status_code == 422
    assert client.get(BASE, params=params | {"source": "MANUAL"}).status_code == 422
    first = client.get(BASE, params={"anchor": DAY}).json()
    assert first["cases"][0]["id"] == str(rows[-1]["id"])
    by_source = client.get(BASE, params={"anchor": DAY, "source": "SUBING_PAPER"}).json()
    assert [row["id"] for row in by_source["cases"]] == [str(row["id"]) for row in rows[100:50:-1]]
    filtered = client.get(BASE, params=params).json()
    assert [row["id"] for row in filtered["cases"]] == [str(row["id"]) for row in rows[50:0:-1]]
    assert filtered["next_offset"] == 50
    last = client.get(BASE, params=params | {"offset": 50}).json()
    assert [row["id"] for row in last["cases"]] == [str(rows[0]["id"])]
    assert last["next_offset"] is None


@pytest.mark.isolated_postgresql
def test_concurrent_claim_correction_and_source_failure(client, monkeypatch, tmp_path):
    from app.backtest_center.store import RunStore

    client.app.state.backtest_store = RunStore(tmp_path / "comparisons.db")
    first, second = create(client), create(client)
    gate = Barrier(2)
    rows = [
        {"native_id": "shared", "contract": "RB2701", "direction": "LONG", "occurred_at": "2026-11-27T21:01:00+08:00", "action": "OPEN"},
        {"native_id": "short", "contract": "RB2701", "direction": "SHORT", "occurred_at": "2026-11-27T21:02:00+08:00", "action": "OPEN"},
        {"native_id": "other", "contract": "JM2701", "direction": "LONG", "occurred_at": "2026-11-27T21:02:00+08:00", "action": "OPEN"},
        {"native_id": "same", "contract": "RB2701", "direction": "LONG", "occurred_at": "2026-11-27T21:03:00+08:00", "action": "CLOSE"},
    ]

    def resolve(_request, key, _contract):
        if key.native_id == "shared" and gate is not None:
            gate.wait(timeout=5)
        return next(row for row in rows if row["native_id"] == key.native_id)

    def read(_request, source, day, scope, **options):
        return {"status": "UNAVAILABLE", "scope": scope, "items": [], "has_more": False}

    monkeypatch.setattr(trade_journal, "resolve", resolve)
    monkeypatch.setattr(trade_journal, "read_evidence", read)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda case_id: link(client, case_id, "shared"), [first, second]))
    gate = None
    assert sorted(row.status_code for row in results) == [200, 409]
    winner, next_case = (first, second) if results[0].status_code == 200 else (second, first)
    detail = case(client, winner)
    fill = detail["timeline"][0]
    assert fill["evidence_status"] == "UNAVAILABLE"
    assert link(client, winner, "short").json()["detail"]["code"] == "JOURNAL_FILL_SCOPE_CONFLICT"
    assert link(client, winner, "other").json()["detail"]["code"] == "JOURNAL_FILL_SCOPE_CONFLICT"
    assert link(client, winner, "same", scope="different").json()["detail"]["code"] == "JOURNAL_FILL_ACCOUNT_CONFLICT"
    assert link(client, winner, "same", source="SUBING_PAPER").status_code == 409
    assert link(client, winner, "same", source="RQALPHA_BACKTEST").status_code == 200
    params = dict(run_id="demo", trade_id="same", contract="RB2701", trading_day=DAY)
    linked = client.get(BASE + "/comparisons", params=params)
    assert linked.status_code == 200 and [item["id"] for item in linked.json()["items"]] == [winner]
    for other in ({"run_id": "different"}, {"trade_id": "shared"}, {"contract": "JM2701"}, {"trading_day": "2026-12-01"}):
        assert client.get(BASE + "/comparisons", params=params | other).json()["items"] == []
    comparison = next(row for row in case(client, winner)["timeline"] if row["kind"] == "COMPARISON")
    assert put(client, f"/cases/{winner}/events/{comparison['id']}/removal", {"reason": "撤销对照"}).status_code == 200
    assert client.get(BASE + "/comparisons", params=params).json()["items"] == []
    assert put(client, f"/cases/{winner}/events/{fill['id']}/removal", {"reason": "误关联"}).status_code == 200
    assert case(client, winner)["timeline"][0]["removal_reason"] == "误关联"
    assert link(client, next_case, "shared").status_code == 200


def test_source_status_without_account_setup(monkeypatch):
    monkeypatch.delenv("GUIYI_SIMULATION_READER_DSN", raising=False)
    app = FastAPI()
    app.include_router(trade_journal.router)
    with TestClient(app) as client:
        result = client.get(BASE + "/evidence", params={"source": "SIMNOW", "trading_day": DAY})
    assert result.json()["status"] == "NOT_CONFIGURED"


def test_backtest_owned_read_uses_native_trading_day_and_keeps_immutable_records(tmp_path):
    from app.backtest_center.store import RunStore, read_published_runs, read_published_trades
    import json

    path = tmp_path / "test.sqlite"
    store = RunStore(path)
    with store.connection(write=True) as db:
        db.execute("""
            INSERT INTO bt_runs (run_id, request_key, request_digest, created_at, updated_at, status, phase, config, report)
            VALUES ('run-x', 'req-x', 'digest', '2026-11-30', '2026-11-30', 'SUCCEEDED', 'done',
            '{"contract":"RB2701","strategy_id":"example","start":"2026-11-30","end":"2026-12-01"}', ?)
        """, (json.dumps({"native_fills": [{"native_trade_id": "fill-x", "trading_day": DAY}]}),))
        db.execute("INSERT INTO bt_rows VALUES ('run-x','trades',1,'fill-x',?)",
                   (json.dumps({"trade_id": "fill-x", "entry_at": "2026-11-27T21:00:00+08:00"}),))
    before = path.read_bytes()
    assert read_published_trades(path, "run-x", date.fromisoformat(DAY), "fill-x")[0]["trade_id"] == "fill-x"
    assert read_published_trades(path, "run-x", date(2026, 11, 27), "fill-x") == []
    assert read_published_runs(path, date.fromisoformat(DAY), "RB2701") == [("run-x", "example")]
    assert read_published_runs(path, date.fromisoformat(DAY), "RB2702") == []
    assert path.read_bytes() == before


@pytest.mark.isolated_postgresql
def test_linking_manual_close_requires_close_evidence_and_counts_activity_day(client, monkeypatch):
    id = create(client)
    operation = uuid4()
    next_day = "2026-12-01"
    manual = {"kind": "CLOSE", "trading_day": next_day, "occurred_at": "2026-11-30T21:12:00+08:00",
              "note": "减仓后平仓"}
    assert put(client, f"/cases/{id}/events/{operation}", manual).status_code == 200

    def resolve(_request, key, _contract):
        return {"contract": "RB2701", "direction": "LONG", "occurred_at": manual["occurred_at"],
                "action": key.native_id}

    monkeypatch.setattr(trade_journal, "resolve", resolve)
    assert link(client, id, "OPEN", trading_day=next_day, replaces_manual=str(operation)).status_code == 409
    assert link(client, id, "CLOSE", trading_day=next_day, replaces_manual=str(operation)).status_code == 200
    filtered = client.get(BASE, params={"anchor": next_day})
    assert [row["id"] for row in filtered.json()["cases"]] == [id]
    assert put(client, f"/summaries/day/{next_day}", {"expected_version": 0, "case_ids": [id]}).status_code == 200


def test_corrupt_evidence_returns_source_status(monkeypatch):
    from app.trade_journal import sources

    monkeypatch.setenv("GUIYI_SIMULATION_READER_DSN", "unreachable://source")
    malformed = {"id": "bad", "contract": "RB2701", "occurred_at": "2026-11-27T21:01:00+08:00",
                 "direction": "LONG", "offset": "OPEN", "quantity": 1, "price": "bad"}
    monkeypatch.setattr(sources, "read_committed_fills", lambda *_: (["demo"], True, [malformed]))
    app = FastAPI()
    app.include_router(trade_journal.router)
    with TestClient(app) as client:
        params = {"source": "SIMNOW", "trading_day": DAY, "scope": "demo"}
        assert client.get(BASE + "/evidence", params=params).json()["status"] == "UNAVAILABLE"
        malformed.pop("price")
        assert client.get(BASE + "/evidence", params=params).json()["status"] == "UNAVAILABLE"
        malformed.update(price="3100", contract=None)
        assert client.get(BASE + "/evidence", params=params).json()["status"] == "UNAVAILABLE"


def test_retired_tq_archive_reuses_verified_close_today(monkeypatch, tmp_path):
    from datetime import datetime
    from decimal import Decimal
    import json
    import sqlite3
    from types import SimpleNamespace

    from guiyi_quant.tq_simulation.journal import digest
    from app.trade_journal import sources

    account = "a" * 64
    filled_at = datetime.fromisoformat("2026-11-27T13:10:00+00:00")
    # Compute the timestamp from the exact recorded instant.
    ts_ns = int(filled_at.timestamp()) * 1_000_000_000
    trade = {"trade_id": "native-fill", "order_id": "native-order", "exchange_id": "SHFE", "instrument_id": "rb2701",
             "trade_date_time": ts_ns, "direction": "SELL", "offset": "CLOSETODAY", "price": "3110"}
    payload = {"account_id": account, "trading_day": "20261130", "trades": [trade]}
    snapshot_id = digest(payload)
    snapshot = payload | {"snapshot_id": snapshot_id, "observed_at": "2026-11-27T13:12:00+00:00"}
    archive = tmp_path.resolve()
    for file_name in ("account.sqlite", "dispatch.sqlite"):
        path = archive / file_name
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE identity(account,profile)")
            db.execute("INSERT INTO identity VALUES (?, 'TQKQ:htdy_tqkq_v1')", (account,))
            db.execute("CREATE TABLE events(kind,payload)")
            db.execute("INSERT INTO events VALUES ('snapshot',?)", (json.dumps(snapshot),))
        path.chmod(0o600)
    state = SimpleNamespace(account_id=account, unresolved_fill_ids=(), orders=[
        SimpleNamespace(order_id="order", side="SELL", offset="CLOSE")], fills=[
        sources.TqKqFill("fill", "order", account, "RB2701", filled_at, filled_at, Decimal("3110"), None, 1,
                         "native-fill", "native-order", snapshot_id),
    ])
    monkeypatch.setattr(sources.LocalStore, "inspect_tip", lambda _path: state)
    monkeypatch.setenv("GUIYI_TRADE_JOURNAL_TQKQ_ARCHIVE", str(archive))
    before = (archive / "dispatch.sqlite").read_bytes()
    result = sources.read_evidence(None, "TQKQ_HISTORY", date.fromisoformat(DAY), account, native_id="fill")
    assert result["status"] == "AVAILABLE"
    assert (result["items"][0]["action"], result["items"][0]["direction"]) == ("CLOSETODAY", "LONG")
    assert (archive / "dispatch.sqlite").read_bytes() == before


@pytest.mark.isolated_postgresql
def test_subing_source_reads_exact_retained_paper_run(owner, client, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy import create_engine
    from app.api import subing_portfolio
    from app.subing_model.store import runs
    from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS, PORTFOLIO_PRODUCTS, portfolio_policy

    engine, schema = owner
    policy = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
    kind = subing_portfolio.KIND
    fill = {"fill_id": "exact-fill", "trading_day": DAY, "contract": "RB2701", "action": "OPEN",
            "side": "LONG", "fill_at": "2026-11-27T21:10:00+08:00", "quantity": 1, "price": "3000", "fee": "3"}
    other = dict(fill, contract="RB2705", trading_day="2026-12-01")
    invalid = {
        "duplicate": other,
        "missing": {key: value for key, value in other.items() if key != "fill_id"},
        "blank": dict(other, fill_id=" "),
        "contract": dict(other, fill_id="second", contract="RB2709"),
        "day": dict(other, fill_id="second", trading_day="2026-11-27"),
    }
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        runs.create(conn)
        for run_id, run_policy in (("paper-run", policy), ("legacy", portfolio_policy(PORTFOLIO_PRODUCTS))):
            conn.execute(runs.insert().values(
                run_id=run_id, sequence=12, identity={"kind": kind, "policy": run_policy}, tail_hash="a" * 64,
                state={"kind": kind, "sequence": 12, "result": {"policy": run_policy, "daily": {DAY: {}},
                       "accounts": {"RB2701": {"fills": [fill]}}}},
            ))
        for name, bad_fill in invalid.items():
            result = dict(policy=policy, daily={DAY: {}, "2026-12-01": {}},
                          accounts={"RB2701": {"fills": [fill]}, "RB2705": {"fills": [bad_fill]}})
            conn.execute(runs.insert().values(
                run_id=name, sequence=12, identity={"kind": kind, "policy": policy}, tail_hash="a" * 64,
                state=dict(kind=kind, sequence=12, result=result),
            ))

    def readonly_store(_):
        return SimpleNamespace(engine=create_engine(engine.url, connect_args={"options": f"-c search_path={schema}"}))

    monkeypatch.setattr(subing_portfolio, "ModelStore", readonly_store)
    monkeypatch.setattr(subing_portfolio, "read_private_settings_content", lambda _: b"fixture")
    monkeypatch.setattr(subing_portfolio, "read_registration", lambda _: pytest.fail("Exact Run should not read active pointer"))
    assert subing_portfolio.read_committed_fills(date.fromisoformat(DAY), "RB2701", "paper-run", "exact-fill") == (
        "paper-run", True, [fill],
    )
    assert subing_portfolio.read_committed_fills(date.fromisoformat(DAY), "JM2701", "paper-run", None) == (
        "paper-run", True, [],
    )
    assert subing_portfolio.read_committed_fills(date.fromisoformat(DAY), "RB2701", "legacy", "exact-fill") == (
        "legacy", True, [fill],
    )
    target = create(client)
    for name in invalid:
        with pytest.raises(ValueError, match="PORTFOLIO_FILL"):
            subing_portfolio.read_execution_days(DAY, DAY, name)
        with pytest.raises(ValueError, match="PORTFOLIO_FILL"):
            subing_portfolio.read_committed_fills(date.fromisoformat(DAY), "RB2701", name, "exact-fill")
        rejected = link(client, target, "exact-fill", source="SUBING_PAPER", scope=name)
        assert rejected.status_code == 503 and rejected.json()["detail"]["code"] == "JOURNAL_SOURCE_UNAVAILABLE"
    assert case(client, target)["timeline"] == []
    monkeypatch.setattr(subing_portfolio, "read_registration", lambda _: {"run_id": "legacy"})
    with pytest.raises(ValueError, match="PORTFOLIO_ACTIVE_SCOPE_UNVERIFIED"):
        subing_portfolio.read_execution_days(DAY, DAY, None)


def _observation_png(color):
    import struct
    import zlib

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" + color)) + chunk(b"IEND", b""))


def _observation():
    import base64

    stamp = "2026-11-30T01:31:00Z"
    pane = {
        "id": "main", "frequency": "1m", "series_kind": "actual_dominant", "physical_contract": "RB2701",
        "source": {"kind": "historical", "dataset_revision": "fixture-A", "completed_at": stamp},
        "window": {"from": stamp, "to": stamp}, "ranges": {"logical": [0, 8]},
        "indicators": [{"id": "MA", "version": "1", "cutoff": stamp, "source": {"kind": "frontend"},
                        "parameters": {"period": 5}}],
        "drawings": [{"kind": "line", "points": [[stamp, "3000"]]}],
    }
    return {
        "note": "观察回抽", "trading_day": DAY,
        "image": base64.b64encode(_observation_png(b"\x01\x02\x03\xff")).decode(),
        "snapshot": {"schema_version": 1, "captured_at": stamp, "product": "RB", "physical_contract": "RB2701",
                     "active_pane": "main", "layout": "two", "panes": [pane, pane | {"id": "higher", "frequency": "1d"}]},
    }


def test_observation_input_requires_complete_original_and_coherent_panes():
    import base64
    import json

    from app.trade_journal.observations import decode_capture
    from app.trade_journal.store import JournalError

    data = _observation()
    capture, png = decode_capture(json.dumps(data).encode())
    assert capture.snapshot.panes[1].frequency == "1d" and png == base64.b64decode(data["image"])
    for invalid in [
        data | {"image": base64.b64encode(png[:-12]).decode()},
        data | {"image": base64.b64encode(png + b"trailing").decode()},
        data | {"note": "   "}, data | {"snapshot": data["snapshot"] | {"physical_contract": "RB2702"}},
        data | {"snapshot": data["snapshot"] | {"panes": [data["snapshot"]["panes"][0]] * 2}},
        data | {"snapshot": data["snapshot"] | {"product": "CU"}},
        data | {"direction": "LONG"},
    ]:
        with pytest.raises(JournalError, match="JOURNAL_OBSERVATION_INVALID"):
            decode_capture(json.dumps(invalid).encode())


@pytest.mark.isolated_postgresql
def test_independent_chart_capture_image_atomicity_retry_and_review(client, owner):
    import base64

    from app.trade_journal.observations import BODY_LIMIT

    engine, schema = owner
    path = API_ROOT / "alembic/versions/20261128_0059_trade_journal_observations.py"
    spec = importlib.util.spec_from_file_location("chart_observation_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.downgrade()
            migration.upgrade()

            decision_spec = importlib.util.spec_from_file_location("decisions", API_ROOT / "alembic/versions/20261202_0061_observation_decisions.py")
            decision_migration = importlib.util.module_from_spec(decision_spec)
            decision_spec.loader.exec_module(decision_migration)
            decision_migration.upgrade()

    data = _observation()
    observation_id, key = uuid4(), uuid4()
    route = f"/observations/{observation_id}"
    assert put(client, route, data, key, Origin="https://outside.invalid").status_code == 403
    assert put(client, route, data, key, **{"content-length": str(BODY_LIMIT + 1)}).status_code == 413
    assert put(client, route, data | {"image": "bad_image"}, key).status_code == 422
    assert client.get(BASE + route).status_code == 404
    assert client.get(BASE + route + "/image").status_code == 404

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: put(client, route, data, key), range(2)))
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["id"] == str(observation_id)

    other_png = base64.b64encode(_observation_png(b"\x04\x05\x06\xff")).decode()
    assert put(client, route, data | {"image": other_png}, key).status_code == 409
    assert put(client, route, data | {"note": "changed"}, key).status_code == 409
    assert put(client, route, data).status_code == 409
    detail = client.get(BASE + route).json()["observation"]
    assert detail["snapshot"] == data["snapshot"] and detail["note"] == data["note"]
    assert "image" not in detail
    original = client.get(BASE + route + "/image")
    assert original.content == base64.b64decode(data["image"])
    assert original.headers["content-type"] == "image/png"
    assert original.headers["x-content-type-options"] == "nosniff"
    for period in ("day", "week"):
        rows = client.get(BASE + "/observations", params={"anchor": DAY, "period": period}).json()["items"]
        assert [(r["id"], r["physical_contract"], r["frequency"]) for r in rows] == [(str(observation_id), "RB2701", "1m")]
        assert "snapshot" not in rows[0] and "image" not in rows[0]
    for product, expected in [("RB", [str(observation_id)]), ("CU", [])]:
        scoped = client.get(BASE + "/observations", params={"anchor": DAY, "product": product})
        assert scoped.status_code == 200
        assert [item["id"] for item in scoped.json()["items"]] == expected
    assert client.get(BASE + "/observations", params={"anchor": "2026-12-01"}).json()["items"] == []
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        assert conn.scalar(text("SELECT count(*) FROM trade_journal_cases")) == 0
        assert conn.scalar(text("SELECT count(*) FROM trade_journal_mutations")) == 1
        with Operations.context(MigrationContext.configure(conn)):
            decision_migration.downgrade()
        with Operations.context(MigrationContext.configure(conn)), pytest.raises(DBAPIError, match="NOT_EMPTY"), conn.begin_nested():
            migration.downgrade()


@pytest.mark.isolated_postgresql
def test_chart_observation_link_existing_plan_version_and_same_contract_case(client, owner):
    engine, schema = owner
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        with Operations.context(MigrationContext.configure(conn)):
            for name in ("20261128_0059_trade_journal_observations", "20261128_0060_trade_journal_observation_links"):
                spec = importlib.util.spec_from_file_location(name, API_ROOT / f"alembic/versions/{name}.py")
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                migration.upgrade()
            migration.downgrade()
            migration.upgrade()

    note_id = str(uuid4())
    path = f"/observations/{note_id}"
    frozen = _observation()
    assert put(client, path, frozen).status_code == 200
    original = client.get(BASE+path).json()
    case_id, wrong_case = create(client), create(client, contract="RB2705")
    plan_id, other_id = str(uuid4()), str(uuid4())
    plan = {"title": "周五收盘计划", "expected_version": 0, "trading_day": "2026-11-27", "product": "RB",
            "entry": "等待回抽", "direction": "WATCH"}
    assert put(client, f"/plans/{plan_id}", plan).status_code == 200
    assert put(client, f"/plans/{plan_id}", plan | {"expected_version":1, "entry":"追踪修订"}).status_code == 200
    assert put(client, f"/plans/{other_id}", plan | {"product": "CU"}).status_code == 200
    plans = client.get(BASE+path+"/link-candidates", params={"kind":"plan","q":"收盘"}).json()["items"]
    assert [(p["target_id"],p["version"]) for p in plans] == [(plan_id,2),(plan_id,1)]
    cases = client.get(BASE+path+"/link-candidates", params={"kind":"case"}).json()["items"]
    assert [c["target_id"] for c in cases] == [case_id]
    link_path = path+"/links"
    plan_link = {"kind":"plan","target_id":plan_id,"version":1}
    case_link = {"kind":"case","target_id":case_id}
    assert put(client,link_path,plan_link | {"target_id":other_id}).status_code == 409
    assert put(client,link_path,case_link | {"target_id":wrong_case}).status_code == 409
    assert put(client,link_path,plan_link | {"version":3}).status_code == 404
    assert put(client,link_path,case_link | {"target_id":str(uuid4())}).status_code == 404
    assert put(client,link_path,case_link | {"version":1}).status_code == 422
    assert put(client,link_path,plan_link,Origin="https://outside.invalid").status_code == 403
    key=uuid4()
    for repeated in (key,key,uuid4()):
        assert put(client,link_path,plan_link,repeated).status_code == 200
    assert put(client,link_path,case_link,key).status_code == 409
    assert put(client,link_path,case_link).status_code == 200
    targets=client.get(BASE+link_path).json()["items"]
    assert len(targets)==2 and next(t for t in targets if t["kind"]=="plan")["plan"]["entry"]=="等待回抽"
    for target in (plan_link,case_link):
        assert [n["id"] for n in client.get(BASE+"/observation-links",params=target).json()["items"]]==[note_id]
    assert not client.get(BASE+"/observation-links",params=plan_link | {"version":2}).json()["items"]
    assert client.get(BASE+path).json()==original
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        with Operations.context(MigrationContext.configure(conn)):
            version = "20261202_0061_observation_decisions"
            spec = importlib.util.spec_from_file_location(version, API_ROOT / f"alembic/versions/{version}.py")
            decisions = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(decisions)
            decisions.upgrade()
    decision_path = path + "/decisions"
    for kind in ("WAIT", "PASS", "COMMENT"):
        request_id = uuid4()
        body = {"kind":kind, "reason":"按计划观察", "trading_day":DAY}
        if kind == "COMMENT":
            body["occurred_at"] = "2026-11-30T09:00:00+08:00"
        url = f"{decision_path}/{request_id}"
        first = put(client, url, body, request_id)
        assert first.status_code == 200 and put(client, url, body, request_id).json() == first.json()
        assert put(client, url, body | {"reason":"变更"}, request_id).status_code == 409
    records = client.get(BASE + decision_path).json()["items"]
    assert [r["kind"] for r in records if not r["retrospective"]] == ["WAIT","PASS"]
    expected_plan = {"id": plan_id, "version": 1, "title": plan["title"]}
    assert all(r["plans"] == [expected_plan] for r in records if not r["retrospective"])
    comment = next(r for r in records if r["kind"] == "COMMENT")
    assert comment["retrospective"] and comment["plans"] == []
    assert client.get(BASE + path + "/image").content == __import__("base64").b64decode(frozen["image"])
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        assert conn.scalar(text("SELECT count(*) FROM trade_journal_events")) == 0
        with Operations.context(MigrationContext.configure(conn)), pytest.raises(DBAPIError, match="LINKS_NOT_EMPTY"), conn.begin_nested():
            migration.downgrade()


@pytest.mark.isolated_postgresql
def test_calendar_monthly_review_and_library_preserve_old_records(client, owner, monkeypatch):
    from app.api import subing_portfolio

    case_id = create(client)
    initial = {"expected_version": 0, "missed": "旧周复盘", "case_ids": [case_id]}
    assert put(client, "/summaries/week/2026-11-30", initial).status_code == 200
    engine, schema = owner
    path = API_ROOT / "alembic/versions/20261203_0062_trade_journal_review.py"
    spec = importlib.util.spec_from_file_location("journal_review", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        observation_path = API_ROOT / "alembic/versions/20261128_0059_trade_journal_observations.py"
        observation_spec = importlib.util.spec_from_file_location("journal_observations", observation_path)
        observations = importlib.util.module_from_spec(observation_spec)
        observation_spec.loader.exec_module(observations)
        migration.op = observations.op = Operations(MigrationContext.configure(conn))
        observations.upgrade()
        migration.upgrade()

    month = "2026-11-01"
    assert put(client, f"/summaries/month/{month}", initial | {"missed": "月复盘"}).status_code == 200
    assert client.get(BASE, params={"period": "month", "anchor": month}).json()["summary"]["content"]["missed"] == "月复盘"
    assert client.get(BASE, params={"period": "week", "anchor": DAY}).json()["summary"]["content"]["missed"] == "旧周复盘"
    assert put(client, "/summaries/month/2026-11-02", initial).status_code == 422

    origin = {"expected_version": 0, "kind": "RULE", "title": "回抽确认", "note": "先看收盘", "case_id": case_id}
    assert put(client, f"/library/{uuid4()}", origin).status_code == 200
    assert client.get(BASE + "/library").json()["entries"][0]["case_id"] == case_id

    fills = [{"fill_id": "unfiled-open", "action": "OPEN", "fee": "12"},
             {"fill_id": "unfiled-close", "action": "CLOSE", "fee": "12", "gross_realized": "720"}]
    monkeypatch.setattr(subing_portfolio, "read_execution_days", lambda *_: ("paper-run", {DAY: fills, "2026-11-27": []}))
    result = client.get(BASE + "/calendar", params={"month": month, "source": "SUBING_PAPER"})
    assert result.status_code == 200, result.text
    assert result.json()["days"][DAY] == {"status": "AVAILABLE", "fills": 2, "net": "696"}
    assert result.json()["days"]["2026-11-27"] == {"status": "OBSERVED_EMPTY", "fills": 0, "net": None}
    assert "2026-11-26" not in result.json()["days"]
    assert result.json()["cases"] == []
    fills[1]["fee"] = None
    result = client.get(BASE + "/calendar", params={"month": month, "source": "SUBING_PAPER"})
    assert result.json()["days"][DAY] == {"status": "PNL_UNAVAILABLE", "fills": 2, "net": None}


@pytest.mark.isolated_postgresql
def test_saved_backtest_links_disappear_when_strategy_retires(client, tmp_path):
    import json

    from app.backtest_center.store import RunStore
    from app.services.strategy_center.catalog import RETIRED_STRATEGIES

    store = client.app.state.backtest_store = RunStore(tmp_path / "runs.db")
    run = store.submit("backtest", {
        "product": "rb", "contract": "RB2701", "warmup_start": "2026-11-01", "start": DAY, "end": DAY,
    })["run_id"]
    store.claim()
    store.admit(run, {})
    trade = {"trade_id": "t1", "direction": "LONG", "status": "OPEN", "entry_price": "3000",
             "entry_at": "2026-11-30T09:11:00+08:00", "contract": "RB2701", "quantity": 1}
    fill = {"native_trade_id": "t1", "contract": "RB2701", "trading_day": DAY, "modeled_fill_at": trade["entry_at"]}
    store.publish(run, {"report": {"native_fills": [fill]}, "trades": [trade], "summary": {}})
    case_id = create(client)
    assert link(client, case_id, "t1", scope=run, source="RQALPHA_BACKTEST").status_code == 200
    params = dict(run_id=run, trade_id="t1", contract="RB2701", trading_day=DAY)
    assert client.get(BASE + "/comparisons", params=params).json()["items"]
    assert case(client, case_id)["timeline"][0]["evidence"]["price"] == "3000"
    config = dict(store.get(run)["config"], strategy_id=sorted(RETIRED_STRATEGIES)[0])
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_runs SET config=? WHERE run_id=?", (json.dumps(config), run))
    assert client.get(BASE + "/comparisons", params=params).json()["items"] == []
    assert case(client, case_id)["timeline"] == []
    assert link(client, case_id, "t1", scope=run, source="RQALPHA_BACKTEST").status_code == 404


@pytest.fixture
def four_book(tmp_path, monkeypatch):
    """Real disposable FOUR644 journal. Short entry and next-day physical roll exit."""
    from datetime import datetime, timedelta
    from decimal import Decimal as D
    import json
    import sqlite3

    from app.simulation_center import htdy_paper
    from app.simulation_center.htdy_forward_store import FOUR_PROFILE, books, stamp
    from guiyi_quant.htdy_paper import FOUR, ExecutionMinute, Observation
    from guiyi_quant.htdy_paper.journal import canonical
    from guiyi_quant.htdy_paper.session import Terms, ROLL_SOURCE
    from guiyi_quant.paper import FeeSchedule

    monkeypatch.setattr(htdy_paper, "runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(htdy_paper, "PAGE_SIZE", 1)
    root = tmp_path / "htdy-four-forward" / "accounts"
    root.mkdir(mode=0o700, parents=True)
    first = datetime.fromisoformat("2026-11-27T21:00:00+08:00")
    second = datetime.fromisoformat("2026-11-30T21:00:00+08:00")
    profile = dict(id="b" * 32, revision="a" * 40, policy=FOUR_PROFILE,
                   activated=stamp(first - timedelta(minutes=10)))
    path = root / "profile.json"
    path.write_text(canonical(profile))
    path.chmod(0o600)
    book = books(root, profile)[FOUR]
    book.initialize()
    fees = FeeSchedule(D(0), D(3), D(0), D(4), D(0), D(5), "fees")
    signals = root / "signals.sqlite"
    with sqlite3.connect(signals) as db:
        db.executescript("""
            CREATE TABLE metadata(profile);
            CREATE TABLE days(day, scope, settled, qualified, issues);
            CREATE TABLE bars(day, symbol, period, source, endpoint, price);
        """)
        db.execute("INSERT INTO metadata VALUES (?)", (canonical(profile),))
        for t, name, price in [(first, DAY, D(20000)), (second, "2026-12-01", D(19980))]:
            day, rolling = date.fromisoformat(name), t == second
            source = ROLL_SOURCE + "1" * 64 if rolling else "minute:entry"
            now, end = t + timedelta(seconds=2), t + timedelta(minutes=2)
            terms = Terms("OI2701", day, t, ROLL_SOURCE + "2" * 64 if rolling else "terms",
                          1, 10, D(5), D(5), D(".1"), D(18000), D(23000), fees)
            if rolling:
                book.commit("roll", "roll_close", now=now, terms=terms, successor="OI2705", expected_end=end)
            else:
                signal = Observation(FOUR, "signal:open", "3" * 64, "OI2701", "60m", day, t, now, now, ("sell",))
                book.commit("plan", "plan", now=now, terms=terms, expected_end=end,
                            signal=signal, opening_quote=(t, price, "quote"))
                db.execute("INSERT INTO bars VALUES (?, 'oi', '1m', ?, ?, ?)", (name, source, stamp(end), str(price)))
            bar = ExecutionMinute("OI2701", day, end, end + timedelta(seconds=1), price, price - 5, price + 5,
                                  D(20), terms.limit_down, terms.limit_up, terms.tick, 1, terms.multiplier,
                                  True, source, terms.source_id)
            book.commit(name, "execute", bar=bar)
            if not rolling:
                book.commit("settle", "mark", day=day, at=t + timedelta(hours=18),
                            marks={"OI2701": (D(19990), D(".1"))}, source_id="settle", settlement=True)
            scope = dict(contracts={"oi": "OI2705" if rolling else "OI2701"}, sessions={"oi": [stamp(end)]})
            db.execute("INSERT INTO days VALUES (?,?,?,0,'[]')", (name, json.dumps(scope), int(not rolling)))
    signals.chmod(0o600)
    return root, profile["id"]


def test_four_native_projection_is_readonly_and_checks_earlier_sources(four_book):
    import sqlite3

    from app.simulation_center import htdy_paper
    from app.trade_journal.sources import read_evidence

    root, run_id = four_book
    files = {p: p.read_bytes() for p in root.iterdir()}
    account = htdy_paper.read_paper("FOUR644")
    assert account["day_net"] == "21" and account["metrics"]["net"] == "43"
    assert account["fill_count"] == 2 and len(account["fills"]) == 1
    assert account["fills"][0]["role"] == "ROLL_CLOSE"
    assert account["fills"][0]["signal"] is None
    view = read_evidence(None, "HTDY_LOCAL_PAPER", date.fromisoformat(DAY), run_id, contract="OI2701", native_id="2")
    assert view["status"] == "AVAILABLE"
    item = view["items"][0]
    assert (item["signal"], item["direction"], item["action"]) == ("signal:open", "SHORT", "OPEN")
    assert (item["fee"], item["commission"], item["execution_cost"]) == ("28", "3", "25")
    assert files == {p: p.read_bytes() for p in root.iterdir()}
    with sqlite3.connect(root / "signals.sqlite") as db:
        db.execute("UPDATE bars SET source='unbound'")
    view = read_evidence(None, "HTDY_LOCAL_PAPER", date(2026, 12, 1), run_id, contract="OI2701", native_id="5")
    assert view["status"] == "UNAVAILABLE" and not view["items"]


@pytest.mark.isolated_postgresql
def test_four_pending_calendar_roll_link_and_cross_month_matching(client, four_book, monkeypatch):
    from guiyi_quant.htdy_paper.local import LocalPaper

    root, run_id = four_book
    source, exit_day = "HTDY_LOCAL_PAPER", "2026-12-01"
    queries = dict(source=source, scope=run_id)
    before = {p: p.read_bytes() for p in root.iterdir()}
    summary = client.get(BASE + "/pending", params={"source": source, "limit": 1}).json()
    assert summary["scope"] == run_id and summary["total"] == summary["matched_total"] == 2
    assert summary["next_offset"] == 1
    close = summary["items"][0]
    assert (close["native_id"], close["contract"], close["direction"], close["action"]) == (
        "5", "OI2701", "SHORT", "CLOSE")
    assert close["trading_day"] == exit_day and close["case_id"] is None and close["gross_realized"] is None
    assert close["occurred_at"].startswith("2026-11-30")
    assert client.get(BASE + "/pending", params={"source": source, "offset": 1}).json()["items"][0]["native_id"] == "2"
    assert client.get(BASE + "/pending", params={"source": source, "day": "2026-11-27"}).json()["total"] is None
    for wrong in ("demo", "A", "f" * 32):
        response = client.get(BASE + "/fills", params=dict(day=DAY, source=source, scope=wrong)).json()
        assert response["status"] == "NO_EVIDENCE" and not response["items"]
    field = dict(product="OI", contract="OI2701", direction="SHORT")
    owner = create(client, **field)
    wrong_side = create(client, **dict(field, direction="LONG"))
    successor = create(client, **dict(field, contract="OI2705"))
    create(client, trading_day="2026-12-02", **field)
    assert link(client, owner, " 2", **queries).status_code == 422
    assert link(client, owner, "2", source=source, scope="f" * 32).status_code == 404
    for bad_id in ("0", "1", "02", "-2", "5"):
        assert link(client, owner, bad_id, **queries).status_code == 404
    assert link(client, wrong_side, "2", **queries).status_code == 409
    assert link(client, successor, "5", trading_day=exit_day, **queries).status_code == 404
    assert link(client, owner, "2", **queries).status_code == 200
    offers = client.get(BASE + "/fills", params=dict(day=exit_day, native_id="5", **queries)).json()
    assert [row["id"] for row in offers["matching_cases"]] == [owner]
    assert link(client, owner, "5", trading_day=exit_day, **queries).status_code == 200
    assert link(client, owner, "5", trading_day=exit_day, **queries).status_code == 409
    result = client.get(BASE + "/pending", params={"source": source}).json()
    assert result["status"] == "VERIFIED_EMPTY" and result["matched_total"] == 2 and result["total"] == 0
    result = client.get(BASE + "/calendar", params=dict(month="2026-12-01", **queries)).json()
    assert result["days"][exit_day] == dict(fills=1, net=None, status="PNL_UNAVAILABLE")
    assert [row["id"] for row in result["cases"]] == [owner]
    result = client.get(BASE, params=dict(source=source, anchor=exit_day, include_amounts=True)).json()
    assert result["cases"][0]["id"] == owner and result["cases"][0]["net"] is None

    calls, audit = [], LocalPaper.audit

    def counted(book):
        calls.append(book.path)
        return audit(book)

    monkeypatch.setattr(LocalPaper, "audit", counted)
    detail = case(client, owner)
    assert len(calls) == 1 and detail["linked_net"] is None
    assert [row["evidence"]["native_id"] for row in detail["timeline"]] == ["2", "5"]
    event = detail["timeline"][-1]
    assert put(client, f"/cases/{owner}/events/{event['id']}/removal", {"reason": "更正"}).status_code == 200
    pending = client.get(BASE + "/pending", params={"source": source}).json()
    assert pending["total"] == 1 and pending["items"] == [close]
    assert before == {p: p.read_bytes() for p in root.iterdir()}


@pytest.mark.isolated_postgresql
def test_pending_uses_current_scope_and_all_committed_days_before_paging(client, owner, monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from sqlalchemy import create_engine
    from app.api import subing_portfolio
    from app.subing_model.store import runs
    from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS, PORTFOLIO_PRODUCTS, portfolio_policy

    engine, schema = owner
    source = "SUBING_PAPER"
    binding = dict(run_id="current")
    start = datetime.fromisoformat("2026-11-27T21:00:00+08:00")
    fills = [dict(contract="RB2701", fill_id=f"r{i}", trading_day=DAY, decision_id=f"decision{i}",
                  fill_at=(start + timedelta(seconds=i)).isoformat(), action="OPEN", side="LONG",
                  fee="0.50", gross_realized="0", price="3050.0", quantity=1) for i in range(205)]
    closing = dict(fills[0], fill_id="close", action="CLOSE", trading_day="2026-12-01",
                   fill_at="2026-11-30T21:00:00+08:00", gross_realized="41.00")
    with engine.begin() as conn:
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        runs.create(conn)
        for name, products in (("current", EXPANDED_PORTFOLIO_PRODUCTS), ("old", PORTFOLIO_PRODUCTS)):
            policy = portfolio_policy(products)
            accounts = {"RB2701": dict(contract="RB2701", run_id=f"{name}:RB2701", fills=[*fills, closing])}
            result = dict(policy=policy, daily={DAY: {}, "2026-12-01": {}, "2026-12-02": {}},
                          accounts=accounts, auto_order=False)
            conn.execute(runs.insert().values(
                run_id=name, sequence=12, identity={"kind": subing_portfolio.KIND, "policy": policy},
                tail_hash="a" * 64, state=dict(kind=subing_portfolio.KIND, sequence=12, result=result),
            ))

    def readonly_store(_):
        return SimpleNamespace(engine=create_engine(engine.url, connect_args={"options": f"-c search_path={schema}"}))

    monkeypatch.setattr(subing_portfolio, "ModelStore", readonly_store)
    monkeypatch.setattr(subing_portfolio, "read_private_settings_content", lambda _: b"fixture")
    monkeypatch.setattr(subing_portfolio, "read_registration", lambda _: binding)

    def pending(**params):
        response = client.get(BASE + "/pending", params=dict(source=source, **params))
        assert response.status_code == 200, response.text
        return response.json()

    for bad in ({"source": "SIMNOW"}, {"source": source, "product": "rb"},
                {"source": source, "day": "2026-11-30T00:00:00"},
                {"source": source, "offset": -1}, {"source": source, "limit": 201}, {}):
        assert client.get(BASE + "/pending", params=bad).status_code == 422
    assert client.post(BASE + "/pending", params={"source": source}).status_code == 405
    page = pending()
    assert page["total"] == page["matched_total"] == 206 and page["next_offset"] == 50
    assert len(page["items"]) == 50 and page["items"][0]["native_id"] == "close"
    assert page["items"][1]["decision_id"] == "decision204"
    assert pending(product="RB", day=DAY)["total"] == 205
    assert pending(product="RB", offset=205, limit=1)["items"][0]["native_id"] == "r0"
    assert pending(day="2026-12-02")["status"] == "VERIFIED_EMPTY"
    assert pending(product="I")["matched_total"] == 0
    missing = pending(day="2026-11-27")
    assert missing["total"] is None and missing["matched_total"] is None and missing["status"] == "NO_EVIDENCE"
    old, current = create(client), create(client)
    assert link(client, old, "r0", source=source, scope="old").status_code == 200
    assert pending()["total"] == 206
    matching = client.get(BASE + "/fills", params=dict(day=DAY, source=source, native_id="r0")).json()
    assert len(matching["items"]) == 205 and [row["id"] for row in matching["matching_cases"]] == [current]
    assert link(client, current, "r0", source=source, scope="current").status_code == 200
    assert link(client, current, "close", source=source, scope="current", trading_day="2026-12-01").status_code == 200
    assert pending()["total"] == 204
    assert case(client, current)["linked_net"] == "40.00"
    results = client.get(BASE, params=dict(anchor=DAY, source=source, include_amounts=True)).json()
    assert {row["id"]: row["net"] for row in results["cases"]} == {old: "-0.50", current: "40.00"}
    binding["run_id"] = "old"
    assert pending()["status"] == "UNAVAILABLE" and pending()["total"] is None
    assert case(client, old)["linked_net"] == "-0.50"

    def failure(_):
        raise RuntimeError("private fixture exception")

    monkeypatch.setattr(subing_portfolio, "read_registration", failure)
    unavailable = pending()
    assert unavailable["status"] == "UNAVAILABLE" and unavailable["total"] is None
    assert "private fixture" not in str(unavailable)


@pytest.mark.isolated_postgresql
def test_unreviewed_includes_previous_month_until_all_dimensions_assessed(client):
    first = create(client, trading_day="2026-10-01")
    second = create(client, trading_day="2026-12-01")
    create(client)
    data = dict(title="跨月案例", closed=True, expected_version=1)
    assert put(client, f"/cases/{first}", data).status_code == 200
    partial = dict(dimensions={"entry": {"rating": "MISSED"}})
    assert put(client, f"/cases/{second}", dict(data, review=partial)).status_code == 200
    page = client.get(BASE + "/unreviewed", params={"limit": 1}).json()
    assert page["total"] == 2 and page["next_offset"] == 1 and page["items"][0]["id"] == second
    page = client.get(BASE + "/unreviewed", params=dict(offset=1, source="MANUAL", product="RB")).json()
    assert [row["id"] for row in page["items"]] == [first]
    assert client.get(BASE + "/unreviewed", params=dict(day="2026-12-01")).json()["total"] == 1
    assert client.get(BASE + "/unreviewed", params=dict(source="HTDY_LOCAL_PAPER")).json()["total"] == 0
    complete = dict(dimensions={name: {"rating": "MET"} for name in (
        "market", "entry", "management", "exit", "execution")})
    assert put(client, f"/cases/{first}", dict(data, expected_version=2, review=complete)).status_code == 200
    assert client.get(BASE + "/unreviewed").json()["total"] == 1
    last = client.get(BASE + "/unreviewed", params={"offset": 1}).json()
    assert last["total"] == 1 and last["items"] == [] and last["next_offset"] is None


def test_four_settlement_uses_preceding_equity_and_requires_an_observation(four_book):
    from datetime import datetime
    import sqlite3

    from app.simulation_center import htdy_paper
    from app.simulation_center.htdy_forward_store import books, identity

    root, run_id = four_book
    book = books(root, identity(root, four=True))["FOUR644"]
    book.commit("next-settle", "mark", day=date(2026, 12, 1),
                at=datetime.fromisoformat("2026-12-01T15:30:00+08:00"),
                marks={}, source_id="second-settlement", settlement=True)
    with sqlite3.connect(root / "signals.sqlite") as db:
        db.execute("UPDATE days SET settled=1 WHERE day='2026-12-01'")
    snapshot = htdy_paper.read_paper("FOUR644")
    assert snapshot["valuation"] == "SETTLEMENT" and snapshot["day_net"] == "21"
    with sqlite3.connect(root / "signals.sqlite") as db:
        db.execute("INSERT INTO days VALUES ('2026-12-02', '{}', 0, 0, '[]')")
    assert htdy_paper.read_paper("FOUR644")["day_net"] is None
    assert htdy_paper.read_execution_days("2026-12-02", "2026-12-02", run_id) == (run_id, {})


@pytest.mark.parametrize("signed, effect, side, action", [
    (2, "open", "LONG", "OPEN"), (-2, "close_today", "LONG", "CLOSETODAY"),
    (-2, "open", "SHORT", "OPEN"), (2, "close", "SHORT", "CLOSE"),
])
def test_four_cost_and_position_direction_follow_the_physical_leg(signed, effect, side, action):
    from app.trade_journal.review import summarize_fills
    from app.trade_journal.sources import _paper_row

    row = _paper_row("HTDY_LOCAL_PAPER", DAY, dict(
        contract="OI2701", sequence=1, signed_quantity=signed, trading_day=DAY,
        fill_at="2026-11-27T21:01:00+08:00", effect=effect, price="20000",
        commission="3.5", execution_cost="25", fee="28.5",
    ))
    assert (row["direction"], row["quantity"], row["action"]) == (side, 2, action)
    assert summarize_fills([row], "HTDY_LOCAL_PAPER")["net"] is None
    assert summarize_fills([dict(row, gross_realized="100")], "HTDY_LOCAL_PAPER")["net"] == "71.5"
