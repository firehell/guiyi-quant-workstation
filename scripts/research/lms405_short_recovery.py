"""Replay one continuous window of a locked original short using read-only physical MDS bars."""

import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

from guiyi_quant.lms405 import Bar, number, physical_contract
from guiyi_quant.lms405.portfolio_tasks import Book, Intent
from lms405_plan_driven_replay import (
    MARKET_FACT_PREFIX, RECOVERY_PRICE_POLICIES, Evaluation, PlanRevision, current_plan, decimal_text, evaluate,
    input_book, input_revision, local_market_case, recovery_price_candidate, revision_digest,
    revision_record, unique_fields,
)
from lms405_replay import check_session_coverage, ohlc, read_local
from lms405_right_side_study import LOCAL, ONE, US
from lms405_sh_lock_lifecycle import completed, signals
from lms_near405_replay import encoded, sha

INPUT_VERSION = "lms405-short-recovery-input-v1"
RULE = "lms405-short-recovery-v1"
OPERATION = "RECOVER_ORIGINAL"
PURPOSE = "RECOVER_ORIGINAL_SHORT"
EVIDENCE_KINDS = {"RESEARCH_ASSUMPTION", "ATTRIBUTED_SOURCE"}


@dataclass(frozen=True)
class Plan:
    revision: PlanRevision
    purpose: str
    kind: str
    evidence: str
    endpoint: str | None
    edge: Decimal | None
    price_policy: str | None
    shape_minutes: tuple[int, ...]


@dataclass(frozen=True)
class StudyInput:
    contract: str
    trading_day: date
    session: str
    start: datetime
    cutoff: datetime
    request_expires_at: datetime
    plans: tuple[Plan, ...]
    book: Book
    preimage_kind: str
    preimage_evidence: str
    signal_rule: dict
    input_sha256: str
    selection: dict | None = None


def shanghai_time(value):
    clock = datetime.fromisoformat(value)
    require_shanghai(clock)
    return clock.astimezone(LOCAL)


def require_shanghai(*clocks):
    if any(clock.utcoffset() != timedelta(hours=8) for clock in clocks):
        raise ValueError("LMS_SHORT_RECOVERY_SHANGHAI_TIME_REQUIRED")


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def load_plan(*, revision, purpose, kind, evidence, recovery):
    revision = input_revision(revision)
    if revision.expires_at is None or kind not in EVIDENCE_KINDS or not has_text(evidence):
        raise ValueError("LMS_SHORT_RECOVERY_PLAN_EVIDENCE_REQUIRED")
    require_shanghai(revision.published_at, revision.known_at, revision.expires_at)
    if purpose == "OTHER":
        if recovery is not None or OPERATION in revision.operations:
            raise ValueError("LMS_SHORT_RECOVERY_PLAN_PURPOSE_MISMATCH")
        return Plan(revision, purpose, kind, evidence, None, None, None, ())
    if purpose != PURPOSE or not isinstance(recovery, dict) or set(recovery) != {
        "endpoint", "edge", "price_policy", "shape_minutes",
    }:
        raise ValueError("LMS_SHORT_RECOVERY_PLAN_PURPOSE_MISMATCH")
    edge = decimal_text(recovery["edge"])
    number(edge, positive=True)
    periods = recovery["shape_minutes"]
    if (recovery["endpoint"] not in ("NEAR", "FAR") or recovery["price_policy"] not in RECOVERY_PRICE_POLICIES
            or periods not in ([1], [5], [1, 5]) or any(type(period) is not int for period in periods)):
        raise ValueError("LMS_SHORT_RECOVERY_PLAN_RULE_INVALID")
    return Plan(revision, purpose, kind, evidence, recovery["endpoint"], edge, recovery["price_policy"], tuple(periods))


