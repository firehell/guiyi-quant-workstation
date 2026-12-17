from datetime import date, datetime, time
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

import pytest

from app.backtest_center import ec_reviewed, ec_transition, historical_plus_costs
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import Session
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


def write_cost_index(tmp_path, monkeypatch, *rows, exchange="GFEX"):
    contract = rows[0]["contract"]
    data = json.dumps({
        "contract": contract, "exchange": exchange, "product": contract[:-4].lower(),
        "status": "cost_boundary_verified", "rows": rows,
    }).encode()
    payload = gzip.compress(data)
    member = tmp_path / f"{contract}.json.gz"
    member.write_bytes(payload)
    index = tmp_path / "index.json"
    index.write_text(json.dumps({
        "schema": historical_plus_costs.COST_INDEX_SCHEMA,
        "unresolved_settlement_fields": [],
        "profiles": {
            contract: {
                "file": member.name, "rows": len(rows), "status": "cost_boundary_verified",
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


def test_workstation_routes_newow_to_archive_and_preserves_reviewed_cost_fallback(cost_index, tmp_path):
    index, member = cost_index
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    settings = Settings(tmp_path / "run.sqlite3", None, bundle, cost_profile=index)
    legacy = Settings(tmp_path / "run.sqlite3", None, bundle)
    assert settings.costs_for("PS2601", "newow_trend") == index
    from app.backtest_center.plus_costs import reviewed_cost_path
    assert settings.costs_for("I2501") == index
    assert legacy.costs_for("I2501") == reviewed_cost_path("I2501") is not None
    signature = settings.bundle_signature("PS2601", "newow_trend")
    member.write_bytes(b"changed")
    assert settings.bundle_signature("PS2601", "newow_trend") != signature


def test_ec2404_applies_launch_order_evidence_only_within_qualified_window(tmp_path, monkeypatch):
    contract = "EC2404"
    before, after, outside = date(2023, 9, 8), date(2023, 9, 11), date(2023, 12, 18)
    rates = {"long_margin_ratio": "0.12", "short_margin_ratio": "0.12"}
    base = {"contract": contract, "commission_type": "by_money", **rates,
            "min_order_quantity": "1.0", "max_order_quantity": None, "settlement_margin": rates}
    original = {**base, "trading_date": before.isoformat(), "open_commission": "0.00001",
                "close_commission": "0.00001", "close_commission_today": "0"}
    adjusted = {**base, "trading_date": after.isoformat(), "open_commission": "0.00005",
                "close_commission": "0.00005", "close_commission_today": "0.00005"}
    extra = {**adjusted, "trading_date": outside.isoformat()}
    index, _ = write_cost_index(tmp_path, monkeypatch, original, adjusted, extra, exchange="INE")
    costs = DatedCosts.load(index, contract, (before, after), signal_frequency="15m", minimum_order_size=True)
    assert costs.order_policy == ec_transition.LAUNCH_POLICY
    assert costs.snapshot()["limit_order_trading_days"] == [before.isoformat(), after.isoformat()]
    assert costs.rows[before]["close_commission_today"] == "0"
    assert costs.rows[after]["close_commission_today"] == "0.00005"
    assert costs.rows_sha256 != DatedCosts.read_historical_costs(index, contract, (before, after)).rows_sha256
    costs.verify_unchanged()

    for days, period, minimum in (((before, outside), "15m", True), ((before,), "1d", True), ((before,), "15m", False)):
        with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
            DatedCosts.load(index, contract, days, signal_frequency=period, minimum_order_size=minimum)
    write_cost_index(tmp_path, monkeypatch, {**adjusted, "close_commission_today": "0"}, exchange="INE")
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        DatedCosts.load(index, contract, (after,), signal_frequency="30m", minimum_order_size=True)


def test_ec2404_extension_binds_phase_changes_and_the_dated_cap(tmp_path, monkeypatch):
    contract = "EC2404"
    september_27, october_9, october_19, october_26 = (
        date(2023, 9, 27), date(2023, 10, 9), date(2023, 10, 19), date(2023, 10, 26),
    )
    days = (september_27, october_9, october_19, october_26)
    proof = ec_transition.load_launch_extension(contract, days)
    rows = []
    for day in days:
        expected = proof["days"][day.isoformat()]
        fields = ("long_margin_ratio", "short_margin_ratio")
        successor = {september_27: "2023-09-28", october_9: "2023-10-10"}.get(day)
        rows.append({
            "contract": contract, "trading_date": day.isoformat(), "commission_type": "by_money",
            "open_commission": expected["fee"], "close_commission": expected["fee"],
            "close_commission_today": expected["close_today_fee"], "min_order_quantity": "1.0",
            "max_order_quantity": "500.0" if day == october_26 else None,
            **dict.fromkeys(fields, expected["intraday_margin"]),
            "settlement_margin": dict.fromkeys(fields, expected["settlement_margin"]),
            "settlement_changes": dict.fromkeys(fields, {"phase": "preceding_close_settlement", "successor": successor})
            if successor else {},
        })

    def load(*records):
        index, _ = write_cost_index(tmp_path, monkeypatch, *records, exchange="INE")
        return DatedCosts.load(index, contract, days, signal_frequency="30m", minimum_order_size=True)

    costs = load(*rows)
    assert costs.order_policy == ec_transition.LAUNCH_EXTENSION_POLICY
    assert costs.order_terms_sha256 == ec_transition.LAUNCH_EXTENSION_SHA256
    assert costs.rows[september_27]["long_margin_ratio"] == "0.12"
    assert costs.settlement_long_margin(september_27) == Decimal(".15")
    assert costs.rows[october_9]["long_margin_ratio"] == "0.15"
    assert costs.settlement_long_margin(october_9) == Decimal(".12")
    assert costs.rows[october_19]["open_commission"] == "0.0001"
    assert costs.rows[october_26]["open_commission"] == "0.0002"
    costs.verify_unchanged()

    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        load(*rows[:-1], {**rows[-1], "max_order_quantity": "1000"})
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        load(*rows[:-1], {**rows[-1], "close_commission_today": "0.0001"})
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        load({**rows[0], "settlement_margin": dict.fromkeys(fields, "0.12")}, *rows[1:])

    path = tmp_path / "unverified-proof.json"
    path.write_bytes(ec_transition.LAUNCH_EXTENSION_PATH.read_bytes() + b"\n")
    monkeypatch.setattr(ec_transition, "LAUNCH_EXTENSION_PATH", path)
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        ec_transition.load_launch_extension(contract, days)


def test_ec_full_order_terms_supplement_pins_missing_warmup_money(tmp_path, monkeypatch):
    contract = "EC2406"
    warmup, successor, execution = date(2024, 3, 20), date(2024, 3, 21), date(2024, 3, 25)
    days = (warmup, execution)
    read = ec_reviewed.read
    _, terms_sha, _, _, rows = read(contract, days)
    warmup_row = dict(ec_reviewed.supplemental_rows(contract, rows))[warmup]
    execution_row = {**warmup_row, "trading_date": execution.isoformat(), "min_order_quantity": "1.0",
                     "long_margin_ratio": "0.18", "short_margin_ratio": "0.18", "settlement_changes": {}}
    index, member = write_cost_index(tmp_path, monkeypatch, execution_row, exchange="INE")
    sessions = tuple(Session(day, datetime.combine(day, time(9, tzinfo=ZoneInfo("Asia/Shanghai"))),
                             datetime.combine(day, time(11, tzinfo=ZoneInfo("Asia/Shanghai")))) for day in days)

    def load():
        return DatedCosts.load(index, contract, days, signal_frequency="15m", minimum_order_size=True,
                               verified_sessions=sessions)

    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        load()

    def bind_fixture_member(physical, requested):
        path, expected, _, sources, dated = read(physical, requested)
        return path, expected, sha256(member.read_bytes()).hexdigest(), sources, dated

    monkeypatch.setattr(ec_reviewed, "read", bind_fixture_member)
    costs = load()
    assert costs.order_policy == ec_reviewed.POLICY
    assert costs.order_terms_sha256 == terms_sha
    assert costs.historical_costs.rows == {execution: execution_row}
    assert costs.rows[warmup]["long_margin_ratio"] == "0.22"
    assert costs.settlement_long_margin(warmup) == Decimal(".18")
    assert costs.effective_at_settlement == {warmup: successor}
    assert costs.opening_budget.days == {warmup: (7, 100), execution: (7, 100)}
    costs.verify_unchanged()

    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        DatedCosts.read_historical_costs(index, contract, days)
    write_cost_index(tmp_path, monkeypatch, {**warmup_row, "open_commission": "0", "min_order_quantity": "1"},
                     execution_row, exchange="INE")
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        load()


def test_ec_order_terms_hold_across_market_activation_and_refuse_unverified_days():
    before, after = date(2026, 7, 3), date(2026, 7, 6)
    days = (before, after)
    _, _, _, sources, rows = ec_reviewed.read("EC2608", days)
    sessions = tuple(Session(day, datetime.combine(day, time(9, tzinfo=ZoneInfo("Asia/Shanghai"))),
                             datetime.combine(day, time(11, tzinfo=ZoneInfo("Asia/Shanghai")))) for day in days)
    assert ec_reviewed.opening_budget(rows, sources, "30m", sessions) == {before: (3, 50), after: (3, 50)}
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        ec_reviewed.read("EC2608", (date(2025, 1, 2),))
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        ec_reviewed.opening_budget(rows, sources, "1d", sessions)
    with pytest.raises(BacktestError, match="PLUS_ORDER_REPORT_FEE_UNVERIFIED"):
        ec_reviewed.opening_budget(rows, sources, "30m", sessions[:1])
