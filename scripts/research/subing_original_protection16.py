"""A traced classroom short-protection application on the already opened JM training tape."""

from datetime import date, datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_protection16 as protection
from guiyi_quant import subing_original_short15 as holding
from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, replay_account
from guiyi_quant.subing_original.exits import ExitObservation
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_short14 as sources
from scripts.research.subing_original_batch6 import encoded, publish
from scripts.research.subing_original_clock_check import c, data, inputs


ROOT = sources.ROOT
OUT = ROOT / "output/subing-original-evidence-16/protection"
DAY = date(2025, 12, 10)
OPEN = datetime.fromisoformat("2025-12-09T22:00:00+08:00")
PROTECT = datetime.fromisoformat("2025-12-09T22:15:00+08:00")
THROUGH = datetime.fromisoformat("2025-12-09T22:18:00+08:00")
SHORT14_SHA = "b24a543ed80589733b21ed6ffe60b618dd00033ed3e245f8855e6e8b2cc4b4b2"
MACD_SHA = "8386807c2b131a2b8105813aa70674094073fd97f07435937f829f55a2a3e1c3"
FIRST_CAMP = ROOT.parent / "期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）"


def _archive():
    _, series, since, _, hashes, tape, days = data("training")
    minutes = tuple(c.blind.recorded_minute(raw) for raw in tape)
    sessions = {date.fromisoformat(day["day"]): tuple(c.SessionWindow(datetime.fromisoformat(w["start"]),
                 datetime.fromisoformat(w["end"])) for w in day["sessions"]) for day in days}
    market, _, _ = c._decision_rows(series, since, hashes)
    c._validate_overlapping_bars(market, minutes, sessions)
    proof, = (day for day in days if day["day"] == str(DAY))
    if proof["status"] != "VERIFIED" or proof["contract"] != "JM2605" or proof["rank1"] is not True:
        raise ValueError("PROTECTION16_DAY_IDENTITY")
    windows = sessions[DAY]
    schedule = holding.ArchivedDayClock(DAY, "jm", "JM2605", "15m", proof["source_sha256"],
        tuple((w.start, w.end) for w in windows), c.expected_intraday_ends(windows, "1m"),
        c.expected_intraday_ends(windows, "15m"))
    warm = [(c.end(row), D(row["close"])) for row in series["15m"] if c.end(row) < windows[0].start][-21:]
    candles = [row for row in series["15m"] if row["trading_day"] == str(DAY)]
    pairs = {c.end(now): (prev, now) for prev, now in zip(candles, candles[1:])}
    selected = tuple(m for m in minutes if m.execution.bar.trading_day == DAY and m.execution.bar.bar_end <= THROUGH)
    return selected, pairs, schedule, tuple(warm), hashes


def _drive(minutes, pairs, schedule, warm, market_sha, *, classroom):
    suffix = "classroom-sma21" if classroom else "unchanged-protection"
    account = OriginalAccount(f"original16:{suffix}:given-jm2605", ResearchPolicy(("jm",)))
    engine = (protection.ClassroomShortReplay(account, schedule, warm_closes=warm, source_sha256=market_sha)
              if classroom else holding.GivenShortReplay(account, "jm", "JM2605", schedule))
    trace = []
    for minute in minutes:
        engine.apply_minute(minute)
        bar = minute.execution.bar
        at = bar.bar_end
        if at == OPEN:
            engine.request_given_short(quantity=4, risk_stop=bar.close + D(10))
        if not engine.state.quantity or at not in pairs:
            continue
        previous, current = pairs[at]
        prior_at = c.end(previous)
        observed = ExitObservation("jm", "JM2605", "15m", at, minute.received_at + holding.TICK, D(current["close"]),
                                   prior_at, D(previous["low"]), D(previous["high"]), D(str(current["ema"])))
        frame = holding.ShortHoldingFrame(observed, DAY, True, engine.minutes[prior_at].received_at + holding.TICK)
        if classroom:
            reviewed, sma = engine.review_classroom_completed(frame)
        else:
            reviewed, sma = engine.review_completed(frame), None
        step = reviewed.holding
        trace.append(dict(end=at, confirmed_at=observed.confirmed_at, close=bar.close, previous_high=observed.previous_high,
                          ema21=observed.ema21, previous_and_current_sma21=sma, status=step.status,
                          reasons=step.reasons, review_actions=reviewed.review_actions, quantity=engine.state.quantity))
    return engine, trace


