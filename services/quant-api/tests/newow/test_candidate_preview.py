"""Isolated candidate API; no external services or production data."""

import importlib.util
from datetime import UTC, datetime
import subprocess

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


def test_preview_entrypoint_exists():
    assert importlib.util.find_spec("app.preview") is not None


@pytest.fixture
def preview(monkeypatch):
    from app.preview import create_preview_app

    monkeypatch.delenv("GUIYI_HOURLY_PREVIEW_PRODUCTS", raising=False)
    monkeypatch.delenv("GUIYI_AU_PERIOD_PREVIEW", raising=False)
    monkeypatch.delenv("GUIYI_PREVIEW_CANDIDATE_ORIGIN", raising=False)
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    sessions = []

    def session_factory():
        session = Session(engine)
        sessions.append(session)
        return session

    app = create_preview_app(
        enabled=True, as_of="2026-09-03T08:00:00Z", session_factory=session_factory
    )
    return app, sessions, session_factory


def test_default_off_and_invalid_cutoff(monkeypatch):
    from app.preview import create_preview_app

    monkeypatch.delenv("GUIYI_CANDIDATE_PREVIEW", raising=False)
    with pytest.raises(ValueError, match="PREVIEW_DISABLED"):
        create_preview_app()
    for value in (None, "bad", "2026-09-03T08:00:00", "2999-01-01T00:00:00Z"):
        with pytest.raises(ValueError, match="PREVIEW_CUTOFF_INVALID"):
            create_preview_app(enabled=True, as_of=value)


def test_identity_is_current_git_and_lightweight(preview, monkeypatch):
    from app.core.env import PROJECT_ROOT
    from app.market_data import composition
    from app.preview import create_preview_app

    def forbidden(*args, **kwargs):
        pytest.fail("preview constructed a live or maintenance dependency")

    for name in (
        "build_historical_data_manager",
        "build_live_market_service",
        "build_market_read_service",
        "get_redis_connection",
        "HistoricalDataManager",
        "LiveMarketService",
        "RQDataLiveProvider",
        "RedisLiveStore",
    ):
        monkeypatch.setattr(composition, name, forbidden)
    _original, sessions, factory = preview
    app = create_preview_app(
        enabled=True,
        as_of="2026-09-03T08:00:00Z",
        session_factory=factory,
    )
    with TestClient(app) as client:
        response = client.get("/api/preview/identity")
    assert response.status_code == 200
    payload = response.json()
    assert (
        payload["code_sha"]
        == subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, text=True
        ).strip()
    )
    assert payload["as_of"] == "2026-09-03T08:00:00+00:00"
    assert payload["realtime"] is False
    assert sessions == []
    assert not any(
        getattr(route, "path", "").startswith(("/api/alerts", "/api/runtime", "/ws"))
        for route in app.routes
    )


def test_preview_and_formal_scope_select_weekly_v2_by_release_state():
    from types import SimpleNamespace
    from app.api.market_newow import _input_quality_policy
    from guiyi_quant.newow.product_identity import InputQualityPolicy

    preview = SimpleNamespace(
        state=SimpleNamespace(candidate_preview_as_of=datetime(2026, 9, 3, tzinfo=UTC))
    )
    production = SimpleNamespace(state=SimpleNamespace())

    assert _input_quality_policy(preview, "b", "1w") is InputQualityPolicy.WEEKLY_V2
    assert _input_quality_policy(preview, "cj", "1w") is InputQualityPolicy.WEEKLY_V2
    assert _input_quality_policy(preview, "au", "1w") is InputQualityPolicy.V1
    assert _input_quality_policy(preview, "b", "1d") is InputQualityPolicy.DAILY_V2
    assert _input_quality_policy(production, "b", "1w") is InputQualityPolicy.WEEKLY_V2
    assert _input_quality_policy(production, "au", "1w") is InputQualityPolicy.V1
    assert _input_quality_policy(production, "cj", "1w") is InputQualityPolicy.WEEKLY_V2


@pytest.mark.parametrize("frequency", ["1m", "15m", "30m"])
def test_au_period_preview_rejects_undeclared_minutes(frequency):
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.api.market_newow import _enforce_product_frequency

    request = Request({"type": "http", "state": {"au_period_preview": True}})
    with pytest.raises(HTTPException) as refused:
        _enforce_product_frequency(request, "au", frequency)
    assert refused.value.status_code == 409
    assert refused.value.detail == {"code": "NEWOW_FREQUENCY_NOT_OPEN"}


