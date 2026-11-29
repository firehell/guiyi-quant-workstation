"""Read-only research replay of the first long protection of an original short."""

import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

from guiyi_quant.lms405 import Bar, number, physical_contract
from guiyi_quant.lms405.portfolio_tasks import Book
from lms405_plan_driven_replay import (
    PlanRevision, decimal_text, input_book, input_revision, local_market_case, revision_digest, unique_fields,
)
from lms405_pre_touch_protection import analyze, first_touches, invalidation_clocks
from lms405_replay import check_session_coverage, ohlc, read_local
from lms405_research_decision_checkpoints import last_bars, public_gate, visible_series
from lms405_research_protection_wait import contact_status
from lms405_right_side_study import LOCAL, ONE, US
from lms405_sh_lock_lifecycle import signals
from lms_near405_replay import encoded, sha

INPUT_VERSION = "lms405-first-short-protection-input-v1"
RULE = "lms405-first-short-protection-v1"
BASELINE_RULE_SHA = "fec2f637ed661644c38ca3cb85706c3118ce7c6b2da97147d8081181d545c4b4"
PERIODS = ((1, 1), (5, 1))
OPERATIONS = {"PRE_TOUCH": "PROTECT_EARLY", "IN_BAND": "PROTECT_REGULAR"}
PROTECTION_OPERATIONS = frozenset(OPERATIONS.values())


def shanghai_time(value):
    clock = datetime.fromisoformat(value)
    if clock.utcoffset() != timedelta(hours=8):
        raise ValueError("LMS_FIRST_PROTECTION_SHANGHAI_TIME_REQUIRED")
    return clock.astimezone(LOCAL)


@dataclass(frozen=True)
class StudyInput:
    contract: str
    trading_day: date
    session: str
    start: datetime
    cutoff: datetime
    plan: PlanRevision
    purpose: str
    band: tuple[Decimal, Decimal]
    plan_evidence: str
    book: Book
    preimage_kind: str
    preimage_evidence: str
    input_sha256: str
    selection: dict | None = None


def load_input(path, *, expected_sha=None):
    raw = path.read_bytes()
    fingerprint = sha(raw)
    if expected_sha is not None and fingerprint != expected_sha:
        raise ValueError("LMS_FIRST_PROTECTION_INPUT_SHA_MISMATCH")
    record = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(record, dict):
        raise ValueError("LMS_FIRST_PROTECTION_INPUT_OBJECT_REQUIRED")
    if record.pop("version") != INPUT_VERSION or record.pop("rule") != RULE:
        raise ValueError("LMS_FIRST_PROTECTION_INPUT_VERSION_INVALID")
    plan_record = record.pop("plan")
    preimage = record.pop("preimage")
    if (not isinstance(plan_record, dict) or not isinstance(preimage, dict)
            or not isinstance(plan_record.get("revision"), dict) or not isinstance(preimage.get("book"), dict)):
        raise ValueError("LMS_FIRST_PROTECTION_INPUT_OBJECT_REQUIRED")
    plan = input_revision(plan_record.pop("revision"))
    lower, upper = map(decimal_text, plan_record.pop("band"))
    book = input_book(preimage.pop("book"))
    request = StudyInput(
        trading_day=date.fromisoformat(record.pop("trading_day")),
        start=shanghai_time(record.pop("start")), cutoff=shanghai_time(record.pop("cutoff_exclusive")),
        plan=plan, band=(lower, upper), plan_evidence=plan_record.pop("evidence"), book=book,
        preimage_kind=preimage.pop("kind"), preimage_evidence=preimage.pop("evidence"),
        purpose=plan_record.pop("purpose"), input_sha256=fingerprint, **record,
    )
    if plan_record or preimage:
        raise ValueError("LMS_FIRST_PROTECTION_UNEXPECTED_INPUT")
    physical_contract(request.contract)
    number(lower, positive=True)
    number(upper, positive=True)
    if (lower >= upper or request.purpose != "PROTECT_ORIGINAL_SHORT"
            or plan.contract != request.contract or not plan.operations or not plan.operations <= PROTECTION_OPERATIONS
            or not isinstance(request.plan_evidence, str) or not request.plan_evidence.strip()):
        raise ValueError("LMS_FIRST_PROTECTION_PLAN_INVALID")
    if (not plan.known_at < request.start or plan.expires_at is None
            or not request.start < request.cutoff <= plan.expires_at):
        raise ValueError("LMS_FIRST_PROTECTION_PLAN_TIME_INVALID")
    if (book.contract != request.contract or book.direction != "SHORT" or not book.original
            or book.protection or book.counter_m or not book.known_at < request.start
            or request.preimage_kind not in ("RESEARCH_ASSUMPTION", "ATTRIBUTED_SOURCE")
            or not isinstance(request.preimage_evidence, str) or not request.preimage_evidence.strip()):
        raise ValueError("LMS_FIRST_PROTECTION_PREIMAGE_INVALID")
    if request.start != request.start.replace(second=0, microsecond=0) or request.session not in ("DAY", "NIGHT"):
        raise ValueError("LMS_FIRST_PROTECTION_WINDOW_INVALID")
    if request.selection is not None and (not isinstance(request.selection, dict)
                                          or request.selection.get("baseline_rule_sha256") != BASELINE_RULE_SHA):
        raise ValueError("LMS_FIRST_PROTECTION_RULE_SHA_MISMATCH")
    return request