def _capture_courses():
    excerpts = ((16, "010-2100.json", (2313,)), (15, "011-1800.json", (1947, 1957, 1978)),
                (15, "011-2400.json", (2516, 2537)),
                (15, "015-300.json", (523, 529)), (15, "021-2400.json", (2562,)),
                (16, "019-1500.json", (1675, 1683)), (16, "019-1800.json", (1973,)),
                (16, "020-2400.json", (2514, 2525)),
                (16, "020-2700.json", (2700,)), (16, "026-600.json", (868, 882, 896)),
                (16, "026-900.json", (901,)))
    report = {}
    for batch, name, points in excerpts:
        file = ROOT / f"output/subing-original-evidence-{batch}/course-index" / name
        blob = file.read_bytes()
        excerpt = json.loads(blob)
        report[name] = {**sources._capture_frames(FIRST_CAMP / excerpt["video"], excerpt["source"], points),
                        "transcript_sha256": sha256(blob).hexdigest()}
    manifest = json.loads((sources.COURSES / "archive.json").read_bytes())
    asset = next(item for item in manifest["assets"] if item["course"] == 3 and item["kind"] == "mp4")
    original = Path(manifest["source_root"]) / asset["name"]
    report["third-camp-c003_r03"] = sources._capture_frames(original, asset["sha256"], (1825, 1845))
    return report


