"""Check whether an initial zone-approach confirmation survives to first contact."""

import argparse
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from lms405_plan_driven_replay import local_market_case
from lms405_pre_touch_protection import analyze, first_touches
from lms405_protection_lot_timing import verified_json
from lms405_protection_timeframes import read_window
from lms405_research_decision_checkpoints import last_bars, visible_series
from lms405_right_side_study import US
from lms405_sh_lock_lifecycle import signals
from lms_near405_replay import encoded


def opening_segment(minutes, start):
    segment = []
    expected = start
    for bar in minutes:
        if bar.start < start:
            continue
        if bar.start != expected:
            break
        segment.append(bar)
        expected = bar.end
    return segment


def observation(series, *, start, cutoff, band, periods, available):
    key = f"{periods[0]}m_to_{periods[1]}m"
    matches = [row for row in analyze(
        series, start=start, cut=cutoff, band=band, side="LONG", leg=None, variants=(periods,),
    )["variants"][key] if row["available_at"] == available]
    if len(matches) > 1 or (matches and matches[0]["segment_start"] != start):
        raise ValueError("LMS_WAIT_CANDIDATE_IDENTITY_AMBIGUOUS")
    return matches[0] if matches else None


def event_identity(event):
    return {key: event[key] for key in ("shape_end", "confirmed_at", "boundary", "close", "available_at")}


def contact_status(contact, reset, opposing):
    clocks = [clock for clock in (reset, opposing) if clock is not None and clock <= contact]
    if not clocks:
        return "SURVIVES_TO_FIRST_TOUCH"
    return "INVALIDATED_BEFORE_CONTACT" if min(clocks) < contact else "CONTACT_AND_INVALIDATION_SAME_BAR"


def assess_wait(series, *, start, cutoff, band, periods, identity):
    available = identity["available_at"]
    visible = visible_series(series, cutoff)
    minutes = opening_segment(visible[1], start)
    _, touches = first_touches(minutes, *band)
    touch = touches.get(start)
    event = observation(visible, start=start, cutoff=cutoff, band=band, periods=periods, available=available)
    if event is None:
        return dict(status="CONFIRMATION_UNAVAILABLE")
    if event_identity(event) != identity or not event["pre_touch_arm"]:
        raise ValueError("LMS_WAIT_FROZEN_ARM_CHANGED")
    if touch is None:
        reset = next((bar.end + US for bar in minutes if event["confirmed_at"] < bar.end
                      and bar.close <= event["boundary"]), None)
        opposing = next((row["available_at"] for row in signals(
            visible, *periods, side="SHORT", start=start, cut=cutoff,
        ) if available <= row["available_at"] and minutes and row["confirmed_at"] <= minutes[-1].end), None)
        return dict(status="INVALIDATED_BEFORE_CONTACT" if reset or opposing else "NO_CONTACT",
                    contact=None, reset=reset, opposing=opposing)
    if available >= touch.start:
        return dict(status="OVERLAPPING_CONTACT", contact=touch.end + US, reset=None, opposing=None)
    if event["touch_known_at"] != touch.end + US:
        raise ValueError("LMS_WAIT_CONTACT_MISMATCH")
    contact = touch.end + US
    reset = event["first_boundary_reset"]
    opposing = event["first_opposing_confirmation"]
    reset, opposing = (clock + US if clock is not None else None for clock in (reset, opposing))
    return dict(status=contact_status(contact, reset, opposing), contact=contact, reset=reset, opposing=opposing)


