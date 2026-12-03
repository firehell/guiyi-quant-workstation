"""Run the frozen May 2026 FU natural-position acceptance sample on local Plus data."""

from datetime import date, datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import pickle
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "services/quant-api"), str(ROOT / "packages/quant-core")]

from app.backtest_center.codec import digest, encode
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import NativeConfig, preflight
from app.backtest_center.provenance import code_digest
from app.backtest_center.rollover_trial import execute_rollover_trial
from app.market_data.newow.rank1_causality import Rank1CausalInput, Rank1PhysicalFact, validate_rank1_as_known

OLD, NEW = "FU2606", "FU2609"
WARMUP, START, ROLL, SUCCESSOR = (date.fromisoformat(s) for s in
                                  ("2026-05-13", "2026-05-15", "2026-05-18", "2026-05-19"))
RATE_SOURCE = ROOT / "output/newow-full-execution-inputs-20261202/rqdata-trading-parameters/fu-01.json.gz"
RANK_SOURCE = ROOT / "output/newow-rollover-fu-20261202"
PHYSICAL = re.compile(r"FU[0-9]{2}(?:0[1-9]|1[0-2])")


def checked_read(path, expected_sha):
    content = path.read_bytes()
    if sha256(content).hexdigest() != expected_sha:
        raise BacktestError("ROLLOVER_TRIAL_SOURCE_DIGEST_MISMATCH")
    return content


def active(rows):
    return tuple(sorted({row["order_book_id"] for row in rows
                        if PHYSICAL.fullmatch(row.get("order_book_id", ""))
                        and date.fromisoformat(row["listed_date"]) <= START < date.fromisoformat(row["de_listed_date"])}))