def replay():
    minutes, pairs, schedule, warm, hashes = _archive()
    market_sha = hashes["15m.json"]
    original, old_trace = _drive(minutes, pairs, schedule, warm, market_sha, classroom=False)
    analogue, trace = _drive(minutes, pairs, schedule, warm, market_sha, classroom=True)
    prefix_minutes = tuple(m for m in minutes if m.execution.bar.bar_end <= PROTECT)
    prefix, prefix_trace = _drive(prefix_minutes, pairs, schedule, warm, market_sha, classroom=True)
    account = analogue.account
    opened, closed = account.fills
    first_check = len(prefix_minutes) + 1
    unfilled, unfilled_trace = _drive(minutes[:first_check], pairs, schedule, warm, market_sha, classroom=True)
    if (prefix_trace != trace or account.tape[:len(prefix.account.tape)] != prefix.account.tape
            or len(prefix.account.fills) != 1 or prefix.state.quantity != 4 or prefix.state.exit_state.pending is None
            or unfilled_trace != trace or unfilled.state.quantity != 4
            or unfilled.state.exit_state.pending != prefix.state.exit_state.pending
            or unfilled.account.order_events[-1].reason != "SLIPPAGE_OUTSIDE_BAR"
            or trace[-1]["end"] != PROTECT or trace[-1]["reasons"] != (protection.REASON,)
            or not trace[-1]["close"] < trace[-1]["ema21"] or trace[-1]["close"] >= analogue.anchor.high
            or (opened.action, opened.quantity, closed.action, closed.quantity) != ("OPEN", 4, "CLEAR", 4)
            or not PROTECT < trace[-1]["confirmed_at"] < closed.bar_end <= closed.fill_at
            or original.state.quantity != 4 or len(original.account.fills) != 1 or original.account.pending_exits):
        raise ValueError("PROTECTION16_SCOPED_REAL_WITNESS")
    records = [journal._record(item) for item in account.tape]
    restored = replay_account(account.run_id, account.policy, (journal._command(row) for row in records))
    final = journal.projection(account)
    if journal.projection(restored) != final:
        raise ValueError("PROTECTION16_ACCOUNT_REPLAY")
    historical = ROOT / "output/subing-original-evidence-14"
    prior = json.loads(inputs.old.read(historical / "short-v2.json", SHORT14_SHA))
    macd = json.loads(inputs.old.read(historical / "macd.json", MACD_SHA))
    archive_context = {
        "first_camp_026": {"previous_high": "COMPLETED_CLOSE_ABOVE_IMMEDIATELY_PRECEDING_HIGH_PROTECT_EXISTING_SHORT",
            "low_golden_cross": "TAKE_PROFIT_ON_EXISTING_SHORT", "false_breakout": "PROMPT_PROTECTION_ON_CONFIRMED_FAILURE",
            "away_from_ma": "AVOID_NEW_SHORT_CHASE", "exit_quantity_or_low_cross_threshold": None},
        "moving_average_limits": {"first_camp_010": "EG2401_5M_SHORT_CASE_ORAL_MA4105_PLUS_10_TO4115",
            "first_camp_011": "CF2401_DAILY_CASE_MOVE_PROTECTION_WITH_FAVOURABLE_DIRECTION_SCHEDULE_UNPROVEN",
            "first_camp_019": "SHORT_MA_PROTECTION_NEAR_LINE_ALLOW_NOISE_BUFFER_UNQUANTIFIED",
            "first_camp_020": "ABOUT_30_PERCENT_OF_MARGIN_PROFIT_EXAMPLE_IS_LONG_NOT_SHORT_REDUCTION_SIZE"},
        "bottom_divergence": {"course_action": "REDUCE_EXISTING_SHORT_SIZE_AND_CLOCK_UNCONFIRMED",
            "lc2401_course_dif_turn": macd["lc2401"]["screen_probe"],
            "first_camp_015_sc2401_5m_cursor_macd": {"2023-10-24T01:35:00+08:00": ("-2.25", "-2.17"),
                "2023-10-24T01:40:00+08:00": ("-2.20", "-2.18")},
            "jm_geometry": {f: p["cases"].get("bottom") for f, p in prior["jm2605_geometry"].items()}},
        "failed_short_breakout": {"course_action": "PROTECT_EXISTING_SHORT_SIZE_AND_BOUNDARY_UNCONFIRMED",
            "jm_geometry": {f: p["cases"].get("box_reentry") for f, p in prior["jm2605_geometry"].items()}},
        "short_handover": {"course_action": "REVIEW_HIGHER_PERIOD_WITH_POSITIVE_FLOATING_WITHOUT_SWITCH",
            "sa2405": prior["sa2405_handover"]},
    }
    report = _wire(dict(policy=protection.POLICY, bridge_policy=holding.POLICY, scope="GIVEN_CLASSROOM_RULE_ON_OPENED_JM_HISTORY",
        course_source=protection.SOURCE, scope_assumption=protection.ASSUMPTION,
        training_index=inputs.old.INDEX, archive_hashes=hashes, courses=_capture_courses(), minute_count=len(minutes),
        controlled_trace=old_trace, controlled_quantity=original.state.quantity, classroom_trace=trace,
        classroom_ledger=final, pending_at_prefix=journal.projection(prefix.account),
        pending_after_first_unfilled=journal.projection(unfilled.account), archived_context=archive_context,
        related_artifact_sha256={"short-v2.json": SHORT14_SHA, "macd.json": MACD_SHA},
        code_sha256={str(Path(file).relative_to(ROOT)): sha256(Path(file).read_bytes()).hexdigest()
            for file in (__file__, protection.__file__, holding.__file__)},
        autonomous_openings=0, independent_blind_score=None))
    tape = gzip.compress("".join(json.dumps(r, separators=(",", ":"), allow_nan=False) + "\n" for r in records).encode(), mtime=0)
    return {**report, "account_tape_sha256": sha256(tape).hexdigest()}, tape


if __name__ == "__main__":
    proof, tape = replay()
    OUT.mkdir(parents=True, exist_ok=True)
    for path, blob in ((OUT / "report-v4.json", encoded(proof)), (OUT / "account-tape-v2.jsonl.gz", tape)):
        if path.exists():
            if blob != path.read_bytes():
                raise ValueError("PROTECTION16_REPORT_DRIFT")
        else:
            publish(path, blob)
    print(OUT / "report-v4.json")
