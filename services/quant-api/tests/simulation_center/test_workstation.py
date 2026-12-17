from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os

from fastapi import FastAPI
from fastapi.testclient import TestClient
import psycopg
import pytest

from app.api.simulation_center import router
from app.simulation_center.config import ObserverConfig, SIMNOW_FIRST_FRONT, read_config
from app.simulation_center.facts import normalize
from app.simulation_center.readback import ReadbackError
from app.simulation_center.store import Writer, _accounts, connect, read_workstation, register_account
from guiyi_quant.simnow_execution.credentials import Credentials, fingerprint_for
from test_facts import sample


def test_api_is_read_only_and_distinguishes_unconfigured(monkeypatch):
    monkeypatch.delenv("GUIYI_SIMULATION_READER_DSN", raising=False)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get("/api/v1/simulations")
        assert (response.status_code, response.json()["status"]) == (200, "NOT_CONFIGURED")
        assert response.json()["version"] == "0.1.16"
        assert response.json()["readback"] is None
        assert "daily_equity" not in response.json()
        assert client.get("/api/v1/simulations?days=5").json()["daily_equity"] == []
        assert client.get("/api/v1/simulations?days=10").status_code == 422
        assert client.get("/api/v1/simulations/fills/fixture/sample").status_code == 422
        assert client.post("/api/v1/simulations", json={}).status_code == 405
        assert client.get("/api/v1/simulations?account=../unsafe").status_code == 422
        assert client.get("/api/v1/simulations?before=2026-11-30:SHFE:1").status_code == 422


def config(alias, user):
    return ObserverConfig.from_dict({
        "alias": alias, "user": user, "password": "fixture-pass", "auth_code": "fixture-auth",
        "app_id": "fixture-app", "front": SIMNOW_FIRST_FRONT, "environment": "SIMNOW_FIRST",
        "deployment": {"strategy_id": "htdy_60m", "formula_version": "test-formula",
                       "profile_id": "test-profile", "risk_policy_version": "test-risk",
                       "instruments": ["SHFE:RB2701"]},
    })


def test_config_rejects_unknown_endpoint_and_hides_credentials():
    value = config("case-a", "INV")
    assert value.deployment.instruments == ("SHFE:RB2701",)
    assert "fixture-pass" not in repr(value)
    with pytest.raises(ValueError, match="SIMNOW_CONFIGURATION_INVALID"):
        ObserverConfig.from_dict({
            "alias": "case-a", "user": "INV", "password": "fixture-pass", "auth_code": "fixture-auth",
            "app_id": "fixture-app", "front": "tcp://127.0.0.1:10201", "environment": "SIMNOW_FIRST",
        })


def test_observer_reads_matching_first_account_from_keychain(tmp_path, monkeypatch):
    account = fingerprint_for("123456")
    config_file = tmp_path / "observer.json"
    metadata = {"alias": "simnow-first", "environment": "SIMNOW_FIRST", "account_id": account}
    config_file.write_text(json.dumps(metadata))
    config_file.chmod(0o600)
    requested = []

    class LocalStore:
        def load(self, fingerprint):
            requested.append(fingerprint)
            return Credentials("123456", "fixture-pass", account)

    monkeypatch.setattr("guiyi_quant.simnow_execution.credentials.CredentialStore", LocalStore)
    registered = read_config(config_file)
    assert registered.account_id == account and registered.front.endswith(":30001")
    assert requested == [account]
    assert "fixture-pass" not in repr(registered) and "123456" not in repr(registered)
    config_file.write_text(json.dumps({**metadata, "environment": "SIMNOW_API_TEST"}))
    with pytest.raises(ValueError, match="SIMNOW_CONFIGURATION_INVALID"):
        read_config(config_file)
    assert requested == [account]