@pytest.mark.parametrize("frequency", ["1d", "1w", "60m"])
def test_au_period_preview_preserves_declared_periods(frequency):
    from starlette.requests import Request
    from app.api.market_newow import _enforce_product_frequency

    request = Request({"type": "http", "state": {"au_period_preview": True}})
    _enforce_product_frequency(request, "au", frequency)


def test_hourly_preview_rejects_mixed_ap_and_pd_pt_scope(preview, monkeypatch):
    monkeypatch.setenv("GUIYI_HOURLY_PREVIEW_PRODUCTS", "ap,pd")
    app, sessions, _factory = preview
    response = TestClient(app).get("/api/v1/market/dominants")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "PREVIEW_QUERY_INVALID"
    assert sessions == []


def test_hourly_preview_rejects_partial_pd_pt_scope(preview, monkeypatch):
    monkeypatch.setenv("GUIYI_HOURLY_PREVIEW_PRODUCTS", "pd")
    app, sessions, _factory = preview
    response = TestClient(app).get("/api/v1/market/dominants")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "PREVIEW_QUERY_INVALID"
    assert sessions == []


def test_retired_su_bing_research_paths_are_rejected(preview):
    from app.preview import _preview_path_allowed

    for path in ("/api/v1/research/new-subing/profiles", "/api/v1/research/subing-decision/runs"):
        assert not _preview_path_allowed(path)
        assert TestClient(preview[0]).get(path).status_code in {403, 404}


@pytest.mark.parametrize("origin", ("http://127.0.0.1:8011", "http://127.0.0.1:8012"))
def test_preview_identity_candidate_origin_can_be_overflow(preview, monkeypatch, origin):
    monkeypatch.setenv("GUIYI_PREVIEW_CANDIDATE_ORIGIN", origin)
    from app.preview import create_preview_app

    _app, _sessions, factory = preview
    app = create_preview_app(
        enabled=True, as_of="2026-09-03T08:00:00Z", session_factory=factory
    )
    payload = TestClient(app).get("/api/preview/identity").json()
    assert payload["candidate_origin"] == origin


def test_preview_identity_rejects_non_loopback_or_non_overflow_origin(monkeypatch):
    from app.preview import create_preview_app

    monkeypatch.setenv("GUIYI_CANDIDATE_PREVIEW", "1")
    for value in (
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8013",
        "http://127.0.0.2:8012",
        "http://localhost:8012",
        "http://127.0.0.1:8012/",
        "http://0.0.0.0:8011",
        "https://127.0.0.1:8011",
        "http://127.0.0.1:8011/extra",
    ):
        monkeypatch.setenv("GUIYI_PREVIEW_CANDIDATE_ORIGIN", value)
        with pytest.raises(ValueError, match="PREVIEW_CANDIDATE_ORIGIN_INVALID"):
            create_preview_app(enabled=True, as_of="2026-09-03T08:00:00Z")


@pytest.mark.parametrize(
    "path",
    [
        "/api/runtime/health",
        "/api/alerts/current-events",
        "/api/v1/market/state",
        "/api/v1/market/research/product",
        "/api/v1/market/newow/trend-detail",
        "/api/v1/market/newow/strategy-detail",
        "/api/v1/market/newow/weekly-snapshot",
        "/api/v1/market/newow/ai-analysis",
        "/api/v1/market/rb/subing/reference",
        "/api/v1/market/dominants/",
        "/api/v1/market/%64ominants",
        "/docs",
        "/openapi.json",
    ],
)
def test_rejects_unapproved_paths_without_db(preview, path):
    app, sessions, _factory = preview
    response = TestClient(app).get(path)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "PREVIEW_ROUTE_FORBIDDEN"
    assert sessions == []


@pytest.mark.parametrize(
    "method", ["post", "put", "patch", "delete", "head", "options"]
)
def test_rejects_methods_without_db(preview, method):
    app, sessions, _factory = preview
    assert (
        getattr(TestClient(app), method)("/api/v1/market/dominants").status_code == 403
    )
    assert sessions == []


