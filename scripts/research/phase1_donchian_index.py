"""Verify each saved P1-10 native result against its physical inputs and index coverage."""

import argparse
import csv
import gzip
import json
from pathlib import Path

from app.backtest_center.codec import digest
from phase1_donchian_verify import verify


def windows(products):
    for product in products:
        for group, frequency, start, end in (
            ("scope", "60m", "2026-11-16", "2026-12-01"),
            ("longd1", "1d", "2026-11-16", "2026-12-01"),
            ("d1scope", "1d", "2026-11-16", "2026-11-19"),
            ("d1base", "1d", "2026-11-16", "2026-11-19"),
        ):
            yield group, product, frequency, start, end
    for frequency in ("60m", "1d"):
        yield "pilot", "jm", frequency, "2025-01-02", "2025-01-27"
        yield "pilot", "rb", frequency, "2026-12-01", "2026-12-02"
        yield "year", "jm", frequency, "2025-01-02", "2025-12-31"
    for product in ("jm", "rb"):
        yield "daily", product, "1d", "2026-11-30", "2026-11-30"
        yield "legacy", product, "1d", "2026-11-04", "2026-11-19"
        yield "short", product, "1d", "2026-11-16", "2026-11-19"


def index(evidence, products, bundle):
    reviewed = evidence / "reviewed"
    rows = []
    variants = ("20/10", "18/10", "22/10", "20/9", "20/11")
    for group, product, freq, start, end in windows(products):
        stem = f"{group}-{product}-{freq}"
        original = evidence / f"{stem}-input.json"
        eligibility = evidence / f"{stem}-eligibility.json"
        receipts = list(sorted(reviewed.glob(stem + "-v*-c*-l*.json")))
        cash_receipt = reviewed / f"{stem}-cash.json"
        if cash_receipt.exists():
            receipts.append(cash_receipt)
        if not receipts:
            if not eligibility.exists() and group == "d1base":
                continue
            receipts = [eligibility]
        for receipt in receipts:
            trial = json.loads(receipt.read_bytes())
            variant, stress, direction = variants[0], 0, "both"
            if receipt == cash_receipt:
                direction = "cash"
            elif receipt != eligibility:
                variant_tag, cost_tag, direction_tag = receipt.stem.split("-")[-3:]
                variant, stress = variants[int(variant_tag[1:])], int(cost_tag[1:])
                direction = {"l0": "both", "l1": "long_only"}[direction_tag]
            result = dict(cohort=group, product=product, frequency=freq, start=start, end=end,
                          variant=variant, stress=stress, direction=direction,
                          input=str(original) if original.is_file() else "", receipt=str(receipt),
                          missing_day=trial.get("day") or "", contract=trial.get("contract") or "")
            if result["missing_day"] == "None":
                result["missing_day"] = ""
            if trial.get("code"):
                result["status"] = trial["code"]
                if not result["contract"]:
                    result["contract"] = ",".join(
                        segment["contract"] for segment in trial.get("publication_by_segment", [])
                        if segment.get("code") == trial["code"] and segment.get("day") == trial.get("day")
                    )
            else:
                raw = reviewed / "runs" / (trial["run_id"] + ".json.gz")
                run = json.loads(gzip.decompress(raw.read_bytes()))
                if run["result_sha256"] != trial["result_sha256"]:
                    raise ValueError(f"Receipt digest mismatch: {receipt.name}")
                snapshot = run["snapshot"]
                config_id = digest(snapshot)
                if (config_id != run["configuration_id"]
                        or digest([config_id, run["result_sha256"]]) != trial["run_id"]):
                    raise ValueError(f"Run identity mismatch: {receipt.name}")
                expected_params = [int(n) for n in variant.split("/")]
                if (snapshot["direction"], snapshot["stress"], snapshot["params"]) != (
                    direction, stress, expected_params
                ):
                    raise ValueError(f"Trial labels mismatch: {receipt.name}")
                payload = json.loads(original.read_bytes())["payload"]
                if (payload["product"], payload["frequency"], payload["since"], payload["through"]) != (
                    product, freq, start, end
                ):
                    raise ValueError(f"Market window mismatch: {receipt.name}")
                result.update(verify(raw, original, bundle), artifact=str(raw),
                              result_sha256=run["result_sha256"], status="VERIFIED")
            rows.append(result)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--coverage", type=Path, default=Path("docs/research/phase1-market-coverage.csv"))
    args = parser.parse_args()
    with args.coverage.open(encoding="utf-8") as stream:
        products = sorted({row["symbol"].lower() for row in csv.DictReader(stream)})
    rows = index(args.evidence, products, args.bundle)
    keys = dict.fromkeys(k for row in rows for k in row if k != "status")
    with args.output.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, [*keys, "status"], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} indexed decisions; {sum(r['status'] == 'VERIFIED' for r in rows)} verified")