def load_input(path, *, expected_sha):
    raw = path.read_bytes()
    fingerprint = sha(raw)
    if fingerprint != expected_sha:
        raise ValueError("LMS_SHORT_RECOVERY_INPUT_SHA_MISMATCH")
    record = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(record, dict) or record.pop("version") != INPUT_VERSION:
        raise ValueError("LMS_SHORT_RECOVERY_INPUT_VERSION_INVALID")
    plans = record.pop("plans")
    preimage = record.pop("preimage")
    if (not isinstance(plans, list) or not plans
            or not isinstance(preimage, dict) or set(preimage) != {"book", "kind", "evidence"}):
        raise ValueError("LMS_SHORT_RECOVERY_INPUT_SCOPE_REQUIRED")
    request = StudyInput(
        trading_day=date.fromisoformat(record.pop("trading_day")),
        start=shanghai_time(record.pop("start")), cutoff=shanghai_time(record.pop("cutoff_exclusive")),
        request_expires_at=shanghai_time(record.pop("request_expires_at")),
        plans=tuple(load_plan(**row) for row in plans), book=input_book(preimage["book"]),
        preimage_kind=preimage["kind"], preimage_evidence=preimage["evidence"], input_sha256=fingerprint, **record,
    )
    physical_contract(request.contract)
    require_shanghai(request.book.known_at)
    revisions = tuple(plan.revision for plan in request.plans)
    if (request.book.contract != request.contract or request.book.direction != "SHORT"
            or request.preimage_kind not in EVIDENCE_KINDS or not has_text(request.preimage_evidence)
            or any(plan.contract != request.contract for plan in revisions)
            or len({plan.id for plan in revisions}) != len(revisions)
            or not any(plan.purpose == PURPOSE and plan.revision.known_at < request.cutoff for plan in request.plans)):
        raise ValueError("LMS_SHORT_RECOVERY_INPUT_SCOPE_MISMATCH")
    if (request.session not in ("DAY", "NIGHT") or request.start != request.start.replace(second=0, microsecond=0)
            or not request.start < request.request_expires_at <= request.cutoff):
        raise ValueError("LMS_SHORT_RECOVERY_WINDOW_INVALID")
    rule = request.signal_rule
    if (not isinstance(rule, dict) or set(rule) != {"version", "source", "author_version"}
            or rule["version"] != RULE or not has_text(rule["source"])
            or rule["author_version"] not in ("UNVERIFIED", "ATTRIBUTED_4.0.5", "OTHER_VERSION")):
        raise ValueError("LMS_SHORT_RECOVERY_RULE_SOURCE_REQUIRED")
    if request.selection is not None and not isinstance(request.selection, dict):
        raise ValueError("LMS_SHORT_RECOVERY_SELECTION_INVALID")
    return request


def select_session(request, sessions):
    matches = [
        item for item in sessions
        if item.is_night == (request.session == "NIGHT")
        and item.window.start <= request.start < request.cutoff <= item.window.end + 2 * US
    ]
    if len(matches) != 1:
        raise ValueError("LMS_SHORT_RECOVERY_WINDOW_OUTSIDE_SESSION")
    return matches[0]


def visible_bars(request, series, cutoff):
    result = {}
    for period in (1, 5):
        rows = [bar for bar in series[period] if bar.end + US < cutoff]
        if (any(bar.contract != request.contract or bar.start is None or not bar.completed
                or bar.end - bar.start != period * ONE for bar in rows)
                or any(left.end > right.start for left, right in zip(rows, rows[1:]))):
            raise ValueError("LMS_SHORT_RECOVERY_BAR_SCOPE_INVALID")
        result[period] = rows
    return result


def candidate_id(book, row):
    return sha(encoded((RULE, asdict(book), {key: value for key, value in row.items() if key != "id"})).encode())


def shape_candidates(request, series, cutoff, session_start, session_end):
    revisions = tuple(plan.revision for plan in request.plans)
    observations = []
    for plan in request.plans:
        revision = plan.revision
        opened = max(request.book.known_at, revision.known_at) + US
        shape_start = max(request.start, opened)
        shapes = {period: completed(rows, shape_start, cutoff) for period, rows in series.items()}
        history_start = opened if plan.price_policy == "WITNESSED_SAME_PLAN" else max(session_start, opened)
        minutes = completed(series[1], history_start, cutoff)
        for period in plan.shape_minutes:
            for event in signals(shapes, period, 1, side="SHORT", start=shape_start, cut=cutoff):
                available = event["available_at"]
                current, issue = current_plan(request.contract, revisions, available + US)
                if current != revision or issue == "PLAN_REVISION_CONFLICT":
                    continue
                priced = recovery_price_candidate(minutes, (event,), plan.edge, "SHORT", plan.price_policy)
                expiry, expiry_reason = min((
                    (session_end, "SESSION_ENDED"),
                    (revision.expires_at, "PLAN_EXPIRED"),
                    (request.request_expires_at, "REQUEST_EXPIRED"),
                    (available + ONE, "MINUTE_EXPIRED"),
                ), key=lambda pair: pair[0])
                payload = dict(event, timeframe=f"{period}m_to_1m", plan_id=revision.id,
                               plan_sha256=revision_digest(revision), edge=plan.edge, endpoint=plan.endpoint,
                               price_policy=plan.price_policy, shape_start=event["shape_end"] - period * ONE,
                               price_evidence=priced["recovery_price_evidence"] if priced else None,
                               expires_at=expiry, expiry_reason=expiry_reason,
                               plan_allows_operation=OPERATION in revision.operations)
                observations.append(payload | dict(id=candidate_id(request.book, payload)))
    return sorted(observations, key=lambda row: (row["available_at"], row["timeframe"], row["shape_end"]))


