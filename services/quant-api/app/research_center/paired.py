"""Read the registered paired research archive and verify its original native Runs."""

from datetime import date
from decimal import Decimal, DecimalException
from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.backtest_center.codec import digest
from app.core.env import PROJECT_ROOT
from app.research_result_files import MAX_BYTES, ResultFileError, read_result_file, safe_result_root


SCHEMA = "phase1_paired_v1"
REGISTRATION = "phase1-p12-newow-trend-vs-donchian-60m-v1"
ARCHIVE_DIRECTORY = "phase1-paired-202612"
DEVELOP_ARCHIVE_ROOT = PROJECT_ROOT / "output" / ARCHIVE_DIRECTORY
COST_TIERS = (("1", 1), ("1.5", 2), ("2", 3))
PairSide = Literal["strategy", "baseline"]
EvidenceKind = Literal["fills", "settlements"]
PairId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
SHA256 = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class PairedEvidenceError(ValueError):
    """A comparison or its bound original is unavailable."""


class Conditions(BaseModel):
    currency: Literal["CNY"]
    initial_capital: Literal["1000000"]
    risk_fraction: Literal["0.005"]
    atr_multiple: Literal["2"]
    direction: Literal["long_only"]
    commission_multiplier: Literal["1", "1.5", "2"]
    slippage_ticks: Literal[1, 2, 3]
    interval: Literal["60m"]
    input_manifest_sha256: SHA256
    execution_policy: Literal["phase1_paired_physical_next_minute_v1"]
    initial_position: Literal["FLAT"]
    atr_bars: Literal[20]
    warmup_bars: Literal[120]
    qualification: Literal["DESCRIPTIVE_HISTORICAL"]


class RunReference(BaseModel):
    id: SHA256
    artifact: str
    sha256: SHA256
    fills_count: int = Field(ge=0)
    settlements_count: int = Field(gt=0)


class Runs(BaseModel):
    strategy: RunReference
    baseline: RunReference


class Pair(BaseModel):
    id: PairId
    product: Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{1,8}$")]
    interval: Literal["60m", "1d"]
    start: date
    end: date
    cohort: Literal["year", "scope"]
    tier: Literal[0, 1, 2]
    status: Literal["COMPLETE", "EVIDENCE_INSUFFICIENT"]
    reason: str | None = None
    day: date | None = None
    contract: str | None = None
    conditions: Conditions | None = None
    metrics: dict | None = None
    runs: Runs | None = None

    def identity(self) -> dict:
        return self.model_dump(mode="json", include={"id", "product", "interval", "start", "end", "cohort", "tier"})


class Registration(BaseModel):
    id: Literal[REGISTRATION]


class Index(BaseModel):
    schema_version: Literal[SCHEMA]
    registration: Registration
    pairs: list[Pair]


def _require(accepted: bool, code: str = "PAIRED_EVIDENCE_INVALID") -> None:
    if not accepted:
        raise PairedEvidenceError(code)


def _amount(raw: str) -> Decimal:
    _require(isinstance(raw, str))
    number = Decimal(raw)
    _require(number.is_finite())
    return number


def _read_run(root: Path, reference: RunReference, conditions: Conditions, side: PairSide) -> dict:
    expected_name = f"{reference.id}.json"
    _require(reference.artifact == expected_name)
    try:
        raw = read_result_file(root / expected_name)
    except ResultFileError as exc:
        raise PairedEvidenceError("PAIRED_RUN_UNAVAILABLE") from exc
    _require(len(raw) <= MAX_BYTES and sha256(raw).hexdigest() == reference.sha256, "PAIRED_RUN_DIGEST_MISMATCH")
    run = json.loads(raw)
    snapshot, result = run["snapshot"], run["result"]
    configuration_id, result_sha = digest(snapshot), digest(result)
    _require(run["run_id"] == reference.id == digest([configuration_id, result_sha])
             and run["configuration_id"] == configuration_id and run["result_sha256"] == result_sha,
             "PAIRED_RUN_IDENTITY_MISMATCH")
    strategy_id = "newow_trend" if side == "strategy" else "donchian_breakout_v1"
    _require(run["input_manifest_sha256"] == conditions.input_manifest_sha256
             and snapshot["input_sha256"] == digest([conditions.input_manifest_sha256, snapshot["inputs"]])
             and snapshot["conditions"] == conditions.model_dump()
             and snapshot["registration"] == REGISTRATION and snapshot["pair_side"] == side
             and snapshot["strategy_id"] == strategy_id and snapshot["direction"] == conditions.direction
             and snapshot["execution_policy_version"] == conditions.execution_policy
             and snapshot["frequency"] == conditions.interval and snapshot["stress"] == conditions.slippage_ticks - 1,
             "PAIRED_CONDITIONS_MISMATCH")
    _require("diagnostic" not in result and result["summary"]["currency"] == conditions.currency)
    report = result["report"]
    _require(report["initial_position"] == conditions.initial_position
             and _amount(report["evaluation_initial_equity"]) == _amount(conditions.initial_capital))
    fills, settlements = report["native_fills"], report["native_settlements"]
    _require(isinstance(fills, list) and isinstance(settlements, list)
             and len(fills) == reference.fills_count and len(settlements) == reference.settlements_count,
             "PAIRED_RUN_COUNT_MISMATCH")
    return run


