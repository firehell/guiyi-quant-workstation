from contextlib import nullcontext
from datetime import UTC, date, datetime
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from guiyi_quant.compute.owned import owned_indicator
from guiyi_quant.newow.product_contracts import ProductFrequency
from app.api.market_newow import archived_indicators
from app.market_data import after_market_history, market_archive
from app.market_data.newow import indicator_archive


NOW = datetime(2026, 12, 5, 8, tzinfo=UTC)
DAY = date(2026, 12, 4)
CUTOFF = datetime(2026, 12, 4, 7, tzinfo=UTC)
FINISHED = datetime(2026, 12, 4, 10, tzinfo=UTC)
RECEIPT = market_archive.MarketArchiveReceipt("a" * 64, DAY, FINISHED, {"rb": "b" * 64})


def window(frequency=ProductFrequency.DAILY):
    panes = {}
    for component in ("main_force_control", "trend_reversal", "up_down_energy", "zhaoyao_mirror"):
        version = owned_indicator(
            f"newow.{component}", frequency=frequency.value, use="web",
        ).formula_version
        panes[component] = {
            "availability": {"status": "ready"},
            "formula_version": version,
            "value": {"component": component, "formula_version": version, "segments": []},
        }
    return {"cutoff": CUTOFF.isoformat(), "trading_day": DAY.isoformat(),
            "revision": "c" * 64, "pane_data": panes}


@pytest.fixture
def archive(monkeypatch, tmp_path):
    monkeypatch.setattr(indicator_archive, "current_retained_receipt", lambda *_a, **_k: RECEIPT)
    monkeypatch.setattr(indicator_archive, "load_operational_products", lambda: ("rb",))
    monkeypatch.setattr(indicator_archive, "readonly_transaction", lambda *_a, **_k: nullcontext())
    monkeypatch.setattr(indicator_archive, "reference_catalog_revision", lambda *_a, **_k: "b" * 64)
    monkeypatch.setattr(market_archive, "formal_archive_root", lambda: tmp_path)
    return tmp_path


def publish(root):
    return indicator_archive.publish_indicator_window(root, RECEIPT, "rb", ProductFrequency.DAILY,
        session_factory=nullcontext, now=NOW, cancelled=lambda: False)


