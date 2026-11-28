"""Query attributed LMS research checkpoints and replay fixed paired protection bands."""

import argparse
from dataclasses import asdict, replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
import csv
import json
import re

from guiyi_quant.lms405.portfolio_tasks import REQUIRED, Intent
from lms405_jm_m_leg_handoff import LONG_BANDS
from lms405_plan_driven_replay import (
    Evaluation, current_plan, evaluate, first_early_candidate, input_book, input_revision, local_market_case,
    recovery_price_candidate, report_rows, revision_digest, revision_record, unique_fields,
)
from lms405_portfolio_environment_audit import DAYS, study as environment_study
from lms405_portfolio_replay import ARCHIVE, input_sources
from lms405_protection_lot_timing import verified_json
from lms405_protection_timeframes import read_window
from lms405_public_plan_roles import load_source
from lms405_right_side_study import LOCAL, ONE, US, at
from lms405_rubber_m_replacements import first_gates
from lms405_sh_lock_lifecycle import OLD_RANGE, digest, signals
from lms405_unlock_boundary_comparison import evaluate as recovery_shapes
from lms_near405_replay import encoded, sha

INPUTS = Path("docs/research/lms405/evidence/plan-market-sequence")
HOLDOUT = INPUTS.with_name("decision-research")
HOLDOUT_RULE = "fec2f637ed661644c38ca3cb85706c3118ce7c6b2da97147d8081181d545c4b4"
HOLDOUT_SEPTEMBER = "ec1191b887c35ab2cc99ed97c9dfe35abc9e7ef3f00e34ff22fb5613a006d3fa"
HOLDOUT_JULY = "318198c1360e24bf7c760550ef02cfe4d0d29853e03f38453f68222bc830314e"
HOLDOUT_OCTOBER = "4063a0d0797dbe8536384edc2a7ddf86a05068f752026cdc9623084574ccdb9a"
SEPTEMBER_ROLES = {
    "S5343083008886025": "SHORT_M_TARGET_AND_REENTRY_WATCH",
    "S5341270434121818": "SHORT_M_TARGET_AND_DIFFICULTY_FILTER",
    "S5340543110616075": "DIVIDER_AND_SHORT_TRIAL_TARGET",
}
OCTOBER_PROTECTION_BANDS = {
    "A5355789916438626": {"LH2701": ("10235", "10265"), "RU2701": ("19760", "19840")},
    "A5356507058536457": {"JM2701": ("1424.5", "1436.5"), "FG2701": ("841", "852"),
                         "OI2701": ("10202", "10219")},
    "A5356507360788540": {"LH2701": ("10025", "10085"), "SH2701": ("1684", "1695"),
                         "RU2701": ("19575", "19685")},
}
P4 = Path("output/lms405-p4-generated-range-20261127/report.json")
P4_SHA = "e269317cae655ab890ad212c07d0680f99e211f56d55bda627159d62da59edc9"
CHECKPOINTS = {
    "JM2701": at("2026-10-23T10:38") + 2 * US,
    "SH2701": at("2026-10-27T14:08") + 2 * US,
    "V2609": at("2026-04-27T09:33") + 2 * US,
}
LATER = {
    "JM2701": ("WRnZKEysLc", "WRo00BFM1E", "WRo0OCbeQG", "WRo2KQ43iX"),
    "SH2701": ("U03", "WRoCCdf0i5", "A5358686695981271", "WRoEvasxQR"),
    "V2609": ("S5292358960155373", "S5292720017903146"),
}


def visible_series(series, cutoff):
    return {period: [bar for bar in bars if bar.completed is True and bar.end + US < cutoff]
            for period, bars in series.items()}


def public_gate(book, plans, plan_id, operation, quantity, instant, *, expires_at):
    """Expose the core gate with no generated facts or assumed approvals."""
    request = Intent(book, operation, quantity, plan_id, expires_at)
    _, row = evaluate(book, Evaluation(instant, request), plans, False)
    return row


def last_bars(series):
    return {f"{period}m": dict(last_end=bars[-1].end if bars else None,
                               known_at=bars[-1].end + US if bars else None,
                               count=len(bars), sha256=digest(bars))
            for period, bars in series.items()}


