"""Minute-price observations on original vetoes, separately from simulated fills.

The caller supplies original slippage-inclusive entry and budget/tick-rounded levels,
the full 30m segment prefix ending at the signal, and the same-rank-one 1m window
starting at the candidate open. All event timestamps label completed bars' ends.

The intact-only comparison uses the original signal's required 2R distance.
A missing intact level leaves room unknown. No alternative orders are generated.
"""

from decimal import Decimal

from guiyi_quant.compute.patterns import DEFAULT_PIVOT_WINDOW
from guiyi_quant.compute.price_action import strict_pivot
from app.backtest_center.luyao_strategy import opposing_pivot_space


OUTCOMES = ("STOP_FIRST", "TARGET_FIRST", "SAME_MINUTE_AMBIGUOUS", "UNRESOLVED")
PIVOT_PATHS = ("CLOSE_BEYOND", "TOUCH_ONLY", "UNTOUCHED")
PIVOT_STOPS = ("CROSSED_BEFORE_STOP", "STOP_BEFORE_CROSS", "UNRESOLVED")


def _order(stop_hit, target_hit):
    if target_hit is None:
        return "UNRESOLVED" if stop_hit is None else "STOP_FIRST"
    if stop_hit is None or target_hit < stop_hit:
        return "TARGET_FIRST"
    if stop_hit == target_hit:
        return "SAME_MINUTE_AMBIGUOUS"
    return "STOP_FIRST"


def _bar_end(bar):
    return bar.bar_end if hasattr(bar, "bar_end") else bar.end


def _is_pivot(bar, key, before, after):
    return strict_pivot(getattr(bar, key), [getattr(b, key) for b in before],
                        [getattr(b, key) for b in after], high=key == "high")


def _intact_comparison(prefix, latest, side, sign, required, entry, required_actual):
    # Signed maximum close strictly after each confirmation and before signal.
    # A new confirmation at the same price starts a new history for that price.
    after = [None] * len(prefix)
    peak = None
    for i in range(len(prefix) - 2, -1, -1):
        after[i] = peak
        signed_close = sign * Decimal(str(prefix[i].close))
        peak = signed_close if peak is None else max(peak, signed_close)
    intact = []
    for px, source in latest.items():
        peak_after_confirm = after[source + DEFAULT_PIVOT_WINDOW]
        if peak_after_confirm is None or peak_after_confirm <= sign * px:
            intact.append(px)
    reference = Decimal(str(prefix[-1].close))
    nearest, veto = opposing_pivot_space(side, reference, required, intact)
    # Native fixed_levels retains the original signal obstacle if the open
    # jumps across it, and uses a newly nearer obstacle if the gap is adverse.
    at_open, _ = opposing_pivot_space(side, entry, required_actual, intact)
    open_pivot = nearest
    if nearest is not None and at_open is not None:
        open_pivot = min(nearest, at_open) if side == "LONG" else max(nearest, at_open)
    open_room = sign * (open_pivot - entry) if open_pivot is not None else None
    return {
        "signal_required_2r": str(required),
        "intact_open_pivot": str(open_pivot) if open_pivot is not None else None,
        "intact_open_space": str(open_room) if open_room is not None else None,
        "intact_open_verdict": ("MISSING" if open_room is None else
                                "INSUFFICIENT" if open_room < required_actual else "SUFFICIENT"),
        "intact_pivot": str(nearest) if nearest is not None else None,
        "intact_space": str(sign * (nearest - reference)) if nearest is not None else None,
        "intact_verdict": "MISSING" if nearest is None else "INSUFFICIENT" if veto else "SUFFICIENT",
    }


def _pivot_history(prefix, side, pivot, sign, required, entry, required_actual):
    window = DEFAULT_PIVOT_WINDOW
    latest = {}
    key, other = ("high", "low") if side == "LONG" else ("low", "high")
    for i in range(window, len(prefix) - window):
        before, after = prefix[i-window:i], prefix[i+1:i+window+1]
        if _is_pivot(prefix[i], key, before, after) and not _is_pivot(prefix[i], other, before, after):
            latest[Decimal(str(getattr(prefix[i], key)))] = i

    nearest, _ = opposing_pivot_space(side, Decimal(str(prefix[-1].close)), None, latest)
    if pivot is None or nearest != pivot:
        raise ValueError("VETO_SIGNAL_PIVOT_MISMATCH")
    if sign * (pivot - Decimal(str(prefix[-1].close))) >= required:
        raise ValueError("VETO_ORIGINAL_ROOM_NOT_INSUFFICIENT")
    source = latest[nearest]
    confirmed = source + window
    broken = next((_bar_end(bar) for bar in prefix[confirmed + 1:-1]
                   if sign * (Decimal(str(bar.close)) - pivot) > 0), None)
    return dict(
        **_intact_comparison(prefix, latest, side, sign, required, entry, required_actual),
        pivot_source_index=source, pivot_confirmed_index=confirmed,
        pivot_source_end=_bar_end(prefix[source]).isoformat(),
        pivot_confirmed_end=_bar_end(prefix[confirmed]).isoformat(),
        pivot_age_bars=len(prefix) - 1 - confirmed,
        pivot_prebroken=broken is not None,
        pivot_first_prior_close_beyond=broken.isoformat() if broken else None,
    )


