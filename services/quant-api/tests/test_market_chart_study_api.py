from app.market_data.market_read_service import MarketDisplaySnapshot, MarketReadState
from app.market_data.market_display_preview import MarketActivity, MarketPreview
from app.market_data.market_data_service import DominantContractSegmentSummary
from app.market_data.aggregation import SessionWindow
from types import SimpleNamespace
from dataclasses import replace
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Event

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import market
from app.compute_runtime import ComputeRuntime
from app.market_data import chart_indicators
from app.market_data.domain import CanonicalBar, MarketSeriesPageResult
from guiyi_quant.compute import REGISTRY


END = datetime(2026, 1, 5, 7, tzinfo=UTC)
PARAMS = {
    "symbol": "rb", "series_kind": "contract", "frequency": "1d", "contract": "RB2605",
    "first": END.isoformat(), "last": END.isoformat(), "count": 1, "studies": "ema10,boll",
}
PATH = "/api/v1/market/indicators/chart-window"
TAIL_PATH = "/api/v1/market/indicators/chart-tail"


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )

    def get_test_db():
        with Session(engine) as session:
            yield session

    app = FastAPI()
    app.include_router(market.router)
    app.dependency_overrides[market.get_db] = get_test_db
    @app.middleware("http")
    async def display_clock(request, call_next):
        request.state.candidate_preview_as_of = getattr(app.state, "display_as_of", None)
        return await call_next(request)

    with ComputeRuntime(REGISTRY, batch_pending=1) as runtime:
        monkeypatch.setattr(chart_indicators, "_CHART_COMPUTE", runtime)
        with TestClient(app) as client:
            yield client
    engine.dispose()


@pytest.mark.parametrize("profile", [None, "newow"])
def test_chart_study_contract_uses_exact_inclusive_bound(client, monkeypatch, profile):
    params = {**PARAMS, **({"profile": profile} if profile else {})}
    monkeypatch.setattr(market, "retain_chart_study_seed", lambda *args: pytest.fail("unexpected Live seed"))
    requests = []

    class Historical:
        def query_page_inclusive(self, request):
            requests.append(request)
            bar = CanonicalBar(
                END, date(2026, 1, 5), Decimal(100), Decimal(101), Decimal(99),
                Decimal(100), Decimal(1), None, None,
            )
            return MarketSeriesPageResult({}, (bar,), (END, END), False, None, ())

    monkeypatch.setattr(market, "build_market_data_service", lambda *args, **kwargs: Historical())
    response = client.get(PATH, params=params)
    assert response.status_code == 200
    assert len(requests) == 2
    assert requests[0].before == END
    assert requests[0].limit == 1
    payload = response.json()
    assert payload["contract"] == "RB2605"
    assert payload["unavailable_reason"] is None
    assert payload["segments"][0]["physical_contract"] == "RB2605"
    features = payload["segments"][0]["features"]
    assert [feature["study"] for feature in features] == ["ema10", "boll"]
    assert len(payload["segments"][0]["bars"][0]["source_bar_sha256"]) == 64
    assert all(feature["points"] == [
        {"status": "WARMING", "values": None, "diagnostic": "LOOKBACK_REQUIRED"},
    ] for feature in features)
    cached = client.get(PATH, params=params)
    assert cached.json() == payload
    assert len(requests) == 3


def test_cold_chart_study_rejects_a_revision_between_read_and_result(client, monkeypatch):
    first = END - timedelta(days=10)
    versions = iter((100, 130, 130, 130, 130))
    seen = []

    class Historical:
        def query_page_inclusive(self, request):
            changed_price = next(versions)
            seen.append(changed_price)
            bars = tuple(
                CanonicalBar(at, at.date(), price, price, price, price, Decimal(1), None, None)
                for index in range(11)
                for at in (first + timedelta(days=index),)
                for price in (Decimal(changed_price if index == 4 else 100),)
            )
            return MarketSeriesPageResult({}, bars, (first, END), False, None, ())

    monkeypatch.setattr(market, "build_market_data_service", lambda *args, **kwargs: Historical())
    params = {**PARAMS, "first": first.isoformat(), "count": 11, "studies": "ema10"}
    rejected = client.get(PATH, params=params)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "MARKET_CHART_STUDY_WINDOW_MISMATCH"
    assert seen == [100, 130]

    response = client.get(PATH, params=params)
    assert response.status_code == 200
    december, january = response.json()["segments"]
    assert Decimal(december["bars"][4]["close"]) == 130
    assert january["calculation_anchor"] == december["calculation_anchor"]
    assert january["features"][0]["points"][3]["values"]["value"] == 103
    assert seen == [100, 130, 130, 130]
    assert client.get(PATH, params=params).json() == response.json()
    assert seen == [100, 130, 130, 130, 130]