def _run_metrics(run: dict) -> tuple[dict, list[str], list[Decimal]]:
    result = run["result"]
    report = result["report"]
    settlements = report["native_settlements"]
    fills = report["native_fills"]
    contracts = set(run["snapshot"]["physical_contracts"])
    initial = _amount(report["evaluation_initial_equity"])
    previous = peak = initial
    drawdown = fees = Decimal(0)
    days, returns = [], []
    for row in settlements:
        day = row["trading_day"]
        _require(not days or day > days[-1], "PAIRED_CALENDAR_MISMATCH")
        _require(row["contract"] in contracts)
        equity = _amount(row["equity"])
        _require(previous == _amount(row["previous_equity"]) and equity > 0, "PAIRED_SETTLEMENT_MISMATCH")
        fees += _amount(row["fees"])
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
        days.append(day)
        returns.append(equity / previous - 1)
        previous = equity
    _require(days == report["evaluation_trading_days"], "PAIRED_CALENDAR_MISMATCH")
    traded_days = set(days)
    trade_ids = set()
    for row in fills:
        trade_id = row["native_trade_id"]
        _require(bool(trade_id) and trade_id not in trade_ids and row["trading_day"] in traded_days
                 and row["contract"] in contracts and bool(row["native_order_id"]) and bool(row["native_fill_at"])
                 and type(row["quantity"]) is int and row["quantity"] > 0
                 and _amount(row["price"]) > 0 and _amount(row["fee"]) >= 0 and row["direction"] == "LONG")
        trade_ids.add(trade_id)
    closed = {row["native_entry_id"] for row in result["trades"] if row["status"] == "CLOSED"}
    pending = {row["native_entry_id"] for row in result["trades"] if row["status"] != "CLOSED"}
    _require((closed | pending) <= trade_ids)
    return {"net_cny": previous - initial, "net_return": previous / initial - 1, "max_drawdown": drawdown,
            "fills": len(fills), "closed_trades": len(closed - pending),
            "fees_cny": fees}, days, returns


def _published_number(value: int | Decimal, registered):
    if isinstance(value, int):
        _require(type(registered) is int and value == registered, "PAIRED_SUMMARY_MISMATCH")
        return value
    # Retain the registered precision, after matching the recomputed native value.
    _require(abs(value - _amount(registered)) <= Decimal("0.0000000001"), "PAIRED_SUMMARY_MISMATCH")
    return registered


