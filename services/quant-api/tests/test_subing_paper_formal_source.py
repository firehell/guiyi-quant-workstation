"""Independent Paper must prove the formal minute source before using completed bars."""
from types import SimpleNamespace

import pytest
from redis import Redis
from sqlalchemy.engine import make_url

from app import subing_portfolio_worker as worker
from app.market_data.market_foundation_scope import MINUTE_SOURCE_POLICY, formal_minute_fingerprint


@pytest.fixture
def source(tmp_path, monkeypatch):
    state = tmp_path / "subing-paper"
    root = tmp_path / "canonical"
    database = "postgresql+psycopg://localhost/guiyi_quant"
    redis_url = "redis://127.0.0.1:16379/0"
    shared = f"DATABASE_URL={database}\nGUIYI_CANONICAL_DATA_ROOT={root}\n"
    minute = tmp_path / "market-minute.env"
    project = tmp_path / "project.env"
    minute.write_text(f"# guiyi-market-source: rqdata_minute\n{shared}REDIS_URL={redis_url}\n")
    project.write_text(f"{shared}REDIS_URL=redis://127.0.0.1:6379/0\n")
    for path in (minute, project):
        path.chmod(0o600)
    monkeypatch.setattr(worker, "STATE_ROOT", state)
    pool = SimpleNamespace(connection_kwargs={"host": "127.0.0.1", "port": 16379, "db": 0})
    client = SimpleNamespace(connection_pool=pool, close=lambda: None)
    binding = [formal_minute_fingerprint(client, make_url(database), root), None, MINUTE_SOURCE_POLICY, None]
    client.mget = lambda *keys: binding

    def connect(url, **kwargs):
        assert url == redis_url
        return client

    monkeypatch.setattr(Redis, "from_url", connect)
    return minute, database, binding


@pytest.mark.parametrize("index, value", [
    (0, "different-fingerprint"), (1, "isolated"), (2, "rqdata-tick-v1"), (3, "legacy"),
])
def test_completed_stream_rechecks_binding_before_each_read(source, index, value):
    _, database, binding = source
    settings, client = worker.settings_and_redis()
    stream = worker.completed_stream(settings, client, database)
    assert stream.kind == "completed"
    binding[index] = value
    with pytest.raises(ValueError, match="MARKET_FORMAL_BINDING_UNPROVEN"):
        stream.redis.get("unused")


@pytest.mark.parametrize("extra", ["rqdata_tick", "rqdata_minute"])
def test_ambiguous_minute_profile_is_rejected_before_connecting(source, extra, monkeypatch):
    from app import subing_paper_preflight
    monkeypatch.setattr(subing_paper_preflight, "STATE_ROOT", worker.STATE_ROOT)
    minute, _, _ = source
    minute.write_text(minute.read_text() + f"# guiyi-market-source: {extra}\n")
    with pytest.raises(ValueError, match="PORTFOLIO_FORMAL_MARKET_SETTINGS_UNPROVEN"):
        subing_paper_preflight.require_minute_profile()


@pytest.mark.parametrize("changed", ["database", "canonical", "redis", "marker"])
def test_profile_change_between_loading_and_binding_is_rejected(source, changed):
    minute, database, _ = source
    settings, client = worker.settings_and_redis()
    project = minute.with_name("project.env")
    path, before, after = {
        "database": (project, "guiyi_quant", "different_catalog"),
        "canonical": (project, "/canonical", "/another_lake"),
        "redis": (minute, ":16379/", ":16380/"),
        "marker": (minute, "rqdata_minute", "rqdata_tick"),
    }[changed]
    path.write_text(path.read_text().replace(before, after))
    with pytest.raises(ValueError, match="PORTFOLIO_FORMAL_MARKET_SETTINGS_UNPROVEN"):
        worker.completed_stream(settings, client, database)


def test_check_rejects_wrong_source_without_opening_paper_owner(source, monkeypatch):
    _, _, binding = source
    binding[2] = "rqdata-tick-v1"
    monkeypatch.setattr(worker, "ModelStore", lambda *a: pytest.fail("opened Paper store"))
    monkeypatch.setattr(worker, "atomic", lambda *a: pytest.fail("wrote Paper state"))
    monkeypatch.setattr(worker, "prepare_day", lambda *a: pytest.fail("read inputs before binding"))
    monkeypatch.setattr("sys.argv", ["worker", "--check", "15", "--day", "2026-12-17"])
    with pytest.raises(SystemExit, match="PORTFOLIO_INPUT_OR_STORAGE_UNAVAILABLE"):
        worker.main()
    assert not worker.STATE_ROOT.exists()
