"""Rebuild the JD2512 holdout from the pre-session plan and completed bars."""

import argparse
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path

from lms405_plan_driven_replay import local_market_case
from lms405_protection_timeframes import VARIANTS, geometry_events, read_window
from lms405_replay import display
from lms405_right_side_study import US, at
from lms405_sh_lock_lifecycle import digest
from lms_near405_replay import encoded, sha

PLAN = Path("docs/research/lms-source-archive/03-单品种分析/2025-11-02/鸡蛋/G63272-556.md")
DAY = date(2025, 11, 3)
START = at("2025-11-03T09:00")
CUTOFF = at("2025-11-03T15:01")
LOW, HIGH, RISK = map(Decimal, ("3147", "3162", "3174"))

def study(*, market_input, output):
    series = read_window(*market_input, "JD2512", DAY)
    minute = series[1]
    assert [len(rows) for rows in series.values()] == [225, 45, 15]

    def touch(mark):
        return next((bar.end for bar in minute if bar.low <= mark <= bar.high), None)

    def strict_up(mark):
        return next((bar.end for before, bar in zip(minute, minute[1:])
                     if before.end == bar.start and before.close <= mark < bar.close), None)

    near = next((bar.end for bar in minute if bar.low <= HIGH and bar.high >= LOW), None)
    paths = {}
    checks = 0
    for shape, confirmation in VARIANTS:
        opts = dict(start=START, side="LONG")
        events = geometry_events(series, shape, confirmation, as_of=CUTOFF, **opts)
        in_band = [event for event in events if LOW <= event["close"] <= HIGH]
        fresh = [] if near is None else [
            event for event in geometry_events(series, shape, confirmation, start=near + US,
                                               as_of=CUTOFF, side="LONG") if LOW <= event["close"] <= HIGH
        ]
        by_time = dict()
        for limit in (at("2025-11-03T09:31"), at("2025-11-03T11:31"), CUTOFF):
            truncated = {key: [bar for bar in bars if bar.end + US < limit] for key, bars in series.items()}
            observed = geometry_events(truncated, shape, confirmation, as_of=limit, **opts)
            assert observed == [event for event in events if event["available_at"] < limit]
            by_time[display(limit)] = len(observed)
            checks += 1
        paths[f"{shape}->{confirmation}"] = dict(first_in_zone=next(iter(in_band), None),
                                                 first_fresh_in_zone=next(iter(fresh), None),
                                                 checks=by_time)
    report = dict(
        case="JD2512-2025-11-03", plan_url="https://guba.sina.com.cn/?s=thread&bid=63272&tid=556",
        plan_sha256=sha(PLAN.read_bytes()), plan_public_at="2025-11-02T19:50:00+08:00",
        history_edit_record=None,
        covered={str(key): dict(count=len(bars), sha256=digest(bars)) for key,bars in series.items()},
        first_zone_overlap=near, level_touches={str(x):touch(x) for x in (LOW, HIGH, RISK)},
        strict_upward_close={str(x):strict_up(x) for x in (LOW, HIGH, RISK)},
        day_extremes=dict(low=min(b.low for b in minute), high=max(b.high for b in minute)),
        geometry=paths, strict_prefix_checks=checks,
        action_judgment="INDETERMINATE", reason="Strategy version and eligible original short are unproved",
        outcome_accessed=False, actions_scored=0, match_rate=None,
    )
    with output.open("x") as stream:
        stream.write(encoded(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("OUTPUT_EXISTS")
    local_market_case(args.env_file, case=partial(study, output=args.output))


if __name__ == "__main__":
    main()