def disposition(row, current, issue, now):
    if row["expires_at"] <= now:
        return row["expiry_reason"]
    if issue:
        return issue
    if current.id != row["plan_id"]:
        return "PLAN_SUPERSEDED"
    if OPERATION not in current.operations:
        return "PLAN_DOES_NOT_ALLOW_ACTION"
    return "AWAITING_PERMISSION"


def assess_candidate(book, row, revisions, now, *, facts=(), approval=None, allow_test_fixture=False):
    """Use the existing scoped research gate. Market geometry never provides its own approval."""
    source = f'{MARKET_FACT_PREFIX}{row["plan_sha256"]}:{row["id"]}'
    if (row["id"] != candidate_id(book, row) or row["price_evidence"] is None or not row["available_at"] < now
            or any(fact.source != source for fact in facts if fact.known_at < now)):
        raise ValueError("LMS_SHORT_RECOVERY_CANDIDATE_SCOPE_MISMATCH")
    if any(fact.name == "ORIGINAL_DIRECTION_SIGNAL"
           and (fact.observed_at, fact.known_at) != (row["confirmed_at"], row["available_at"])
           for fact in facts if fact.known_at < now):
        raise ValueError("LMS_SHORT_RECOVERY_SIGNAL_CLOCK_MISMATCH")
    if approval is not None and approval.known_at < now and approval.decided_at <= row["available_at"]:
        raise ValueError("LMS_SHORT_RECOVERY_APPROVAL_PRECEDES_CANDIDATE")
    intent = Intent(book, OPERATION, book.protection, row["plan_id"], row["expires_at"])
    return evaluate(book, Evaluation(now, intent, facts, approval), revisions, allow_test_fixture)


def replay_window(request, series, *, session_start, session_end, cutoff=None):
    cutoff = request.cutoff if cutoff is None else cutoff
    if not session_start <= request.start <= cutoff <= min(request.cutoff, session_end + 2 * US):
        raise ValueError("LMS_SHORT_RECOVERY_CUTOFF_OUTSIDE_WINDOW")
    series = visible_bars(request, series, cutoff)
    revisions = tuple(plan.revision for plan in request.plans)
    observations = shape_candidates(request, series, cutoff, session_start, session_end)
    locks_present = bool(request.book.original and request.book.protection)
    priced = [row for row in observations if locks_present and row["price_evidence"] is not None]
    candidates = [row for row in priced if row["plan_allows_operation"] and row["available_at"] + US < row["expires_at"]]
    minutes = completed(series[1], request.start, cutoff)
    clocks = {request.start, cutoff, session_end, request.request_expires_at}
    clocks.update(bar.end + 2 * US for bar in minutes)
    clocks.update(row["expires_at"] for row in candidates if row["available_at"] < row["expires_at"])
    clocks.update(plan.known_at + US for plan in revisions)
    clocks.update(plan.expires_at for plan in revisions)
    clocks.add(request.book.known_at + US)

    timeline, last_dispositions = [], {}
    minute_index = 0
    for now in sorted(clock for clock in clocks if request.start <= clock <= cutoff):
        current, issue = current_plan(request.contract, revisions, now)
        known_book = request.book.known_at < now
        active, ended = [], []
        for row in priced:
            if row["available_at"] >= now:
                break
            previous = last_dispositions.get(row["id"])
            if previous is not None and previous != "AWAITING_PERMISSION":
                continue
            state = disposition(row, current, issue, now)
            if state == "AWAITING_PERMISSION":
                after, gate = assess_candidate(request.book, row, revisions, now)
                if after != request.book:
                    raise ValueError("LMS_SHORT_RECOVERY_UNSIGNED_BOOK_CHANGED")
                active.append(dict(id=row["id"], scope=gate["request_scope"], missing=gate["unknown"]))
            else:
                ended.append(dict(id=row["id"], reason=state))
            last_dispositions[row["id"]] = state
        while minute_index < len(minutes) and minutes[minute_index].end + US < now:
            minute_index += 1
        bar = minutes[minute_index - 1] if minute_index else None
        latest_geometry = [row["id"] for row in observations if bar is not None
                           and row["confirmed_at"] == bar.end and row["available_at"] < now]
        if not known_book:
            decision, status = "WAIT", "POSITION_NOT_KNOWN"
        elif not locks_present:
            decision, status = "NO_RECOVERY_APPLICABLE", "NO_ATTRIBUTED_ORIGINAL_SHORT_AND_PROTECTION"
        else:
            decision = "CONTINUE_LOCK"
            status = ("CANDIDATE_AWAITING_PERMISSION" if active else
                      ended[0]["reason"] if ended else issue or "WAIT_NO_VALID_CANDIDATE")
        timeline.append(dict(
            as_of_exclusive=now, last_completed_bar_end=bar.end if bar else None,
            last_close=bar.close if bar else None, plan_id=current.id if current else None, plan_status=issue,
            position_known=known_book, market_geometry=latest_geometry, active=active, ended=ended,
            decision=decision, status=status, permission="UNKNOWN" if active else None,
        ))
    book = dict(kind=request.preimage_kind, evidence=request.preimage_evidence, book=asdict(request.book))
    return dict(
        rule=RULE, input_sha256=request.input_sha256, signal_rule=request.signal_rule, selection=request.selection,
        contract=request.contract, trading_day=request.trading_day, session=request.session, start=request.start,
        cutoff_exclusive=cutoff, request_expires_at=request.request_expires_at,
        plans=[asdict(plan) | dict(revision=revision_record(plan.revision), sha256=revision_digest(plan.revision))
               for plan in request.plans if plan.revision.known_at < cutoff],
        position_before=book if request.book.known_at < cutoff else None,
        position_after=asdict(request.book) if request.book.known_at < cutoff else None,
        observations=observations, candidates=candidates, timeline=timeline,
        author_self_report=None, attributed_author_action=None, author_action_samples=0, executable=False,
    )


