"""Replay the JM2605 Original case over timestamped completed inputs."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.account import (
    MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy, SubmitExit, SubmitOpenings,
)
from guiyi_quant.subing_original.decision import (
    DecisionFrame, DecisionState, advance, apply_account_protection, apply_entry_cancellation, apply_fill,
)
from guiyi_quant.subing_original.entry import O5_JM_15M_LONG, ORIGINAL_REVIEWED, DailyBackground, EntryObservation
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original.holding import HoldingObservation
from scripts.research import subing_original_jm_calibration as calibration

D = Decimal
CASE = calibration.ARCHIVE / "jm-chart-01"
START = datetime.fromisoformat("2026-02-03T21:15:00+08:00")
END = datetime.fromisoformat("2026-02-04T21:15:00+08:00")
PRODUCT = "jm"
CONTRACT = calibration.CONTRACT


def _code_identity():
    tracked = (
        "scripts/research/subing_original_jm_replay.py",
        "scripts/research/subing_original_jm_calibration.py",
        "scripts/research/subing_original_account_witness.py",
        "scripts/research/subing_original_account_journal.py",
        *(f"packages/quant-core/guiyi_quant/subing_original/{name}.py"
          for name in ("entry", "exits", "holding", "decision", "account")),
    )
    return {name: calibration.digest(calibration.ROOT / name) for name in tracked}


def _at(row):
    return datetime.fromisoformat(row["bar_end"])


def load_completed_source():
    rows, rank1, known = calibration.load_source()
    audit = json.loads((calibration.ARCHIVE / "phase-a-closeout-20261022/facts-audit.json").read_text())
    path = CASE / "lifecycle/60m.json"
    digest = calibration.digest(path)
    raw = json.loads(path.read_text())
    keys = ("bar_end", "trading_day", "open", "high", "low", "close", "volume")
    if (digest != audit["source_sha256"]["60m.json"] or raw["request_identity"]["contract"] != CONTRACT
            or len(raw["bars"]) != audit["validated_rows"]["60m"]
            or any(any(a[k] != b[k] for k in keys) for a, b in zip(raw["bars"], rows["60m"], strict=True))):
        raise ValueError("ORIGINAL_HANDOVER_60M_SOURCE_MISMATCH")
    if not rank1["selected_since"] <= str(date(2026, 2, 4)) <= str(date(2026, 2, 5)) <= rank1["selected_through"]:
        raise ValueError("ORIGINAL_HANDOVER_RANK1_UNPROVEN")
    return rows, {**known, "60m.json": digest, "rank1": calibration.MAPPING_SHA}


def _cross(previous, current):
    return cross_point((previous["dif"], previous["dea"]), current["dif"], current["dea"]).cross


def _entry(previous, row, daily, source):
    now, former, d_at = map(_at, (row, previous, daily))
    dday = date.fromisoformat(daily["trading_day"])
    return EntryObservation(
        PRODUCT, CONTRACT, "15m", date.fromisoformat(row["trading_day"]), now, now, source["15m.json"],
        cross=_cross(previous, row), dif=D(str(row["dif"])), dea=D(str(row["dea"])), volume=D(row["volume"]),
        previous_volume=D(previous["volume"]), previous_bar_end=former, previous_confirmed_at=former,
        previous_source_identity=source["15m.json"],
        prior_trading_day=dday, daily=DailyBackground(CONTRACT, dday, d_at, d_at,
                          D(daily["close"]), D(str(daily["ema"])), source["1d.json"]),
        close=D(row["close"]), ema21=D(str(row["ema"])),
        previous_dif=D(str(previous["dif"])), previous_dea=D(str(previous["dea"])),
    )


def _exit(previous, row, frequency):
    at = _at(row)
    return ExitObservation(
        PRODUCT, CONTRACT, frequency, at, at, D(row["close"]), _at(previous), D(previous["low"]),
        D(previous["high"]), D(str(row["ema"])), raw_macd_cross=_cross(previous, row) == "DEATH",
    )


def _upper(frames, ends, at):
    # Look up only completed higher facts strictly earlier than the 15m decision instant.
    result = {}
    for frequency, rows in frames.items():
        i = bisect_left(ends[frequency], at) - 1
        if i >= 0:
            row = rows[i]
            result[frequency] = dict(frequency=frequency, at=_at(row), close=D(row["close"]),
                                     ema21=D(str(row["ema"])), dif=row["dif"], dea=row["dea"])
    return result


def run_case(rows, source, policy, execution_minutes=None):
    account = OriginalAccount(f"original-jm-case:{policy}", ResearchPolicy((PRODUCT,))) if execution_minutes is not None else None
    state = DecisionState(PRODUCT, CONTRACT)
    bars = rows["15m"]
    owned = {_at(row): (previous, row) for previous, row in zip(bars, bars[1:]) if START <= _at(row) <= END}
    earlier_daily = next(row for row in reversed(rows["1d"])
                         if _at(row) < START and row["trading_day"] < owned[START][1]["trading_day"])
    higher = {frequency: rows[frequency] for frequency in ("30m", "60m", "1d")}
    ends = {frequency: tuple(map(_at, raw)) for frequency, raw in higher.items()}
    thirty_minute = {_at(row): (previous, row) for previous, row in zip(higher["30m"], higher["30m"][1:])}
    if any(any(a >= b for a, b in zip(t, t[1:])) for t in ends.values()):
        raise ValueError("ORIGINAL_HANDOVER_TAPE_ORDER")
    minutes = execution_minutes or {}
    steps = []
    for at in sorted(set(owned) | set(minutes)):
        if account is not None and at in minutes:
            previous_fills, previous_events = len(account.fills), len(account.order_events)
            account.apply(MinuteBatch(tuple(minutes[at])))
            for event in account.order_events[previous_events:]:
                if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                        and event.status in ("REJECTED", "CANCELLED", "EXPIRED")):
                    state = apply_entry_cancellation(state, event)
            for fill in account.fills[previous_fills:]:
                state = apply_fill(state, fill)
            account_exit = account.pending_exits.get(CONTRACT)
            if (account_exit and account_exit.reasons in (("RESEARCH_DAY_LOSS_LIMIT",), ("RESEARCH_EXPLICIT_PRICE_STOP",))
                    and (state.exit_state.pending is None or account_exit.intent_id != state.exit_state.pending.intent_id)):
                state = apply_account_protection(state, account_exit)
            p = account.positions.get(CONTRACT)
            if state.quantity != (p.quantity if p else 0):
                raise ValueError("ORIGINAL_CASE_ACCOUNT_POSITION_DISAGREEMENT")
        if at not in owned:
            continue
        previous, row = owned[at]
        upper = _upper(higher, ends, at)
        if state.as_of == at:
            steps.append(dict(at=at, status="ACCOUNT_EVENT_AT_DECISION_INSTANT", quantity=state.quantity,
                              holding=state.period.active_frequency if state.period else None, upper=upper))
            continue
        entry = _entry(previous, row, earlier_daily, source) if at == START else None
        observed = None
        candidate = None
        gross = None
        if state.quantity:
            if state.period.active_frequency == "15m":
                observed = _exit(previous, row, "15m")
            elif state.period.active_frequency == "30m" and at in thirty_minute:
                observed = _exit(*thirty_minute[at], "30m")
            if "30m" in upper:
                target = upper["30m"]
                # Price/EMA facts are displayed above. Required holding admissibility remains unconfirmed.
                candidate = HoldingObservation(PRODUCT, CONTRACT, "30m", target["at"], target["at"], None)
            if account is not None and not account.unproven_marks and account.last_received_at == at:
                gross = sum(((D(row["close"]) - lot.price) * lot.quantity
                             * account.marks[CONTRACT].execution.facts.multiplier
                             for lot in account.positions[CONTRACT].lots), D(0))
        decision = advance(state, DecisionFrame(at, entry=entry, entry_policy=policy, exit=observed,
                           upper=candidate, gross_floating=gross, mark_at=at if gross is not None else None))
        state = decision.state
        submitted = None
        if account is not None and decision.entry and decision.entry.intent:
            if at not in minutes:
                raise ValueError("ORIGINAL_ENTRY_MINUTE_MISSING")
            intent = decision.entry.intent
            request = OpenRequest(intent.decision_id, intent.product, intent.contract, intent.side, 4,
                                  intent.confirmed_at, D(row["close"])-D(10), "O5_O6_EXPLICIT_STOP_PROBE")
            account.apply(SubmitOpenings(at, (request,)))
            submitted = request.decision_id
            event = account.order_events[-1]
            if event.status == "REJECTED":
                state = apply_entry_cancellation(state, event)
        if account is not None and decision.status == "EXIT_INTENT":
            account.apply(SubmitExit(decision.exit))
            submitted = decision.exit.intent_id
        steps.append(dict(
            at=at, trading_day=row["trading_day"], status=decision.status, reasons=decision.reasons,
            close=D(row["close"]), ema21=D(str(row["ema"])), previous_low=D(previous["low"]),
            close_below_previous_low=D(row["close"]) < D(previous["low"]), cross=_cross(previous, row),
            upper=upper, gross_floating=gross, quantity=state.quantity,
            holding=state.period.active_frequency if state.period else None,
            continuation=asdict(state.continuation) if state.period else None,
            handover=asdict(decision.handover) if decision.handover else None,
            entry=asdict(decision.entry) if decision.entry else None, submitted=submitted,
            exit=asdict(decision.exit) if decision.exit else None,
        ))
    return dict(steps=steps, timeline_end=END, account=account, era="HISTORICAL_COMPLETION_CLOCK_PROXY")


def main():
    from app.market_data.research_inputs import _wire

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Established execution archive for explicit O5 comparison")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--journal-dir", type=Path, help="Write a recoverable execution journal into this directory")
    parser.add_argument("--restore-report", type=Path, help="Verify an existing report's journals in a new process")
    args = parser.parse_args()
    if args.output.exists() or args.archive and args.restore_report or args.journal_dir and not args.journal_dir.is_dir():
        parser.error("Use a new output, one replay mode and an existing journal directory if specified")
    if args.restore_report is not None:
        from scripts.research.subing_original_account_journal import restore

        raw = args.restore_report.read_bytes()
        existing = json.loads(raw)
        if existing.get("code_sha256") != _code_identity():
            raise ValueError("ORIGINAL_CASE_CODE_IDENTITY_CHANGED")
        directory = args.journal_dir or args.restore_report.parent
        journals = (existing["comparison"]["execution"]["journal"],
                    existing["owner_context_witness"]["result"]["journal"])
        if not all(journals):
            raise ValueError("ORIGINAL_CASE_JOURNAL_MISSING")
        report = dict(report_sha256=sha256(raw).hexdigest(), accounts=[restore(j, directory) for j in journals])
        with args.output.open("x") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        print(args.output)
        return
    if args.journal_dir is not None and args.archive is None:
        parser.error("Writing a journal requires the comparative execution archive")
    rows, source = load_completed_source()
    code_identity = _code_identity()
    minutes = None
    execution = None
    owner_context = None
    if args.archive:
        minutes, execution, owner_context = verified_minutes(args.archive)
    scopes = {}
    for policy in (ORIGINAL_REVIEWED, O5_JM_15M_LONG):
        case = run_case(rows, source, policy, minutes if policy == O5_JM_15M_LONG else None)
        account = case.pop("account")
        if account is not None:
            from scripts.research.subing_original_account_witness import detail
            case["execution"] = detail(account, args.journal_dir)
        scopes[policy] = case
    report = dict(source=source, code_sha256=code_identity, execution_source=execution, original=scopes[ORIGINAL_REVIEWED],
                  comparison=scopes[O5_JM_15M_LONG])
    if owner_context is not None:
        from scripts.research.subing_original_account_witness import single_case

        bars, ema, chart_identity = owner_context
        report["owner_context_witness"] = single_case(minutes, bars, ema, args.journal_dir, confirmed_top=True)
        report["owner_context_source"] = chart_identity
    if code_identity != _code_identity():
        raise ValueError("ORIGINAL_CASE_CODE_IDENTITY_CHANGED")
    with args.output.open("x") as handle:
        json.dump(_wire(report), handle, ensure_ascii=False, indent=2, allow_nan=False)
    print(args.output)


def verified_minutes(archive):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.private_settings import load_private_readonly_settings
    from scripts.research.subing_original_account_witness import (
        DAYS, ROOT, CanonicalMonthlyStore, DatabaseCoverageSource, MarketCatalog, MarketDataService,
        archive_days, case_context, read_minutes,
    )
    from guiyi_quant.trading_universe import TRADING_PRODUCTS

    owners, facts, hashes = archive_days(archive, TRADING_PRODUCTS, DAYS)
    settings, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), connect_args={"connect_timeout": 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=600):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(
                db, ROOT / "data/universe/product_window_starts.csv", reuse_session_windows=True,
            )
            groups, evidence = read_minutes(market, owners, facts)
            case = case_context(market, CASE)
    except OperationalError:
        raise SystemExit("ORIGINAL_REPLAY_CATALOG_UNREACHABLE") from None
    finally:
        engine.dispose()
    picked = {at: tuple(r for r in group if r.execution.bar.product == PRODUCT)
              for at, group in groups.items() if START <= at <= END}
    return ({at: group for at, group in picked.items() if group}, dict(
        source_sha256=hashes, minute=[entry for entry in evidence if entry["product"] == PRODUCT],
    ), case)


if __name__ == "__main__":
    main()
