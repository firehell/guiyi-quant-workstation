"""Recompute JM previous-low sequences from the opened training and clock-development tapes."""

import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
from unittest.mock import patch

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_break_sequence as holding
from scripts.research import subing_original_clock_check as clock
from scripts.research.subing_original_batch6 import publish


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/subing-original-integrated-11/break/report-v3.json"


def _setup(sample):
    model, rows, since, through, _, minutes, proofs = clock.data(sample)
    warm, events = clock.frames(rows, since, minutes, proofs)
    run_id = clock.c.RUN_ID if sample == "training" else "jm2605-clock-08-development-base"
    settings = dict(model=clock.c.entry.entry_model_payload(model), warm=warm, since=str(since),
                    through=str(through), run_id=run_id, scenario="base")
    return settings, events


def _drive(settings, events, *, trace_sequences):
    stream = clock.ResearchStream(settings)
    records = []
    for event in events:
        last_count = len(stream.trace)
        before = stream.state
        stream.step(event)
        if trace_sequences and len(stream.trace) != last_count:
            trace = stream.trace[-1]
            prior = getattr(before, "previous_low_sequence", None)
            after = getattr(stream.state, "previous_low_sequence", None)
            records.append({
                "event_index": stream.count, "bar_end": trace["bar_end"], "active_period": trace["frequency"],
                "position_id": before.exit_state.position_id if before.exit_state else None,
                "quantity_after_applied_fills": stream.state.quantity,
                "sequence_before_minute": asdict(prior) if prior else None,
                "sequence_after_decision": asdict(after) if after else None,
                "status": trace["status"], "reasons": trace["reasons"], "exit": trace["exit"],
            })
    return stream, records


def _sample(sample):
    settings, events = _setup(sample)
    before, _ = _drive(settings, events, trace_sequences=False)
    # Bind the new engine to the same open-minute and active-management adapters.
    # This scoped binding is used only by this sequential offline audit program.
    with patch.object(clock.c, "holding", holding):
        after, records = _drive(settings, events, trace_sequences=True)
        checkpoint = next((row["event_index"] for row in records if row["status"] == "EXIT_INTENT"), len(events) // 2)
        restored, _ = _drive(settings, events[:checkpoint], trace_sequences=False)
        checkpoint_hash = restored.fingerprint()
        for event in events[checkpoint:]:
            restored.step(event)
        if restored.fingerprint() != after.fingerprint():
            raise ValueError("ORIGINAL_BREAK_SEQUENCE_RESTART_MISMATCH")
    first_seen, reached_two = {}, {}
    for item in records:
        progress = item["sequence_after_decision"]
        if progress is None:
            continue
        key = progress["position_id"], progress["frequency"], progress["active_since"]
        if progress["first_at"] == item["bar_end"]:
            first_seen[key] = item["bar_end"]
        if progress["second_at"] == item["bar_end"]:
            reached_two[key] = {"first_at": progress["first_at"], "second_at": progress["second_at"],
                                "count_prefix_proven": progress["prefix_proven"], "status": item["status"],
                                "reasons": item["reasons"]}
    old = {(row["frequency"], row["bar_end"]): row for row in before.trace}
    new = {(row["frequency"], row["bar_end"]): row for row in after.trace}
    changes = [{"frequency": freq, "bar_end": at, "old": old.get((freq, at)), "new": new.get((freq, at))}
               for freq, at in sorted(set(old) | set(new), key=lambda key: (key[1], key[0]))
               if old.get((freq, at)) != new.get((freq, at))]
    return {
        "since": settings["since"], "through": settings["through"], "minutes": len(events),
        "old_fills": len(before.account.fills), "new_fills": len(after.account.fills),
        "resulting_account_projection_sha256": payload_hash(clock.c.journal.projection(after.account)),
        "decision_changes": changes,
        "period_observations": Counter(row["active_period"] for row in records),
        "first_previous_low_by_period": Counter(key[1] for key in first_seen),
        "second_previous_low_by_period": Counter(key[1] for key in reached_two),
        "second_breaks": tuple({"position_id": k[0], "frequency": k[1], "active_since": k[2], **v}
                               for k, v in reached_two.items()),
        "checkpoint": {"event_index": checkpoint, "state_sha256": checkpoint_hash,
                       "resumed_terminal_sha256": restored.fingerprint()},
        "full_holding_sequence": records,
    }


def replay():
    sources = (__file__, holding.__file__, holding.reviewed.__file__, clock.__file__, clock.c.__file__)
    return _wire({
        "policy": holding.POLICY, "scope": "OPENED_TRAINING_AND_DEVELOPMENT_ONLY",
        "direct_sources": ("O3-13", "O3-14", "O3-15", "B2", "B3", "B10", "B11", "T1"),
        "source_sha256": {"training": clock.inputs.old.INDEX, "development": clock.SOURCE},
        "code_sha256": {str(Path(path).relative_to(ROOT)): clock.inputs.old.sha256(Path(path).read_bytes()).hexdigest()
                        for path in sources},
        "unproved": ("30M_CLEAR_WITHOUT_CONFIRMED_FIRST_REDUCTION",
                     "15M_SECOND_BREAK_ACTION_AFTER_MORE_THAN_THREE_INTERVENING_BARS",
                     "60M_TWICE_BELOW_PREVIOUS_LOW", "OWNER_HYPOTHETICAL_C01_NIGHT_ENTRY"),
        "historical_simulation_only": True, "blind_score": None,
        "training": _sample("training"), "development": _sample("development"),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    publish(args.output, json.dumps(replay(), ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n")
    print(args.output)