@pytest.mark.isolated_postgresql
def test_column_scoped_account_reader_across_diagnostic_migration():
    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("isolated Simulation Center PostgreSQL required")
    with connect(dsn) as conn, conn.transaction(force_rollback=True):
        conn.execute("CREATE ROLE scoped_account_reader")
        conn.execute("GRANT USAGE ON SCHEMA guiyi_simulation TO scoped_account_reader")
        conn.execute("GRANT SELECT (alias, observed_at) ON guiyi_simulation.readbacks TO scoped_account_reader")
        conn.execute("""GRANT SELECT (alias, deployment, status, status_at)
                        ON guiyi_simulation.accounts TO scoped_account_reader""")
        conn.execute("""INSERT INTO guiyi_simulation.accounts (alias, native_key)
                        VALUES ('scoped-account', 'fixture-key')""")
        conn.execute("ALTER TABLE guiyi_simulation.accounts DROP COLUMN last_readback_failure")

        def selected():
            return next(row for row in _accounts(conn, datetime.now(UTC)) if row["alias"] == "scoped-account")

        conn.execute("SET LOCAL ROLE scoped_account_reader")
        assert selected()["last_readback_failure"] is None
        conn.execute("RESET ROLE")
        conn.execute("ALTER TABLE guiyi_simulation.accounts ADD COLUMN last_readback_failure jsonb")
        conn.execute("SET LOCAL ROLE scoped_account_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            selected()
        conn.execute("RESET ROLE")
        conn.execute("GRANT SELECT (last_readback_failure) ON guiyi_simulation.accounts TO scoped_account_reader")
        conn.execute("""UPDATE guiyi_simulation.accounts SET last_readback_failure = '{"code":"INCOMPLETE"}'
                        WHERE alias = 'scoped-account'""")
        conn.execute("SET LOCAL ROLE scoped_account_reader")
        assert selected()["last_readback_failure"] == {"code": "INCOMPLETE"}
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SELECT native_key FROM guiyi_simulation.accounts")


@pytest.mark.isolated_postgresql
def test_registered_identity_stays_selectable_without_observation():
    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("isolated Simulation Center PostgreSQL required")
    alias = "registered-only"
    native_key = sha256(b"simnow:9999:REG").hexdigest()
    with connect(dsn) as conn:
        register_account(conn, alias, native_key)
        first = read_workstation(dsn, alias, None)
        register_account(conn, alias, native_key)
        later = read_workstation(dsn, alias, None, now=datetime.now(UTC) + timedelta(days=1))
        row = next(item for item in later["accounts"] if item["alias"] == alias)
        assert row == next(item for item in first["accounts"] if item["alias"] == alias)
        assert row["status"] == "REGISTERED" and row["observed_at"] is None
        assert later["selected"] == alias and later["readback"] is None
        assert later["equity"] == later["fills"] == []
        for pair in [(alias, "1" * 64), ("other-alias", native_key)]:
            with pytest.raises(ReadbackError, match="ACCOUNT_BINDING_CONFLICT"):
                register_account(conn, *pair)
        with pytest.raises(ReadbackError, match="ACCOUNT_BINDING_CONFLICT"):
            with Writer.claim(dsn, config(alias, "WRONG"), registered_only=True):
                pytest.fail("formal observer accepted a different registration")
        with Writer.claim(dsn, config(alias, "REG"), registered_only=True) as writer:
            writer.status("OBSERVING")
            register_account(conn, alias, native_key)
            active = read_workstation(dsn, alias, None)
            updated = next(item for item in active["accounts"] if item["alias"] == alias)
            assert updated["status"] == "OBSERVING" and updated["deployment"] == row["deployment"]


@pytest.mark.isolated_postgresql
def test_postgresql_retains_prior_round_and_isolates_accounts(monkeypatch):
    dsn = os.getenv("GUIYI_SIMULATION_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("isolated Simulation Center PostgreSQL required")
    first = config("case-a", "INV")
    second = config("case-b", "INV2")
    observed = datetime.now(UTC)
    original = {
        **normalize(sample(), first.user, "20261130"),
        "generation": 1, "watermark": 1,
        "observed_at": observed.isoformat(), "started_at": (observed - timedelta(seconds=4)).isoformat(),
    }

    with Writer.claim(dsn, first) as writer, Writer.claim(dsn, second) as other:
        with pytest.raises(ReadbackError, match="ACCOUNT_ALREADY_OWNED"):
            with Writer.claim(dsn, first):
                pytest.fail("duplicate writer")
        invalid_second = {**original, "orders": [], "fills": [],
                          "observed_at": (observed + timedelta(seconds=1)).isoformat()}
        with pytest.raises(ReadbackError, match="RETAINED_ORDER_REGRESSION"):
            writer.publish(original, invalid_second)
        assert read_workstation(dsn, "case-a", None)["readback"] is None
        assert read_workstation(dsn, "case-a", None)["fills"] == []
        writer.publish(original)
        assert read_workstation(dsn, "case-b", None)["readback"] is None
        assert read_workstation(dsn, "case-a", None)["fills"] == original["fills"]
        assert read_workstation(dsn, "case-a", original["fills"][0]["id"])["fills"] == []
        assert read_workstation(dsn, "case-b", None)["equity"] == []
        duplicate = {**original, "observed_at": (observed + timedelta(seconds=1)).isoformat()}
        writer.publish(duplicate)
        assert len(read_workstation(dsn, "case-a", None)["fills"]) == 1
        omitted = {
            **duplicate, "orders": [], "fills": [], "observed_at": (observed + timedelta(seconds=2)).isoformat(),
        }
        with pytest.raises(ReadbackError, match="RETAINED_ORDER_REGRESSION"):
            writer.publish(omitted)
        conflicting = {**duplicate, "fills": [{**original["fills"][0], "price": "55.10"}],
                       "observed_at": (observed + timedelta(seconds=2)).isoformat()}
        with pytest.raises(ReadbackError, match="RETAINED_FILL_CONFLICT"):
            writer.publish(conflicting)
        failure = {"generation": 2, "failed_at": (observed + timedelta(seconds=3)).isoformat(),
                   "missing_sections": ["fills"], "reason": "NATIVE_QUERY_TIMEOUT"}
        writer.failed_readback(failure)
        other.status("STOPPED")
        current = read_workstation(dsn, "case-a", None)
        assert current["readback"]["observed_at"] == duplicate["observed_at"]
        assert current["accounts"][0]["status"] == "READBACK_FAILED"
        assert current["accounts"][0]["last_readback_failure"] == failure
        assert len(current["equity"]) == 2

    with pytest.raises(ReadbackError, match="ACCOUNT_BINDING_CONFLICT"):
        with Writer.claim(dsn, config("case-b", "INV")):
            pytest.fail("cross-account alias")
    with Writer.claim(dsn, first) as restarted:
        restarted.status("RECONCILING")
        assert read_workstation(dsn, "case-a", None)["fills"] == original["fills"]
    monkeypatch.setenv("GUIYI_SIMULATION_READER_DSN", dsn)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        result = client.get("/api/v1/simulations?account=case-a").json()
        assert result["version"] == "0.1.16"
        assert result["source"] == "SIMNOW_CTP"
        url = "/api/v1/simulations/samples/"
        params = {"observed_at": original["observed_at"]}
        exact = client.get(url + "case-a", params=params)
        assert exact.status_code == 200 and exact.json()["sample"] == original
        assert client.get(url + "case-b", params=params).status_code == 404
        fill_url = "/api/v1/simulations/fills/{}/sample"
        fill_params = {"fill": original["fills"][0]["id"]}
        archived = client.get(fill_url.format("case-a"), params=fill_params)
        assert archived.status_code == 200 and archived.json()["sample"] == original
        assert client.get(fill_url.format("case-b"), params=fill_params).status_code == 404
        day_rows = client.get("/api/v1/simulations?account=case-a&days=5").json()["daily_equity"]
        assert len(day_rows) == 1 and day_rows[0]["trading_day"] == original["trading_day"]
        assert datetime.fromisoformat(day_rows[0]["observed_at"]) == datetime.fromisoformat(duplicate["observed_at"])
        assert client.get("/api/v1/simulations?account=case-b&days=20").json()["daily_equity"] == []
        assert client.get(url + "case-a", params={"observed_at": "2026-01-01T00:00:00"}).status_code == 422
        assert result["readback"]["account"]["equity"] == "100.01"
        assert "INV" not in str(result) and "fixture-pass" not in str(result)
        assert client.get("/api/v1/simulations?account=missing").status_code == 404


def test_waiting_requires_current_close_and_expires_at_next_open(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import app.db.session as database
    import app.db.readonly as readonly
    from app.market_data.market_phase import MarketPhaseResolver
    from app.simulation_center.store import _verified_wait

    close = datetime(2026, 12, 15, 7, tzinfo=UTC)
    stamp = close + timedelta(seconds=6)
    end = close + timedelta(hours=6)
    phase = SimpleNamespace(current_session=SimpleNamespace(end=close), trading_day=close.date(),
                            next_session_start=end)
    def resolve(self, symbol, at):
        assert symbol == "jm" and at < close
        return phase
    monkeypatch.setattr(MarketPhaseResolver, "resolve", resolve)
    monkeypatch.setattr(database, "SessionLocal", nullcontext)
    monkeypatch.setattr(readonly, "readonly_transaction", lambda *args, **kwargs: nullcontext())
    conn = SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=lambda: {"day": "2026-12-15"}))
    minute = dict(at=close.isoformat(), reconciled=True)
    pilot = dict(current=True, contract="JM2701", observed_at=stamp.isoformat(),
                 evaluations={"subing_portfolio_16": minute})
    row = dict(alias="trial", status_at=stamp, observed_at=stamp, pilot=pilot,
               last_readback_failure=dict(failed_at=(close - timedelta(hours=1)).isoformat(),
                                          recovered_at=(close - timedelta(minutes=50)).isoformat()))
    assert _verified_wait(conn, row, end - timedelta(seconds=1))
    assert not _verified_wait(conn, row, end)
    assert not _verified_wait(conn, row, end + timedelta(days=1))
    assert not _verified_wait(conn, dict(row, pilot=dict(pilot, current=False)), stamp)
    assert not _verified_wait(conn, dict(row, observed_at=None), stamp)
    assert not _verified_wait(conn, dict(row, last_readback_failure=dict(failed_at=stamp.isoformat())), stamp)
    phase.next_session_start = None
    assert not _verified_wait(conn, row, stamp)
    phase.next_session_start = end
    phase.current_session.end = end
    assert not _verified_wait(conn, row, stamp)