def test_chart_study_timeout_does_not_wait_for_the_compute_worker(client, monkeypatch):
    entered, release = Event(), Event()
    calculate = REGISTRY.calculate

    def blocked_calculation(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return calculate(*args, **kwargs)

    class Historical:
        def query_page_inclusive(self, request):
            bar = CanonicalBar(END, END.date(), *(Decimal(100),) * 4, Decimal(1), None, None)
            return MarketSeriesPageResult({}, (bar,), (END, END), False, None, ())

    monkeypatch.setattr(market, "build_market_data_service", lambda *args, **kwargs: Historical())
    monkeypatch.setattr(market, "_CHART_STUDY_BUDGET_SECONDS", 0.5)
    monkeypatch.setattr(REGISTRY, "calculate", blocked_calculation)
    try:
        response = client.get(PATH, params=PARAMS)
        assert entered.is_set()
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "MARKET_CHART_STUDY_BUDGET_EXCEEDED"
        retry = client.get(PATH, params=PARAMS)
        assert retry.status_code == 503
        assert retry.json()["detail"]["code"] == "MARKET_CHART_STUDY_BUSY"
    finally:
        release.set()


def test_chart_study_rejects_invalid_requests_or_busy_and_never_reads_synthetic_owner(client, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("market read must not be called")

    monkeypatch.setattr(market, "build_market_data_service", unexpected)
    invalid = client.get(PATH, params={**PARAMS, "studies": "ema21,ema21"})
    assert invalid.status_code == 422
    invalid = client.get(PATH, params={**PARAMS, "count": 2001})
    assert invalid.status_code == 422
    continuous = {key: value for key, value in PARAMS.items() if key != "contract"}
    response = client.get(PATH, params={**continuous, "series_kind": "continuous"})
    assert response.status_code == 200
    assert response.json()["unavailable_reason"] == "PHYSICAL_OWNER_REQUIRED"
    assert response.json()["segments"] == []
    assert market._CHART_STUDY_GATE.acquire(blocking=False)
    try:
        response = client.get(PATH, params=PARAMS)
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "MARKET_CHART_STUDY_BUSY"
    finally:
        market._CHART_STUDY_GATE.release()


def test_live_study_keeps_only_the_verified_prefix_before_a_missing_bar(monkeypatch):
    from types import SimpleNamespace
    from app.market_data import chart_study_live

    ends = tuple(END + timedelta(minutes=index) for index in range(1, 5))
    trading_day = END.date()
    rank = SimpleNamespace(contract="RB2605", start_trading_day=trading_day)
    market_data = SimpleNamespace(
        dominant_segment_for_day=lambda symbol, day: rank,
        expected_contract_replay_endpoints=lambda **kwargs: tuple((at, trading_day) for at in ends),
    )
    monkeypatch.setattr(chart_study_live, "_owner_segment", lambda scope, segment: "owner")
    scope = SimpleNamespace(symbol="rb", contract=rank.contract, frequency=None)
    seed = SimpleNamespace(block=SimpleNamespace(rows=(
        SimpleNamespace(bar=SimpleNamespace(bar_end=END, trading_day=trading_day), owner_segment="owner"),
    )))
    for observed in ((ends[0], ends[1], ends[3]), (ends[0], ends[1])):
        display = SimpleNamespace(
            state=SimpleNamespace(canonical_end=END, phase="TRADING", trading_day=trading_day),
            source="live", trading_day=trading_day, contract=rank.contract,
            bars=tuple(SimpleNamespace(bar_end=at, trading_day=trading_day) for at in observed), preview=None,
        )
        rows, preview, reason = chart_study_live._verified_tail(market_data, scope, display, seed, ends[-1], False, ends[-1])
        assert tuple(row.bar.bar_end for row in rows) == ends[:2]
        assert all(row.contract == "RB2605" for row in rows)
        assert preview is None
        assert reason == "MARKET_CHART_STUDY_LIVE_GAP"


@pytest.mark.parametrize("profile", [None, "newow", "htdy", "subing"])
def test_tdx_chart_studies_require_free_profile(client, monkeypatch, profile):
    monkeypatch.setattr(market, "build_market_data_service", lambda *args, **kwargs: pytest.fail("unexpected Market read"))
    profile_param = {} if profile is None else {"profile": profile}
    history = client.get(PATH, params={**PARAMS, **profile_param, "studies": "bdma,bd"})
    assert history.status_code == 422
    assert history.json()["detail"]["facts"] == {"field": "studies", "reason": "free_profile_required"}
    if profile in ("htdy", "subing"):
        tail = client.get(TAIL_PATH, params={**PARAMS, **profile_param, "studies": "bdma,bd",
                                           "canonical_end": END.isoformat(), "source_revision": "0" * 64})
        assert tail.status_code == 422
        assert tail.json()["detail"]["facts"] == history.json()["detail"]["facts"]


def test_free_chart_studies_share_canonical_and_intraday_tail_inputs(client, monkeypatch, tmp_path):
    minute = timedelta(minutes=1)
    start = END - 60 * minute
    day = start.date()
    contract = "RB2605"
    bars = tuple(
        CanonicalBar(start + index * minute, day, close, close + 4, close - 3, close, Decimal(1), None, None)
        for index in range(30)
        for close in (Decimal(100 + index),)
    )
    history, completed, preview_bar = bars[:28], bars[28], bars[29]
    canonical_end = history[-1].bar_end
    now = completed.bar_end + timedelta(seconds=20)
    client.app.state.display_as_of = now
    page = MarketSeriesPageResult({}, history, (start, canonical_end), False, None, ())
    rank = DominantContractSegmentSummary("rb", contract, day, day)
    state = MarketReadState("rb", "contract", "1m", True, "TRADING", day, True, True, contract, canonical_end, {})
    activity = MarketActivity(contract, "test-generation", preview_bar, now, now)

    class Historical:
        def __init__(self, session):
            self.catalog = SimpleNamespace(canonical_root=tmp_path, session=session, partitions=lambda *_: ("v1",))

        def query_page_inclusive(self, _request):
            return page

        def query_page(self, _request, *, mapping_cache):
            return page

        def historical_metadata_evidence(self, **_scope):
            return "metadata-v1"

        def dominant_segment_for_day(self, _symbol, _day):
            return rank

        def expected_contract_replay_endpoints(self, *, cutoff, after, **_scope):
            return tuple((bar.bar_end, day) for bar in bars if after < bar.bar_end <= cutoff)

        def session_windows(self, **_scope):
            return (SessionWindow(start - minute, END),)

    class DisplayReader:
        def display_snapshot(self, _query, _end, _as_of):
            return MarketDisplaySnapshot(state, "realtime", day, contract, (completed,), MarketPreview(activity=activity))

    monkeypatch.setattr(market, "build_market_data_service", lambda session, **_: Historical(session))
    monkeypatch.setattr(market, "open_market_read_service", lambda: nullcontext(DisplayReader()))
    studies = "ema10,ema21,ema60,boll,macd,bdma,bd"
    scope = {"symbol": "rb", "series_kind": "contract", "contract": contract, "frequency": "1m",
             "profile": "free", "studies": studies}
    response = client.get(PATH, params={**scope, "first": start.isoformat(), "last": canonical_end.isoformat(),
                                        "count": len(history)})
    assert response.status_code == 200, response.json()
    canonical = response.json()
    segment, = canonical["segments"]
    features = segment["features"]
    assert [feature["study"] for feature in features] == studies.split(",")
    bdma, bd = features[-2:]
    assert (bdma["formula_version"], bd["formula_version"]) == ("tdx_bdma_v1", "tdx_bd_v1")
    assert bdma["backend_version"] == bd["backend_version"] == "guiyi_tdx_math_v1"
    assert bdma["points"][20]["values"]["rsi_marker_price"] == pytest.approx(float(history[20].high) * 1.002)
    assert bd["points"][-1]["values"]["value"] == pytest.approx((127 / 113.5 - 1) * 100)

    params = {**scope, "canonical_end": canonical_end.isoformat(), "source_revision": canonical["source_revision"],
              "completed_through": completed.bar_end.isoformat(), "include_preview": True}
    response = client.get(TAIL_PATH, params=params)
    assert response.status_code == 200, response.json()
    tail = response.json()
    live, = tail["segments"]
    active = tail["preview"]["segment"]
    assert live["segment_id"] == active["segment_id"] == segment["segment_id"]
    assert live["bars"][0]["source"] == "completed_live"
    assert active["bars"][0]["source"] == "active_preview"
    assert live["features"][-2]["points"][0]["values"]["rsi_marker_price"] == pytest.approx(float(completed.high) * 1.002)
    assert active["features"][-2]["points"][0]["values"]["rsi_marker_price"] == pytest.approx(float(preview_bar.high) * 1.002)

    activity = replace(activity, bar=replace(preview_bar, high=preview_bar.high + 5))
    changed = client.get(TAIL_PATH, params=params).json()
    assert changed["segments"] == tail["segments"]
    revised = changed["preview"]["segment"]["features"]
    assert revised[-2]["points"][0]["values"]["rsi_marker_price"] == pytest.approx(float(activity.bar.high) * 1.002)
    assert revised[-1] == active["features"][-1]


def test_classic_shape_history_and_tail_preserve_confirmation_and_ignore_preview(client, monkeypatch, tmp_path):
    step = timedelta(minutes=1)
    start = END - 120 * step
    day = start.date()
    contract = "RB2605"
    prices = [108.] * 20
    for a, b in ((108, 90), (90, 101), (101, 90.2), (90.2, 99)):
        prices.extend(a + (b-a)*i/8 for i in range(8))
    prices.extend((100, 103, 103.2, 101.2, 103, 106))
    bars = tuple(
        CanonicalBar(start + i * step, day, close, close + 2, close - 2, close, Decimal(200-i), None, None)
        for i, close in enumerate(map(lambda value: Decimal(str(value)), prices))
    )
    history, completed, preview_bar = bars[:54], bars[54:57], bars[57]
    end = history[-1].bar_end
    now = completed[-1].bar_end + timedelta(seconds=10)
    client.app.state.display_as_of = now
    page = MarketSeriesPageResult({}, history, (start, end), False, None, ())
    rank = DominantContractSegmentSummary("rb", contract, day, day)
    state = MarketReadState("rb", "contract", "1m", True, "TRADING", day, True, True, contract, end, {})

    class Historical:
        def __init__(self, session):
            self.catalog = SimpleNamespace(canonical_root=tmp_path, session=session, partitions=lambda *_: ("test",))

        def query_page_inclusive(self, _request):
            return page

        def query_page(self, _request, *, mapping_cache):
            return page

        def historical_metadata_evidence(self, **_scope):
            return "metadata"

        def dominant_segment_for_day(self, _symbol, _day):
            return rank

        def expected_contract_replay_endpoints(self, *, cutoff, after, **_scope):
            return tuple((bar.bar_end, day) for bar in bars if after < bar.bar_end <= cutoff)

    class DisplayReader:
        def display_snapshot(self, _query, _end, _as_of):
            activity = MarketActivity(contract, "test", preview_bar, now, now)
            return MarketDisplaySnapshot(state, "realtime", day, contract, completed, MarketPreview(activity=activity))

    monkeypatch.setattr(market, "build_market_data_service", lambda session, **_: Historical(session))
    monkeypatch.setattr(market, "open_market_read_service", lambda: nullcontext(DisplayReader()))
    scope = dict(symbol="rb", series_kind="contract", frequency="1m", profile="free", contract=contract,
                 studies="classic_patterns")
    response = client.get(PATH, params={**scope, "first": start.isoformat(), "last": end.isoformat(), "count": len(history)})
    assert response.status_code == 200, response.json()
    historical = response.json()
    confirmed = next(event for event in historical["patterns"]["events"]
                     if event["state"] == "CONFIRMED" and event["kind"] == "double_bottom")
    assert confirmed["source"] == "canonical"
    assert confirmed["available_at"] == confirmed["bar_end"]
    params = {**scope, "canonical_end": end.isoformat(), "source_revision": historical["source_revision"],
              "completed_through": completed[-1].bar_end.isoformat(), "include_preview": True}
    response = client.get(TAIL_PATH, params=params)
    assert response.status_code == 200, response.json()
    live = response.json()
    assert live["preview"] is None
    events = [event for event in live["patterns"]["events"] if event["pattern_id"] == confirmed["pattern_id"]]
    assert [event["state"] for event in events] == ["BREAKOUT", "RETEST"]
    assert {event["source"] for event in events} == {"completed_live"}
    assert all(datetime.fromisoformat(event["available_at"]) == now for event in events)
    client.app.state.display_as_of = now + timedelta(seconds=5)
    assert client.get(TAIL_PATH, params=params).json() == live
