"""Dispatch and verify the fixed Newow history matrix through the Backtest Center."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import fcntl
from hashlib import sha256
from itertools import groupby, product
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode

from backtest_history import Rejected, TIMELINE_VERSION, dispatch, local_api


START = "2023-01-01"
END = "2026-12-02"
MODES = ("newow_trend", "newow_oscillation", "newow_main_rise", "newow_dual_fusion")
PERIODS = ("5m", "15m", "30m", "60m", "1d", "1w")
SCOPE_PATH = Path(__file__).resolve().parents[1] / "output/newow-full-execution-inputs-20261202/scope.json"
SCOPE_SHA256 = "0841ab2d13ca2c782ac170578e7b0555c6d098da63092fe997e0d537d22da7b2"
SHA = re.compile(r"[0-9a-f]{64}")
RUN_ID = re.compile(r"[0-9a-f]{32}")


def load_scope(path=SCOPE_PATH):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != SCOPE_SHA256:
        raise Rejected({"code": "BACKTEST_HISTORY_SCOPE_CHANGED"})
    return json.loads(raw)


def selections(scope):
    symbols = sorted({row[0] for row in scope["rank1"]})
    if len(symbols) != 57 or scope["through"] != END:
        raise Rejected({"code": "BACKTEST_HISTORY_SCOPE_INVALID"})
    for symbol, strategy, period in product(symbols, MODES, PERIODS):
        yield {"product": symbol, "strategy_id": strategy, "signal_frequency": period, "start": START, "end": END}


def member_key(selection):
    return "/".join(selection[name] for name in ("product", "strategy_id", "signal_frequency"))


def describe_scope(scope, selection):
    symbol = selection["product"]
    rank = [(day, contract) for p, day, contract in scope["rank1"]
            if p == symbol and selection["start"] <= day <= selection["end"]]
    official_sessions = scope["sessions"][symbol]
    days = sorted(day for day in official_sessions if selection["start"] <= day <= selection["end"])
    if days != [day for day, _ in rank] or not days:
        raise Rejected({"code": "BACKTEST_HISTORY_SCOPE_INVALID", "product": symbol})
    segments = []
    owner = defaultdict(list)
    for contract, rows in groupby(rank, key=lambda row: row[1]):
        dates = [day for day, _ in rows]
        if segments:
            # An old-contract close may occur on the successor's first trading day.
            owner[segments[-1]["contract"]].append(dates[0])
        segments.append({"contract": contract, "start": dates[0], "end": dates[-1]})
        owner[contract].extend(dates)
    return days, segments, dict(owner), official_sessions


def aware(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("Expected an explicit timezone")
    return at


def fill_pages(request, run_id, contract, after, through, identity):
    while after < through:
        end = min(after + timedelta(days=31), through)
        offset = 0
        expected = None
        while True:
            query = urlencode({"contract": contract, "after": after.isoformat(), "through": end.isoformat(),
                               "offset": offset, "limit": 200})
            page = request(f"/runs/{run_id}/fills?{query}")
            total = page["total"]
            if (page["run_id"] != run_id or page["contract"] != contract
                    or aware(page["after"]) != after or aware(page["through"]) != end
                    or any(page[key] != value for key, value in identity.items())
                    or type(total) is not int or total < 0 or (expected is not None and total != expected)
                    or len(page["items"]) != min(200, total - offset)):
                raise ValueError("Invalid native fill page")
            expected = total
            yield from page["items"]
            offset += len(page["items"])
            if offset == total:
                break
        after = end


def verify_run(request, scope, selection, run_id):
    try:
        if not RUN_ID.fullmatch(run_id):
            raise ValueError("Invalid run identity")
        days, segments, physical, sessions = describe_scope(scope, selection)
        run = request(f"/runs/{run_id}")
        snapshot = run["snapshot"]
        proof = run["submission_identity"]["selection_proof"]
        identity = {"signal_frequency": selection["signal_frequency"], "data_revision": snapshot["data_revision"],
                    "input_sha256": snapshot["input_sha256"], "result_digest": run["result_digest"]}
        if (run["run_id"] != run_id or run["status"] != "SUCCEEDED" or run["config"]["sample_type"] != "historical"
                or proof["selection"] != selection or any(run["config"][k] != v for k, v in selection.items())
                or snapshot["continuation_policy"] != TIMELINE_VERSION or snapshot["contract_segments"] != segments
                or snapshot["physical_contracts"] != list(physical) or proof["input_sha256"] != identity["input_sha256"]
                or proof["data_revision"] != identity["data_revision"]
                or not all(SHA.fullmatch(identity[key]) for key in ("result_digest", "input_sha256"))):
            raise ValueError("Run does not cover the frozen member")
        report = request(f"/runs/{run_id}/report")
        settlements = report["native_settlements"]
        if (report["native_analysis_source"] != "rqalpha-plus/sys_analyser" or report["evaluation_trading_days"] != days
                or [row["trading_day"] for row in settlements] != days):
            raise ValueError("Unexpected settlement coverage")
        matched_attempts = {}
        for attempt in report["attempts"]:
            available = aware(attempt["signal_available_at"])
            if attempt.get("signal_bar_end") is not None and aware(attempt["signal_bar_end"]) >= available:
                raise ValueError("Signal clock precedes completion")
            if attempt["reason"] == "NATIVE_FILLED":
                key = (attempt["contract"], attempt["native_order_id"])
                if key in matched_attempts:
                    raise ValueError("Duplicate filled attempt")
                matched_attempts[key] = attempt
        native = {}
        fees = defaultdict(Decimal)
        physical_days = {contract: set(dates) for contract, dates in physical.items()}
        for fill in report["native_fills"]:
            contract, day = fill["contract"], fill["trading_day"]
            key = (contract, fill["native_trade_id"])
            opened = aware(fill["modeled_fill_at"])
            closed = aware(fill["native_fill_at"])
            fee = Decimal(fill["fee"])
            attempt = matched_attempts.pop((contract, fill["native_order_id"]))
            order_quantity = attempt.get("order_quantity", 1)
            if (key in native or type(fill["quantity"]) is not int or fill["quantity"] <= 0
                    or fill["quantity"] != order_quantity
                    or day not in physical_days[contract] or not any(aware(lo) < closed <= aware(hi) for lo, hi in sessions[day])
                    or not aware(fill["signal_available_at"]) < opened or closed - opened != timedelta(minutes=1)
                    or attempt["signal_id"] != fill["signal_id"]
                    or aware(attempt["signal_available_at"]) != aware(fill["signal_available_at"])
                    or not fee.is_finite() or fee < 0):
                raise ValueError("Invalid physical fill or execution clock")
            native[key] = fill
            fees[day] += fee
        if matched_attempts or any(Decimal(row["fees"]) != fees[row["trading_day"]] for row in settlements):
            raise ValueError("Native fees disagree with daily settlements")
        readback = {}
        for contract, calendar in physical.items():
            after = aware(sessions[calendar[0]][0][0])
            through = aware(sessions[calendar[-1]][-1][1])
            for fill in fill_pages(request, run_id, contract, after, through, identity):
                key = (contract, fill["native_trade_id"])
                if key in readback:
                    raise ValueError("Duplicate archived fill")
                readback[key] = fill
        if native != readback:
            raise ValueError("Archived fill readback disagrees with the report")
        tail = request(f"/runs/{run_id}/settlements/{days[-1]}")
        if (tail["run_id"] != run_id or tail["trading_day"] != days[-1]
                or any(tail[key] != identity[key] for key in ("result_digest", "data_revision"))
                or tail["settlement"] != settlements[-1] or Decimal(tail["fees"]) != fees[days[-1]]):
            raise ValueError("Invalid terminal settlement")
        return {"status": "ACCEPTED", "run_id": run_id, **identity, "coverage_days": len(days),
                "first_trading_day": days[0], "last_trading_day": days[-1], "physical_segments": len(segments),
                "signal_attempts": len(report["attempts"]), "fills": len(readback), "settlements": len(settlements)}
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise Rejected({"code": "BACKTEST_HISTORY_READBACK_INVALID", "run_id": run_id}) from None


def save_journal(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False, mode="w", encoding="utf-8") as stream:
        json.dump(state, stream, sort_keys=True, ensure_ascii=False, indent=2)
        stream.write("\n")
    Path(stream.name).replace(path)


def execute(request, scope, journal, *, origin, apply=False, limit=None):
    members = list(selections(scope))
    keys = {member_key(selection) for selection in members}
    state = json.loads(journal.read_bytes()) if journal.exists() else {
        "scope_sha256": SCOPE_SHA256, "origin": origin, "results": {},
    }
    if state["scope_sha256"] != SCOPE_SHA256 or state["origin"] != origin or not state["results"].keys() <= keys:
        raise Rejected({"code": "BACKTEST_HISTORY_SCOPE_CHANGED"})
    capability = request("/eligibility")
    offered = {member_key({**entry, "signal_frequency": period}) for entry in capability.get("guided", ())
               for period in entry.get("frequencies", ())}
    if not keys <= offered:
        raise Rejected({"code": "BACKTEST_HISTORY_RUNTIME_NOT_READY", "version": capability.get("version")})
    results = state["results"]
    processed = 0
    for selection in members:
        key = member_key(selection)
        if results.get(key, {}).get("status") == "ACCEPTED":
            continue
        if limit is not None and processed >= limit:
            break
        processed += 1
        try:
            if apply:
                committed = dispatch(request, selection)
                result = verify_run(request, scope, selection, committed["run_id"])
            else:
                proof = request("/preflight", selection)
                result = {"status": proof["status"], "diagnostic": proof.get("diagnostic"),
                          "preflight_id": proof.get("preflight_id")}
        except Rejected as exc:
            result = {"status": "BLOCKED", "diagnostic": exc.diagnostic}
        results[key] = result
        save_journal(journal, state)
    if len(results) == len(members) and all(result["status"] == "ACCEPTED" for result in results.values()):
        # Only the published Run archive can authorize a completed batch.
        for selection in members:
            key = member_key(selection)
            record = results.get(key)
            if record is None or verify_run(request, scope, selection, record["run_id"]) != record:
                raise Rejected({"code": "BACKTEST_HISTORY_READBACK_INVALID", "member": key})
    counts = Counter(result["status"] for result in results.values())
    return {"scope_sha256": SCOPE_SHA256, "expected": len(members), "counts": dict(counts),
            "complete": counts["ACCEPTED"] == len(members)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--scope", type=Path, default=SCOPE_PATH, help="absolute path to the frozen scope JSON")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if not args.scope.is_absolute():
        parser.error("--scope must be an absolute path")
    try:
        scope = load_scope(args.scope)
        journal = args.journal.resolve()
        journal.parent.mkdir(parents=True, exist_ok=True)
        with journal.with_name(journal.name + ".lock").open("a+b") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Rejected({"code": "BACKTEST_HISTORY_BATCH_ALREADY_RUNNING"}) from None
            summary = execute(local_api(args.origin), scope, journal, origin=args.origin.rstrip("/"),
                              apply=args.apply, limit=args.limit)
    except Rejected as exc:
        print(json.dumps({"diagnostic": exc.diagnostic}, ensure_ascii=False))
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"diagnostic": {"code": "BACKTEST_HISTORY_BATCH_UNAVAILABLE"}}))
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["complete"] else 2


if __name__ == "__main__":
    raise SystemExit("REFERENCE_STRATEGY_RETIRED")
