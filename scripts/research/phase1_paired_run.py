"""Launch one preregistered historical product/window using the workstation Plus interpreter."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from app.api.workstation_settings import PLUS, PROFILE, profile
from app.backtest_center.codec import digest
from app.backtest_center.errors import BacktestError
from app.runtime_handover import runtime_directory


def write_json(path, payload, *, immutable=False):
    encoded = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        staged.write(encoded)
        staged_path = Path(staged.name)
    try:
        if not immutable:
            os.replace(staged_path, path)
            return
        try:
            os.link(staged_path, path)
        except FileExistsError:
            if path.read_bytes() != encoded:
                raise ValueError("PAIRED_ORIGINAL_ID_CONFLICT") from None
    finally:
        staged_path.unlink(missing_ok=True)


def launch():
    runner = Path(__file__).resolve()
    root = runner.parents[2]
    values, _ = profile(runtime_directory() / PROFILE)
    env = {**os.environ, **{k: values[k] for k in PLUS}, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(str(root / p) for p in ("services/quant-api", "packages/quant-core"))}
    executable = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    os.execve(executable, [executable, "-u", str(runner), "--native", *sys.argv[1:]], env)


def retained_originals(folder, stem, state_path, input_sha, tiers):
    untouched = {str(tier) for tier in range(3) if tier not in tiers}
    if not untouched:
        return {}
    if state_path.exists():
        state = json.loads(state_path.read_bytes())
        if state["input_sha256"] != input_sha:
            return {}
        return {tier: pair for tier, pair in state.get("originals_by_tier", {}).items() if tier in untouched}

    # Legacy receipts carry the input identity in the two immutable originals.
    retained = {}
    for tier in sorted(untouched):
        try:
            pair = json.loads((folder / f"{stem}-tier{tier}-originals.json").read_bytes())
            for side in ("strategy", "baseline"):
                item = pair[side]
                run_id = item["id"]
                if not re.fullmatch(r"[a-f0-9]{64}", run_id) or item["artifact"] != run_id + ".json":
                    break
                original = json.loads((folder / item["artifact"]).read_bytes())
                snapshot, result = original["snapshot"], original["result"]
                if (original["input_manifest_sha256"] != input_sha
                        or snapshot["conditions"]["input_manifest_sha256"] != input_sha or snapshot["pair_side"] != side
                        or snapshot["stress"] != int(tier) or "report" not in result or "diagnostic" in result
                        or digest(snapshot) != original["configuration_id"] or digest(result) != original["result_sha256"]
                        or digest([original["configuration_id"], original["result_sha256"]]) != original["run_id"]
                        or original["run_id"] != run_id):
                    break
            else:
                retained[tier] = pair
        except (OSError, KeyError, ValueError, TypeError):
            continue  # Unbound or unavailable legacy receipts provide no retained tier.
    return retained


def replay_window(folder, stem, payload, input_sha, bundle, tiers):
    from phase1_paired_native import prepare_window, simulate

    state_path = folder / (stem + "-execution-state.json")
    with (folder / (stem + "-execution.lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BacktestError("PAIRED_EXECUTION_ALREADY_RUNNING") from None
        originals = retained_originals(folder, stem, state_path, input_sha, tiers)
        state = {"status": "RUNNING", "input_sha256": input_sha, "running_tiers": list(tiers),
                 "originals_by_tier": dict(originals)}
        write_json(state_path, state)
        try:
            prepared = prepare_window(payload, bundle)
        except BacktestError as exc:
            row = {"status": "EVIDENCE_INSUFFICIENT", "reason": exc.code}
            print(json.dumps(dict(stem=stem, **row)), flush=True)
            for tier in tiers:
                originals[str(tier)] = {"strategy": row, "baseline": row}
            write_json(state_path, {"status": "COMPLETE", "input_sha256": input_sha, "originals_by_tier": originals})
            return

        for tier in tiers:
            row = {}
            for side in ("strategy", "baseline"):
                try:
                    native = simulate(payload, input_sha, bundle, tier, side == "strategy", prepared)
                except BacktestError as exc:
                    row[side] = {"status": "EVIDENCE_INSUFFICIENT", "reason": exc.code}
                    print(json.dumps(dict(stem=stem, tier=tier, side=side, **row[side])), flush=True)
                    continue
                artifact = native["run_id"] + ".json"
                write_json(folder / artifact, native, immutable=True)
                row[side] = {"artifact": artifact, "id": native["run_id"]}
                if code := native["result"].get("diagnostic"):
                    row[side].update(status="EVIDENCE_INSUFFICIENT", reason=code)
                print(json.dumps(dict(stem=stem, tier=tier, side=side, **row[side])), flush=True)
            originals[str(tier)] = row
        write_json(state_path, {"status": "COMPLETE", "input_sha256": input_sha, "originals_by_tier": originals})


def main():
    from app.backtest_center.plus_bundle_access import bundle_access

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("input", type=Path)
    parser.add_argument("--tier", type=int, choices=range(3), action="append",
                        help="Replay only the selected costs and retain other tiers with the same input.")
    args = parser.parse_args()
    source = json.loads(args.input.read_bytes())
    payload, input_sha = source["payload"], source["sha256"]
    if digest(payload) != input_sha:
        raise ValueError("PAIRED_INPUT_DIGEST_MISMATCH")
    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    stem = args.input.name.removesuffix("-input.json")
    tiers = tuple(dict.fromkeys(args.tier if args.tier is not None else range(3)))
    with bundle_access(bundle):
        replay_window(args.input.parent, stem, payload, input_sha, bundle, tiers)


if __name__ == "__main__":
    if "--native" not in sys.argv:
        launch()
    main()