def test_market_cutoff_and_readonly_rollback(preview, monkeypatch):
    from app.api import market
    from app.market_data.market_data_service import MarketDataError

    captured = []

    class Reader:
        def query_page(self, query):
            captured.append(query.before)
            raise MarketDataError("DATASET_OR_PARTITION_MISSING")

    def reader(session):
        assert session.scalar(text("PRAGMA query_only")) == 1
        return Reader()

    monkeypatch.setattr(market, "build_market_data_service", reader)
    app, sessions, _factory = preview
    client = TestClient(app)
    base = {"symbol": "rb", "series_kind": "actual_dominant", "frequency": "1d"}
    for before in (None, "2026-09-08T08:00:00Z", "2026-09-01T08:00:00Z"):
        response = client.get(
            "/api/v1/market/bars/page",
            params={**base, **({"before": before} if before else {})},
        )
        assert response.status_code == 409
    assert captured == [datetime(2026, 9, 3, 8, tzinfo=UTC)] * 2 + [
        datetime(2026, 9, 1, 8, tzinfo=UTC)
    ]
    assert all(not session.in_transaction() for session in sessions)
    with sessions[0].get_bind().connect() as connection:
        assert connection.scalar(text("PRAGMA query_only")) == 0


def test_errors_are_sanitized_and_rollback(preview, monkeypatch):
    from app.api import market

    def broken(session):
        session.execute(text("SELECT 1"))
        raise RuntimeError("sensitive driver details")

    monkeypatch.setattr(market, "build_market_data_service", broken)
    app, sessions, _factory = preview
    response = TestClient(app).get("/api/v1/market/dominants")
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "PREVIEW_QUERY_UNAVAILABLE"}}
    assert all(not session.in_transaction() for session in sessions)


def test_database_write_is_rejected_and_not_persisted(preview, monkeypatch):
    from app.api import market

    def attempted_write(session):
        session.execute(text("CREATE TABLE forbidden_preview_write (id integer)"))
        pytest.fail("write was allowed")

    monkeypatch.setattr(market, "build_market_data_service", attempted_write)
    app, sessions, _factory = preview
    response = TestClient(app).get("/api/v1/market/dominants")
    assert response.status_code == 503
    with sessions[0].get_bind().connect() as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM sqlite_master WHERE name='forbidden_preview_write'"
                )
            )
            == 0
        )


@pytest.mark.parametrize(
    "query", ["before=bad", "before=2026-09-01T08:00:00", "before=x&before=y"]
)
def test_invalid_cutoff_query_is_rejected_before_database(preview, query):
    app, sessions, _factory = preview
    response = TestClient(app).get("/api/v1/market/bars/page?" + query)
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "PREVIEW_QUERY_INVALID"}}
    assert sessions == []


def test_intraday_candidate_does_not_implicitly_expand_formal_scope():
    from types import SimpleNamespace
    from app.api.market_newow import _enforce_product_frequency
    request = SimpleNamespace(state=SimpleNamespace())
    for frequency in ("5m", "15m", "30m", "60m"):
        with pytest.raises(ValueError, match="NEWOW_FREQUENCY_NOT_OPEN"):
            _enforce_product_frequency(request, "zz", frequency)


@pytest.mark.parametrize("raw", ("", "rb,au", "rb,rb", "rb,", "../../rb"))
def test_intraday_batch_scope_rejects_invalid_configuration(monkeypatch, raw):
    from app.preview import _intraday_preview_products
    monkeypatch.delenv("GUIYI_INTRADAY_PREVIEW_PRODUCT", raising=False)
    monkeypatch.setenv("GUIYI_INTRADAY_PREVIEW_PRODUCTS", raw)
    with pytest.raises(ValueError, match="PREVIEW_SCOPE_INVALID"):
        _intraday_preview_products()


