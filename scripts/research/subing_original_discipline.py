"""Apply Original discipline to the already opened JM training and pressure ledgers."""

import gzip
import json
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_discipline as discipline
from guiyi_quant.subing_one_lot import POLICY as ONE_LOT_POLICY
from guiyi_quant.subing_original.account import MinuteBatch, OriginalAccount, SubmitExit
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_clock_check as clock
from scripts.research.subing_original_batch6 import publish


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/subing-original-discipline-10/discipline/report-v2.json"
CLOCK_REPORTS = ROOT / "output/subing-original-clock-08"
DAILY_SHA = "2cce074381a008277e48815b4f7c1d6d77d982177c41182add634d1996b5df20"
BASE_SHA = "0d678bbe26e6c4d7cfcd4b48a59a89100607758b5220800515a012245e12960a"
D = Decimal
TICK = timedelta(microseconds=1)


def _read(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"ORIGINAL_DISCIPLINE_SOURCE_DRIFT {path.name}")
    return json.loads(raw)


def _windows(days, start):
    mapping = {}
    for day in days:
        if day["status"] != "VERIFIED" or day["rank1"] is not True or day["contract"] != "JM2605":
            raise ValueError("ORIGINAL_DISCIPLINE_SESSION_PROOF")
        trading_day = date.fromisoformat(day["day"])
        mapping[trading_day] = tuple(discipline.SessionProof(
            trading_day, datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"]),
            start, day["source_sha256"],
        ) for w in day["sessions"])
    return mapping


def _event(account, windows, budget, at, label):
    if account.last_received_at is None or not account.last_received_at <= at <= account.last_received_at + TICK:
        raise ValueError("ORIGINAL_DISCIPLINE_LEDGER_CHECKPOINT_CLOCK")
    mark = account.marks["JM2605"]
    executed_exits = {fill.decision_id for fill in account.fills if fill.action != "OPEN" and fill.fill_at <= at}
    resolved = tuple(sorted({order.decision_id for order in account.order_events
                             if order.status == "FILLED" and order.decision_id in executed_exits and order.at <= at}))
    reading = discipline.LedgerReading(
        account.run_id, account.day, at, mark.execution.bar.source_identity, discipline.EQUITY_NET,
        account.day_start, account.valuation()["equity"], sum(p.quantity for p in account.positions.values()),
        tuple(order.intent_id for order in account.pending_exits.values()), resolved,
    )
    session = next(window for window in windows[account.day] if window.start <= at <= window.end + TICK)
    return discipline.DisciplineEvent(account.run_id, "jm", at, label, session, reading, budget)


def _run(events):
    state = discipline.initial_state(events[0].account_id)
    facts = []
    for event in events:
        result = discipline.advance(state, event)
        if discipline.advance(result.state, event) != result:
            raise ValueError("ORIGINAL_DISCIPLINE_DUPLICATE_DISAGREEMENT")
        state = result.state
        facts.append({
            "checkpoint": event.event_id, "at": event.at,
            "trading_day": event.session.trading_day if event.session else None,
            "ledger": asdict(event.ledger) if event.ledger else None,
            "status": result.status, "reasons": result.reasons, "loss": result.daily_loss,
            "budget": result.approved_budget, "pending_ids": state.pending_exits,
            "account_clear_pending": state.rules.account_clear_pending, "product_halts": state.rules.product_halts,
        })
    return state, facts