def study(session, market, request):
    from app.market_data.domain import canonical_bar_source_sha256
    from app.market_data.market_data_service import MarketDataError
    from app.market_data.session_clock import SessionClockError, resolved_session_windows_for_trading_day

    contract, day = request.contract, request.trading_day
    symbol = contract[:-4].lower()
    try:
        sessions = resolved_session_windows_for_trading_day(
            session, exchange=market.catalog.exchange_for_symbol(symbol), symbol=symbol, trading_day=day,
        )
    except SessionClockError as exc:
        raise ValueError("LMS_SHORT_RECOVERY_" + exc.code) from None
    resolved = select_session(request, sessions)
    carry_starts = [max(request.book.known_at, plan.revision.known_at) + US for plan in request.plans
                    if plan.price_policy == "WITNESSED_SAME_PLAN" and plan.revision.known_at < request.cutoff]
    segment_start = resolved.window.start.astimezone(LOCAL)
    history_start = min(segment_start, *carry_starts) if carry_starts else segment_start
    series, evidence, canonical = {}, {}, {}
    for period in (1, 5):
        step = period * ONE
        try:
            source = read_local(market, symbol, contract, f"{period}m", day, day)
        except MarketDataError as exc:
            raise ValueError(f"LMS_SHORT_RECOVERY_{period}M_MDS_{exc.code}") from None
        check_session_coverage(source.bars, {day: sessions}, step)
        start = history_start if period == 1 else request.start
        scoped = [bar for bar in source.bars if bar.bar_end - step >= start and bar.bar_end + US < request.cutoff]
        canonical[period] = scoped
        series[period] = [Bar(contract, (end := bar.bar_end.astimezone(LOCAL)), *ohlc(bar), start=end - step)
                          for bar in scoped]
        evidence[f"{period}m"] = dict(
            request=source.request_identity, count=len(scoped),
            in_window_count=sum(bar.bar_end - step >= request.start for bar in scoped),
            source_bar_sha256=sha(encoded([canonical_bar_source_sha256(bar) for bar in scoped]).encode()),
            volume=sum((bar.volume for bar in scoped), Decimal(0)),
        )
    minutes = {bar.bar_end: bar for bar in canonical[1]}
    for bar in canonical[5]:
        parts = [minutes[bar.bar_end - n * ONE] for n in range(4, -1, -1)]
        if (parts[0].open, max(m.high for m in parts), min(m.low for m in parts), parts[-1].close,
                sum(m.volume for m in parts)) != (*ohlc(bar), bar.volume):
            raise ValueError("LMS_SHORT_RECOVERY_MINUTE_AGGREGATE_DIVERGED")
    report = replay_window(request, series, session_start=segment_start,
                           session_end=resolved.window.end.astimezone(LOCAL))
    return report | dict(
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
        parser.error("LMS_SHORT_RECOVERY_OUTPUT_EXISTS")
    try:
        request = load_input(args.input, expected_sha=args.input_sha256)
        result = local_market_case(args.env_file, case=lambda *, market_input: study(*market_input, request))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(encoded(result))
    except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as exc:
        code = str(exc)
        parser.exit(2, (code if code.isidentifier() and code.startswith((
            "LMS_SHORT_RECOVERY_", "PLAN_REPLAY_",
        )) else "LMS_SHORT_RECOVERY_INPUT_OR_MARKET_UNVERIFIED") + "\n")


if __name__ == "__main__":
    main()
