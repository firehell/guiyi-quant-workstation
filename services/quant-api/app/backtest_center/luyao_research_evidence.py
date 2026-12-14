"""Descriptive paired decisions from published blind studies. No simulated fills."""

from decimal import Decimal

from app.backtest_center.luyao_strategy import opposing_pivot_space

from .luyao_blind import list_studies, read_study


def summarize_study(study):
    if study["status"] != "REVEALED":
        raise ValueError("BLIND_STUDY_NOT_REVEALED")
    by_id = {
        who: {label["case_id"]: label for label in labels}
        for who, labels in study["labels"].items()
    }
    prefixes = {p["case_id"]: p for p in study["prefixes"]}
    groups = {}
    for case in study["result"]["cases"]:
        case_id = case["case_id"]
        a, b = (by_id[who][case_id] for who in ("A", "B"))
        g = groups.setdefault(
            (case.get("sampling_arm", "legacy"), case["cohort"]),
            dict(
                sampling_arm=case.get("sampling_arm", "legacy"),
                cohort=case["cohort"],
                cases=0,
                scored=0,
                both_skip=0,
                one_take=0,
                opposite_take=0,
                joint_take=0,
                anchor=0,
                reversal=0,
                other_route=0,
                same_trigger=0,
                vetoed=0,
                space_clear=0,
                space_unknown=0,
            ),
        )
        g["cases"] += 1
        g["scored"] += case["status"] == "SCORED"
        if not a["take"] and not b["take"]:
            g["both_skip"] += 1
            continue
        if a["take"] != b["take"]:
            g["one_take"] += 1
            continue
        if a["direction"] != b["direction"]:
            g["opposite_take"] += 1
            continue
        g["joint_take"] += 1
        route = a.get("route") if a.get("route") == b.get("route") else None
        g[
            {"ANCHOR": "anchor", "ABSOLUTE_REVERSAL": "reversal"}.get(
                route, "other_route"
            )
        ] += 1
        if route in ("ANCHOR", "ABSOLUTE_REVERSAL") and a.get("trigger_i") is not None:
            g["same_trigger"] += a["trigger_i"] == b.get("trigger_i")
        side = a["direction"]
        prefix = prefixes[case_id]
        required = prefix["reward_distance"][side]
        _, veto = opposing_pivot_space(
            side,
            Decimal(prefix["current"]),
            None if required is None else Decimal(required),
            (
                Decimal(p["price"])
                for p in prefix["pivots"]
                if p["side"] == ("high" if side == "LONG" else "low")
            ),
        )
        g["space_unknown" if veto is None else "vetoed" if veto else "space_clear"] += 1
    return dict(
        study_id=study["study_id"],
        result_digest=study["result_digest"],
        protocol=study["protocol"]["version"],
        groups=list(groups.values()),
        revealed_at=study["revealed_at"],
    )


def recent_evidence(store):
    # The full archive and pagination remain available in the Backtest Center.
    items = list_studies(store, limit=20)["items"]
    return [
        summarize_study(read_study(store, row["study_id"]))
        for row in items
        if row["status"] == "REVEALED"
    ]
