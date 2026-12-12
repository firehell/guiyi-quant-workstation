"""Capture Batch 6 in date order and lock Original model results before rendering."""

from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile

from scripts.research import subing_original_blind as blind

PROTOCOL = blind.ROOT / "docs/research/subing-original-batch6-protocol.md"
PROTOCOL_SHA = "768cff019cddadfd7259f664f3d0c452c41cd45de7078fcbbc09b92c31c829d1"
MODEL_COMMIT = "f269a84734ce80ff917a8b1a850a03145e789a28"
MODEL_ROOT = "packages/quant-core/guiyi_quant"
CASES = {"01": date(2026, 2, 12), "02": date(2026, 2, 13)}
OUTPUT = blind.ROOT / "output/subing-original-batch6/blind"
HAS_CASE = "FIRST_COMPLETED_GOLDEN_CROSS"
EMPTY = {"NO_COMPLETED_GOLDEN_CROSS", "NO_TRADING_DAY"}


def digest(content):
    return sha256(content).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def publish(path, data):
    """Atomic exclusive creation; incomplete writes cannot become a valid seal."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staging = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(staging, path)
        finally:
            staging.unlink()


def verified_model(*, model_commit=MODEL_COMMIT):
    import guiyi_quant

    repo = blind.ROOT
    sources = (
        "subing_original/decision.py", "subing_original/entry.py",
        "indicators/subing_ths.py", "indicators/subing_macd.py",
    )
    dependencies = (
        "__init__.py", "subing_original/__init__.py", "subing_original/exits.py",
        "subing_original/holding.py", "indicators/__init__.py",
        "indicators/ema.py", "indicators/macd.py", "indicators/models.py",
    )
    command = ["git", "-c", "core.fsmonitor=false"]
    actual_source = Path(guiyi_quant.__file__).resolve().parent
    diff = subprocess.run(
        [*command, "diff", "--quiet", model_commit, "--",
         *(f"{MODEL_ROOT}/{name}" for name in (*sources, *dependencies))],
        cwd=repo, check=False, capture_output=True,
    )
    if actual_source != repo / MODEL_ROOT or diff.returncode != 0:
        raise SystemExit("BATCH6_FROZEN_MODEL_MISMATCH")
    return {name: digest((actual_source / name).read_bytes()) for name in sources}


def model_outputs(body):
    from app.market_data.research_inputs import _wire, payload_hash
    from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, advance
    from guiyi_quant.subing_original.entry import ORIGINAL_REVIEWED, DailyBackground, EntryObservation

    previous, current = body["context"][-2:]
    daily = body["prior_daily"]
    cutoff, prev_at, d1_at = (datetime.fromisoformat(row["bar_end"]) for row in (current, previous, daily))
    day, d1_day = (date.fromisoformat(row["trading_day"]) for row in (current, daily))
    ids = body["provenance"]
    intraday_source, daily_source = ids["m15_prefix_source_sha256"], ids["daily_prefix_source_sha256"]
    observation = EntryObservation(
        product=blind.PRODUCT, contract=blind.CONTRACT, frequency="15m", trading_day=day,
        bar_end=cutoff, confirmed_at=cutoff, source_identity=f"{intraday_source}:{cutoff.isoformat()}",
        cross="GOLDEN", dif=Decimal(str(current["dif"])), dea=Decimal(str(current["dea"])),
        previous_dif=Decimal(str(previous["dif"])), previous_dea=Decimal(str(previous["dea"])),
        volume=Decimal(current["volume"]), previous_volume=Decimal(previous["volume"]),
        previous_bar_end=prev_at, previous_confirmed_at=prev_at,
        previous_source_identity=f"{intraday_source}:{prev_at.isoformat()}",
        prior_trading_day=d1_day, daily=DailyBackground(
            blind.CONTRACT, d1_day, d1_at, d1_at, Decimal(daily["close"]),
            Decimal(str(daily["ema21"])), f"{daily_source}:{d1_at.isoformat()}",
        ),
        close=Decimal(current["close"]), ema21=Decimal(str(current["ema21"])),
    )
    results = {}
    for name, item in (
        ("actual_volume", observation),
        ("equal_volume", replace(observation, volume=observation.previous_volume)),
    ):
        result = advance(DecisionState(blind.PRODUCT, blind.CONTRACT), DecisionFrame(cutoff, entry=item)).entry
        if result is None or result.policy != ORIGINAL_REVIEWED or item.near_zero is not None:
            raise SystemExit("BATCH6_MODEL_IDENTITY_MISMATCH")
        basis = _wire(asdict(item))
        results[name] = {"observation_sha256": payload_hash(basis), "observation": basis,
                         "decision": _wire(asdict(result))}
    return results


def lock_model(output, case, case_json, body, source_sha):
    locked_dir = output / "model-locks"
    locked_dir.mkdir(mode=0o700, exist_ok=True)
    path = locked_dir / f"case-{case}.json"
    facts = {
        "case": case, "protocol_sha256": PROTOCOL_SHA, "case_sha256": digest(case_json),
        "model_commit": MODEL_COMMIT, "model_source_sha256": source_sha,
        "historical_clock": "historical_completed_endpoint_availability_not_observed",
        "forecast": model_outputs(body),
    }
    if path.exists():
        existing = json.loads(path.read_bytes())
        existing.pop("locked_at")
        if existing != facts:
            raise SystemExit("BATCH6_EXISTING_MODEL_LOCK_CONFLICT")
    else:
        publish(path, encoded({**facts, "locked_at": datetime.now(UTC).isoformat()}))
    commitment = output / f"case-{case}-model.sha256"
    expected = (digest(path.read_bytes()) + "\n").encode()
    if commitment.exists():
        if commitment.read_bytes() != expected:
            raise SystemExit("BATCH6_MODEL_LOCK_HASH_MISMATCH")
    else:
        publish(commitment, expected)


def capture(output, only):
    source_sha = verified_model()
    output.mkdir(parents=True, exist_ok=True)
    for case in (only,) if only else CASES:
        if case == "02":
            blind.require_first_case_sealed(output, cases=CASES, protocol_hash=PROTOCOL_SHA)
        target = output / f"case-{case}.json"
        if target.exists():
            raise SystemExit("BATCH6_CASE_ALREADY_CAPTURED")
        body = blind.read_case(case, cases=CASES, protocol_hash=PROTOCOL_SHA, recognize_closed=True)
        content = encoded(body)
        if body["status"] == HAS_CASE:
            if verified_model() != source_sha:
                raise SystemExit("BATCH6_FROZEN_MODEL_MISMATCH")
            lock_model(output, case, content, body, source_sha)
        publish(target, content)
        print(f"case-{case} {body['status']}")
        if body["status"] not in EMPTY:
            break


def render(output, case):
    if case == "02":
        blind.require_first_case_sealed(output, cases=CASES, protocol_hash=PROTOCOL_SHA)
    case_json = (output / f"case-{case}.json").read_bytes()
    body = json.loads(case_json)
    if (body["case"] != case or body["protocol_sha256"] != PROTOCOL_SHA
            or body["trading_day"] != CASES[case].isoformat()):
        raise SystemExit("BATCH6_CASE_IDENTITY_MISMATCH")
    if body["status"] != HAS_CASE:
        return
    locked = (output / "model-locks" / f"case-{case}.json").read_bytes()
    lock = json.loads(locked)
    expected = (output / f"case-{case}-model.sha256").read_text().strip()
    if (expected != digest(locked) or lock["case_sha256"] != digest(case_json)
            or lock["case"] != case or lock["protocol_sha256"] != PROTOCOL_SHA
            or lock["model_commit"] != MODEL_COMMIT):
        raise SystemExit("BATCH6_MODEL_LOCK_HASH_MISMATCH")
    blind.render(case, output, title="第六批盲呈现")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--case", choices=CASES, help="Capture a single pre-registered date")
    modes.add_argument("--render", choices=CASES, help="Render a previously locked case")
    args = parser.parse_args()
    if digest(PROTOCOL.read_bytes()) != PROTOCOL_SHA:
        parser.error("BATCH6_PROTOCOL_CHANGED")
    if args.render:
        render(args.output, args.render)
    else:
        capture(args.output, args.case)


if __name__ == "__main__":
    main()