def _training_cases():
    root = clock.inputs.old.BASE
    index = _read(root / "chains.json", clock.inputs.old.INDEX)
    frozen = _read(root / "report.json", index["report_sha256"])
    raw = (root / "account-tape.jsonl.gz").read_bytes()
    if sha256(raw).hexdigest() != index["account_tape_sha256"]:
        raise ValueError("ORIGINAL_DISCIPLINE_TRAINING_TAPE_HASH")
    commands = tuple(journal._command(json.loads(line)) for line in gzip.decompress(raw).splitlines())
    policy = clock.policy("base")
    account = OriginalAccount(frozen["run_id"], policy)
    start = commands[0].rows[0].received_at - timedelta(days=1)
    windows = _windows(frozen["minute_days"], start)
    budget = discipline.DailyBudget(account.run_id, policy.day_loss_limit, discipline.EQUITY_NET, start,
                                   "CLOCK_08_BASE_RESEARCH_POLICY")
    events = []
    first_exit_id = None
    for command in commands:
        account.apply(command)
        if isinstance(command, SubmitExit) and first_exit_id is None:
            first_exit_id = command.obligation.intent_id
            events.append(_event(account, windows, budget, command.obligation.confirmed_at, "TRAINING_TECHNICAL_EXIT_PENDING"))
        if first_exit_id and isinstance(command, MinuteBatch) and len(events) == 1:
            if any(fill.decision_id == first_exit_id for fill in account.fills) and not account.pending_exits:
                events.append(_event(account, windows, budget, account.last_received_at, "TRAINING_TECHNICAL_EXIT_RECONCILED"))
    if _wire(journal.projection(account)) != frozen["final"] or len(events) != 2:
        raise ValueError("ORIGINAL_DISCIPLINE_TRAINING_LEDGER_DRIFT")
    rounds = index["trades"]
    receipts = [fill for fill in account.fills if fill.action != "OPEN"]
    metrics = {
        "closed_rounds": len(rounds),
        "loss_rounds_gross": sum(D(row["gross"]) < 0 for row in rounds),
        "loss_rounds_net_including_open_and_close_fees": sum(D(row["net"]) < 0 for row in rounds),
        "exit_receipts": len(receipts),
        "loss_receipts_gross": sum(fill.gross < 0 for fill in receipts),
        "loss_receipts_net_of_receipt_fee_only": sum(fill.gross - fill.fee < 0 for fill in receipts),
        "trigger_under_original_streak_method": None,
    }
    consecutive = 0
    scoped_sequence = []
    for trade in rounds:
        if trade["status"] != "CLOSED":
            continue
        consecutive = consecutive + 1 if D(trade["net"]) < 0 else 0
        scoped_sequence.append({"round": trade["open_intent_id"], "confirmed_at": trade["fills"][-1]["fill_at"],
                                "round_net": trade["net"], "consecutive_net_losing_closed_rounds": consecutive,
                                "reached_scoped_threshold": consecutive >= ONE_LOT_POLICY["loss_streak_trigger"]})
    return {"account_tape_sha256": index["account_tape_sha256"], "training_index_sha256": clock.inputs.old.INDEX,
            "actual_training_policy": asdict(policy), "discipline": _run(events)[1], "loss_diagnostics": metrics,
            "one_lot_counting_only_on_four_lot_training": {
                "scope": "HYPOTHETICAL_COUNTING_DIAGNOSTIC_NOT_ONE_LOT_REPLAY", "scoped_policy": dict(ONE_LOT_POLICY),
                "source": "docs/research/subing-trading-demands.md:242",
                "closed_round_sequence": scoped_sequence,
            }}


def _pressure_events():
    frozen = _read(CLOCK_REPORTS / "development-daily_cap.json", DAILY_SHA)
    baseline = _read(CLOCK_REPORTS / "development-base.json", BASE_SHA)
    model, rows, since, through, _, records, days = clock.data("development")
    warm, events = clock.frames(rows, since, records, days)
    settings = dict(model=clock.c.entry.entry_model_payload(model), warm=warm, since=str(since), through=str(through),
                    run_id=frozen["report"]["run_id"], scenario="daily_cap")
    stream = clock.ResearchStream(settings)
    at_halt = datetime.fromisoformat(frozen["states"]["DAILY_HALT"][1])
    start = datetime.fromisoformat(events[0][0]) - timedelta(days=1)
    windows = _windows(days, start)
    budget = discipline.DailyBudget(stream.account.run_id, stream.account.policy.day_loss_limit,
                                   discipline.EQUITY_NET, start, "CLOCK_08_DAILY_CAP_STRESS_BUDGET")
    items = []
    stopped_day = None
    for event in events:
        stream.step(event)
        account = stream.account
        at = account.last_received_at
        if at == at_halt:
            stopped_day = account.day
            items.append(_event(account, windows, budget, at, "PRESSURE_DAILY_CAP_AND_CLEAR"))
        elif stopped_day is not None and len(items) == 1 and not account.pending_exits:
            items.append(_event(account, windows, budget, at, "PRESSURE_EXIT_FILL_SAME_DAY_STILL_HALTED"))
        elif len(items) == 2 and account.day == stopped_day and at == windows[stopped_day][-1].end:
            items.append(_event(account, windows, budget, at, "PRESSURE_DAY_CLOSED"))
        elif len(items) == 3 and account.day > stopped_day:
            items.append(_event(account, windows, budget, at, "PRESSURE_NEXT_DAY_FIRST_COMPLETED_MINUTE"))
    if (len(items) != 4 or stream.path != frozen["minute_path"]
            or clock.c._wire(stream.candidates) != frozen["report"]["candidates"]
            or clock.c._wire(stream.trace) != frozen["report"]["holding_trace"]
            or _wire(journal.projection(stream.account)) != frozen["report"]["final"]):
        raise ValueError("ORIGINAL_DISCIPLINE_PRESSURE_LEDGER_DRIFT")
    return items, {
        "inputs_sha256": clock.SOURCE, "pressure_sha256": DAILY_SHA, "base_sha256": BASE_SHA,
        "start": since, "through": through,
        "minute_projection_sha256": stream.path, "archived_internal_state_sha256": frozen["final_hash"],
        "current_internal_state_sha256": stream.fingerprint(),
        "pressure_policy": frozen["report"]["research_account_policy"],
        "base_policy": baseline["report"]["research_account_policy"],
        "pressure_close": next(fill for fill in frozen["report"]["fills"] if fill["action"] == "CLEAR"),
        "base_close": next(fill for fill in baseline["report"]["fills"] if fill["action"] == "CLEAR"),
    }


