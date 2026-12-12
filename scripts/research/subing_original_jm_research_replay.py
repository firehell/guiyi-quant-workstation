"""Recompute the already disclosed 2026-03-02 JM2605 decision chain offline."""

from argparse import ArgumentParser
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from guiyi_quant import subing_original_entry_v4, subing_original_jm_research
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy
from guiyi_quant.subing_original.account import SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original_jm_research import RecordedOpening, advance_jm_research, apply_jm_research_fill
from guiyi_quant.subing_original_entry_v4 import NearZeroReview
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_jm_30m_ema_review as previous_review
from scripts.research.subing_original_jm_entry_v4 import observation_from_rows


CASE = "2026-03-02"
UNRESOLVED = (
    "30M_PREVIOUS_LOW_ONLY", "RANGE_OR_DIVERGENCE_AS_INDEPENDENT_EXIT",
    "30M_TO_60M_HANDOVER", "HOLDING_BASIS_DOWNGRADE",
)


def opening_inputs(case):
    previous, current = case["context"][-2:]
    identity = case["provenance"]
    daily = case["daily_context"]
    if not daily or daily[-1] != case["prior_daily"]:
        raise ValueError("JM_RESEARCH_REPLAY_DAILY_PREFIX")
    return observation_from_rows(previous, current, daily, {
        "15m.json": identity["m15_prefix_source_sha256"], "1d.json": identity["daily_prefix_source_sha256"],
    })


def read_holding(root, identity):
    directory = blind.case_directory(root, CASE)
    old = previous_review.review(directory)
    hashes = old["source_sha256"]
    review_dir = directory / "chart-review-through-1500"
    opening, opening_sha = blind.read_json(directory / "open.json")
    handover, handover_sha = blind.read_json(review_dir / "owner-handover.json")
    public, public_sha = blind.read_json(review_dir / "public.json")
    annotation, _ = blind.read_json(review_dir / "owner-annotation.json")
    receipt, receipt_sha = blind.read_json(review_dir / "closeout/receipt.json")
    report, _ = blind.read_json(review_dir / "closeout/report.json")
    questions = tuple(previous_review.read_question(review_dir / name) for name in (
        "next-30m", "next-30m-0002", "next-30m-0003",
    ))
    tape_30m = tuple(question[0] for question in questions)
    if (
        opening["identity"] != identity or opening_sha != hashes["opening"]
        or any(public.get(name) != value for name, value in identity.items())
        or annotation["public_sha256"] != public_sha or public["opening_execution_sha256"] != opening_sha
        or annotation["model_lock_sha256"] != public["model_lock_sha256"]
        or handover["effective_at"] != public["cutoff"] or handover_sha != hashes["handover"]
        or any(question["handover_sha256"] != handover_sha for question in tape_30m)
        or any(left["context"][-1] != right["context"][-2] for left, right in zip(tape_30m, tape_30m[1:]))
        or report["receipt_sha256"] != receipt_sha or report["status"] != "SIMULATED_CLEAR_FILLED"
        or receipt["identity"]["opening_sha256"] != opening_sha
        or receipt["identity"]["handover_sha256"] != handover_sha
        or receipt["identity"]["closing_public_sha256"] != hashes["public_30m"]
        or receipt["identity"]["closing_owner_answer_sha256"] != hashes["owner_answer"]
        or len(receipt["verified_minute_inputs"]) != 1
    ):
        raise ValueError("JM_RESEARCH_REPLAY_ARCHIVE_BINDING")
    return old, opening, public, handover, tape_30m, receipt, report


def _step(state, context, frequency):
    at = datetime.fromisoformat(context[-1]["bar_end"]) + blind.TIME_TICK
    fact = blind.technical_observation(context, frequency, at)
    step = advance_jm_research(state, DecisionFrame(at, exit=fact)).decision
    return step.state, {"bar_end": fact.bar_end, "close": fact.close, "previous_low": fact.previous_low,
                        "ema21": fact.ema21, **blind.decision_view(step)}


