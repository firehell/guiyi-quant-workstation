"""Reconcile H1 previous-low decisions against existing offline account tapes."""

from collections import Counter
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_break_ledger as holding
from scripts.research import subing_original_break_sequence as earlier
from scripts.research import subing_original_episode_check as episodes
from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_replay as shared
from scripts.research import subing_original_shared_signals as signals


ROOT = Path(__file__).resolve().parents[2]


class ReceiptAudit:
    def __init__(self):
        self.breaks = []
        self.fills = []

    def advance_jm_research(self, state, frame, **options):
        result = holding.advance_jm_research(state, frame, **options)
        decision = result.decision
        observed = decision.state.previous_low_sequence
        before = getattr(state, "previous_low_sequence", None)
        bar = frame.exit
        if (bar is not None and observed is not None and bar.bar_end == observed.last_break_at
                and (before is None or before.last_break_at != observed.last_break_at)):
            receipt = decision.state.first_30m_reduction
            self.breaks.append({
                "previous_low": bar.previous_low, "close": bar.close, "ema21": bar.ema21,
                "observed": asdict(observed), "quantity": decision.state.quantity,
                "opening": asdict(decision.state.opening_witness) if decision.state.opening_witness else None,
                "decision": decision.status, "reasons": decision.reasons,
                "intent_id": decision.exit.intent_id if decision.exit else None,
                "new_intent": decision.exit.action if decision.status == "EXIT_INTENT" else None,
                "first_30m_reduction": {**asdict(receipt), "settled_at": receipt.settled_at} if receipt else None,
            })
        return result

    def apply_jm_research_fill(self, state, fill):
        updated = holding.apply_jm_research_fill(state, fill)
        position = updated.exit_state if fill.action == "OPEN" else state.exit_state
        self.fills.append({**asdict(fill), "position_id": position.position_id,
                           "management_period": position.basis_frequency, "quantity_before": state.quantity,
                           "quantity_after": updated.quantity})
        return updated


def _compare(before, after, audit, *, minutes):
    if [row["fill_id"] for row in audit.fills] != [fill.fill_id for fill in after.account.fills]:
        raise ValueError("H1_ACCOUNT_RECEIPT_COVERAGE")
    journal = earlier.clock.c.journal
    baseline = journal.projection(before.account)
    final = journal.projection(after.account)
    return {
        "minutes": minutes, "prior_fills": len(before.account.fills), "fills": audit.fills,
        "tape_unchanged": before.account.tape == after.account.tape,
        "decisions_unchanged": before.trace == after.trace,
        "projection_unchanged": baseline == final,
        "projection_sha256": payload_hash(final), "terminal_valuation": after.account.valuation(),
        "first_breaks_by_period": Counter(row["observed"]["frequency"] for row in audit.breaks
                                         if row["observed"]["observed_breaks"] == 1),
        "second_breaks_by_period": Counter(row["observed"]["frequency"] for row in audit.breaks
                                          if row["observed"]["observed_breaks"] == 2),
        "breaks": audit.breaks,
    }


def _single(sample):
    clock = earlier.clock
    settings, events = earlier._setup(sample)
    with patch.object(clock.c, "holding", holding.sequence):
        before, _ = earlier._drive(settings, events, trace_sequences=False)
    audit = ReceiptAudit()
    with patch.object(clock.c, "holding", audit):
        after, _ = earlier._drive(settings, events, trace_sequences=False)
    # Rebuild and resume at the first live exit obligation on the known tape.
    checkpoint = next((v[0] for k, v in after.first.items() if k in ("REDUCE_PENDING", "CLEAR_PENDING")),
                      len(events) // 2)
    with patch.object(clock.c, "holding", holding):
        resumed, _ = earlier._drive(settings, events[:checkpoint], trace_sequences=False)
        prefix_hash = resumed.fingerprint()
        for event in events[checkpoint:]:
            resumed.step(event)
    if resumed.fingerprint() != after.fingerprint():
        raise ValueError("H1_ACCOUNT_PREFIX_REPLAY")
    return {**_compare(before, after, audit, minutes=len(events)), "checkpoint": checkpoint,
            "prefix_sha256": prefix_hash, "resumed_sha256": resumed.fingerprint()}


def _shared():
    data = inputs.load(expected_sha256=inputs.MARKET_SHA)
    observations = signals.replay(data)
    with patch.object(shared.joint, "holding", holding.sequence):
        before = shared.run(data, observations)
    audit = ReceiptAudit()
    with patch.object(shared.joint, "holding", audit):
        after = shared.run(data, observations)
    result = _compare(before, after, audit, minutes=len(data["minutes"]))
    if [(row["action"], row["quantity"], row["quantity_after"]) for row in result["fills"]] != [
        ("OPEN", 4, 4), ("REDUCE", 1, 3), ("CLEAR", 3, 0),
    ]:
        raise ValueError("H1_SEALED_SHARED_ACCOUNT_DRIFT")
    return {**result, "input_sha256": inputs.MARKET_SHA, "signals_sha256": payload_hash(observations),
            "different_c01_given_position": True}


def _b10():
    audit = ReceiptAudit()
    with patch.object(episodes.clock.c, "holding", audit):
        result = episodes.rebound()
    # The existing B10 runner also exercises three physically truncated prefixes.
    # Its first pass is the complete given-position ledger.
    path = result["path"]
    complete_fills = audit.fills[:len(path["fills"])]
    if [row["fill_id"] for row in complete_fills] != [row["fill_id"] for row in path["fills"]]:
        raise ValueError("H1_B10_ACCOUNT_RECEIPT_DRIFT")
    actions = audit.breaks[:2]
    if ([(row["new_intent"], row["quantity"], row["observed"]["observed_breaks"]) for row in actions]
            != [("REDUCE", 4, 1), ("CLEAR", 3, 2)] or actions[1]["first_30m_reduction"]["settled_at"] is None
            or actions[1]["observed"]["intervening_before_second"] != 2):
        raise ValueError("H1_B10_BREAK_WITNESS_DRIFT")
    return {"scope": path["given"]["scope"], "input_sha256": result["lock"], "owner_entry_proven": False,
            "fills": complete_fills, "breaks": actions, "prefix_cutoffs": path["verified_through"]}


def replay():
    sources = (__file__, holding.__file__, holding.sequence.__file__, earlier.__file__, earlier.clock.__file__,
               earlier.clock.c.__file__, episodes.__file__, shared.__file__, inputs.__file__, signals.__file__)
    return _wire({
        "policy": holding.POLICY, "scope": "OPENED_TRAINING_DEVELOPMENT_AND_SHARED_SIMULATION",
        "confirmed_sources": ("B1", "B2", "B3", "B10", "B11", "O3-13", "O3-14", "O3-15", "P3", "T1"),
        "unknown": ("30M_TWO_LOW_BREAKS_WITHOUT_SETTLED_B1", "30M_ONLY_A_LATER_THIRD_BREAK_AFTER_UNPAID_SECOND",
                    "15M_MORE_THAN_THREE_INTERVENING_BARS", "60M_PREVIOUS_LOW_SEQUENCE_ACTION",
                    "C01_OWNER_NIGHT_OPEN_OR_FILL_TIMES"),
        "source_sha256": {"training": earlier.clock.inputs.old.INDEX, "development": earlier.clock.SOURCE},
        "code_sha256": {str(Path(path).relative_to(ROOT)): sha256(Path(path).read_bytes()).hexdigest()
                        for path in sources},
        "training": _single("training"), "development": _single("development"), "shared": _shared(),
        "b10_given_position": _b10(),
    })


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2, allow_nan=False))
