from datetime import date
from decimal import Decimal
import gzip
from hashlib import sha256
import json

import pytest

from app.backtest_center import historical_plus_costs
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.worker import Settings


DAY = date(2025, 11, 25)
NEXT = date(2025, 11, 26)


@pytest.fixture
def cost_index(tmp_path, monkeypatch):
    row = {
        "contract": "PS2601",
        "trading_date": DAY.isoformat(),
        "long_margin_ratio": "0.10",
        "short_margin_ratio": "0.12",
        "commission_type": "by_volume",
        "open_commission": "3",
        "close_commission": "2",
        "close_commission_today": "1",
        "settlement_margin": {"long_margin_ratio": "0.11", "short_margin_ratio": "0.13"},
        "settlement_changes": {
            field: {"phase": "preceding_close_settlement", "successor": NEXT.isoformat()}
            for field in ("long_margin_ratio", "short_margin_ratio")
        },
    }
    return write_cost_index(tmp_path, monkeypatch, row)


def write_cost_index(tmp_path, monkeypatch, row):
    data = json.dumps({
        "contract": "PS2601", "exchange": "GFEX", "product": "ps", "status": "cost_boundary_verified", "rows": [row],
    }).encode()
    payload = gzip.compress(data)
    member = tmp_path / "PS2601.json.gz"
    member.write_bytes(payload)
    index = tmp_path / "index.json"
    index.write_text(json.dumps({
        "schema": historical_plus_costs.COST_INDEX_SCHEMA,
        "unresolved_settlement_fields": [],
        "profiles": {
            "PS2601": {
                "file": member.name, "rows": 1, "status": "cost_boundary_verified",
                "compressed_sha256": sha256(payload).hexdigest(), "json_sha256": sha256(data).hexdigest(),
            },
        },
    }))
    monkeypatch.setattr(historical_plus_costs, "COST_INDEX_SHA256", sha256(index.read_bytes()).hexdigest())
    return index, member


def test_separates_intraday_fees_and_changed_settlement_margin(cost_index):
    index, _ = cost_index
    costs = DatedCosts.read_historical_costs(index, "PS2601", (DAY,))
    assert Decimal(costs.rows[DAY]["long_margin_ratio"]) == Decimal("0.10")
    assert costs.settlement_long_margin(DAY) == Decimal("0.11")
    assert costs.effective_at_settlement == {DAY: NEXT}
    assert costs.snapshot()["historical_cost_index_sha256"] == sha256(index.read_bytes()).hexdigest()
    costs.verify_unchanged()


def test_cost_evidence_cannot_admit_orders_on_its_own(cost_index, monkeypatch):
    index, _ = cost_index
    monkeypatch.setattr("app.backtest_center.plus_costs.REVIEWED_COSTS", {})
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        DatedCosts.load(index, "PS2601", (DAY,), signal_frequency="5m")


def test_normal_loader_uses_historical_costs_only_with_matching_order_terms(tmp_path, monkeypatch):
    reviewed = DatedCosts.load(None, "PS2601", (DAY,), signal_frequency="5m")
    money = (
        "commission_type", "open_commission", "close_commission", "close_commission_today",
        "long_margin_ratio", "short_margin_ratio",
    )
    row = {
        "contract": "PS2601", "trading_date": DAY.isoformat(),
        **{field: reviewed.rows[DAY][field] for field in money},
        "settlement_margin": {field: reviewed.margin_at_settlement[DAY][field] for field in money[-2:]},
        "settlement_changes": {},
    }
    index, _ = write_cost_index(tmp_path, monkeypatch, row)
    costs = DatedCosts.load(index, "PS2601", (DAY,), signal_frequency="5m")
    assert costs.rows[DAY] == {field: reviewed.rows[DAY][field] for field in money}
    assert costs.snapshot()["historical_order_terms_sha256"] == reviewed.artifact_sha256
    assert costs.rows_sha256 != reviewed.rows_sha256
    costs.verify_unchanged()

    row["open_commission"] = str(Decimal(row["open_commission"]) + 1)
    write_cost_index(tmp_path, monkeypatch, row)
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        DatedCosts.load(index, "PS2601", (DAY,), signal_frequency="5m")


def test_fails_closed_on_insufficient_coverage_and_changed_payload(cost_index):
    index, member = cost_index
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        DatedCosts.read_historical_costs(index, "PS2601", (NEXT,))
    costs = DatedCosts.read_historical_costs(index, "PS2601", (DAY,))
    member.write_bytes(member.read_bytes() + b"tampered")
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_CHANGED_DURING_RUN"):
        costs.verify_unchanged()
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_NOT_VERIFIED"):
        DatedCosts.read_historical_costs(index, "PS2601", (DAY,))


def test_workstation_routes_newow_to_archive_and_keeps_bd_cost_source(cost_index, tmp_path):
    index, member = cost_index
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    settings = Settings(tmp_path / "run.sqlite3", None, bundle, cost_profile=index)
    legacy = Settings(tmp_path / "run.sqlite3", None, bundle)
    assert settings.costs_for("PS2601", "newow_trend") == index
    assert settings.costs_for("I2501", "bd_dual_tranche") == legacy.costs_for("I2501", "bd_dual_tranche")
    signature = settings.bundle_signature("PS2601", "newow_trend")
    member.write_bytes(b"changed")
    assert settings.bundle_signature("PS2601", "newow_trend") != signature