@pytest.mark.parametrize("params", (
    {"symbol": "au", "series_kind": "actual_dominant"},
    {"symbol": "rb", "series_kind": "physical_contract", "contract": "RB2701"},
    {"symbol": "rb", "series_kind": "actual_dominant", "contract": "RB2701"},
))
def test_intraday_batch_raw_bars_cannot_bypass_scope(preview, monkeypatch, params):
    monkeypatch.setenv("GUIYI_INTRADAY_PREVIEW_PRODUCTS", "rb,jm")
    response = TestClient(preview[0]).get("/api/v1/market/bars/page", params={**params, "frequency": "1m"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "PREVIEW_PRODUCT_OUT_OF_SCOPE"


@pytest.mark.parametrize('raw', ('ma,rb', 'ma,ma', 'ma,ur', 'zz'))
def test_ma_candidate_cannot_expand_its_single_product_scope(monkeypatch, raw):
    from app.preview import _intraday_preview_products
    monkeypatch.delenv('GUIYI_INTRADAY_PREVIEW_PRODUCT', raising=False)
    monkeypatch.setenv('GUIYI_INTRADAY_PREVIEW_PRODUCTS', raw)
    with pytest.raises(ValueError, match='PREVIEW_SCOPE_INVALID'):
        _intraday_preview_products()


@pytest.mark.parametrize('raw', ('cf,rb', 'cf,ma', 'cf,cf', 'oi,rb', 'oi,ma', 'oi,oi', 'oi,zz', 'p,rb', 'p,ma', 'p,p', 'p,zz', 'lc,rb', 'lc,ma', 'lc,lc', 'lc,zz', 'fg,rb', 'fg,ma', 'fg,fg', 'fg,zz', 'ao,rb', 'ao,ma', 'ao,ao', 'ao,zz', 'cu,rb', 'cu,ma', 'cu,cu', 'cu,zz', 'ps,rb', 'ps,ma', 'ps,ps', 'ps,zz', 'y,rb', 'y,ma', 'y,y', 'y,zz', 'si,rb', 'si,ma', 'si,si', 'si,zz', 'a,rb', 'a,ma', 'a,a', 'a,zz', 'b,rb', 'b,ma', 'b,b', 'b,zz', 'bz,rb', 'bz,ma', 'bz,bz', 'bz,zz', 'eb,rb', 'eb,ma', 'eb,eb', 'eb,zz', 'ec,rb', 'ec,ma', 'ec,ec', 'ec,zz', 'eg,rb', 'eg,ma', 'eg,eg', 'eg,zz', 'l,rb', 'l,ma', 'l,l', 'l,zz', 'pd,rb', 'pd,ma', 'pd,pd', 'pd,zz', 'pf,rb', 'pf,ma', 'pf,pf', 'pf,zz', 'pg,rb', 'pg,ma', 'pg,pg', 'pg,zz', 'pl,rb', 'pl,ma', 'pl,pl', 'pl,zz', 'pr,rb', 'pr,ma', 'pr,pr', 'pr,zz', 'pt,rb', 'pt,ma', 'pt,pt', 'pt,zz', 'px,rb', 'px,ma', 'px,px', 'px,zz', 'rs,rb', 'rs,ma', 'rs,rs', 'rs,zz', 'ru,rb', 'ru,ma', 'ru,ru', 'ru,zz', 'bu,rb', 'bu,ma', 'bu,bu', 'bu,zz', 'pb,rb', 'pb,ma', 'pb,pb', 'pb,zz', 'sn,rb', 'sn,ma', 'sn,sn', 'sn,zz', 'al,rb', 'al,ma', 'al,al', 'al,zz', 'zn,rb', 'zn,ma', 'zn,zn', 'zn,zz', 'pp,rb', 'pp,ma', 'pp,pp', 'pp,zz'))
def test_p7_candidate_rejects_multi_product_preview_scope(monkeypatch, raw):
    from app.preview import _intraday_preview_products
    monkeypatch.delenv('GUIYI_INTRADAY_PREVIEW_PRODUCT', raising=False)
    monkeypatch.setenv('GUIYI_INTRADAY_PREVIEW_PRODUCTS', raw)
    with pytest.raises(ValueError, match='PREVIEW_SCOPE_INVALID'):
        _intraday_preview_products()


def test_minute_session_preview_enforces_symbol_and_cutoff(preview, monkeypatch):
    from datetime import timedelta
    from app.market_data.aggregation import SessionWindow

    class Calendar:
        def calendar_day_facts(self, *, symbol, since, through):
            return ((since, True),)

        def previous_trading_day(self, symbol, day):
            return day - timedelta(days=1)

        def session_windows(self, *, symbol, trading_day):
            start = datetime(trading_day.year, trading_day.month, trading_day.day, 1, tzinfo=UTC)
            return (SessionWindow(start, start + timedelta(hours=1)),)

    monkeypatch.setattr("app.api.market.build_market_data_service", lambda _: Calendar())
    monkeypatch.setenv("GUIYI_AU_PERIOD_PREVIEW", "1")
    client = TestClient(preview[0])
    path = "/api/v1/market/minute-session"
    assert client.get(path, params={"symbol": "rb", "trading_day": "2026-09-03"}).status_code == 403
    assert client.get(path, params={"symbol": "au", "trading_day": "2026-09-03"}).status_code == 200
    after = client.get(path, params={"symbol": "au", "trading_day": "2026-09-04"})
    assert after.status_code == 409
    assert after.json()["detail"]["code"] == "TRADING_DAY_UNAVAILABLE"