def select_session(request, sessions):
    wanted_night = request.session == "NIGHT"
    matches = [item for item in sessions if item.is_night == wanted_night
               and item.window.start <= request.start < request.cutoff <= item.window.end + 2 * US
               and (item.window.start.date() < request.trading_day if wanted_night
                    else item.window.start.date() == request.trading_day)]
    if len(matches) != 1:
        raise ValueError("LMS_FIRST_PROTECTION_WINDOW_OUTSIDE_SESSION")
    return matches[0]


def window_prefix(request, series, cutoff):
    if not request.start <= cutoff <= request.cutoff:
        raise ValueError("LMS_FIRST_PROTECTION_CUTOFF_OUTSIDE_WINDOW")
    visible = visible_series(series, cutoff)
    scoped = {period: [bar for bar in visible[period] if bar.start >= request.start] for period in (1, 5)}
    expected_count = max(0, (cutoff - request.start - 2 * US) // ONE)
    if (len(scoped[1]) != expected_count
            or any(b.start != request.start + i * ONE for i, b in enumerate(scoped[1]))
            or any(b.contract != request.contract or b.end - b.start != period * ONE
                   for period, bars in scoped.items() for b in bars)):
        raise ValueError("LMS_FIRST_PROTECTION_WINDOW_COVERAGE_MISMATCH")
    return scoped


def candidate_rows(series, request, cutoff, touch):
    if not series[1]:
        return []
    rows = []
    shape_rows = analyze(series, start=request.start, cut=cutoff, band=request.band,
                         side="LONG", leg=None, variants=PERIODS)["variants"]
    for shape, confirm in PERIODS:
        key = f"{shape}m_to_{confirm}m"
        opposite = signals(series, shape, confirm, side="SHORT", start=request.start, cut=cutoff)
        for event in shape_rows[key]:
            same_bar = touch is not None and event["confirmed_at"] == touch.end
            if event["in_band"]:
                kind = "IN_BAND"
            elif event["pre_touch_arm"]:
                kind = "PRE_TOUCH"
            elif same_bar and event["relation"] == "BELOW":
                kind = "COINCIDENT_TOUCH"
            else:
                continue
            reset, opposing = invalidation_clocks(
                event, series[confirm], opposite, side="LONG", through=series[1][-1].end,
                segment_contains_end=lambda end: request.start < end,
            )
            identity = ":".join((request.contract, key, event["shape_end"].isoformat(),
                                 event["confirmed_at"].isoformat()))
            rows.append(dict(
                id=identity, kind=kind, timeframe=key, shape_start=event["shape_end"] - shape * ONE,
                shape_end=event["shape_end"], confirmed_at=event["confirmed_at"], available_at=event["available_at"],
                ibar=event["ibar"], pinbar=event["pinbar"], boundary=event["boundary"], close=event["close"],
                expires_at=min(event["available_at"] + ONE, request.plan.expires_at),
                reset_known_at=reset + US if reset else None, opposing_known_at=opposing + US if opposing else None,
            ))
    return sorted(rows, key=lambda row: (row["available_at"], row["kind"] != "IN_BAND", row["timeframe"]))


def wait_status(row, touch, as_of):
    reset, opposing = (value if value is not None and value < as_of else None
                       for value in (row["reset_known_at"], row["opposing_known_at"]))
    if touch and row["confirmed_at"] == touch.end:
        return "TOUCH_AND_CONFIRMATION_SAME_BAR"
    if row["kind"] != "PRE_TOUCH":
        return None
    if touch is None:
        return "INVALIDATED_BEFORE_CONTACT" if reset or opposing else "NO_CONTACT"
    if row["available_at"] >= touch.start:
        return "CONTACT_ORDER_WITHIN_MINUTE_UNKNOWN"
    return contact_status(touch.end + US, reset, opposing)


def checkpoint(request, at, candidates, touch, last_end):
    known = [row for row in candidates if row["available_at"] < at]
    contact = touch if touch is not None and touch.end + US < at else None
    geometry = [row for row in known if row["kind"] in OPERATIONS and at < row["expires_at"]
                and all(clock is None or at <= clock for clock in (row["reset_known_at"], row["opposing_known_at"]))]
    fresh = [row for row in geometry if OPERATIONS[row["kind"]] in request.plan.operations]
    blocked = [row["id"] for row in geometry if OPERATIONS[row["kind"]] not in request.plan.operations]
    first = fresh[0] if fresh else None
    gate = (public_gate(request.book, [request.plan], request.plan.id, OPERATIONS[first["kind"]],
                        request.book.original, at, expires_at=first["expires_at"]) if first else None)
    if gate is not None and gate["after"] != request.book:
        raise ValueError("LMS_FIRST_PROTECTION_UNSIGNED_BOOK_CHANGED")
    if first:
        market_state = f'{first["kind"]}_CANDIDATE'
    elif blocked:
        market_state = "WAIT_PLAN_RESTRICTS_CANDIDATE"
    else:
        market_state = "WAIT_NO_FRESH_CANDIDATE" if known else "WAIT_NO_CANDIDATE"
    return dict(
        as_of_exclusive=at, last_completed_bar_end=last_end,
        plan_status="PLAN_EXPIRED" if at == request.plan.expires_at else "PLAN_APPLICABLE",
        zone_state="TOUCHED" if contact else "NOT_YET_TOUCHED",
        first_touch_known_at=contact.end + US if contact else None,
        market_state=market_state, blocked_by_plan=blocked,
        fresh_early=[row["id"] for row in fresh if row["kind"] == "PRE_TOUCH"],
        fresh_regular=[row["id"] for row in fresh if row["kind"] == "IN_BAND"],
        at_contact={row["id"]: status for row in known
                    if (status := wait_status(row, contact, at)) is not None},
        decision="WAIT", decision_gate=gate["status"] if gate else None,
        missing=gate["unknown"] if gate else [],
    )


def replay_window(request, series, *, cutoff=None):
    cutoff = request.cutoff if cutoff is None else cutoff
    series = window_prefix(request, series, cutoff)
    _, touches = first_touches(series[1], *request.band)
    touch = touches.get(request.start)
    candidates = candidate_rows(series, request, cutoff, touch)
    last_end = series[1][-1].end if series[1] else None
    clocks = {request.start: None, **{bar.end + 2 * US: bar.end for bar in series[1]}, cutoff: last_end}
    position = asdict(request.book)
    return dict(
        rule=RULE, baseline_rule_sha256=BASELINE_RULE_SHA, input_sha256=request.input_sha256,
        contract=request.contract, trading_day=request.trading_day, session=request.session,
        start=request.start, cutoff_exclusive=cutoff, band=request.band,
        plan=dict(id=request.plan.id, source=request.plan.source, published_at=request.plan.published_at,
                  known_at=request.plan.known_at, expires_at=request.plan.expires_at, purpose=request.purpose,
                  operations=sorted(request.plan.operations), evidence=request.plan_evidence,
                  revision_sha256=revision_digest(request.plan)),
        position_before=position, position_after=position, preimage_kind=request.preimage_kind,
        preimage_evidence=request.preimage_evidence, selection=request.selection,
        first_touch=dict(start=touch.start, end=touch.end, known_at=touch.end + US,
                         low=touch.low, high=touch.high) if touch else None,
        candidates=[row | dict(wait_at_first_touch=wait_status(row, touch, cutoff)) for row in candidates],
        timeline=[checkpoint(request, at, candidates, touch, end) for at, end in sorted(clocks.items())],
        market_bars=last_bars(series), author_action=None, author_action_samples=0, executable=False,
    )


def study(session, market, request):
    from app.market_data.domain import canonical_bar_source_sha256
    from app.market_data.session_clock import SessionClockError, resolved_session_windows_for_trading_day

    symbol = request.contract[:-4].lower()
    day = request.trading_day
    try:
        sessions = resolved_session_windows_for_trading_day(
            session, exchange=market.catalog.exchange_for_symbol(symbol), symbol=symbol, trading_day=day,
        )
    except SessionClockError as exc:
        raise ValueError("LMS_FIRST_PROTECTION_" + exc.code) from None
    resolved = select_session(request, sessions)
    series, evidence = {}, {}
    for period, _ in PERIODS:
        step = period * ONE
        source = read_local(market, symbol, request.contract, f"{period}m", day, day)
        check_session_coverage(source.bars, {day: sessions}, step)
        scoped = [bar for bar in source.bars
                  if request.start + step <= bar.bar_end and bar.bar_end + US < request.cutoff]
        series[period] = [Bar(request.contract, (end := bar.bar_end.astimezone(LOCAL)), *ohlc(bar), start=end - step)
                          for bar in scoped]
        evidence[f"{period}m"] = dict(
            request=source.request_identity, count=len(scoped),
            source_bar_sha256=sha(encoded([canonical_bar_source_sha256(bar) for bar in scoped]).encode()),
            volume=sum((bar.volume for bar in scoped), Decimal(0)),
        )
    minutes = {bar.end: bar for bar in series[1]}
    for bar in series[5]:
        parts = [minutes[bar.start + n * ONE] for n in range(1, 6)]
        if (parts[0].open, max(b.high for b in parts), min(b.low for b in parts), parts[-1].close) != ohlc(bar):
            raise ValueError("LMS_FIRST_PROTECTION_MINUTE_AGGREGATE_DIVERGED")
    return replay_window(request, series) | dict(
        market_source="RQData Canonical via MarketDataService.query_contract_trading_days",
        canonical=evidence, resolved_session=asdict(resolved),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("LMS_FIRST_PROTECTION_OUTPUT_EXISTS")
    try:
        request = load_input(args.input, expected_sha=args.input_sha256)
        result = local_market_case(args.env_file, case=lambda *, market_input: study(*market_input, request))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(encoded(result))
    except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as exc:
        code = str(exc)
        parser.exit(2, (code if code.isidentifier() and code.startswith(("LMS_FIRST_PROTECTION_", "PLAN_REPLAY_"))
                        else "LMS_FIRST_PROTECTION_INPUT_OR_MARKET_UNVERIFIED") + "\n")


if __name__ == "__main__":
    main()
