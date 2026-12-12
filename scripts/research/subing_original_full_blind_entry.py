"""Read the registered entry dates in order and seal both model judgments before display."""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime, timedelta
import fcntl
import json
from pathlib import Path
from subprocess import check_output

from scripts.research import subing_original_batch6 as sealed
from scripts.research import subing_original_blind as blind

PROTOCOL_PATH = "docs/research/subing-original-full-blind-protocol.md"
PROTOCOL_COMMIT = "06035a93f2edd000631b65efde5a735e85cf7869"
PROTOCOL_SHA = "e25947d9e7b44ca340d263ea98251df255c4eeddb460ad288d4dcfa5cf5243e7"
MODEL_COMMIT = "20f578887fdc4351f454cf44598aad2bbfcf1145"
OUTPUT = blind.ROOT / "output/subing-original-full-blind"
HAS_CASE = sealed.HAS_CASE
NO_QUESTION = sealed.EMPTY | {"INELIGIBLE_OTHER_RANK1", "DATA_INSUFFICIENT"}
SCENARIOS = ("actual_volume", "equal_volume")
BLOCKS = ((date(2026, 3, 2), date(2026, 3, 13)), (date(2026, 3, 16), date(2026, 4, 10)))
CASES = {
    day.isoformat(): day
    for first, last in BLOCKS
    for offset in range((last - first).days + 1)
    if (day := first + timedelta(days=offset))
}


def verify_protocol():
    committed_bytes = check_output(
        ["git", "show", f"{PROTOCOL_COMMIT}:{PROTOCOL_PATH}"], cwd=blind.ROOT,
    )
    worktree_bytes = (blind.ROOT / PROTOCOL_PATH).read_bytes()
    if committed_bytes != worktree_bytes or sealed.digest(committed_bytes) != PROTOCOL_SHA:
        raise SystemExit("FULL_BLIND_PROTOCOL_MISMATCH")


def case_path(output, case):
    return output / f"case-{case}.json"


def read_case_identity(output, case):
    content = case_path(output, case).read_bytes()
    body = json.loads(content)
    if (body["case"] != case or body["trading_day"] != case
            or body["protocol_sha256"] != PROTOCOL_SHA or body["protocol_commit"] != PROTOCOL_COMMIT):
        raise SystemExit("FULL_BLIND_CASE_IDENTITY_MISMATCH")
    return content, body


def model_lock_path(output, case, scenario):
    return output / "model-locks" / f"case-{case}-{scenario}.json"


def model_commitment_path(output, case):
    return output / f"case-{case}-model.sha256.json"


def pending_case_path(output, case):
    return output / "model-locks" / f"case-{case}-facts.pending"


def verify_model_commitment(output, case, case_bytes):
    """Read only the evidence bindings and timestamps for a previously published question."""
    commitment_bytes = model_commitment_path(output, case).read_bytes()
    commitment = json.loads(commitment_bytes)
    expected_case_sha = sealed.digest(case_bytes)
    if (commitment["case"] != case or commitment["case_sha256"] != expected_case_sha
            or commitment["protocol_sha256"] != PROTOCOL_SHA
            or commitment["model_commit"] != MODEL_COMMIT
            or set(commitment["lock_sha256"]) != set(SCENARIOS)):
        raise SystemExit("FULL_BLIND_MODEL_COMMITMENT_MISMATCH")
    locked_times = []
    for key in SCENARIOS:
        content = model_lock_path(output, case, key).read_bytes()
        lock = json.loads(content)
        if (sealed.digest(content) != commitment["lock_sha256"][key]
                or lock["case"] != case or lock["case_sha256"] != expected_case_sha
                or lock["protocol_sha256"] != PROTOCOL_SHA or lock["protocol_commit"] != PROTOCOL_COMMIT
                or lock["model_commit"] != MODEL_COMMIT or lock["scenario"] != key):
            raise SystemExit("FULL_BLIND_MODEL_LOCK_MISMATCH")
        locked_at = datetime.fromisoformat(lock["locked_at"])
        if locked_at.utcoffset() is None or locked_at > datetime.now(UTC):
            raise SystemExit("FULL_BLIND_MODEL_LOCK_CLOCK")
        locked_times.append(locked_at)
    return sealed.digest(commitment_bytes), max(locked_times)


def lock_model(output, case, case_bytes, body, source_sha):
    """Publish disjoint, immutable result files before the question can be displayed."""
    (output / "model-locks").mkdir(mode=0o700, exist_ok=True)
    case_sha = sealed.digest(case_bytes)
    forecasts = sealed.model_outputs(body)
    digests = {}
    identity = {
        "case": case, "case_sha256": case_sha, "protocol_sha256": PROTOCOL_SHA,
        "model_commit": MODEL_COMMIT,
    }
    for key in SCENARIOS:
        path = model_lock_path(output, case, key)
        lock = {
            **identity, "protocol_commit": PROTOCOL_COMMIT,
            "model_source_sha256": source_sha, "scenario": key,
            "historical_clock": "historical_completed_endpoint_availability_not_observed",
            **forecasts[key],
        }
        if path.exists():
            # Recover a local publish interrupted before the public case appeared.
            previous = json.loads(path.read_bytes())
            previous.pop("locked_at")
            if previous != lock:
                raise SystemExit("FULL_BLIND_EXISTING_LOCK_CONFLICT")
        else:
            sealed.publish(path, sealed.encoded({**lock, "locked_at": datetime.now(UTC).isoformat()}))
        digests[key] = sealed.digest(path.read_bytes())
    content = sealed.encoded({**identity, "lock_sha256": digests})
    commitment_path = model_commitment_path(output, case)
    if commitment_path.exists():
        if commitment_path.read_bytes() != content:
            raise SystemExit("FULL_BLIND_EXISTING_COMMITMENT_CONFLICT")
    else:
        sealed.publish(commitment_path, content)
    verify_model_commitment(output, case, case_bytes)


