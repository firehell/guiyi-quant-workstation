"""Within-opportunity paired decisions, conditional on the original trigger side."""

from decimal import Decimal as D

from app.backtest_center.luyao_strategy import MIN_OPEN_INTEREST

from .luyao_blind_market import _levels
from .luyao_near_obstacle import local_obstacle


def _price(value):
    return D(str(value)) if value is not None else None


def _text(value):
    return None if value is None else format(value, "f")


def _measurement(packet, label, side):
    sign = 1 if side == "LONG" else -1
    ref = D(packet["current"])
    pressure, invalid = map(_price, (label["pressure"], label["invalidation"]))
    room = None if pressure is None else sign * (pressure - ref)
    stop = None if invalid is None else sign * (ref - invalid)
    risk = _price(packet["risk_distance"][side])
    required = _price(packet["reward_distance"][side])
    bars = packet.get("minute_bars") or packet["bars"]
    oi = _price(bars[-1]["oi"])
    checks = dict(
        direction=label["direction"] == side,
        structure=label["structure_ok"],
        trigger_valid=label["trigger_valid"],
        liquidity=None if oi is None else oi >= MIN_OPEN_INTEREST,
        stop=None if stop is None or risk is None else 0 < stop <= risk,
        space=None if room is None or required is None else room >= required,
    )
    return dict(
        reference=_text(ref),
        remaining_space=_text(room),
        required_space=_text(required),
        stop_distance=_text(stop),
        risk_budget=_text(risk),
        open_interest=_text(oi),
        pressure=_text(pressure),
        invalidation=_text(invalid),
        checks=checks,
    )


def _pressure_comparison(packet, labels, side):
    _, obstacle, veto = _levels(packet, side)
    reference = D(packet["current"])
    tick = D(packet["tick"])
    required = _price(packet["reward_distance"][side])
    sign = 1 if side == "LONG" else -1

    def measure(price):
        room = None if price is None else sign * (price - reference)
        return dict(
            pressure=_text(price),
            distance=_text(room),
            passes_2r=None if room is None or required is None else room >= required,
        )

    engine = measure(obstacle)
    engine["passes_2r"] = None if veto is None else not veto
    reviewers = {}
    for reviewer, label in labels.items():
        price = _price(label["pressure"])
        reviewers[reviewer] = dict(
            **measure(price),
            price_delta_ticks=_text(
                None if price is None or obstacle is None else (price - obstacle) / tick
            ),
            take=label["take"],
        )
    return dict(
        reference=_text(reference),
        tick=_text(tick),
        required_space=_text(required),
        engine=engine,
        candidate=measure(local_obstacle(packet, side)),
        reviewers=reviewers,
    )


def summarize_pairs(cases, trigger_labels, close_labels):
    """Same-reader transitions only. Joint count requires both readers to change on the same case."""

    def index(labels):
        return {r: {l["case_id"]: l for l in labels[r]} for r in ("A", "B")}

    first, last = index(trigger_labels), index(close_labels)
    routes = {}
    rows = []
    for case in cases:
        case_id, route = case["case_id"], case["route"]
        side = case["trigger"]["direction"]
        group = routes.setdefault(
            route,
            dict(
                cases=0,
                joint_take_to_skip=0,
                any_take_to_skip=0,
                reviewers={
                    r: dict.fromkeys(
                        (
                            "take_to_skip",
                            "take_to_take",
                            "skip_to_take",
                            "skip_to_skip",
                        ),
                        0,
                    )
                    for r in ("A", "B")
                },
            ),
        )
        group["cases"] += 1
        reviews = {}
        switches = 0
        for r in ("A", "B"):
            a, b = first[r][case_id], last[r][case_id]
            before = _measurement(case["trigger"], a, side)
            after = _measurement(case["close"], b, side)
            fixed = _measurement(case["close"], a, side)
            changes = [
                {"condition": k, "from": v, "to": after["checks"][k]}
                for k, v in before["checks"].items()
                if v != after["checks"][k]
            ]
            transition = (
                ("take" if a["take"] else "skip")
                + "_to_"
                + ("take" if b["take"] else "skip")
            )
            group["reviewers"][r][transition] += 1
            switches += transition == "take_to_skip"
            reviews[r] = dict(
                transition=transition,
                trigger=before,
                close=after,
                frozen_levels_at_close=fixed,
                changes=changes,
                revised_judgments=[
                    {"field": key, "from": a.get(key), "to": b.get(key)}
                    for key in (
                        "direction",
                        "anchor",
                        "pressure",
                        "invalidation",
                        "structure_ok",
                        "trigger_valid",
                    )
                    if (
                        (_price(a.get(key)) != _price(b.get(key)))
                        if key in ("anchor", "pressure", "invalidation")
                        else a.get(key) != b.get(key)
                    )
                ],
                trigger_reason=a["reason"],
                close_reason=b["reason"],
            )
        group["joint_take_to_skip"] += switches == 2
        group["any_take_to_skip"] += switches > 0
        comparison = {}
        if route == "ANCHOR":
            comparison["pressure_comparison"] = {
                stage: _pressure_comparison(
                    case[stage], {r: sheets[r][case_id] for r in ("A", "B")}, side
                )
                for stage, sheets in (("trigger", first), ("close", last))
            }
        rows.append(
            {
                **{
                    k: case[k]
                    for k in (
                        "case_id",
                        "route",
                        "product",
                        "contract",
                        "trigger_at",
                        "cutoff",
                    )
                },
                "reviews": reviews,
                **comparison,
            }
        )
    return dict(routes=routes, cases=rows)