def evaluate_veto_path(*, side, entry, stop, protect, target, pivot, required, required_actual, prefix, path):
    """Score signed stop vs +1R/+2R first touch, and the original signal pivot.

    A minute open has known precedence over intraminute extremes. A completed
    close beyond the pivot uses strict inequality. The pivot/stop field compares
    that close to first stop touch. Both pivot descriptors span the whole window,
    including prices after a hypothetical barrier would have terminated a trade.
    """
    if side not in ("LONG", "SHORT") or not prefix or not path:
        raise ValueError("VETO_PATH_INPUT_MISSING")
    sign = 1 if side == "LONG" else -1
    if not (sign * stop < sign * entry < sign * protect <= sign * target):
        raise ValueError("VETO_PATH_LEVEL_ORDER")
    if (_bar_end(prefix[-1]) >= path[0].end
            or any(_bar_end(a) >= _bar_end(b) for a, b in zip(prefix, prefix[1:]))
            or any(a.end >= b.end for a, b in zip(path, path[1:]))):
        raise ValueError("VETO_PATH_TIME_ORDER")
    if required_actual != sign * (target - entry):
        raise ValueError("VETO_OPEN_REWARD_MISMATCH")
    if required is None:
        raise ValueError("VETO_SIGNAL_REWARD_REQUIRED")
    history = _pivot_history(prefix, side, pivot, sign, required, entry, required_actual)
    levels = {"stop": stop, "protect": protect, "target": target, "pivot": pivot}
    hits = {}
    first_close = None
    for i, bar in enumerate(path):
        if not bar.volume:
            continue
        for key, price in levels.items():
            if key in hits:
                continue
            direction = -sign if key == "stop" else sign
            extreme = bar.high if direction == 1 else bar.low
            if direction * (extreme - price) >= 0:
                phase = 0 if direction * (bar.open - price) >= 0 else 1
                hits[key] = (i, phase)
        if first_close is None and sign * (bar.close - pivot) > 0:
            first_close = (i, 2)

    stop_hit = hits.get("stop")
    close_order = _order(stop_hit, first_close)
    pivot_vs_stop = {"TARGET_FIRST": "CROSSED_BEFORE_STOP", "STOP_FIRST": "STOP_BEFORE_CROSS",
                     "UNRESOLVED": "UNRESOLVED"}[close_order]
    return {
        **history, **{key: str(px) for key, px in levels.items()}, "entry": str(entry),
        "path_start": path[0].end.isoformat(), "path_end": path[-1].end.isoformat(),
        "path_minutes": len(path), "traded_minutes": sum(bar.volume > 0 for bar in path),
        "outcome_1r": _order(stop_hit, hits.get("protect")),
        "outcome_2r": _order(stop_hit, hits.get("target")),
        "first_touch": {k: path[hits[k][0]].end.isoformat() if k in hits else None for k in levels},
        "pivot_path": "CLOSE_BEYOND" if first_close else "TOUCH_ONLY" if "pivot" in hits else "UNTOUCHED",
        "pivot_first_close_beyond": path[first_close[0]].end.isoformat() if first_close else None,
        "pivot_vs_stop": pivot_vs_stop,
        "pivot_touch_vs_stop": _order(stop_hit, hits.get("pivot")),
    }


def summarize_veto_paths(rows):
    """Counts of scored signals, with original stop vs +2R stratified by prior close breach."""
    summary = {key: dict.fromkeys(labels, 0) for key, labels in (
        ("outcome_1r", OUTCOMES), ("outcome_2r", OUTCOMES),
        ("pivot_path", PIVOT_PATHS), ("pivot_vs_stop", PIVOT_STOPS)
    )}
    stale = {key: dict.fromkeys(OUTCOMES, 0) for key in ("PREBROKEN", "INTACT")}
    intact = {key: dict.fromkeys(OUTCOMES, 0) for key in ("INSUFFICIENT", "SUFFICIENT", "MISSING")}
    total = 0
    for row in rows:
        for key, counts in summary.items():
            counts[row[key]] += 1
        stale["PREBROKEN" if row["pivot_prebroken"] else "INTACT"][row["outcome_2r"]] += 1
        intact[row["intact_verdict"]][row["outcome_2r"]] += 1
        total += 1
    return {**summary, "count": total, "stale_vs_outcome_2r": stale, "intact_vs_outcome_2r": intact}