def _given_recheck(next_open):
    at = next_open.at + TICK
    plan = discipline.original.plan_initial_stop(
        contract="JM2605", frequency="15m", side="LONG", entry_reference=D(1100), stop_price=D(1090),
        risk_budget=D(5000), multiplier=D(60), confirmed_at=next_open.at, opening_at=at,
        source_identity="GIVEN_PROTECTIVE_STOP_FOR_RECOVERY_BRANCH",
    )
    fresh = discipline.FreshEntry("jm", next_open.ledger.trading_day, at, "GIVEN_FRESH_TREND_AND_ENTRY",
                                  "JM2605", "15m", "LONG", "TREND", True, True, plan)
    streak_clear = discipline.StreakReading("jm", next_open.ledger.trading_day, at,
                                            "GIVEN_INDEPENDENT_STREAK_REVIEW", False)
    return replace(next_open, at=at, event_id="GIVEN_NEXT_DAY_FRESH_FACTS_RECHECK",
                   ledger=replace(next_open.ledger, known_at=at), streak=streak_clear, entry=fresh)


def replay():
    source_events, pressure = _pressure_events()
    trigger, filled, closed, next_open = source_events
    recheck = _given_recheck(next_open)
    missing_prior = (trigger, replace(closed, ledger=None, event_id="WITHHELD_CLOSE_RECONCILIATION"),
                     replace(next_open, ledger=None, event_id="WITHHELD_NEXT_DAY_RECONCILIATION"), recheck)
    given_streak = discipline.StreakReading("jm", filled.ledger.trading_day, filled.at, "GIVEN_STREAK_TRIGGER", True)
    streak_case = (replace(filled, streak=given_streak, event_id="GIVEN_STREAK_TRIGGER"), next_open, recheck)
    recovered, original_trace = _run(source_events)
    cases = {
        "actual_pressure_checkpoints": original_trace,
        "if_missing_execution_reconciliation": _run(missing_prior)[1],
        "if_fresh_independent_entry_facts_provided": _run((*source_events, recheck))[1],
        "if_certified_streak_trigger_provided": _run(streak_case)[1],
    }
    independently_restored, _ = _run(source_events[:2])
    for event, trace in zip(source_events[2:], original_trace[2:], strict=True):
        result = discipline.advance(independently_restored, event)
        if result.status != trace["status"]:
            raise ValueError("ORIGINAL_DISCIPLINE_RESUME_TRACE_DRIFT")
        independently_restored = result.state
    if independently_restored != recovered:
        raise ValueError("ORIGINAL_DISCIPLINE_RESUME_STATE_DRIFT")
    return _wire({
        "policy": discipline.POLICY, "scope": "OPENED_TRAINING_AND_CLOCK08_PRESSURE_ONLY", "real_fills": 0,
        "new_simulated_orders": 0, "owner_sources": ("c005_r01#2026-11-08", "c008_r03#2026-11-08", "c023_r06",
                                                     "docs/research/subing-trading-demands.md:242"),
        "session_clock": "ARCHIVED_TRADING_SESSION_AND_COMPLETED_ENDPOINT_PROXY",
        "unknown": ("ORIGINAL_STREAK_COUNT_AND_UNIT", "ZERO_RESULT_STREAK_RULE", "ORIGINAL_DAY_LOSS_GROSS_NET_AND_BASE",
                    "ORIGINAL_UNCONDITIONAL_RECOVERY_PERMISSION", "OPENING_DELAY_AS_UNIVERSAL_FIXED_MINUTES"),
        "training": _training_cases(), "pressure": pressure, "checkpoints": cases,
        "duplicate_and_prefix_resume": {"checkpoints": len(original_trace), "terminal": payload_hash(asdict(recovered))},
        "code_sha256": {str(Path(file).relative_to(ROOT)): sha256(Path(file).read_bytes()).hexdigest()
                        for file in (__file__, discipline.__file__, discipline.original.__file__)},
    })


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    publish(OUT, json.dumps(replay(), ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n")
    print(OUT)