def compare_clocks(series, *, start, initial_cutoff, cutoff, band, periods, available):
    args = dict(start=start, band=band, periods=periods)
    first_cut = available + US
    first = observation(visible_series(series, first_cut), cutoff=first_cut, available=available, **args)
    if first is None:
        raise ValueError("LMS_WAIT_CONFIRMATION_NOT_REPRODUCED")
    args["identity"] = identity = event_identity(first)
    initial = assess_wait(series, cutoff=initial_cutoff, **args)
    result = assess_wait(series, cutoff=cutoff, **args)
    checks = {available, first_cut, initial_cutoff, cutoff}
    contact = result.get("contact")
    if contact is not None:
        checks.update((contact, contact + US))
    for cut in sorted(checks):
        observed = assess_wait(series, cutoff=cut, **args)
        if observed != assess_wait(visible_series(series, cut), cutoff=cut, **args):
            raise ValueError("LMS_WAIT_PREFIX_CHANGED")
        if cut == contact and observed.get("contact") is not None:
            raise ValueError("LMS_WAIT_CONTACT_BEFORE_AVAILABLE")
        if cut == available and observed["status"] != "CONFIRMATION_UNAVAILABLE":
            raise ValueError("LMS_WAIT_SIGNAL_BEFORE_AVAILABLE")
    return dict(timeframe=periods, confirmation=identity, initial=initial, after_wait=result, prefix_checks=len(checks))


def study(session, market, reference, *, reference_sha):
    if reference["version"] != "lms405-as-of-decision-research-v1":
        raise ValueError("LMS_WAIT_REFERENCE_MISMATCH")
    inputs = [
        ("P4", row["contract"], row["trading_day"], row["opens_at"], row["cutoff_exclusive"],
         row["fixed_inputs"]["market"], name, row["bands"][name], arm)
        for row in reference["paired_protection"]["cases"]
        for name, arm in row["arms"].items()
        if arm["first_early_protection"] is not None
    ]
    inputs.extend(
        ("TRANSFER", row["contract"], row["trading_day"], row["start"], row["cutoff_exclusive"],
         row["market"], "author", row["band"], row["geometry"])
        for row in reference["holdout"]["october_market_transfer"]
        if row.get("conditional_early_policy", {}).get("operation") == "PROTECT_EARLY"
    )
    results = []
    for cohort, contract, day, start, initial_cutoff, expected_market, arm, bounds, geometry in inputs:
        start, initial_cutoff = map(datetime.fromisoformat, (start, initial_cutoff))
        series = read_window(session, market, contract, date.fromisoformat(day))
        if encoded(last_bars(visible_series(series, initial_cutoff))) != encoded(expected_market):
            raise ValueError("LMS_WAIT_INITIAL_MARKET_CHANGED")
        night = opening_segment(series[1], start)
        if len(night) < 35 or not any(bar.end == night[-1].end for bar in series[5]):
            raise ValueError("LMS_WAIT_OPENING_SEGMENT_INCOMPLETE")
        cutoff = night[-1].end + 2 * US
        available = datetime.fromisoformat(geometry["first_early_protection"])
        period_pairs = [(period, 1) for period in (1, 5)
                        if geometry["early_by_period"][f"{period}m_to_1m"] == geometry["first_early_protection"]]
        if not period_pairs:
            raise ValueError("LMS_WAIT_FROZEN_TIMEFRAME_MISSING")
        band = tuple(map(Decimal, bounds))
        results.append(dict(cohort=cohort, contract=contract, arm=arm, trading_day=day, start=start, band=band,
                            initial_cutoff=initial_cutoff, same_segment_cutoff=cutoff, early_known_at=available,
                            period_comparisons=[compare_clocks(series, start=start, initial_cutoff=initial_cutoff,
                                                              cutoff=cutoff, band=band, periods=periods,
                                                              available=available) for periods in period_pairs],
                            added_horizon_seconds=int((cutoff - initial_cutoff).total_seconds()),
                            market=last_bars(visible_series(series, cutoff))))
    return dict(version="lms405-early-protection-wait-sensitivity-v1", reference_sha256=reference_sha, cases=results,
                assumes_unchanged_plan_and_preimage=True, extends_original_approval=False,
                author_action_samples=0, author_match_rate=None, executable=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        reference = verified_json(args.reference, args.reference_sha)
        result = local_market_case(args.env_file, case=lambda *, market_input: study(
            *market_input, reference, reference_sha=args.reference_sha,
        ))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(encoded(result))
    except (KeyError, ValueError, OSError, TypeError, ArithmeticError, StopIteration) as exc:
        code = str(exc)
        parser.exit(2, (code if code.isidentifier() and code.startswith(("LMS_WAIT_", "PLAN_REPLAY_"))
                        else "LMS_WAIT_INPUT_UNVERIFIED") + "\n")


if __name__ == "__main__":
    main()
