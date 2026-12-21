"""Read-only CDV2 adapter. Source facts remain distinct from batch and account facts."""

from guiyi_quant.newow.composite_explanation import calculate_composite_volatility
from guiyi_quant.newow.composite_decision_v2 import compute_cdv2
from guiyi_quant.newow.composite_decision_presentation import describe_hourly_cdv2
from guiyi_quant.newow.cross_period_prices import (
    PriceSource,
    select_cross_period_prices,
)
from guiyi_quant.newow.subplots import calculate_zhaoyao_mirror, mirror_care
from guiyi_quant.newow.daily_weekly_path import build_daily_weekly_path
from guiyi_quant.newow.product_contracts import (
    ProductFrequency,
    FeatureRuntimeStatus,
    MainState,
)
from guiyi_quant.newow.trend_channel_display import build_trend_channel_layer

PERIODS = {
    ProductFrequency.WEEKLY: "week",
    ProductFrequency.DAILY: "day",
    ProductFrequency.HOURLY: "m60",
}
SIGNALS = {
    MainState.BUILD: "buy",
    MainState.HOLD: "hold",
    MainState.CLEAR: "sell",
    MainState.FLAT: "wait",
}


def build_decision_v2(
    trend,
    oscillation,
    main_rise,
    read,
    identity,
    *,
    path_strategy=None,
    main_paths=None,
    workstation_path=None,
):
    cutoff = read.as_of
    current_frames = [
        f
        for f in trend[identity.frequency].frames
        if f.bar.bar.observation_eligible and f.bar.bar.bar_end <= cutoff
    ]

    def interrupted_tail(frame, frequency):
        if frame is None:
            return True
        b = frame.bar.bar
        return any(
            g.physical_contract == b.physical_contract
            and g.segment_id == b.segment_id
            and b.bar_end < g.effective_at <= cutoff
            for g in read.data_interruptions_by_frequency.get(frequency, ())
        ) or any(
            boundary.old_contract == b.physical_contract
            and boundary.old_segment_id == b.segment_id
            and b.bar_end <= boundary.effective_at <= cutoff
            for boundary in read.boundaries
        )

    anchor = current_frames[-1] if current_frames else None
    if interrupted_tail(anchor, identity.frequency):
        anchor = None
    owner = (
        (anchor.bar.bar.physical_contract, anchor.bar.bar.segment_id)
        if anchor
        else None
    )
    states = {"trend": {}, "oscillation": {}}
    ages = {"trend": {}, "oscillation": {}}
    facts = []
    prefixes = {}
    main_facts = []
    axes = [("trend", trend), ("oscillation", oscillation)]
    if main_paths:
        axes.append(("main_rise", main_paths))
    for axis, replays in axes:
        for frequency, period in PERIODS.items():
            replay = replays.get(frequency)
            frames = (
                [
                    f
                    for f in replay.frames
                    if f.bar.bar.observation_eligible and f.bar.bar.bar_end <= cutoff
                ]
                if replay
                else []
            )
            frame = frames[-1] if frames else None
            ready = (
                not interrupted_tail(frame, frequency)
                and frame.availability.status is FeatureRuntimeStatus.READY
                and (frame.bar.bar.physical_contract, frame.bar.bar.segment_id) == owner
            )
            prefix = (
                [
                    f
                    for f in replay.frames
                    if f.bar.calculation_segment_id == frame.bar.calculation_segment_id
                    and f.bar.bar.observation_eligible
                    and (f.bar.bar.physical_contract, f.bar.bar.segment_id) == owner
                    and f.bar.bar.bar_end <= frame.bar.bar.bar_end
                ]
                if ready
                else []
            )
            # The local signal adapter requires 11 K bars. A physical
            # warm-up prefix counts, but its actions are never exposed.
            if ready and len(prefix) < 11:
                ready = sum(
                    f.bar.calculation_segment_id == frame.bar.calculation_segment_id
                    and (f.bar.bar.physical_contract, f.bar.bar.segment_id) == owner
                    and f.bar.bar.bar_end <= frame.bar.bar.bar_end for f in replay.frames
                ) >= 11
                if not ready:
                    prefix = []
            state = SIGNALS.get(frame.main_state) if ready else None
            actions = [a for f in prefix for a in f.actions]
            last = actions[-1] if actions else None
            positions = {f.bar.bar.bar_end: i for i, f in enumerate(prefix)}
            age = (
                len(prefix) - 1 - positions[last.bar_end]
                if last and last.bar_end in positions
                else -1
            )
            if axis != "main_rise":
                states[axis][period] = state
                ages[axis][period] = age
            prefixes[(axis, frequency)] = prefix
            (main_facts if axis == "main_rise" else facts).append(
                {
                    "role": f"{axis}_{period}",
                    "state": state,
                    "age": age,
                    "frequency": frequency.value,
                    "bar_end": frame.bar.bar.bar_end.isoformat() if ready else None,
                    "physical_contract": frame.bar.bar.physical_contract
                    if ready
                    else None,
                    "segment_id": frame.bar.bar.segment_id if ready else None,
                    "calculation_segment_id": frame.bar.calculation_segment_id if ready else None,
                    "last_signal_trading_day": last.trading_day.isoformat() if last else None,
                    "last_signal": {
                        "action_id": last.signal_id,
                        "kind": last.kind.value,
                        "bar_end": last.bar_end.isoformat(),
                        "price": format(last.reference_price, "f"),
                        "calculation_segment_id": last.calculation_segment_id,
                    } if last else None,
                    "formula_versions": list(replay.identity.formula_versions)
                    if replay
                    else [],
                    "source_category": "canonical_strategy_replay",
                    "status": "ready" if ready else "unavailable",
                    "reason": None
                    if ready
                    else "PERIOD_NOT_OPEN"
                    if frequency is ProductFrequency.HOURLY and not replay
                    else "WARMING_OR_OWNER_CONTEXT_UNAVAILABLE",
                }
            )
    daily = prefixes.get(("trend", ProductFrequency.DAILY), [])
    cross = None
    if daily:
        actions = [a for f in daily for a in f.actions]
        if actions and 0 <= ages["trend"]["day"] <= 2:
            cross = {
                "type": "buy" if actions[-1].kind.value == "BUILD" else "sell",
                "bars_ago": ages["trend"]["day"],
                "source": "canonical_daily_replay",
            }
    volatility, vol_pct = None, None
    measured = (
        calculate_composite_volatility(tuple(f.bar for f in daily))
        if len(daily) >= 6
        else None
    )
    if measured:
        volatility, vol_pct = measured.level.value, measured.value_pct
    main_prefix = prefixes.get(("trend", identity.frequency), [])
    recent = (
        [
            f
            for f in main_rise.frames
            if f.bar.bar.observation_eligible
            and f.bar.bar.bar_end <= cutoff
            and (f.bar.bar.physical_contract, f.bar.bar.segment_id) == owner
            and f.availability.status is FeatureRuntimeStatus.READY
            and (
                main_prefix
                and f.bar.calculation_segment_id
                == main_prefix[-1].bar.calculation_segment_id
            )
        ]
        if main_rise
        else []
    )
    j_reduce = any(h.kind == "J" for f in recent[-3:] for h in f.hints)
    mirror_frames = [
        f
        for f in current_frames
        if anchor
        and f.bar.bar.observation_eligible
        and f.bar.bar.bar_end <= cutoff
        and (f.bar.bar.physical_contract, f.bar.bar.segment_id) == owner
        and f.bar.calculation_segment_id == anchor.bar.calculation_segment_id
    ]
    mirror = (
        calculate_zhaoyao_mirror(tuple(f.bar.bar for f in mirror_frames))
        if mirror_frames
        else None
    )
    care = mirror_care(mirror.caution) if mirror else False
    cdv2 = compute_cdv2(
        states["trend"],
        states["oscillation"],
        osc_age=ages["oscillation"]["day"],
        cross=cross,
        volatility=volatility,
        j_reduce=j_reduce,
        care=care,
    )
    cdv2.update(
        {
            "as_of": cutoff.isoformat(),
            "basis": "completed",
            "facts": facts,
            "signal_ages": ages,
            "volatility_pct": format(vol_pct, "f") if vol_pct is not None else None,
            "extra_sources": {
                "j_reduce": f"main_rise_{identity.frequency.value}_last_3_completed_bars"
                if main_rise
                else "unavailable",
                "care": "zhaoyao_last_66_completed_bars" if mirror else "unavailable",
                "tent": "explicitly_disabled",
            },
            "adapter_version": "newow_cdv2_care_v3402_v1",
            "care_input": {
                "status": "ready" if mirror else "unavailable",
                "value": care if mirror else None,
                "window_size": min(66, len(mirror_frames)),
                "bar_end": mirror_frames[-1].bar.bar.bar_end.isoformat()
                if mirror
                else None,
                "physical_contract": owner[0] if owner else None,
                "calculation_segment_id": anchor.bar.calculation_segment_id
                if anchor
                else None,
                "contribution": -3 if care else 0,
                "formula_version": mirror.formula_version if mirror else None,
            },
            "missing_roles": [f["role"] for f in facts if f["status"] != "ready"],
        }
    )
    cdv2["presentation"] = describe_hourly_cdv2(
        cdv2, states["trend"], states["oscillation"]
    )
    prices = None
    path_current = None
    snapshot_trading_day = None
    channels = {}
    if anchor:

        def price_fact(value, product_bar, category):
            b = product_bar.bar
            return PriceSource(
                value,
                product_bar.frequency.value,
                b.bar_end,
                b.physical_contract,
                b.segment_id,
                product_bar.calculation_segment_id,
                b.source_identity,
                category,
            )

        current_bar = (
            anchor.bar
            if identity.frequency is ProductFrequency.HOURLY
            else daily[-1].bar
            if daily
            else anchor.bar
        )
        current = price_fact(
            current_bar.bar.close, current_bar, "canonical_completed_close"
        )
        path_current = current
        snapshot_trading_day = current_bar.bar.trading_day
        previous = next(
            (
                f.bar
                for f in reversed(daily)
                if f.bar.bar.bar_end < current_bar.bar.bar_end
                and f.bar.bar.observation_eligible
                and f.bar.calculation_segment_id == daily[-1].bar.calculation_segment_id
            ),
            None,
        )
        prev = (
            price_fact(previous.bar.close, previous, "canonical_previous_daily_close")
            if previous
            else None
        )
        channels = {}
        for freq in (
            ProductFrequency.DAILY,
            ProductFrequency.WEEKLY,
            ProductFrequency.HOURLY,
        ):
            prefix = prefixes.get(("trend", freq), [])
            if not prefix:
                continue
            tail = prefix[-1].bar
            physical_prefix = tuple(
                f.bar
                for f in trend[freq].frames
                if f.bar.calculation_segment_id == tail.calculation_segment_id
                and (f.bar.bar.physical_contract, f.bar.bar.segment_id) == owner
                and f.bar.bar.bar_end <= tail.bar.bar_end
            )
            layer = build_trend_channel_layer(physical_prefix, (tail,))
            point = layer.points[-1]
            if point.availability.status is FeatureRuntimeStatus.READY:
                channels[freq] = (
                    price_fact(point.upper, tail, "canonical_channel"),
                    price_fact(point.lower, tail, "canonical_channel"),
                )
        day = channels.get(ProductFrequency.DAILY, (None, None))
        week = channels.get(ProductFrequency.WEEKLY, (None, None))
        prices = select_cross_period_prices(
            as_of=cutoff,
            current=current,
            previous_close=prev,
            daily_signal=states["trend"]["day"],
            weekly_signal=states["trend"]["week"],
            period="week"
            if identity.frequency is ProductFrequency.WEEKLY
            else "best_available"
            if identity.frequency is ProductFrequency.HOURLY
            else "day",
            target_daily=day[0],
            cost_daily=day[1],
            target_weekly=week[0],
            cost_weekly=week[1],
            weekly_override=week if all(week) else None,
            source_family="canonical_channel",
        )
        prices["adapter_version"] = "guiyi_canonical_channel_cross_period_v2"
        prices["source_note"] = (
            "Canonical HHV10/LLV10; not private batch price facts. Monthly input unavailable."
        )
    paths = build_daily_weekly_path(
        as_of=cutoff,
        current=path_current, signals_only=workstation_path is not None,
        periods={
            freq.value: (
                states["trend"][PERIODS[freq]],
                prefixes.get(("trend", freq), []),
                channels.get(freq, (None, None))[0],
            )
            for freq in (
                ProductFrequency.DAILY,
                ProductFrequency.WEEKLY,
                ProductFrequency.HOURLY,
            )
        },
    )
    from .historical_path import project_historical_path

    path_strategy = path_strategy or identity.strategy.value
    selected = (
        (main_paths or {})
        if path_strategy == "main_rise"
        else oscillation
        if path_strategy == "oscillation" or path_strategy.startswith("osc-test")
        else trend
    )
    selected_replay = selected.get(identity.frequency)
    if path_strategy == "main_rise" and selected_replay is None:
        selected_replay = main_rise

    def valid_path_context(replay, frequency):
        if replay is None:
            return None
        fs = [
            f
            for f in replay.frames
            if f.bar.bar.observation_eligible and f.bar.bar.bar_end <= cutoff
        ]
        return (
            replay
            if fs
            and not interrupted_tail(fs[-1], frequency)
            and fs[-1].availability.status is FeatureRuntimeStatus.READY
            else None
        )

    selected_replay = valid_path_context(selected_replay, identity.frequency)
    # ETA uses raw daily, then weekly channel prices. Its destination is
    # distinct from the capped status card and per-period entry costs.
    destinations = {
        kind: next((channels[freq][index] for freq in (ProductFrequency.DAILY, ProductFrequency.WEEKLY)
                    if freq in channels and channels[freq][index] is not None), None)
        for index, kind in enumerate(("target", "cost"))
    }
    project_path = workstation_path.project if workstation_path is not None else project_historical_path
    paths["history"] = project_path(
        replay=selected_replay,
        daily=valid_path_context(
            selected.get(ProductFrequency.DAILY), ProductFrequency.DAILY
        ),
        weekly=valid_path_context(
            selected.get(ProductFrequency.WEEKLY), ProductFrequency.WEEKLY
        ),
        cutoff=cutoff,
        prices=prices if anchor else None,
        frequency=identity.frequency.value,
        price_overrides={key: str(fact.value) if fact else None for key, fact in destinations.items()},
        calendar_context=getattr(read, "path_calendar", None),
        snapshot_trading_day=snapshot_trading_day,
        strategy=path_strategy,
        fusion_peer=valid_path_context(
            oscillation.get(identity.frequency), identity.frequency
        )
        if path_strategy == "fusion"
        else None,
        fusion_weekly=valid_path_context(
            oscillation.get(ProductFrequency.WEEKLY), ProductFrequency.WEEKLY
        )
        if path_strategy == "fusion"
        else None,
    )
    source = paths["history"].get("source")
    if source:
        source["destinations"] = {key: fact.wire() if fact else None for key, fact in destinations.items()}
    if workstation_path is None:
        paths["version"] = "guiyi_daily_weekly_path_v3"
    for row in paths["periods"]:
        if row["frequency"] == "60m":
            # The private batch field has no proved futures equivalent.
            row.update(stop=None, stop_reason="EVIDENCE_REQUIRED")
        replay = trend.get(ProductFrequency(row["frequency"]))
        row["formula_versions"] = (
            list(replay.identity.formula_versions) if replay else []
        )
    return {"cdv2": cdv2, "prices": prices, "daily_weekly_path": paths,
            **({"main_rise_facts": main_facts} if main_facts else {})}
