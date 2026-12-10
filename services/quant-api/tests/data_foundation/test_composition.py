from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.market_data.composition import (
    build_historical_data_manager,
    build_market_data_service,
    build_metadata_synchronizer,
    canonical_root,
)
from app.market_data.metadata import MetadataSynchronizer


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def test_historical_manager_uses_configured_canonical_root(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "canonical"
    root.mkdir()
    monkeypatch.setenv("GUIYI_CANONICAL_DATA_ROOT", str(root))
    session = _session()

    manager = build_historical_data_manager(session)

    assert manager.store.root == root.resolve()
    assert canonical_root() == root.resolve()
    session.close()


def test_market_data_service_uses_configured_canonical_root(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "canonical"
    root.mkdir()
    monkeypatch.setenv("GUIYI_CANONICAL_DATA_ROOT", str(root))
    session = _session()

    service = build_market_data_service(session)

    assert service.catalog.canonical_root == root.resolve()
    assert service.store.root == root.resolve()
    session.close()


@pytest.mark.parametrize("recovery_enabled", ["0", "1"])
def test_formal_minute_build_does_not_initialize_provider(monkeypatch, tmp_path, recovery_enabled):
    from app.market_data import composition, day_preparation, market_foundation_scope, rqdata_adapter
    from app.market_data.operational_universe import load_operational_products

    binding = "a" * 64
    calls = []
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    monkeypatch.setenv("GUIYI_OBSERVATION_STREAM_ENABLED", "1")
    monkeypatch.setenv("GUIYI_RUNTIME_HANDOVER_ENABLED", "1")
    monkeypatch.setenv("GUIYI_LIVE_RECOVERY_ENABLED", recovery_enabled)
    monkeypatch.setenv("GUIYI_CANONICAL_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(composition, "get_redis_connection", lambda: object())
    monkeypatch.setattr(market_foundation_scope, "require_formal_minute_binding", lambda *_: binding)
    monkeypatch.setattr(day_preparation, "build_day_metadata_preparation", lambda *_, **kw: calls.append(kw))
    monkeypatch.setattr(
        rqdata_adapter, "RQDataClient",
        lambda: pytest.fail("Formal minute construction must not initialize RQData"),
    )
    with _session() as session:
        live = composition.build_live_market_service(session)
        feed = composition.build_market_feed_service(session)
    assert live._formal_minute_binding == feed._formal_minute_binding == binding
    assert live._recovery_guard_enabled is (recovery_enabled == "1")
    assert feed._recovery_guard_enabled is False
    for call in calls:
        from app.market_data.product_retirement import predecessor_59_market_scope

        assert call["state_path"].name == "market-day-metadata-preparation-minute-51.json"
        assert call["products"] == load_operational_products()
        prior = {path.name: scope for path, scope in call["previous_scopes"]}
        expected = predecessor_59_market_scope(call["products"])
        assert prior["market-day-metadata-preparation-tick-59.json"] == expected
        assert prior["market-day-metadata-preparation-minute.json"] == expected
        assert prior["market-day-metadata-preparation-tick-57.json"] == set(expected) - {"ic", "im"}


def test_metadata_synchronizer_uses_existing_composition_boundary(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "canonical"
    root.mkdir()
    monkeypatch.setenv("GUIYI_CANONICAL_DATA_ROOT", str(root))
    session = _session()
    adapter = SimpleNamespace()
    catalog = SimpleNamespace()

    synchronizer = build_metadata_synchronizer(
        session,
        adapter=adapter,
        catalog=catalog,
    )

    assert isinstance(synchronizer, MetadataSynchronizer)
    assert synchronizer.adapter is adapter
    assert synchronizer.catalog is catalog
    session.close()


def test_historical_manager_lazily_constructs_provider_from_explicit_settings(
    tmp_path, monkeypatch
) -> None:
    from app.market_data import rqdata_adapter

    root = tmp_path / "canonical"
    root.mkdir()
    received = []
    client = SimpleNamespace()

    def build_client(*, settings=None):
        received.append(settings)
        return client

    monkeypatch.setattr(rqdata_adapter, "RQDataClient", build_client)
    session = _session()
    settings = {"RQDATA_LICENSE_KEY": "runtime-bound-license"}

    manager = build_historical_data_manager(
        session,
        data_root=root,
        provider_settings=settings,
    )

    assert received == []
    assert manager.provider.client is client
    assert received == [settings]
    assert manager.provider.matches_provider_settings(settings)
    session.close()


def test_rqdata_client_explicit_settings_do_not_load_ambient_configuration(
    monkeypatch,
) -> None:
    from app.market_data import rqdata_adapter

    calls = []
    fake_rqdatac = SimpleNamespace(
        init=lambda *args, **kwargs: calls.append((args, kwargs))
    )
    monkeypatch.setitem(sys.modules, "rqdatac", fake_rqdatac)
    monkeypatch.setenv("RQDATA_LICENSE_KEY", "ambient-license")
    monkeypatch.setattr(
        rqdata_adapter,
        "load_project_env",
        lambda: (_ for _ in ()).throw(
            AssertionError("explicit Runtime settings must not load project env")
        ),
    )

    rqdata_adapter.RQDataClient(
        settings={"RQDATA_LICENSE_KEY": "runtime-license"}
    )

    assert calls == [(('license', 'runtime-license'), {})]
