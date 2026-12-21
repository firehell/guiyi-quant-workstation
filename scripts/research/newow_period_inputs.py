"""Freeze physical 30m and 60m inputs for the registered Newow period comparison."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timedelta
from functools import cache
from itertools import groupby
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace

from app.api.workstation_settings import PROFILE, RANK1_REPLAY, profile
from app.backtest_center.codec import digest
from app.backtest_center.contracts import BacktestSelection
from app.backtest_center.rank1_replay import CFFEX_REPLAY_POLICY
from app.backtest_center.selection import SelectionBlocked, _POLICY, _dated_sessions, load_selection_plan
from app.backtest_center.store import RunStore
from app.backtest_center.worker import default_store_path
from app.db.readonly import readonly_transaction
from app.db.session import SessionLocal
from app.market_data.aggregation import SessionWindow, expected_intraday_ends
from app.market_data.catalog import CatalogError
from app.market_data.composition import build_market_data_service
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.market_data_service import MarketDataError
from app.runtime_handover import runtime_directory
from sqlalchemy.exc import OperationalError

from phase1_paired_run import write_json


ROOT = Path(__file__).resolve().parents[2]
COVERAGE = ROOT / "docs/research/phase1-market-coverage.csv"
PREVIOUS = ROOT / "output/phase1-paired-202612"
OUTPUT = ROOT / "output/newow-period-202612"
WINDOWS = {"year": ("2025-01-02", "2025-12-31"), "scope": ("2026-11-16", "2026-12-01")}
FREQUENCIES = ("30m", "60m")
PRIOR_BARS = 120
SHA256 = re.compile(r"^[0-9a-f]{64}$")
CFFEX_RUNS = {
    "ic": ("18c794029cf644bbaa89906332e55d8d",
           "e0bc3c43fc5c07517ab010a9cf82bcfced9554e8a7a3a4bb83f47a8c25b2cb22",
           "907b4d9204a593934bc67d69600712435fee329d4cc7788ccbde830462fe5673"),
    "im": ("0aa6ad680d9b4120adc4b1da0177850f",
           "32e0c091ab5d8bf40eb154e92450f4e45438379a48f7900268c139fbe4490c7c",
           "386fc0487897896d9ba2829555f0e0f1298cf2c0cc9c51508bc84d64840e4b9f"),
}


class InputBlocked(SelectionBlocked):
    def __init__(self, code, day, contract, **details):
        super().__init__(code, day, contract=contract)
        self.details = details

    def diagnostic(self):
        return {**super().diagnostic(), **self.details}


def registered_products():
    with COVERAGE.open(encoding="utf-8", newline="") as stream:
        products = sorted({row["symbol"].lower() for row in csv.DictReader(stream)})
    if len(products) != 43:
        raise ValueError("PERIOD_REGISTERED_PRODUCT_COUNT_CONFLICT")
    return products


def check_input(snapshot, identity):
    payload = snapshot["payload"]
    keys = ("product", "frequency", "since", "through")
    if tuple(payload[key] for key in keys) != identity or digest(payload) != snapshot["sha256"]:
        raise ValueError("PERIOD_INPUT_IDENTITY_CONFLICT")
    _, frequency, _, _ = identity
    sessions = payload["sessions"]
    for segment in payload["segments"]:
        warmup, first, last = (segment[name] for name in ("warmup", "start", "end"))
        prefix_open = datetime.fromisoformat(sessions[first][0][0])
        actual = tuple(datetime.fromisoformat(row[0]) for row in segment["signal_bars"])
        if sum(end < prefix_open for end in actual) < PRIOR_BARS:
            raise SelectionBlocked("PERIOD_PHYSICAL_WARMUP_INCOMPLETE", date.fromisoformat(first),
                                   contract=segment["contract"])
        expected = tuple(
            end
            for day, windows in sorted(sessions.items()) if warmup <= day <= last
            for end in expected_intraday_ends(tuple(
                SessionWindow(datetime.fromisoformat(start), datetime.fromisoformat(end))
                for start, end in windows
            ), frequency)
        )
        if actual != expected:
            raise SelectionBlocked("PERIOD_PHYSICAL_SIGNAL_ENDPOINT_MISMATCH", date.fromisoformat(first),
                                   contract=segment["contract"])


@cache
def cffex_archive(product):
    run_id, result_sha, mapping_sha = CFFEX_RUNS[product]
    store = RunStore.open_reader(default_store_path())
    published = store.research_publication(run_id)
    run = store.get(run_id)
    proof = run["submission_identity"]["selection_proof"]
    rows = proof["rank1_proof"]
    policies = sorted({row["replay_policy"] for row in rows if "replay_policy" in row})
    if (published["result_digest"] != result_sha or run["result_digest"] != result_sha
            or (published["config"]["product"], published["config"]["signal_frequency"]) != (product, "30m")
            or published["snapshot"]["evaluation_trading_days"] != [row["trading_day"] for row in rows]
            or policies != [CFFEX_REPLAY_POLICY]
            or digest({"policy": [_POLICY, *policies], "rows": rows}) != mapping_sha
            or proof["mapping_sha256"] != mapping_sha
            or len(rows) != len({row["trading_day"] for row in rows})):
        raise ValueError("PERIOD_PUBLISHED_CFFEX_MAPPING_IDENTITY_CONFLICT")
    return {row["trading_day"]: row for row in rows}


def cffex_plan(market, selection):
    product, start, end = selection.product, selection.start, selection.end
    archive = cffex_archive(product)
    calendar = market.calendar_day_facts(symbol=product, since=start, through=end)
    if tuple(day for day, _ in calendar) != tuple(start + timedelta(days=i) for i in range((end - start).days + 1)):
        raise SelectionBlocked("TRADING_CALENDAR_MISSING")
    current = tuple((row.trade_date, row.contract) for row in market.main_contracts(
        symbol=product, since=start, through=end,
    ))
    expected = tuple(day for day, trade in calendar if trade)
    if not expected or tuple(day for day, _ in current) != expected:
        raise SelectionBlocked("MAIN_CONTRACT_MAP_UNVERIFIED")
    rows = []
    for day, contract in current:
        row = archive.get(day.isoformat())
        if row is None:
            raise SelectionBlocked("PERIOD_PUBLISHED_CFFEX_RANK1_DAY_MISSING", day, contract=contract)
        if row["contract"] != contract:
            raise SelectionBlocked("MAIN_CONTRACT_MAP_CONFLICT", day, contract=contract)
        opened = _dated_sessions(market, product, day)[0][0]
        previous = market.previous_trading_day(product, day)
        prior_windows = _dated_sessions(market, product, previous)
        if (row.get("replay_policy") != CFFEX_REPLAY_POLICY
                or row["source_day"] != previous.isoformat()
                or row["source_sessions_sha256"] != digest(prior_windows)
                or row["source_closed_at"] != prior_windows[-1][1]
                or row["first_session_open"] != opened
                or not SHA256.fullmatch(row["evidence_sha256"])
                or not datetime.fromisoformat(row["source_closed_at"]) <= datetime.fromisoformat(
                    row.get("source_available_at", row["source_closed_at"])
                ) < datetime.fromisoformat(opened)):
            raise SelectionBlocked("PERIOD_PUBLISHED_CFFEX_RANK1_CLOCK_UNVERIFIED", day, contract=contract)
        rows.append(row)
    segments = []
    for contract, group in groupby(rows, key=lambda row: row["contract"]):
        days = [row["trading_day"] for row in group]
        segments.append({"contract": contract, "start": days[0], "end": days[-1]})
    return SimpleNamespace(segments=segments, rank1_proof=rows,
                           mapping_sha256=digest({"policy": [_POLICY, CFFEX_REPLAY_POLICY], "rows": rows}))


def inspect_slice_gap(market, product, contract, frequency, warmup, first, last, error):
    diagnostic = {}
    day = first
    if error.code == "DATASET_OR_PARTITION_MISSING":
        absent = []
        for trading_day, trading in market.calendar_day_facts(symbol=product, since=warmup, through=last):
            if not trading:
                continue
            try:
                market.query_contract_trading_days(ContractTradingDayQuery(
                    product, contract, BarFrequency(frequency), trading_day, trading_day,
                ))
            except MarketDataError as exc:
                absent.append({"trading_day": trading_day.isoformat(), "code": exc.code})
        if absent:
            day = date.fromisoformat(absent[0]["trading_day"])
        diagnostic["physical_day_gaps"] = absent
    return InputBlocked(error.code, day, contract, first_owner_day=first, physical_since=warmup,
                        physical_through=last, **diagnostic)


def inspect_opening_listing(product, frequency, start, end):
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=15):
        market = build_market_data_service(session)
        days = market.calendar_day_facts(symbol=product, since=date.fromisoformat(start), through=date.fromisoformat(end))
        first = next((day for day, trading in days if trading), None)
        if first is None:
            return None
        owners = market.main_contracts(symbol=product, since=first, through=first)
        if len(owners) != 1 or owners[0].trade_date != first:
            return None
        contract = owners[0].contract
        listed = market.contract_lifecycle_start(symbol=product, contract=contract)
        through = first - timedelta(days=1)
        dated = tuple(day for day, trade in market.calendar_day_facts(symbol=product, since=listed, through=through)
                      if trade)
        expected = tuple(end for day in dated for end in expected_intraday_ends(
            market.session_windows(symbol=product, trading_day=day), frequency,
        ))
        if len(expected) >= PRIOR_BARS:
            return None
        result = market.query_contract_trading_days(ContractTradingDayQuery(
            product, contract, BarFrequency(frequency), listed, through,
        ))
        if tuple(bar.bar_end for bar in result.bars) != expected:
            return None
    return InputBlocked("BACKTEST_PHYSICAL_WARMUP_BEFORE_LISTING", first, contract,
                        physical_listing_day=listed, available_prior_bars=len(expected),
                        available_prior_trading_days=dated, initial_resolver_code="TRADING_SESSION_MISSING")


def read_canonical(product, frequency, start, end, *, archived_rank1):
    selected = BacktestSelection(product=product, signal_frequency=frequency, strategy_id="newow_trend",
                                 start=date.fromisoformat(start), end=date.fromisoformat(end))
    plan = None if archived_rank1 else load_selection_plan(selected, checkpointed=True)
    segments = []
    sessions = {}
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=90):
        market = build_market_data_service(session)
        if archived_rank1:
            plan = cffex_plan(market, selected)
        for index, part in enumerate(plan.segments):
            first, last = (date.fromisoformat(part[key]) for key in ("start", "end"))
            successor = plan.segments[index + 1]["start"] if index + 1 < len(plan.segments) else part["end"]
            contract = part["contract"]
            warmup = first
            prior_count = 0
            try:
                listed = market.contract_lifecycle_start(symbol=product, contract=contract)
                while prior_count < PRIOR_BARS:
                    warmup = market.previous_trading_day(product, warmup)
                    if warmup < listed:
                        raise SelectionBlocked("BACKTEST_PHYSICAL_WARMUP_BEFORE_LISTING", warmup, contract=contract)
                    prior_count += len(expected_intraday_ends(
                        market.session_windows(symbol=product, trading_day=warmup), frequency,
                    ))
                for day, trade in market.calendar_day_facts(
                    symbol=product, since=warmup, through=date.fromisoformat(successor),
                ):
                    if trade and day.isoformat() not in sessions:
                        sessions[day.isoformat()] = _dated_sessions(market, product, day)
                result = market.query_contract_trading_days(ContractTradingDayQuery(
                    product, contract, BarFrequency(frequency), warmup, last,
                ))
            except (CatalogError, MarketDataError) as exc:
                raise inspect_slice_gap(market, product, contract, frequency, warmup, first, last, exc) from exc
            bars = [[bar.bar_end.isoformat(), *[str(getattr(bar, key)) for key in ("open", "high", "low", "close")]]
                    for bar in result.bars]
            segments.append(dict(part, warmup=warmup.isoformat(), through=successor, signal_bars=bars))
    return dict(product=product, frequency=frequency, since=start, through=end, segments=segments, sessions=sessions,
                rank1=list(plan.rank1_proof), mapping_sha256=plan.mapping_sha256)


def preserve_gap(path, stem, previous):
    retained = path.with_name(f"{stem}-initial-resolver-gap.json")
    if previous is not None and not retained.exists():
        write_json(retained, previous, immutable=True)


def process(cell, previous_inputs, reuse_only):
    cohort, product, frequency = cell
    start, end = WINDOWS[cohort]
    identity = (product, frequency, start, end)
    stem = "-".join(cell)
    path = OUTPUT / f"{stem}-input.json"
    gap_path = OUTPUT / f"{stem}-gap.json"
    if path.exists():
        check_input(json.loads(path.read_bytes()), identity)
        return stem, "retained", None
    archive = product in CFFEX_RUNS
    prior_gap = json.loads(gap_path.read_bytes()) if gap_path.exists() else None
    if prior_gap is not None:
        code = prior_gap["code"]
        needs_followup = code == "TRADING_SESSION_MISSING" or (archive and (
            code == "POINT_IN_TIME_RANK1_EVIDENCE_MISSING"
            or (code == "DATASET_OR_PARTITION_MISSING" and "physical_since" not in prior_gap)
        ))
        if reuse_only or not needs_followup:
            return stem, "gap", code
    previous = PREVIOUS / path.name
    prior_sha = previous_inputs.get(stem)
    try:
        if prior_sha and previous.exists():
            snapshot = json.loads(previous.read_bytes())
            if snapshot["sha256"] != prior_sha:
                raise ValueError("PERIOD_OLD_REGISTRATION_INPUT_CONFLICT")
            source = "prior_frozen_paired_input"
        elif reuse_only:
            return stem, "deferred", None
        else:
            payload = read_canonical(product, frequency, start, end, archived_rank1=archive)
            if archive:
                run_id, result_sha, mapping_sha = CFFEX_RUNS[product]
                payload["rank1_archive"] = {"run_id": run_id, "result_sha256": result_sha,
                                            "full_mapping_sha256": mapping_sha}
            snapshot = {"sha256": digest(payload), "payload": payload}
            source = "canonical_market_data_service_with_published_cffex_rank1" if archive else "canonical_market_data_service"
        check_input(snapshot, identity)
        write_json(path, snapshot, immutable=True)
        if prior_gap is not None:
            preserve_gap(gap_path, stem, prior_gap)
            gap_path.unlink()
        return stem, source, snapshot["sha256"]
    except SelectionBlocked as exc:
        if exc.code == "TRADING_SESSION_MISSING":
            try:
                exc = inspect_opening_listing(product, frequency, start, end) or exc
            except (CatalogError, MarketDataError, SelectionBlocked):
                pass
        diagnostic = json.loads(json.dumps(exc.diagnostic(), default=str))
    except (MarketDataError, CatalogError) as exc:
        diagnostic = {"code": exc.code}
    except OperationalError as exc:
        # A database transport failure cannot establish a market-data gap.
        return stem, "retryable_infrastructure", getattr(exc.orig, "sqlstate", None)
    error = {
        "status": "EVIDENCE_INSUFFICIENT", "cohort": cohort, "product": product, "frequency": frequency,
        "since": start, "through": end, "required_prior_bars": PRIOR_BARS, **diagnostic,
    }
    if archive:
        run_id, result_sha, mapping_sha = CFFEX_RUNS[product]
        error["rank1_archive"] = {"run_id": run_id, "result_sha256": result_sha, "full_mapping_sha256": mapping_sha}
    if prior_gap != error:
        preserve_gap(gap_path, stem, prior_gap)
        write_json(gap_path, error, immutable=prior_gap is None)
    return stem, "gap", diagnostic["code"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", choices=WINDOWS, action="append")
    parser.add_argument("--product", type=str.lower, choices=registered_products(), action="append")
    parser.add_argument("--frequency", choices=FREQUENCIES, action="append")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--reuse-only", action="store_true")
    args = parser.parse_args()
    if not args.reuse_only:
        values, _ = profile(runtime_directory() / PROFILE)
        os.environ.update({name: values[name] for name in RANK1_REPLAY if name in values})
    OUTPUT.mkdir(parents=True, exist_ok=True)
    index = json.loads((PREVIOUS / "index.json").read_bytes())
    if index["registration"]["id"] != "phase1-p12-newow-trend-vs-donchian-60m-v1":
        raise ValueError("PERIOD_OLD_REGISTRATION_ID_CONFLICT")
    previous_inputs = {
        row["id"].removesuffix("-tier0"): row["conditions"]["input_manifest_sha256"]
        for row in index["pairs"] if row["tier"] == 0 and "conditions" in row
    }
    cells = [
        (cohort, product, frequency)
        for product in (args.product or registered_products())
        for cohort in (args.cohort or WINDOWS)
        for frequency in (args.frequency or FREQUENCIES)
    ]
    statuses = Counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [(cell, pool.submit(process, cell, previous_inputs, args.reuse_only)) for cell in cells]
        for cell, job in jobs:
            try:
                stem, status, detail = job.result()
            except (KeyError, TypeError, ValueError, OSError) as exc:
                stem, status, detail = "-".join(cell), "worker_input_invalid", type(exc).__name__
            statuses[status] += 1
            print(json.dumps({"cell": stem, "status": status, "detail": detail}), flush=True)
    print(json.dumps({"summary": statuses}), flush=True)
    return int(bool(statuses["retryable_infrastructure"] or statuses["worker_input_invalid"]))


if __name__ == "__main__":
    raise SystemExit(main())