def test_prior_scope_archive_remains_readable_during_index_admission(archive, monkeypatch):
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.product_retirement import predecessor_59_market_scope
    from app.market_data.newow.market_reference_after_close import _current_scope_receipt

    products = set(predecessor_59_market_scope(load_operational_products()))
    previous = products - {"ic", "im"}
    receipt = market_archive.MarketArchiveReceipt(RECEIPT.identity, DAY, FINISHED,
                                                  dict.fromkeys(previous, "b" * 64))
    monkeypatch.setattr(indicator_archive, "current_retained_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(indicator_archive, "load_operational_products", lambda: products)
    monkeypatch.setattr(indicator_archive, "indicator_window", lambda *_a, **_k: window())

    assert _current_scope_receipt(receipt, products) is None
    assert indicator_archive.publish_indicator_window(archive, receipt, "rb", ProductFrequency.DAILY,
        session_factory=nullcontext, now=NOW, cancelled=lambda: False)
    assert indicator_archive.read_indicator_archive(archive, "rb", ProductFrequency.DAILY, now=NOW)["status"] == "ready"
    assert indicator_archive.read_indicator_archive(archive, "ic", ProductFrequency.DAILY, now=NOW)["status"] == "pending"


def test_archive_is_independent_and_idempotent(archive, monkeypatch):
    calls = []

    def calculate(_session, product, frequency, requested_day, *, now, cancelled):
        calls.append((product, frequency, requested_day, now))
        return window()

    monkeypatch.setattr(indicator_archive, "indicator_window", calculate)
    assert publish(archive) and publish(archive)
    assert calls == [("rb", ProductFrequency.DAILY, DAY, FINISHED)]
    result = indicator_archive.read_indicator_archive(archive, "rb", ProductFrequency.DAILY, now=NOW)
    assert result == {"status": "ready", "receipt": RECEIPT.identity, **window()}
    artifact = next(archive.rglob("*.json"))
    assert set(json.loads(artifact.read_text())["body"]) == {"schema", "receipt", "catalog_revision",
        "product", "frequency", "cutoff", "trading_day", "revision", "pane_data"}


def test_archive_uses_compact_json_within_existing_size_limit(archive, monkeypatch):
    result = window()
    result["pane_data"]["main_force_control"]["value"]["segments"] = [
        {"points": [{"index": i, "value": i / 10} for i in range(200)]},
    ]
    limit = 12_000
    monkeypatch.setattr(indicator_archive, "MAX_HISTORY_BYTES", limit)
    monkeypatch.setattr(after_market_history, "MAX_HISTORY_BYTES", limit)
    monkeypatch.setattr(indicator_archive, "indicator_window", lambda *_args, **_kwargs: result)

    assert publish(archive)
    artifact = next(archive.rglob("*.json"))
    parsed = json.loads(artifact.read_bytes())
    assert artifact.stat().st_size < limit < len(json.dumps(parsed, indent=2).encode())
    assert indicator_archive.read_indicator_archive(archive, "rb", ProductFrequency.DAILY, now=NOW) == {
        "status": "ready", "receipt": RECEIPT.identity, **result,
    }


def test_archive_corruption_and_new_receipt_fail_closed(archive, monkeypatch):
    monkeypatch.setattr(indicator_archive, "indicator_window", lambda *_a, **_k: window())
    assert publish(archive)
    artifact = next(archive.rglob("*.json"))
    initial = artifact.read_text()
    body = json.loads(initial)
    body["body"]["revision"] = "d" * 64
    artifact.write_text(json.dumps(body))
    with pytest.raises(ValueError, match="NEWOW_INDICATOR_ARCHIVE_INVALID"):
        indicator_archive.read_indicator_archive(archive, "rb", ProductFrequency.DAILY, now=NOW)
    artifact.write_text(initial)
    newer = market_archive.MarketArchiveReceipt("d" * 64, DAY, FINISHED, {"rb": "b" * 64})
    monkeypatch.setattr(indicator_archive, "current_retained_receipt", lambda *_a, **_k: newer)
    assert indicator_archive.read_indicator_archive(archive, "rb", ProductFrequency.DAILY, now=NOW) == {
        "status": "pending", "receipt": None}
    assert indicator_archive.publish_indicator_window(archive, newer, "rb", "1d",
        session_factory=nullcontext, now=NOW, cancelled=lambda: False)
    assert list(archive.rglob("*.json")) == [artifact]
    assert indicator_archive.read_indicator_archive(archive, "rb", ProductFrequency.DAILY, now=NOW)["receipt"] == newer.identity


def test_archive_writer_checks_receipt_catalog_before_calculating(archive, monkeypatch):
    monkeypatch.setattr(indicator_archive, "reference_catalog_revision", lambda *_a, **_k: "c" * 64)
    monkeypatch.setattr(indicator_archive, "indicator_window", lambda *_a, **_k: pytest.fail("must not calculate"))
    with pytest.raises(ValueError, match="MARKET_ARCHIVE_SOURCE_CHANGED"):
        publish(archive)
    assert not list(archive.rglob("*.json"))


def test_archive_endpoint_requires_formal_mode_and_exact_keys(archive, monkeypatch):
    app = FastAPI()
    app.add_api_route("/archived-indicators", archived_indicators)
    client = TestClient(app)
    path = "/archived-indicators?product=rb&frequency=1d"
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "bar_1m")
    assert client.get(path).json()["detail"] == {"code": "MARKET_INDICATOR_ARCHIVE_NOT_ENABLED"}
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    assert client.get(path + "&strategy=trend").status_code == 422
    assert client.get(path).json() == {"status": "pending", "receipt": None}
    monkeypatch.setattr(indicator_archive, "indicator_window", lambda *_a, **_k: window())
    assert publish(archive)
    assert client.get(path).json() == {"status": "ready", "receipt": RECEIPT.identity, **window()}