def _validate_pair(root: Path, pair: Pair) -> tuple[dict, dict]:
    conditions, references, registered = pair.conditions, pair.runs, pair.metrics
    _require(conditions is not None and references is not None and registered is not None)
    _require(pair.interval == conditions.interval
             and (conditions.commission_multiplier, conditions.slippage_ticks) == COST_TIERS[pair.tier]
             and references.strategy.id != references.baseline.id, "PAIRED_CONDITIONS_MISMATCH")
    runs = {
        "strategy": _read_run(root, references.strategy, conditions, "strategy"),
        "baseline": _read_run(root, references.baseline, conditions, "baseline"),
    }
    strategy, baseline = runs.values()
    left, right = strategy["snapshot"], baseline["snapshot"]
    _require(bool(left["inputs"]) and left["inputs"] == right["inputs"]
             and bool(left["physical_contracts"]) and left["physical_contracts"] == right["physical_contracts"],
             "PAIRED_CONDITIONS_MISMATCH")
    for snapshot in (left, right):
        _require((snapshot["product"].upper(), snapshot["start"], snapshot["end"])
                 == (pair.product.upper(), pair.start.isoformat(), pair.end.isoformat()), "PAIRED_WINDOW_IDENTITY_MISMATCH")
    left_metrics, days, left_returns = _run_metrics(strategy)
    right_metrics, right_days, right_returns = _run_metrics(baseline)
    _require(days == right_days and days and days[0] == pair.start.isoformat() and days[-1] == pair.end.isoformat(),
             "PAIRED_CALENDAR_MISMATCH")
    comparisons = {
        "days": len(days),
        "mean_daily_return_difference": sum(a - b for a, b in zip(left_returns, right_returns, strict=True)) / len(days),
        "cumulative_return_difference": left_metrics["net_return"] - right_metrics["net_return"],
        "max_drawdown_difference": left_metrics["max_drawdown"] - right_metrics["max_drawdown"],
    }
    metrics = {key: _published_number(value, registered[key]) for key, value in comparisons.items()}
    for side, values in (("strategy", left_metrics), ("baseline", right_metrics)):
        metrics[side] = {key: _published_number(value, registered[side][key]) for key, value in values.items()}
    small_sample = len(days) < 60 or min(left_metrics["closed_trades"], right_metrics["closed_trades"]) < 30
    metrics["sample_size_status"] = "SMALL_SAMPLE" if small_sample else "DESCRIPTIVE_HISTORICAL"
    _require(metrics["sample_size_status"] == registered["sample_size_status"], "PAIRED_SUMMARY_MISMATCH")
    summary = {**pair.identity(), "conditions": conditions.model_dump(), "metrics": metrics,
               "status": "COMPLETE", "physical_contracts": left["physical_contracts"],
               "runs": {side: {**getattr(references, side).model_dump(exclude={"artifact"}),
                               "strategy_id": run["snapshot"]["strategy_id"],
                               "formula_version": run["snapshot"]["formula_version"],
                               "profile_id": run["snapshot"]["profile_id"],
                               "decision_policy": run["snapshot"]["decision_policy"],
                               "result_sha256": run["result_sha256"]} for side, run in runs.items()}}
    return summary, runs


class PairedArchive:
    def __init__(self, root: Path):
        try:
            self.root = safe_result_root(root)
            path = self.root / "index.json"
            if not path.exists() and not path.is_symlink():
                self.index = None
                return
            raw = read_result_file(path)
            _require(len(raw) <= MAX_BYTES)
            self.index = Index.model_validate_json(raw)
            ids = [pair.id for pair in self.index.pairs]
            _require(len(ids) == len(set(ids)) and all(pair.start <= pair.end for pair in self.index.pairs))
        except (OSError, ValueError) as exc:
            raise PairedEvidenceError("PAIRED_INDEX_INVALID") from exc

    def _verified(self, pair: Pair) -> tuple[dict, dict]:
        if pair.status != "COMPLETE":
            raise PairedEvidenceError("PAIRED_WINDOW_INSUFFICIENT")
        try:
            return _validate_pair(self.root, pair)
        except PairedEvidenceError:
            raise
        except (OSError, ValueError, TypeError, AttributeError, KeyError, DecimalException) as exc:
            raise PairedEvidenceError("PAIRED_EVIDENCE_INVALID") from exc

    def list(self) -> dict:
        qualified, excluded = [], []
        if self.index is None:
            return {"status": "UNAVAILABLE", "registration_id": None, "comparisons": qualified, "excluded": excluded}
        for pair in self.index.pairs:
            reason = pair.reason or "PAIRED_WINDOW_INSUFFICIENT"
            if pair.status == "COMPLETE":
                try:
                    qualified.append(self._verified(pair)[0])
                    continue
                except PairedEvidenceError as exc:
                    reason = str(exc)
            fees, ticks = COST_TIERS[pair.tier]
            excluded.append({**pair.identity(), "status": "EVIDENCE_INSUFFICIENT", "reason": reason,
                             "commission_multiplier": fees, "slippage_ticks": ticks,
                             **pair.model_dump(mode="json", include={"day", "contract"}, exclude_none=True)})
        return {"status": "AVAILABLE", "registration_id": self.index.registration.id,
                "comparisons": qualified, "excluded": excluded}

    def evidence(self, pair_id: str, side: PairSide, kind: EvidenceKind, run_id: str, day: date | None,
                 offset: int, limit: int) -> dict:
        pair = next((pair for pair in self.index.pairs if pair.id == pair_id), None) if self.index else None
        if pair is None:
            raise PairedEvidenceError("PAIRED_WINDOW_NOT_FOUND")
        summary, runs = self._verified(pair)
        _require(run_id == summary["runs"][side]["id"], "PAIRED_RUN_CHANGED")
        report = runs[side]["result"]["report"]
        rows = report["native_fills" if kind == "fills" else "native_settlements"]
        if day is not None:
            rows = [row for row in rows if row["trading_day"] == day.isoformat()]
        return {"pair_id": pair_id, "side": side, "kind": kind, "run": summary["runs"][side],
                "total": len(rows), "offset": offset, "items": rows[offset:offset + limit],
                "next_offset": offset + limit if offset + limit < len(rows) else None}
