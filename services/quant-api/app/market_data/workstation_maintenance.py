"""Read retained native CLI results for the data workstation."""

from calendar import monthrange
from datetime import date, datetime
from hashlib import sha256
from itertools import islice
import json
import re

from app.market_data.after_market import _public_historical_publications
from app.market_data.after_market_history import _bytes
from app.market_data.domain import BarFrequency
from app.runtime_handover import runtime_directory


def read_contract_maintenance(symbol: str, contract: str, month: date) -> dict:
    # The operator archives existing CLI JSON by content hash. API requests
    # select an identity only; they never supply a filesystem path.
    root = runtime_directory() / "market-foundation" / "manual-maintenance" / symbol / contract
    try:
        # Bound directory enumeration before opening any files.
        candidates = tuple(islice(root.iterdir(), 129))
    except FileNotFoundError:
        return {"state": "no_evidence", "items": []}
    if len(candidates) > 128 or root.resolve() != root:
        raise ValueError("MAINTENANCE_EVIDENCE_DIRECTORY_INVALID")
    items = []
    for path in sorted(candidates):
        if re.fullmatch(r"[a-f0-9]{64}\.json", path.name) is None:
            continue
        raw = _bytes(path, max_bytes=512_000)
        if sha256(raw).hexdigest() != path.stem:
            raise ValueError("MAINTENANCE_EVIDENCE_DIGEST_MISMATCH")
        report = json.loads(raw)
        if not isinstance(report, dict) or report.get("readonly") is not False:
            raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
        if report.get("symbol") != symbol or report.get("contract") != contract:
            raise ValueError("MAINTENANCE_EVIDENCE_IDENTITY_MISMATCH")
        row = _project(report, month)
        if row:
            items.append({"receipt_sha256": path.stem, **row})
    return {"state": "available" if items else "no_evidence", "items": items}


def _project(report: dict, month: date) -> dict | None:
    command, status = report.get("command"), report.get("status")
    plan_hash = report.get("plan_sha256")
    counts = {key: report.get(key) for key in ("applied", "blocked", "failed")}
    if (report.get("schema_version") != 2 or not isinstance(status, str)
            or status not in {"passed", "partial", "failed", "blocked", "skipped_busy", "noop"}
            or not isinstance(plan_hash, str) or re.fullmatch(r"[a-f0-9]{64}", plan_hash) is None
            or any(type(value) is not int or value < 0 for value in counts.values())):
        raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
    last = month.replace(day=monthrange(month.year, month.month)[1])
    publications = []
    if command == "data.contract-session-repair":
        start = through = date.fromisoformat(str(report.get("trading_day")))
        derived = report.get("derived_frequencies", ["60m"])
        if not isinstance(derived, list):
            raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
        frequencies = ["1m", *derived]
        windows = report.get("sessions", [])
        if not isinstance(windows, list) or not all(isinstance(window, dict) for window in windows):
            raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
        windows = [{"start": _instant(window.get("start")), "end": _instant(window.get("end"))}
                   for window in windows]
        raw_publications = _public_historical_publications(report.get("publications"), (report["symbol"],))
        if raw_publications is None or len(raw_publications) != counts["applied"]:
            raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
        for record in raw_publications:
            kind, _, contract, frequency = record["dataset"]
            if (kind != "contract" or contract != report["contract"] or frequency not in frequencies
                    or (record["year"], record["month"]) != (start.year, start.month)):
                raise ValueError("MAINTENANCE_EVIDENCE_IDENTITY_MISMATCH")
            publications.append({"frequency": frequency, "content_sha256": record["file_name"][5:-8]})
    elif command == "data.contract-warmup":
        window = report.get("effective_window")
        if not isinstance(window, dict):
            raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
        start, through = (date.fromisoformat(str(window.get(key))) for key in ("start", "through"))
        frequencies = []
        windows = []
        targets = report.get("targets")
        if not isinstance(targets, list):
            raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
        for target in targets:
            if not isinstance(target, dict):
                raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
            key = target.get("dataset")
            if (not isinstance(key, list) or len(key) != 4 or key[:3] != ["contract", report["symbol"], report["contract"]]):
                raise ValueError("MAINTENANCE_EVIDENCE_IDENTITY_MISMATCH")
            if (target.get("year"), target.get("month")) == (month.year, month.month):
                frequencies.append(key[3])
                windows.append({"start": _instant(target.get("missing_start")), "end": _instant(target.get("missing_end"))})
        if not frequencies:
            return None
    else:
        raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
    if (any(item not in tuple(f.value for f in BarFrequency) for item in frequencies)
            or start > through or any(window["start"] > window["end"] for window in windows)):
        raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
    if through < month or start > last:
        return None
    return {
        "command": command, "status": status, "plan_sha256": plan_hash, "frequencies": list(dict.fromkeys(frequencies)),
        "start": start, "through": through, "sessions": windows, **counts, "publications": publications,
    }


def _instant(value: object) -> datetime:
    instant = datetime.fromisoformat(str(value))
    if instant.tzinfo is None:
        raise ValueError("MAINTENANCE_EVIDENCE_INVALID")
    return instant