def test_formal_worker_only_publishes_independent_indicators(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from app.market_data.newow import market_reference_after_close as worker

    owner = Mock(spec=["assert_owned", "should_drain", "mark_ready", "mark_not_ready"])
    owner.should_drain.return_value = False
    monkeypatch.setattr("app.redis_connections.get_redis_connection", lambda: nullcontext(object()))
    monkeypatch.setattr("app.market_data.market_foundation_scope.require_formal_minute_binding", lambda *_: None)
    monkeypatch.setattr("app.market_data.operational_universe.load_operational_products", lambda: ["rb"])
    monkeypatch.setattr(market_archive, "current_retained_receipt", lambda *args, **kwargs: RECEIPT)
    monkeypatch.setattr(market_archive, "formal_archive_root", lambda: tmp_path)
    monkeypatch.setattr(worker, "run_receipt", lambda *a, **kw: pytest.fail("reference retired"))
    publish = Mock(return_value=True)
    monkeypatch.setattr(indicator_archive, "publish_indicator_window", publish)
    monkeypatch.setattr("time.sleep", lambda _: None)
    worker.serve_formal_receipts(owner, stop_requested=lambda: owner.mark_ready.call_count >= 12)
    assert [call.args for call in publish.call_args_list] == [
        (tmp_path, RECEIPT, "rb", frequency) for frequency in worker.FREQUENCIES
    ]
    proof = owner.mark_ready.call_args.args[0]
    assert proof["reference_retired"] and proof["indicator_archive"] == "current"


@pytest.mark.parametrize("product", ("ic", "im"))
@pytest.mark.parametrize("frequency", ("1w", "1d", "5m", "15m", "30m", "60m"))
def test_archive_exposes_formal_interval_for_index_futures(archive, monkeypatch, product, frequency):
    ind_frequency = ProductFrequency(frequency)
    receipt = market_archive.MarketArchiveReceipt(RECEIPT.identity, DAY, FINISHED,
                                                  {product: RECEIPT.revisions["rb"]})
    monkeypatch.setattr(indicator_archive, "current_retained_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(indicator_archive, "load_operational_products", lambda: (product,))
    monkeypatch.setattr(indicator_archive, "indicator_window", lambda *_a, **_k: window(ind_frequency))
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    app = FastAPI()
    app.add_api_route("/archived-indicators", archived_indicators)
    client = TestClient(app)
    url = f"/archived-indicators?product={product.upper()}&frequency={frequency}"
    assert client.get(url).json() == {"status": "pending", "receipt": None}
    assert indicator_archive.publish_indicator_window(
        archive, receipt, product, ind_frequency, session_factory=nullcontext,
        now=NOW, cancelled=lambda: False,
    )
    assert client.get(url).json() == {"status": "ready", "receipt": receipt.identity, **window(ind_frequency)}
    assert client.get(url.replace(f"frequency={frequency}", "frequency=1m")).json() == {
        "detail": {"code": "NEWOW_FREQUENCY_NOT_OPEN"}
    }


def test_archive_keeps_preview_and_retired_product_closed(archive, monkeypatch):
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    app = FastAPI()
    app.add_api_route("/archived-indicators", archived_indicators)

    @app.middleware("http")
    async def preview(request, call_next):
        if request.headers.get("X-Test-Preview") == "1":
            request.state.candidate_preview_as_of = NOW
        return await call_next(request)

    client = TestClient(app)
    retired_response = client.get("/archived-indicators?product=rs&frequency=5m")
    assert retired_response.status_code == 409
    assert retired_response.json() == {"detail": {"code": "PRODUCT_RETIRED"}}

    preview_response = client.get(
        "/archived-indicators?product=rb&frequency=1d", headers={"X-Test-Preview": "1"},
    )
    assert preview_response.status_code == 409
    assert preview_response.json() == {"detail": {"code": "MARKET_INDICATOR_ARCHIVE_NOT_ENABLED"}}