def owner_choice(output, case, case_bytes):
    commitment_hash, model_locked_at = verify_model_commitment(output, case, case_bytes)
    answer_path = output / f"case-{case}-owner-seal.json"
    if not answer_path.exists():
        return None
    try:
        answer = json.loads(answer_path.read_bytes())
        at = datetime.fromisoformat(answer["recorded_at"])
        if (answer["case"] != case or answer["case_sha256"] != sealed.digest(case_bytes)
                or answer["protocol_sha256"] != PROTOCOL_SHA
                or answer["model_commitment_sha256"] != commitment_hash
                or at.utcoffset() is None or not model_locked_at < at <= datetime.now(UTC)
                or not answer["owner_response"].strip()
                or answer["near_zero"] not in ("YES", "NO", "UNSURE")
                or any(answer[key] not in ("OPEN_LONG", "NO_OPEN_LONG", "UNSURE") for key in SCENARIOS)):
            raise ValueError
        actual_volume = answer["actual_volume"]
        holding_states = ("PENDING",) if actual_volume == "OPEN_LONG" else ("NOT_STARTED",)
        if answer["holding_status"] not in holding_states:
            raise ValueError
        return actual_volume
    except (OSError, AttributeError, TypeError, ValueError, KeyError):
        raise SystemExit("FULL_BLIND_OWNER_SEAL_MISMATCH") from None


def ordered_state(output):
    """Advance after no entry was selected or after a proved zero-fill termination."""
    count = 0
    for case in CASES:
        if not case_path(output, case).exists():
            return case, count, "SCAN"
        content, body = read_case_identity(output, case)
        if body["status"] == HAS_CASE:
            count += 1
            if body["question_number"] != count:
                raise SystemExit("FULL_BLIND_QUESTION_ORDER_MISMATCH")
            choice = owner_choice(output, case, content)
            if choice == "OPEN_LONG":
                if not (output / "holding" / case / "open.json").exists():
                    return case, count, "ACTUAL_OPEN_SELECTED"
                from scripts.research.subing_original_full_blind_holding import confirmed_no_entry

                if not confirmed_no_entry(output, case):
                    return case, count, "ACTUAL_OPEN_SELECTED"
            elif choice != "NO_OPEN_LONG":
                return case, count, "OWNER_ANSWER_PENDING"
        elif body["status"] not in NO_QUESTION:
            raise SystemExit("FULL_BLIND_DAY_STATUS_MISMATCH")
    return None, count, "WINDOWS_EXHAUSTED"


def capture_locked(output):
    current, count, state = ordered_state(output)
    if state != "SCAN":
        print(current or "", state)
        return
    source_sha = sealed.verified_model(model_commit=MODEL_COMMIT)
    for case in CASES:
        if case < current:
            continue
        pending = pending_case_path(output, case)
        if pending.exists():
            # A restart must retain the original selected cutoff, even if the
            # Catalog has changed before both model files were published.
            body = json.loads(pending.read_bytes())
            if (body["status"] != HAS_CASE or body["case"] != case or body["trading_day"] != case
                    or body["protocol_sha256"] != PROTOCOL_SHA
                    or body["protocol_commit"] != PROTOCOL_COMMIT
                    or body["question_number"] != count + 1):
                raise SystemExit("FULL_BLIND_PENDING_CASE_MISMATCH")
        else:
            if (model_commitment_path(output, case).exists()
                    or any(model_lock_path(output, case, key).exists() for key in SCENARIOS)):
                raise SystemExit("FULL_BLIND_PENDING_CASE_MISSING")
            body = blind.read_case(
                case, cases=CASES, protocol_hash=PROTOCOL_SHA, recognize_closed=True,
                recognize_other_rank1=True, daily_context_size=3,
            )
            body["protocol_commit"] = PROTOCOL_COMMIT
            if body["status"] == HAS_CASE:
                body["question_number"] = count + 1
                pending.parent.mkdir(mode=0o700, exist_ok=True)
                sealed.publish(pending, sealed.encoded(body))
        if body["status"] == HAS_CASE:
            content = pending.read_bytes()
            if sealed.verified_model(model_commit=MODEL_COMMIT) != source_sha:
                raise SystemExit("FULL_BLIND_MODEL_CHANGED_DURING_CAPTURE")
            lock_model(output, case, content, body, source_sha)
            sealed.publish(case_path(output, case), content)
            pending.unlink()
            print(case, body["status"])
            return
        if body["status"] not in NO_QUESTION:
            raise SystemExit("FULL_BLIND_DAY_STATUS_MISMATCH")
        sealed.publish(case_path(output, case), sealed.encoded(body))
        print(case, body["status"])
    print("WINDOWS_EXHAUSTED")


def capture(output):
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".capture.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        capture_locked(output)


def render(output, case):
    content, body = read_case_identity(output, case)
    if body["status"] != HAS_CASE:
        raise SystemExit("FULL_BLIND_NO_QUESTION")
    verify_model_commitment(output, case, content)
    blind.render(case, output, title="焦煤完整盲验", number=body["question_number"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--render", choices=CASES, help="Render a previously sealed date")
    args = parser.parse_args()
    verify_protocol()
    if args.render:
        render(args.output, args.render)
    else:
        capture(args.output)


if __name__ == "__main__":
    main()
