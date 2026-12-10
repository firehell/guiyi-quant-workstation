"""Read back the 44 registered P1-12 windows and publish verified local research evidence."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from phase1_paired_native import REGISTRATION, conditions, prepare_window
from phase1_paired_run import write_json
from phase1_paired_verify import verify_pair


class EvidenceUnavailable(ValueError):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.details = dict(status="EVIDENCE_INSUFFICIENT", reason=reason, **details)


def read(path, invalid):
    try:
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise EvidenceUnavailable(invalid) from None
    if not isinstance(record, dict):
        raise EvidenceUnavailable(invalid)
    return record


def registered_input(folder, stem, window):
    input_file = folder / (stem + "-input.json")
    source = read(input_file, "PAIRED_INPUT_FILE_INVALID")
    if source is None:
        eligibility = read(folder / (stem + "-eligibility.json"), "PAIRED_INPUT_ELIGIBILITY_INVALID") or {}
        if eligibility.get("status") == "excluded" and isinstance(eligibility.get("code"), str):
            raise EvidenceUnavailable(eligibility["code"], day=eligibility.get("day"), contract=eligibility.get("contract"))
        raise EvidenceUnavailable("PAIRED_INPUT_FILE_MISSING")
    try:
        payload = source["payload"]
        identity = tuple(payload[key] for key in ("product", "frequency", "since", "through"))
        valid = identity == window and digest(payload) == source["sha256"]
    except (KeyError, TypeError, ValueError):
        raise EvidenceUnavailable("PAIRED_INPUT_FILE_INVALID") from None
    if not valid:
        raise EvidenceUnavailable("PAIRED_INPUT_IDENTITY_CONFLICT")
    return input_file, source


def tier_originals(folder, stem, row, state, input_sha):
    if state is None:
        originals = read(folder / (row["id"] + "-originals.json"), "PAIRED_ORIGINALS_RECORD_INVALID")
        if originals is None:
            # Existing completed cost-tier receipts can outlive a legacy discovery failure.
            rejected = read(folder / (stem + "-execution-eligibility.json"), "PAIRED_EXECUTION_ELIGIBILITY_INVALID")
            if rejected is None:
                raise EvidenceUnavailable("PAIRED_ORIGINALS_RECORD_MISSING")
            if not isinstance(rejected.get("reason"), str):
                raise EvidenceUnavailable("PAIRED_EXECUTION_ELIGIBILITY_INVALID")
            raise EvidenceUnavailable(rejected["reason"])
    else:
        if state.get("input_sha256") != input_sha:
            raise EvidenceUnavailable("PAIRED_EXECUTION_INPUT_MISMATCH")
        status = state.get("status")
        if status == "RUNNING":
            running = state.get("running_tiers")
            if not isinstance(running, list):
                raise EvidenceUnavailable("PAIRED_EXECUTION_STATE_INVALID")
            if row["tier"] in running:
                raise EvidenceUnavailable("PAIRED_EXECUTION_INCOMPLETE")
        if status == "EVIDENCE_INSUFFICIENT" and isinstance(state.get("reason"), str):
            raise EvidenceUnavailable(state["reason"])
        if status not in {"RUNNING", "COMPLETE"} or not isinstance(state.get("originals_by_tier"), dict):
            raise EvidenceUnavailable("PAIRED_EXECUTION_STATE_INVALID")
        originals = state["originals_by_tier"].get(str(row["tier"]))
        if originals is None:
            raise EvidenceUnavailable("PAIRED_EXECUTION_TIER_NOT_REPLAYED")

    if (not isinstance(originals, dict) or originals.keys() != {"strategy", "baseline"}
            or any(not isinstance(item, dict) for item in originals.values())):
        raise EvidenceUnavailable("PAIRED_ORIGINALS_RECORD_INVALID")
    reasons = list(dict.fromkeys(item["reason"] for item in originals.values() if isinstance(item.get("reason"), str)))
    if reasons:
        raise EvidenceUnavailable(" / ".join(reasons), diagnostics=originals)
    for side, item in originals.items():
        run_id = item.get("id")
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{64}", run_id) or item.get("artifact") != run_id + ".json":
            raise EvidenceUnavailable("PAIRED_ORIGINALS_RECORD_INVALID", side=side)
        if not (folder / item["artifact"]).is_file():
            raise EvidenceUnavailable("PAIRED_ORIGINAL_FILE_MISSING", side=side, diagnostics=originals)
    return originals


def trials(coverage):
    yield "year", "jm", "2025-01-02", "2025-12-31"
    with coverage.open(encoding="utf-8") as stream:
        products = sorted({row["symbol"].lower() for row in csv.DictReader(stream)})
    for product in products:
        yield "scope", product, "2026-11-16", "2026-12-01"


def rows(folder, bundle, coverage):
    for cohort, product, start, end in trials(coverage):
        stem = f"{cohort}-{product}-60m"
        window_error = None
        preparation = None
        try:
            input_file, source = registered_input(folder, stem, (product, "60m", start, end))
            payload, input_sha = source["payload"], source["sha256"]
            state = read(folder / (stem + "-execution-state.json"), "PAIRED_EXECUTION_STATE_INVALID")
        except EvidenceUnavailable as exc:
            window_error = exc
        for tier in range(3):
            row = {"id": f"{stem}-tier{tier}", "cohort": cohort, "product": product.upper(), "interval": "60m",
                   "start": start, "end": end, "tier": tier}
            try:
                if window_error is not None:
                    raise window_error
                row["conditions"] = conditions(input_sha, tier)
                originals = tier_originals(folder, stem, row, state, input_sha)
                if preparation is None:
                    try:
                        preparation = prepare_window(payload, bundle)
                    except BacktestError as exc:
                        window_error = EvidenceUnavailable(exc.code)
                        raise window_error from None
                    except (OSError, KeyError, TypeError, ValueError):
                        window_error = EvidenceUnavailable("PAIRED_PHYSICAL_INPUT_READBACK_FAILED")
                        raise window_error from None
                links, metrics = verify_pair(folder, input_file, payload, originals, bundle, preparation)
            except EvidenceUnavailable as exc:
                yield dict(row, **exc.details)
                continue
            except (json.JSONDecodeError, UnicodeError, KeyError, TypeError, OSError):
                yield dict(row, status="EVIDENCE_INSUFFICIENT", reason="PAIRED_ORIGINAL_FILE_INVALID", diagnostics=originals)
                continue
            except ValueError as exc:
                yield dict(row, status="EVIDENCE_INSUFFICIENT", reason="PAIRED_INDEPENDENT_READBACK_FAILED",
                           verification_failure=str(exc), diagnostics=originals)
                continue
            yield dict(row, status="COMPLETE", metrics=metrics, runs=links, input_artifact=input_file.name,
                       physical_contracts=[segment["contract"] for segment in payload["segments"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--coverage", type=Path, default=Path("docs/research/phase1-market-coverage.csv"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    pairs = []
    for pair in rows(args.folder, args.bundle, args.coverage):
        pairs.append(pair)
        print(pair["id"], pair["status"], pair.get("verification_failure", pair.get("reason", "")), flush=True)
    registration = Path("docs/research/phase1-paired-registration.md")
    write_json(args.output or args.folder / "index.json", {
        "schema_version": "phase1_paired_v1", "pairs": pairs, "registration": {
            "id": REGISTRATION, "document_sha256": sha256(registration.read_bytes()).hexdigest(),
            "qualification": "DESCRIPTIVE_HISTORICAL", "cost_tiers": [0, 1, 2], "registered_windows": len(pairs) // 3,
        },
    })
    print(dict(Counter(row["status"] for row in pairs)))


if __name__ == "__main__":
    main()