def replay(root):
    case, frozen_entry, identity = blind.read_opening(root, CASE)
    old, opening, public, handover, tape_30m, receipt, report = read_holding(root, identity)
    options = opening_inputs(case)
    observation = options.pop("observation")
    answer, answer_sha = blind.read_json(root / f"case-{CASE}-owner-seal.json")
    frame = DecisionFrame(observation.confirmed_at, entry=observation)
    initial = DecisionState(blind.PRODUCT, blind.CONTRACT)
    actual = advance_jm_research(initial, frame, **options)
    equal = advance_jm_research(initial, frame, volume_scenario="EQUAL_PREVIOUS", **options)
    if actual.entry.evidence.cross != "GOLDEN" or actual.entry.evidence.cross_height is None or answer["near_zero"] != "YES":
        raise ValueError("JM_RESEARCH_REPLAY_OPENING_FACTS")
    account = OriginalAccount(f"{CASE}-jm-original-conditional", ResearchPolicy((blind.PRODUCT,)))
    reviewed_at = datetime.fromisoformat(answer["recorded_at"])
    conditioned = advance_jm_research(
        initial, frame, **options, near_zero=NearZeroReview(
            contract=blind.CONTRACT, bar_end=observation.bar_end, reviewed_at=reviewed_at,
            source_identity=answer_sha, cross_height=actual.entry.evidence.cross_height,
            classification="NEAR", mode="POST_HOC",
        ),
        recorded_opening=RecordedOpening(
            f"{account.run_id}:owner-open", observation.source_identity, answer_sha, reviewed_at,
        ),
    )
    state = conditioned.decision.state
    intent = state.pending_entry
    if frozen_entry["status"] != "WAIT_CONFIRMATION" or actual.entry.intent or equal.entry.intent or intent is None:
        raise ValueError("JM_RESEARCH_REPLAY_OPENING_TRACKS")

    anchor = blind.recorded_minute(opening["anchor"])
    if (anchor.execution.bar.bar_end != intent.bar_end or anchor.execution.bar.close != observation.close
            or not anchor.active_rank1 or opening["automatic_price_stop"] is not False
            or len(opening["minutes"]) != 1):
        raise ValueError("JM_RESEARCH_REPLAY_EXECUTION_ANCHOR")
    account.apply(MinuteBatch((anchor,)))
    request = OpenRequest(
        intent.decision_id, intent.product, intent.contract, intent.side, blind.OPEN_LOTS,
        intent.confirmed_at, observation.close - blind.RISK_PROBE, answer_sha,
    )
    account.apply(SubmitOpenings(intent.confirmed_at, (request,)))
    opening_minute = blind.recorded_minute(opening["minutes"][0])
    account.apply(MinuteBatch((opening_minute,)))
    opened, = account.fills
    state = apply_jm_research_fill(state, opened)
    if public["context"][-7] != case["context"][-1]:
        raise ValueError("JM_RESEARCH_REPLAY_15M_OPENING_PREFIX")
    trace = []
    for previous, current in zip(public["context"][-7:-1], public["context"][-6:], strict=True):
        state, row = _step(state, (previous, current), "15m")
        trace.append(row)
    if ([row["status"] for row in trace] != ["HOLD"] * 5 + ["HANDOVER"]
            or state.period.active_since != datetime.fromisoformat(handover["effective_at"]) + blind.TIME_TICK
            or state.quantity != handover["remaining_quantity"]):
        raise ValueError("JM_RESEARCH_REPLAY_HANDOVER_DISAGREEMENT")
    held_trace = []
    for question in tape_30m:
        state, row = _step(state, question["context"], "30m")
        held_trace.append(row)
    if ([row["status"] for row in held_trace] != ["HOLD", "HOLD", "EXIT_INTENT"]
            or state.exit_state.pending.quantity != state.quantity or state.quantity != blind.OPEN_LOTS):
        raise ValueError("JM_RESEARCH_REPLAY_30M_DISAGREEMENT")

    clear = state.exit_state.pending
    account.apply(SubmitExit(clear))
    closing_minute = blind.recorded_minute(receipt["verified_minute_inputs"][0])
    account.apply(MinuteBatch((closing_minute,)))
    closed = account.fills[-1]
    state = apply_jm_research_fill(state, closed)
    results = []
    for fill, row, expected in zip(
        account.fills, (opening_minute, closing_minute), report["opening_and_closing_fills"], strict=True,
    ):
        bar, terms = row.execution.bar, row.execution.facts
        slippage = abs(fill.price - bar.close)
        result = blind._wire({
            **asdict(fill), "reference_minute_close": bar.close, "minute_open": bar.open,
            "minute_high": bar.high, "minute_low": bar.low, "minute_volume": bar.volume,
            "tick_size": terms.tick_size, "contract_multiplier": terms.multiplier,
            "adverse_slippage_points": slippage, "slippage_cost": slippage * terms.multiplier * fill.quantity,
        })
        if any(result[field] != value for field, value in expected.items() if field not in ("fill_id", "decision_id")):
            raise ValueError("JM_RESEARCH_REPLAY_EXECUTION_DISAGREEMENT")
        results.append(result)
    if state.quantity != 0 or account.positions or account.pending_exits or account.equity() != Decimal(report["equity"]):
        raise ValueError("JM_RESEARCH_REPLAY_ACCOUNT_DISAGREEMENT")
    return blind._wire({
        "mode": "POST_CASE_OWNER_OPENING_CONDITIONAL_REPLAY",
        "frozen_model_commit": blind.MODEL,
        "research_source_sha256": {
            "entry": blind.digest(Path(subing_original_entry_v4.__file__).read_bytes()),
            "decision": blind.digest(Path(subing_original_jm_research.__file__).read_bytes()),
            "replay": blind.digest(Path(__file__).read_bytes()),
        },
        "frozen_entry_status": frozen_entry["status"],
        "frozen_given_owner_2230_exit_status": old["original_frozen_decision"]["status"],
        "v4_actual_entry": asdict(actual.entry),
        "v4_equal_previous_volume_entry": asdict(equal.entry),
        "v4_given_post_case_near_zero": asdict(conditioned.entry),
        "recorded_opening_answer_sha256": conditioned.opening_answer_sha256,
        "historical_rule_evidence_sha256": old["source_sha256"],
        "15m_decisions": trace,
        "30m_decisions": held_trace,
        "simulated_fills": results,
        "net_realized_pnl": account.equity() - account.policy.initial_cash,
        "flat_after_clear_fill": True,
        "execution_scope": "SMALLEST_SEALED_OPEN_AND_CLOSE_PHYSICAL_MINUTE_INPUTS",
        "original_blind_scoring": False,
        "unresolved": UNRESOLVED,
    })


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=blind.OUTPUT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = blind.encoded(replay(args.archive))
    if args.output is None:
        print(result.decode(), end="")
    else:
        blind.publish(args.output, result)
        print(args.output)


if __name__ == "__main__":
    main()