def rank_proof(bundle, packets):
    import h5py

    provider_sha = "130392ce92fd2eb3a24d402990030eb7369c03829cd0729c3071c37d14e0c19f"
    catalog_sha = "1b1e46fbc360af5fdfeb4065333b542c34347c683b1a6c5cc766ccfa88abf0c2"
    provider = json.loads(checked_read(RANK_SOURCE / "rqdata-rank1-full-scope.json", provider_sha))
    catalog = json.loads(checked_read(RANK_SOURCE / "rank1-screen-inputs.json", catalog_sha))
    universe = active(provider["instruments"])
    with (bundle / "instruments.pk").open("rb") as file:
        native_universe = active(pickle.load(file))
    if (provider["rank"], provider["rule"]) != (1, 2) or not universe or universe != native_universe:
        raise BacktestError("ROLLOVER_TRIAL_RANK1_UNIVERSE_UNVERIFIED")
    catalog_rows = {date.fromisoformat(day): (contract, previous) for product, day, contract, previous in catalog["rows"]
                    if product == "fu" and START <= date.fromisoformat(day) <= ROLL}
    if catalog_rows != {START: (OLD, "2026-05-14"), ROLL: (NEW, START.isoformat())} or any(
        provider["mapping"]["fu"].get(day.isoformat()) != owner for day, (owner, _) in catalog_rows.items()
    ):
        raise BacktestError("ROLLOVER_TRIAL_RANK1_MAP_CONFLICT")
    packet = packets[OLD]
    day_bounds = {
        day: (min(s.start for s in packet.sessions if s.day == day), max(s.end for s in packet.sessions if s.day == day))
        for day in catalog_rows
    }
    first, last = day_bounds[START], day_bounds[ROLL]
    clock = catalog["clocks"]["fu"]
    if tuple(map(datetime.fromisoformat, clock[START.isoformat()])) != first or tuple(map(datetime.fromisoformat, clock[ROLL.isoformat()])) != last:
        raise BacktestError("ROLLOVER_TRIAL_MARKET_CLOCK_CONFLICT")

    facts = []
    with h5py.File(bundle / "futures.h5", "r") as daily:
        day_code = int(START.strftime("%Y%m%d"))
        for code in universe:
            rows = [row for row in daily[code][:] if int(row["datetime"]) // 1_000_000 == day_code]
            if len(rows) != 1:
                raise BacktestError("ROLLOVER_TRIAL_RANK1_DAILY_FACTS_MISSING")
            facts.append(Rank1PhysicalFact(code, Decimal(str(rows[0]["volume"])), Decimal(str(rows[0]["open_interest"]))))
    record, = validate_rank1_as_known((Rank1CausalInput(
        "fu", ROLL, START, first[1], last[0], universe, tuple(facts),
        provider["mapping"]["fu"][ROLL.isoformat()], catalog_rows[ROLL][0],
    ),))
    return {"old_contract": OLD, "new_contract": record.contract, "trading_day": ROLL.isoformat(),
            "switch_at": record.decision_session_open.isoformat(), "prior_day": START.isoformat(),
            "prior_close": record.source_bar_end.isoformat(), "rank1_eligible_contracts": len(universe),
            "provider_mapping_sha256": provider_sha, "catalog_scope_sha256": catalog_sha,
            "old_leg_scope": "FROZEN_PHYSICAL_WITH_HISTORICAL_MAP_AGREEMENT",
            "source_policy": "前一交易日量仓双首及历史映射对齐。旧腿使用冻结物理合约，供应商原始发布时间未证实。"}


def dated_terms(packets):
    artifact_sha = "81de75ed897fb7cee39f385189868d87f0429e0cdfbd7a42536fc25bb66cceb2"
    raw = json.loads(gzip.decompress(checked_read(RATE_SOURCE, artifact_sha)))
    rows_sha = raw.pop("sha256")
    if digest(raw) != rows_sha:
        raise BacktestError("ROLLOVER_TRIAL_COST_ROW_DIGEST_MISMATCH")
    terms = {}
    for code, packet in packets.items():
        required = set(packet.days) | {SUCCESSOR}
        matching = [row for row in raw["rows"]
                    if row["contract"] == code and date.fromisoformat(row["trading_day"]) in required]
        rows = {date.fromisoformat(row["trading_day"]): row for row in matching}
        if len(rows) != len(matching) or required != rows.keys() or any(
            not Decimal(0) < Decimal(row["min_order_quantity"]) <= Decimal(1) <= Decimal(row["max_order_quantity"])
            or row["trade_unit"] != "10吨/手" for row in rows.values()
        ):
            raise BacktestError("ROLLOVER_TRIAL_COST_OR_MINIMUM_UNVERIFIED")
        margin_fields = ("long_margin_ratio", "short_margin_ratio")
        if len({tuple(row[name] for name in margin_fields) for row in rows.values()}) != 1:
            raise BacktestError("ROLLOVER_TRIAL_SETTLEMENT_MARGIN_BOUNDARY_UNVERIFIED")
        active_rows = {day: rows[day] for day in packet.days}
        terms[code] = DatedCosts(RATE_SOURCE, artifact_sha, digest(list(active_rows.values())), active_rows,
                                 active_rows, code, "fu_may2026_reviewed_terms_trial_v1", (), {})
    return terms


def main(bundle: Path, output: Path):
    config = NativeConfig(OLD, WARMUP, START, ROLL, Decimal("100000"), Decimal(1), 0, "historical")
    with bundle_access(bundle):
        from dataclasses import replace
        packets = {code: preflight(replace(config, contract=code), bundle) for code in (OLD, NEW)}
        proof = rank_proof(bundle, packets)
        proof["code_sha256"] = digest({
            "native": code_digest(),
            "rollover": sha256((ROOT / "services/quant-api/app/backtest_center/rollover_trial.py").read_bytes()).hexdigest(),
            "trial_inputs": sha256(Path(__file__).read_bytes()).hexdigest(),
        })
        terms = dated_terms(packets)
        result = execute_rollover_trial(config, packets, terms, proof)
        with output.open("x", encoding="utf-8") as file:
            file.write(encode(result) + "\n")
        print(result["status"], result["run_id"], len(result["fills"]), len(result["settlements"]), flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: Plus Python -I -B tools/run_fu_rollover_trial.py BUNDLE RESULT_JSON")
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]))
