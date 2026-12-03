from datetime import date
from decimal import Decimal

import pytest

from app.backtest_center import bd_inputs
from app.backtest_center.codec import digest, encode
from app.backtest_center.contracts import RunConfig
from app.backtest_center.errors import BacktestError
from guiyi_quant.bd_strategy import STRATEGY_ID


def config():
    return RunConfig(
        strategy_id=STRATEGY_ID, product="rb", contract="RB2605", signal_frequency="30m",
        warmup_start=date(2026, 1, 5), start=date(2026, 1, 12), end=date(2026, 1, 30),
    ).model_dump(mode="json")


def test_native_admission_rechecks_resolved_identity():
    raw = config()
    assert bd_inputs.native_config(raw).contract == "RB2605"
    for key, invalid in (("profile_id", "other"), ("formula_version", "other"), ("contract", "RB2699"),
                         ("product", "i"), ("signal_frequency", "5m"), ("parameters", {"lookahead": 2})):
        with pytest.raises(BacktestError, match="PLUS_NATIVE_CONFIG_NOT_ADMITTED"):
            bd_inputs.native_config({**raw, key: invalid})


@pytest.fixture
def sample_terms(monkeypatch, tmp_path):
    rows = [
        {"contract": "RB2605", "trading_date": day, "long_margin_ratio": rate, "short_margin_ratio": rate}
        for day, rate in (("2026-01-29", "0.07"), ("2026-01-30", "0.07"), ("2026-02-02", "0.09"))
    ]
    monkeypatch.setattr(bd_inputs, "ROWS_DIGEST", digest(rows))
    path = tmp_path / "costs.json"
    path.write_text(encode({
        "rows": rows, "source": bd_inputs.SOURCE, "source_artifact_sha256": bd_inputs.SOURCE_ARTIFACT,
    }))
    monkeypatch.setattr(bd_inputs, "TERMS_PATH", path)
    return path


def test_reviewed_settlement_changes_only_on_jan_30(sample_terms):
    earlier, final = date(2026, 1, 29), date(2026, 1, 30)
    result = bd_inputs.dated_costs("RB2605", [earlier, final])
    assert result.rows[final]["long_margin_ratio"] == "0.07"
    assert result.settlement_long_margin(earlier) == Decimal("0.07")
    assert result.settlement_long_margin(final) == Decimal("0.09")
    assert result.margin_at_settlement[final]["short_margin_ratio"] == "0.09"
    assert result.snapshot()["margin_change_at_preceding_settlement"] == {"2026-01-30": "2026-02-02"}
    result.verify_unchanged()


def test_missing_cost_terms_and_auxiliary_day_cannot_be_admitted(sample_terms, tmp_path):
    with pytest.raises(BacktestError, match="PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"):
        bd_inputs.dated_costs("I2605", [date(2026, 1, 12)])
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        bd_inputs.dated_costs("RB2605", [date(2026, 2, 2)])
    path = tmp_path / "terms.json"
    path.write_bytes(sample_terms.read_bytes().replace(b"0.07", b"0.19", 1))
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_NOT_VERIFIED"):
        bd_inputs.dated_costs("RB2605", [date(2026, 1, 12)], path=path)


def test_urea_costs_bind_daily_exchange_evidence(monkeypatch, tmp_path):
    day = date(2026, 1, 12)
    docs = [{"date": str(day), "url": "https://www.czce.com.cn/example", "sha256": "a" * 64}]
    rows = [{"contract": "UR2605", "trading_date": str(day), "long_margin_ratio": "0.08",
             "short_margin_ratio": "0.08", "open_commission": "0.0001",
             "close_commission": "0.0001", "close_commission_today": "0.0001", "commission_type": "by_money"}]
    rows.insert(0, {**rows[0], "trading_date": "2026-01-09"})
    artifact = {"source": bd_inputs.UR_COST_SOURCE, "source_artifact_sha256": digest(docs),
                "source_documents": docs, "rows": rows}
    path = tmp_path / "urea-terms.json"
    path.write_text(encode(artifact))
    monkeypatch.setattr(bd_inputs, "UR_ROWS_DIGEST", digest(rows))
    monkeypatch.setattr(bd_inputs, "UR_SOURCE_ARTIFACT", digest(docs))
    terms = bd_inputs.dated_costs("UR2605", [day], path=path)
    assert terms.rows[day]["close_commission_today"] == "0.0001"
    assert terms.snapshot()["cost_source"] == bd_inputs.UR_COST_SOURCE
    assert terms.snapshot()["cost_effective_evidence"] == (docs[0]["url"],)
    assert terms.rows[day] == rows[0]
    assert terms.margin_at_settlement[day] == rows[1]
    assert terms.snapshot()["intraday_cost_reference_dates"] == {"2026-01-12": "2026-01-09"}
    rows[0]["open_commission"] = "0.0002"
    monkeypatch.setattr(bd_inputs, "UR_ROWS_DIGEST", digest(rows))
    path.write_text(encode(artifact))
    with pytest.raises(BacktestError, match="PLUS_COST_EFFECTIVE_TIME_UNVERIFIED"):
        bd_inputs.dated_costs("UR2605", [day], path=path)
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_NOT_VERIFIED"):
        bd_inputs.dated_costs("RB2605", [day], path=path)
    docs[0]["sha256"] = "b" * 64
    path.write_text(encode(artifact))
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_NOT_VERIFIED"):
        bd_inputs.dated_costs("UR2605", [day], path=path)