def source_at(index, key, *, before=None):
    published = datetime.fromisoformat(index[key]["published_at"])
    known = published + ONE
    if before is not None and known >= before:
        return None
    source = load_source(index, key)
    return dict(id=key, source=source["source_url"], archive_sha256=source["archive_sha256"],
                published_at=published, known_at=known)


def legacy_episode(file):
    sequence = json.loads((INPUTS / file).read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    return input_book(sequence["seed"]), tuple(map(input_revision, sequence["revisions"]))


def is_current(event, cutoff):
    return event["available_at"] < cutoff < event["available_at"] + ONE


def query(case, series, cutoff, index, *, session_start):
    visible = visible_series(series, cutoff)
    snapshot = dict(physical_contract=case, as_of_exclusive=cutoff, bars=last_bars(visible))
    if case == "V2609":
        prior = source_at(index, "S5290904148773752", before=cutoff)
        band = (Decimal(5226), Decimal(5262))
        geometry, fresh = None, None
        if prior is not None:
            reference_start = max(session_start, prior["known_at"] + US)
            geometry = recovery_shapes(visible, start=reference_start, cut=cutoff, side="LONG", band=band)
            fresh = next((event for event in geometry["candidates"] if is_current(event, cutoff)), None)
        return snapshot | dict(
            current_plan=None, plan_status="CURRENT_RECOVERY_PLAN_UNAVAILABLE",
            previous_reference=prior | dict(band=band, role="EARLIER_UPSIDE_TARGET", historical_revision_verified=False)
            if prior is not None else None,
            position_preimage=None,
        ) | dict(
            observations=geometry, observation=fresh, candidate_operation="RECOVER_ORIGINAL" if fresh else None,
            candidate_expires_at=fresh["available_at"] + ONE if fresh else None,
            affected_legs=dict(close="OPPOSITE_PROTECTION_IF_PRESENT", preserve="ORIGINAL_LONG_IF_PRESENT"),
            decision="WAIT", missing=["SAME_VERSION_RECOVERY_PLAN", "ATTRIBUTED_POSITION_PREIMAGE",
                                       "ORIGINAL_DIRECTION_SIGNAL", "SCOPED_APPROVAL"],
        )

    jm = case == "JM2701"
    book, plans = legacy_episode("jm-m-then-night-0.json" if jm else "sh-recover-reprotect.json")
    plan, plan_status = current_plan(case, plans, cutoff)
    recorded = source_at(index, "WRnTlEfj1t" if jm else "WRoAkcEppg", before=cutoff)
    if ((recorded is not None) != (book.known_at < cutoff)
            or recorded is not None and recorded["known_at"] != book.known_at):
        raise ValueError("LMS_CHECKPOINT_POSITION_SOURCE_CLOCK_CHANGED")
    if plan is not None:
        revision = source_at(index, plan.id)
        if (revision["published_at"], revision["known_at"], revision["source"]) != (
            plan.published_at, plan.known_at, plan.source
        ):
            raise ValueError("LMS_CHECKPOINT_PLAN_SOURCE_CHANGED")
    operation = "ENTER_COUNTER_M" if jm else "RECOVER_ORIGINAL"
    quantity = Decimal(20)
    market_event = historical_event = None
    alternatives = []
    applicable = plan == plans[0] and plan_status is None and book.known_at < cutoff
    request_book = book
    if jm:
        # Same pressure and extreme-M price proxies as the prior clear-then-enter replay.
        clear_end = None
        if applicable:
            first = first_gates(visible, max(book.known_at, plan.known_at) + US, cutoff,
                                bands={"m": LONG_BANDS["m"]})
            clear_end = first["m_far_strict_close"]["end"]
        clear_projection_visible = clear_end is not None and clear_end + 5 * US < cutoff
        if clear_projection_visible:
            conditional_clear = clear_end + 5 * US
            request_book = replace(book, original=Decimal(0), protection=Decimal(0), known_at=conditional_clear)
            follow = first_gates(visible, conditional_clear + US, cutoff, bands={"extreme_m": LONG_BANDS["extreme_m"]})
            gate_end = follow["extreme_m_far_strict_close"]["end"]
            if gate_end is not None:
                bar = next(bar for bar in visible[1] if bar.end == gate_end)
                historical_event = dict(close=bar.close, confirmed_at=bar.end, available_at=bar.end + US,
                                        threshold=LONG_BANDS["extreme_m"][1], evidence_kind="PRICE_PROXY")
                market_event = historical_event if is_current(historical_event, cutoff) else None
        morning = source_at(index, "WRnY5bznUE", before=cutoff)
        if morning is not None:
            alternatives.append(morning | dict(observation="JM2701_NOT_DISPLAYED", account_scope=None,
                                               position_inference=None))
        operation_legs = dict(open="INDEPENDENT_M_LONG", required_prior_change="SEPARATELY_CLEARED_OLD_TREND_AND_PROTECTION")
        extra = dict(old_trend_clear_price_proxy_end=clear_end,
                     conditional_preimage_after_clear=asdict(request_book) if clear_projection_visible else None,
                     clear_verified=False,
                     separate_management="CLEAR_TREND_AND_M_ENTRY_REQUIRE_SEPARATE_EVIDENCE")
    else:
        if applicable:
            start = max(book.known_at, plan.known_at) + US
            events = signals(visible, 5, 1, side="SHORT", start=start, cut=cutoff)
            minutes = [bar for bar in visible[1] if bar.start >= start]
            historical_event = recovery_price_candidate(minutes, events, OLD_RANGE[1], "SHORT", "FRESH_IN_SEGMENT")
            market_event = recovery_price_candidate(minutes, [event for event in events if is_current(event, cutoff)],
                                                    OLD_RANGE[1], "SHORT", "FRESH_IN_SEGMENT")
        operation_legs = dict(close="PROTECTION_LONG_20", preserve="ORIGINAL_SHORT_20")
        extra = dict(recovery_proxy=dict(band=OLD_RANGE, edge=OLD_RANGE[1], periods=(5, 1)))

    visibility = book.known_at < cutoff
    bound = applicable and market_event is not None
    expires_at = market_event["available_at"] + ONE if market_event else None
    gate = public_gate(request_book, plans, plan.id, operation, quantity, cutoff, expires_at=expires_at) if bound else None
    return snapshot | dict(
        current_plan=revision_record(plan) | dict(revision_sha256=revision_digest(plan),
                                                  source_sha256=revision["archive_sha256"])
        if plan is not None else None,
        historical_plan_revision_verified=False, plan_status=plan_status,
        position_preimage=dict(book=asdict(book), source=recorded, role="LAST_REPORTED_CONDITIONAL_PREIMAGE",
                               actual_current_position_verified=False) if visibility else None,
        other_visible_position_evidence=alternatives, candidate_operation=operation if market_event else None,
        affected_legs=operation_legs, observation=market_event, candidate_expires_at=expires_at,
        first_historical_observation=historical_event,
        gate=report_rows([gate])[0] if gate else None, decision="WAIT",
        missing=[*REQUIRED[operation], "SCOPED_APPROVAL", "VERIFIED_CURRENT_LEG_IDENTITY"],
    ) | extra


def checkpoint_study(session, market, case, cutoff, *, include_verification=False):
    index = input_sources()
    series = read_window(session, market, case, CHECKPOINTS[case].date())
    start = series[1][0].start
    if not start < cutoff <= series[1][-1].end + 2 * US:
        raise ValueError("LMS_CHECKPOINT_OUTSIDE_VERIFIED_TRADING_DAY")
    result = query(case, series, cutoff, index, session_start=start)
    boundaries = {cutoff - US, cutoff}
    event = result["observation"]
    if event is not None:
        known_at, expires_at = event["available_at"], result["candidate_expires_at"]
        boundaries.update((known_at, known_at + US, expires_at, expires_at + US))
    checks = []
    for instant in sorted(boundaries):
        if not start < instant <= series[1][-1].end + 2 * US:
            continue
        prefix = query(case, visible_series(series, instant), instant, index, session_start=start)
        if prefix != query(case, series, instant, index, session_start=start):
            raise ValueError("LMS_CHECKPOINT_PREFIX_DIVERGED")
        same_observation = None if event is None else prefix["observation"] == event
        if same_observation is not None and same_observation != (known_at < instant < expires_at):
            raise ValueError("LMS_CHECKPOINT_CANDIDATE_VISIBILITY_DIVERGED")
        checks.append(dict(at=instant, same_observation=same_observation,
                           current_candidate=prefix["candidate_operation"]))
    result["checked_boundaries"] = checks
    if include_verification:
        result["subsequent_verification"] = [
            source for key in LATER[case] if (source := source_at(index, key))["known_at"] >= cutoff
        ]
    return result


def paired_band(series, *, start, cutoff, band):
    """Run identical unsigned protection conditions, starting with a short original leg."""
    lower, upper = band
    visible = visible_series(series, cutoff)
    minutes = [bar for bar in visible[1] if bar.start >= start]
    touch = next((bar.end + US for bar in minutes if bar.low <= upper and lower <= bar.high), None)
    strict = next((bar.end + US for bar in minutes if bar.close > upper), None)
    regular, early = {}, {}
    for shape in (1, 5):
        key = f"{shape}m_to_1m"
        confirmations = signals(visible, shape, 1, side="LONG", start=start, cut=cutoff)
        regular[key] = next((event["available_at"] for event in confirmations
                             if lower <= event["close"] <= upper), None)
        first_early = first_early_candidate(visible, start=start, cutoff=cutoff, band=band, periods=(shape, 1))
        early[key] = first_early["available_at"] if first_early else None
    first_regular = min((value for value in regular.values() if value is not None), default=None)
    first_early = min((value for value in early.values() if value is not None), default=None)
    return dict(first_touch_known_at=touch, first_strict_close_above=strict,
                first_regular_protection=first_regular, first_early_protection=first_early,
                regular_by_period=regular, early_by_period=early)


def delta_seconds(author, generated):
    return int((generated - author).total_seconds()) if author is not None and generated is not None else None


def candidate_path(arm, *, early_allowed):
    options = [(arm["first_regular_protection"], "PROTECT_REGULAR")]
    if early_allowed:
        options.append((arm["first_early_protection"], "PROTECT_EARLY"))
    ready = [(instant, action) for instant, action in options if instant is not None]
    if not ready:
        return dict(first_known_at=None, operation="WAIT")
    instant, operation = min(ready, key=lambda row: row[0])
    return dict(first_known_at=instant, operation=operation)


def check_band_prefix(series, arm, *, start, band, cuts):
    for cut in cuts:
        prefix = paired_band(visible_series(series, cut), start=start, cutoff=cut, band=band)
        expected = {name: {period: value if value is not None and value < cut else None
                           for period, value in clock.items()}
                    if isinstance(clock, dict) else clock if clock is not None and clock < cut else None
                    for name, clock in arm.items()}
        if prefix != expected:
            raise ValueError("LMS_CHECKPOINT_BAND_PREFIX_DIVERGED")


def band_observation_cuts(arms):
    clocks = {instant for arm in arms for key, instant in arm.items()
              if key.startswith("first_") and instant is not None}
    clocks.update(instant for arm in arms for key in ("regular_by_period", "early_by_period")
                  for instant in arm[key].values() if instant is not None)
    return {boundary for instant in clocks for boundary in (instant, instant + US)}


def pair_study(session, market):
    frozen = verified_json(P4, P4_SHA)["generated_range_comparison"]
    current = environment_study(session, market, compare_ranges=True)["generated_range_comparison"]
    if encoded(current) != encoded(frozen):
        raise ValueError("LMS_CHECKPOINT_P4_FROZEN_INPUT_CHANGED")
    cases = []
    next_day = dict(zip(DAYS[:-1], DAYS[1:], strict=True))
    for row in frozen["cases"]:
        proposed = row["frozen_at_open"]
        if row["declared_role"] != "PROTECTION" or proposed is None:
            continue
        contract = row["contract"]
        trading_day = next_day[date.fromisoformat(row["session_date"])]
        series = read_window(session, market, contract, trading_day)
        start = datetime.fromisoformat(row["opening_at"])
        cutoff = start + 35 * ONE + 2 * US
        if series[1][0].start != start or len([bar for bar in visible_series(series, cutoff)[1]
                                               if bar.start >= start]) != 35:
            raise ValueError("LMS_CHECKPOINT_P4_OPENING_COVERAGE_INCOMPLETE")
        author = tuple(map(Decimal, row["declared_bounds"]))
        generated = tuple(Decimal(proposed[key]) for key in ("lower", "upper"))
        bands = {"author": author, "generated": generated}
        arms = {key: paired_band(series, start=start, cutoff=cutoff, band=band) for key, band in bands.items()}
        cuts = band_observation_cuts(tuple(arms.values()))
        for key, arm in arms.items():
            check_band_prefix(series, arm, start=start, band=bands[key], cuts=cuts)
        condition_grid = {key: {policy: candidate_path(arm, early_allowed=allow)
                                for policy, allow in (("ALLOW_EARLY", True), ("REGULAR_ONLY", False))}
                          for key, arm in arms.items()}
        eligible_delta = {
            policy: dict(
                operation_changed=condition_grid["author"][policy]["operation"] !=
                condition_grid["generated"][policy]["operation"],
                known_at_changed=condition_grid["author"][policy]["first_known_at"] !=
                condition_grid["generated"][policy]["first_known_at"],
                delta_seconds=delta_seconds(condition_grid["author"][policy]["first_known_at"],
                                            condition_grid["generated"][policy]["first_known_at"]),
            )
            for policy in ("ALLOW_EARLY", "REGULAR_ONLY")
        }
        cases.append(dict(
            contract=contract, trading_day=trading_day, opens_at=start, cutoff_exclusive=cutoff,
            plan_id=row["revision"], declared_known_at=row["declared_known_at"], plan_source=row["source"],
            fixed_inputs=dict(position="HYPOTHETICAL_ORIGINAL_SHORT_1_NO_PROTECTION_OR_M", approval=None,
                              market=last_bars(visible_series(series, cutoff)), generated_context_hash=proposed["context_hash"]),
            bands=bands, lower_error_ticks=Decimal(proposed["lower_error_ticks"]),
            upper_error_ticks=Decimal(proposed["upper_error_ticks"]), overlap=proposed["overlap"], arms=arms,
            first_event_delta_seconds={key: delta_seconds(arms["author"][key], arms["generated"][key])
                                       for key in arms["author"] if key.startswith("first_")},
            condition_grid=condition_grid, band_only_candidate_change=eligible_delta,
            author_action_status="UNKNOWN", prefix_checks=2 * len(cuts),
            missing=["VERIFIED_HISTORICAL_PLAN_REVISION", "ATTRIBUTED_CURRENT_POSITION",
                     "AUTHOR_CONFIRMATION_RULE", "SCOPED_APPROVAL", "SAME_ACCOUNT_ACTION_DISCLOSURE"],
        ))
    if len(cases) != frozen["summary"]["paired_author_bands"] or len(cases) != 12:
        raise ValueError("LMS_CHECKPOINT_P4_PAIR_COUNT_CHANGED")
    summary = {
        policy: dict(
            operation_changed=sum(row["band_only_candidate_change"][policy]["operation_changed"] for row in cases),
            clock_changed=sum(row["band_only_candidate_change"][policy]["known_at_changed"] for row in cases),
            wait_vs_protect_changed=sum(
                (row["condition_grid"]["author"][policy]["operation"] == "WAIT") !=
                (row["condition_grid"]["generated"][policy]["operation"] == "WAIT") for row in cases
            ),
            both_arms_with_confirmation=sum(
                row["band_only_candidate_change"][policy]["delta_seconds"] is not None for row in cases
            ),
        )
        for policy in ("ALLOW_EARLY", "REGULAR_ONLY")
    }
    summary["author_band_condition_only_operation_changed"] = sum(
        row["condition_grid"]["author"]["ALLOW_EARLY"]["operation"] !=
        row["condition_grid"]["author"]["REGULAR_ONLY"]["operation"] for row in cases
    )
    summary["generated_band_condition_only_operation_changed"] = sum(
        row["condition_grid"]["generated"]["ALLOW_EARLY"]["operation"] !=
        row["condition_grid"]["generated"]["REGULAR_ONLY"]["operation"] for row in cases
    )
    return dict(frozen_range_report_sha256=P4_SHA, cases=cases, summary=summary, generated_only_sensitivity=True)


def transfer_window(session, market, *, contract, trading_day, start, band):
    from app.market_data.market_data_service import MarketDataError

    cutoff = start + 35 * ONE + 2 * US
    try:
        series = read_window(session, market, contract, trading_day)
    except MarketDataError as exc:
        return dict(market_status=exc.code, cutoff_exclusive=cutoff)
    except ValueError as exc:
        if str(exc) != "SESSION_OR_BAR_COVERAGE_MISMATCH":
            raise
        return dict(market_status="SESSION_OR_BAR_COVERAGE_MISMATCH", cutoff_exclusive=cutoff)
    visible = visible_series(series, cutoff)
    if series[1][0].start >= cutoff:
        return dict(market_status="NO_OPENING_SESSION_AT_REQUESTED_CLOCK", cutoff_exclusive=cutoff,
                    first_verified_trading_day_bar=series[1][0].start)
    if series[1][0].start != start or len(visible[1]) != 35:
        return dict(market_status="OPENING_COVERAGE_INCOMPLETE", cutoff_exclusive=cutoff)
    arm = paired_band(series, start=start, cutoff=cutoff, band=band)
    cuts = band_observation_cuts((arm,)) | {cutoff}
    check_band_prefix(series, arm, start=start, band=band, cuts=cuts)
    return dict(market_status="VERIFIED", cutoff_exclusive=cutoff, market=last_bars(visible), geometry=arm,
                conditional_early_policy=candidate_path(arm, early_allowed=True),
                conditional_regular_control=candidate_path(arm, early_allowed=False), prefix_checks=len(cuts))


def holdout_study(session, market):
    rule = verified_json(HOLDOUT / "protection-holdout-rule-v1.json", HOLDOUT_RULE)
    transfer = verified_json(HOLDOUT / "protection-holdout-september-scope.json", HOLDOUT_SEPTEMBER)
    july = verified_json(HOLDOUT / "protection-holdout-july-sensitivity.json", HOLDOUT_JULY)
    october = verified_json(HOLDOUT / "protection-holdout-october-transfer-scope.json", HOLDOUT_OCTOBER)
    if any(scope["rule_sha256"] != HOLDOUT_RULE for scope in (transfer, july, october)):
        raise ValueError("LMS_CHECKPOINT_HOLDOUT_RULE_MISMATCH")
    with ARCHIVE.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    index = input_sources()
    november = []
    september = []
    for row in rows:
        source_id, published = row["source_id"], row["published_at"]
        if (published[:10] in rule["holdout"]["plan_publication_dates_shanghai"]
                and row["category"] == rule["holdout"]["source_category"]):
            november.append(source_at(index, source_id) | dict(
                product_headings=row["products"].split(";") if row["products"] else [],
                declared_contracts=row["contracts"], admission="PUBLIC_CHAPTER_UNAVAILABLE",
            ))
        screen = transfer["screen"]
        if (screen["first_publication_date"] <= published[:10] <= screen["last_publication_date"]
                and row["category"] == screen["source_category"] and "4.0.5" in row["versions"]
                and re.fullmatch(r"[A-Za-z]+[0-9]{4}", row["contracts"])
                and time(15) <= datetime.fromisoformat(published).astimezone(LOCAL).time() < time(21)):
            september.append(source_at(index, source_id) | dict(
                contract=row["contracts"], admission="NOT_ORIGINAL_SHORT_PROTECTION_BAND",
                archived_role=SEPTEMBER_ROLES[source_id],
            ))
    if (any(row["declared_contracts"] for row in november)
            or {row["id"] for row in september} != SEPTEMBER_ROLES.keys()):
        raise ValueError("LMS_CHECKPOINT_HOLDOUT_SOURCE_ADMISSION_CHANGED")

    retrospective = []
    for row in july["cases"]:
        retrospective.append(row | dict(
            source=source_at(index, row["source_id"]),
            missing=["EXACT_PREOPEN_PLAN_VERSION", "ATTRIBUTED_POSITION_PREIMAGE", "AUTHOR_ACTION_CLOCK_OR_WAIT_INTERVAL"],
            admitted_for_author_scoring=False,
        ) | transfer_window(session, market, contract=row["contract"], trading_day=date.fromisoformat(row["trading_day"]),
                            start=datetime.fromisoformat(row["start"]), band=tuple(map(Decimal, row["band"]))))

    market_transfer = []
    for window in october["governing_dates_shanghai"]:
        start = at(f'{window["plan_publication_date"]}T21:00')
        for source_id in window["sources"]:
            (row,) = (entry for entry in rows if entry["source_id"] == source_id)
            source = source_at(index, source_id)
            contracts = row["contracts"].split(";")
            bands = OCTOBER_PROTECTION_BANDS[source_id]
            if (source["published_at"].astimezone(LOCAL).date() != start.date() or source["known_at"] >= start
                    or not bands.keys() <= set(contracts)):
                raise ValueError("LMS_CHECKPOINT_HOLDOUT_OCTOBER_SOURCE_CHANGED")
            for contract in contracts:
                result = dict(contract=contract, source=source, start=start, trading_day=window["trading_day"],
                              admitted_for_author_scoring=False)
                if contract not in bands:
                    market_transfer.append(result | dict(status="NO_MATCHING_PROTECTION_BAND"))
                    continue
                band = tuple(map(Decimal, bands[contract]))
                if (source_id, contract) == ("A5355789916438626", "LH2701"):
                    market_transfer.append(result | dict(band=band, status="OTHER_VERSION_TRIAL_6_0"))
                    continue
                market_transfer.append(result | dict(
                    band=band, status="CONDITIONAL_PRICE_GEOMETRY",
                    missing=["EXACT_PREOPEN_PLAN_VERSION", "ATTRIBUTED_POSITION_PREIMAGE",
                             "AUTHOR_ACTION_CLOCK_OR_WAIT_INTERVAL"],
                ) | transfer_window(session, market, contract=contract, trading_day=date.fromisoformat(window["trading_day"]),
                                    start=start, band=band))
    role_candidates = retrospective + [row for row in market_transfer if row["status"] == "CONDITIONAL_PRICE_GEOMETRY"]
    return dict(rule_sha256=HOLDOUT_RULE, november_articles=november, september_sources=september,
                july_retrospective=retrospective, october_market_transfer=market_transfer,
                summary=dict(november_product_headings=sum(len(row["product_headings"]) for row in november),
                             scanned_physical_contract_rows=len(september) + len(retrospective) + len(market_transfer),
                             semantic_exclusions=len(september) + sum(
                                 row["status"] == "NO_MATCHING_PROTECTION_BAND" for row in market_transfer),
                             confirmed_other_version=sum(
                                 row["status"] == "OTHER_VERSION_TRIAL_6_0" for row in market_transfer),
                             role_candidates=len(role_candidates), verified_market_windows=sum(
                                 row["market_status"] == "VERIFIED" for row in role_candidates),
                             action_admitted=0, action_scoreable=0, action_unknown=len(role_candidates),
                             author_match_rate=None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mode", choices=("checkpoints", "paired", "holdout", "all"), default="all")
    parser.add_argument("--case", choices=tuple(CHECKPOINTS))
    parser.add_argument("--at", type=datetime.fromisoformat, help="Exclusive timezone-aware cutoff for one --case.")
    args = parser.parse_args()
    if (args.output.exists() or (args.case and args.mode != "checkpoints")
            or args.at is not None and (not args.case or args.at.utcoffset() is None)):
        parser.error("LMS_CHECKPOINT_ARGUMENT_SCOPE_INVALID")

    def run(*, market_input):
        session, market = market_input
        result = dict(version="lms405-as-of-decision-research-v1", author_action_samples=0,
                      author_match_rate=None, executable=False)
        if args.mode in ("checkpoints", "all"):
            names = (args.case,) if args.case else CHECKPOINTS
            result["checkpoints"] = {
                case: checkpoint_study(session, market, case, (args.at or CHECKPOINTS[case]).astimezone(LOCAL),
                                       include_verification=args.at is None)
                for case in names
            }
        if args.mode in ("paired", "all"):
            result["paired_protection"] = pair_study(session, market)
        if args.mode in ("holdout", "all"):
            result["holdout"] = holdout_study(session, market)
        result["content_sha256"] = sha(encoded(result).encode())
        return result

    try:
        result = local_market_case(args.env_file, case=run)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(encoded(result))
    except (KeyError, ValueError, OSError, TypeError, ArithmeticError) as exc:
        code = str(exc)
        parser.exit(2, (code if code.isidentifier() and code.startswith(("LMS_CHECKPOINT_", "PLAN_REPLAY_"))
                        else "LMS_CHECKPOINT_INPUT_UNVERIFIED") + "\n")


if __name__ == "__main__":
    main()
