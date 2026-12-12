"""Recompute a given short and its only established full exit on the opened JM tape."""

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_short15 as holding
from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, replay_account
from guiyi_quant.subing_original.exits import ExitObservation
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_clock_check as clock
from scripts.research.subing_original_batch6 import encoded, publish


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/subing-original-evidence-15/short"
RUN_ID = "original-short15-given-jm-20260106"
DAY = date(2026, 1, 6)
ENTRY_CUTOFF = datetime.fromisoformat("2026-01-05T22:00:00+08:00")
EXIT_CUTOFF = datetime.fromisoformat("2026-01-06T10:00:00+08:00")
THROUGH = datetime.fromisoformat("2026-01-06T10:03:00+08:00")


def _opened_input():
    _, rows, since, _, hashes, records, days = clock.data("training")
    seconds = tuple(clock.c.blind.recorded_minute(record) for record in records)
    expected, _, _ = clock.c._decision_rows(rows, since, hashes)
    sessions = {date.fromisoformat(day["day"]): tuple(
        clock.c.SessionWindow(datetime.fromisoformat(window["start"]), datetime.fromisoformat(window["end"]))
        for window in day["sessions"]
    ) for day in days}
    clock.c._validate_overlapping_bars(expected, seconds, sessions)
    day_proof, = (item for item in days if item["day"] == str(DAY))
    if day_proof["status"] != "VERIFIED" or day_proof["rank1"] is not True or day_proof["contract"] != "JM2605":
        raise ValueError("SHORT15_ARCHIVED_DAY_PROOF")
    windows = sessions[DAY]
    day_clock = holding.ArchivedDayClock(DAY, "jm", day_proof["contract"], "15m", day_proof["source_sha256"],
        tuple((window.start, window.end) for window in windows), clock.c.expected_intraday_ends(windows, "1m"),
        clock.c.expected_intraday_ends(windows, "15m"))
    selected = tuple(minute for minute in seconds if minute.execution.bar.trading_day == DAY
                     and minute.execution.bar.bar_end <= THROUGH)
    fifteen = [row for row in rows["15m"] if row["trading_day"] == str(DAY)]
    pairs = {clock.c.end(current): (previous, current) for previous, current in zip(fifteen, fifteen[1:])}
    return selected, pairs, hashes, day_clock


def _replay(minutes, pairs, day_clock):
    engine = holding.GivenShortReplay(OriginalAccount(RUN_ID, ResearchPolicy(("jm",))), "jm", "JM2605", day_clock)
    by_end = {minute.execution.bar.bar_end: minute for minute in minutes}
    trace = []
    pending_checkpoint = None
    for minute in minutes:
        at = minute.execution.bar.bar_end
        engine.apply_minute(minute)
        if at == ENTRY_CUTOFF:
            engine.request_given_short(quantity=4, risk_stop=minute.execution.bar.close + D(10))
        if engine.position is None or not engine.state.quantity or at not in pairs:
            continue
        previous, current = pairs[at]
        previous_end = clock.c.end(previous)
        bar = ExitObservation("jm", "JM2605", "15m", at, minute.received_at + holding.TICK, D(current["close"]),
                              previous_end, D(previous["low"]), D(previous["high"]), D(str(current["ema"])))
        frame = holding.ShortHoldingFrame(bar, DAY, True, by_end[previous_end].received_at + holding.TICK)
        found = engine.review_completed(frame)
        trace.append(dict(bar_end=at, confirmed_at=bar.confirmed_at, close=bar.close, previous_high=bar.previous_high,
                          chart_ema21=bar.ema21, status=found.holding.status, observations=found.observations,
                          review_actions=found.review_actions, quantity=engine.state.quantity,
                          pending=asdict(found.holding.exit) if found.holding.exit else None))
        if found.holding.status == "EXIT_INTENT":
            pending_checkpoint = len(engine.account.tape)
    if pending_checkpoint is None:
        raise ValueError("SHORT15_EXPECTED_REAL_TRIGGER_MISSING")
    return engine, trace, pending_checkpoint


def replay():
    minutes, pairs, sources, day_clock = _opened_input()
    engine, trace, checkpoint = _replay(minutes, pairs, day_clock)
    account = engine.account
    close_trigger = next(row for row in trace if row["status"] == "EXIT_INTENT")
    opened, closed = account.fills
    if (engine.anchor.high != D(1082) or close_trigger["bar_end"] != EXIT_CUTOFF or close_trigger["close"] != D("1082.5")
            or close_trigger["quantity"] != 4 or engine.state.quantity != 0
            or [(item.action, item.side, item.quantity) for item in (opened, closed)]
            != [("OPEN", "SHORT", 4), ("CLEAR", "SHORT", 4)]
            or not (ENTRY_CUTOFF < engine.opening.confirmed_at < opened.bar_end <= opened.fill_at
                    < close_trigger["confirmed_at"] < closed.bar_end <= closed.fill_at)):
        raise ValueError("SHORT15_DAY_HIGH_ACTION_OR_EXECUTION_DRIFT")
    restored = replay_account(account.run_id, account.policy, account.tape[:checkpoint])
    pending = journal.projection(restored)
    if restored.pending_exits[engine.state.contract].remaining != 4 or len(restored.fills) != 1:
        raise ValueError("SHORT15_PENDING_LEDGER_DRIFT")
    for item in account.tape[checkpoint:]:
        restored.apply(item)
    records = [journal._record(item) for item in account.tape]
    whole = replay_account(account.run_id, account.policy, (journal._command(row) for row in records))
    final = journal.projection(account)
    if journal.projection(restored) != final or journal.projection(whole) != final:
        raise ValueError("SHORT15_ACCOUNT_RESTART_DRIFT")
    output = _wire(dict(
        policy=holding.POLICY, scope="GIVEN_SHORT_ACTUAL_MARKET_SIMULATED_FILLS", autonomous_openings=0,
        independent_blind_score=None, minute_count=len(minutes), market_sha256=sources,
        training_index=clock.inputs.old.INDEX, archived_day_clock=asdict(day_clock), opening_request=asdict(engine.opening),
        pre_entry_day_high=asdict(engine.anchor), management=trace, final=final,
        restart=dict(checkpoint=checkpoint, pending_at_checkpoint=pending, final_projection_sha256=payload_hash(final)),
        unknown=("C2_PREVIOUS_HIGH_REDUCTION_OR_CLEAR_QUANTITY", "BOX_ORIGINAL_SIZE_OR_CONFIRMATION",
                 "BOTTOM_DIVERGENCE_ORIGINAL_PIVOTS_CLOCK_SIZE", "SHORT_HANDOVER_ACTIVATION_CLOCK"),
        code_sha256={str(Path(file).relative_to(ROOT)): sha256(Path(file).read_bytes()).hexdigest()
                     for file in (__file__, holding.__file__, holding.review.__file__, journal.__file__)},
    ))
    tape = gzip.compress("".join(json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n"
                                  for record in records).encode(), mtime=0)
    return {**output, "account_tape_sha256": sha256(tape).hexdigest()}, tape


def _seal(path, blob):
    if path.exists():
        if path.read_bytes() != blob:
            raise ValueError("SHORT15_ARTIFACT_CHANGED")
    else:
        publish(path, blob)


if __name__ == "__main__":
    report, tape = replay()
    OUT.mkdir(parents=True, exist_ok=True)
    _seal(OUT / "account-tape-v2.jsonl.gz", tape)
    _seal(OUT / "report-v2.json", encoded(report))
    print(OUT / "report-v2.json")
