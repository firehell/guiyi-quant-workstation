"""Test one-tick band sensitivity in the already revealed LMS research disagreements."""

import argparse
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from lms405_plan_driven_replay import local_market_case
from lms405_protection_lot_timing import verified_json
from lms405_protection_timeframes import read_window
from lms405_research_decision_checkpoints import candidate_path, last_bars, paired_band, visible_series
from lms405_reversal_stage_bounds import SPECS_SHA
from lms405_sizing_audit import SPECS, load_specs
from lms_near405_replay import encoded

OFFSETS = {"band_down": (-1, -1), "band_up": (1, 1), "lower_down": (-1, 0),
           "lower_up": (1, 0), "upper_down": (0, -1), "upper_up": (0, 1)}


def study(session, market, reference, *, reference_sha):
    specs = load_specs(verified_json(SPECS, SPECS_SHA))
    if reference["version"] != "lms405-as-of-decision-research-v1":
        raise ValueError("LMS_BOUNDARY_REFERENCE_MISMATCH")
    windows = [
        ("P4", row["contract"], row["trading_day"], row["opens_at"], row["cutoff_exclusive"],
         row["fixed_inputs"]["market"], row["bands"], row["arms"])
        for row in reference["paired_protection"]["cases"]
        if row["band_only_candidate_change"]["ALLOW_EARLY"]["operation_changed"]
    ]
    windows.extend(
        ("TRANSFER", row["contract"], row["trading_day"], row["start"], row["cutoff_exclusive"], row["market"],
         {"author": row["band"]}, {"author": row["geometry"]})
        for row in reference["holdout"]["october_market_transfer"]
        if row.get("conditional_early_policy", {}).get("operation") == "PROTECT_EARLY"
    )
    output = []
    for cohort, contract, trading_day, start, cutoff, expected_market, bands, expected_arms in windows:
        start, cutoff = map(datetime.fromisoformat, (start, cutoff))
        series = read_window(session, market, contract, date.fromisoformat(trading_day))
        if encoded(last_bars(visible_series(series, cutoff))) != encoded(expected_market):
            raise ValueError("LMS_BOUNDARY_MARKET_PREFIX_CHANGED")
        tick = specs[contract]["tick"]
        arms = {}
        for name, raw_band in bands.items():
            lower, upper = map(Decimal, raw_band)
            original = paired_band(series, start=start, cutoff=cutoff, band=(lower, upper))
            if encoded(original) != encoded(expected_arms[name]):
                raise ValueError("LMS_BOUNDARY_ORIGINAL_ARM_CHANGED")
            original_path = candidate_path(original, early_allowed=True)
            variants = {}
            for variation, (low_steps, high_steps) in OFFSETS.items():
                band = (lower + tick * low_steps, upper + tick * high_steps)
                if not band[0] < band[1]:
                    raise ValueError("LMS_BOUNDARY_INVALID_SHIFT")
                arm = paired_band(series, start=start, cutoff=cutoff, band=band)
                path = candidate_path(arm, early_allowed=True)
                variants[variation] = dict(
                    band=band, path=path, first_touch_known_at=arm["first_touch_known_at"],
                    operation_changed=path["operation"] != original_path["operation"],
                    clock_changed=path["first_known_at"] != original_path["first_known_at"],
                )
            arms[name] = dict(band=(lower, upper), path=original_path, variations=variants)
        output.append(dict(cohort=cohort, contract=contract, start=start, trading_day=trading_day,
                           cutoff_exclusive=cutoff, tick=tick, arms=arms))
    return dict(version="lms405-protection-one-tick-sensitivity-v1", reference_sha256=reference_sha,
                windows=output, author_action_samples=0, author_match_rate=None, executable=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        reference = verified_json(args.reference, args.reference_sha)
        report = local_market_case(args.env_file, case=lambda *, market_input: study(
            *market_input, reference, reference_sha=args.reference_sha,
        ))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(encoded(report))
    except (KeyError, ValueError, OSError, TypeError, ArithmeticError) as exc:
        code = str(exc)
        parser.exit(2, (code if code.isidentifier() and code.startswith(("LMS_BOUNDARY_", "PLAN_REPLAY_"))
                        else "LMS_BOUNDARY_INPUT_UNVERIFIED") + "\n")


if __name__ == "__main__":
    main()
