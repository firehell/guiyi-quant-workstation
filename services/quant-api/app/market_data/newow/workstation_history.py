"""Recompute a fixed Canonical chart and its four panes in one read-only snapshot."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from guiyi_quant.newow.product_contracts import LEGACY_PRODUCT_FREQUENCIES, ProductFrequency, ProductStrategy

from app.api.newow_presentation import _product_response, _bar, _json_value, _status, auxiliary_layer_value
from guiyi_quant.newow.product_adapters import build_product_identity, label_calculation_segments
from .auxiliary_dispatch import calculate_auxiliary_component
from .product_query import NewowProductQuery
from .product_reader import NewowProductReadCancelled
from .product_service import _shared_input_proof
from app.market_data.composition import build_database_coverage_source, build_market_data_service
from app.market_data.operational_universe import load_active_products
from app.reference_trading.presentation import newow_state_point

from .composition import NewowComposition
from .product_release import FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY, candidate_input_quality_policy
from .product_service import AuxiliaryComponent, ProductSection, ProductServiceQuery

_SHANGHAI = ZoneInfo("Asia/Shanghai")
INDICATOR_COMPONENTS = (
    AuxiliaryComponent.ZHAOYAO_MIRROR, AuxiliaryComponent.UP_DOWN_ENERGY,
    AuxiliaryComponent.MAIN_FORCE_CONTROL, AuxiliaryComponent.TREND_REVERSAL,
)


def selected_close(reader, product, frequency, requested_day, now, cancelled):
    anchor = now
    if requested_day is not None:
        if requested_day > now.astimezone(_SHANGHAI).date():
            raise ValueError("NEWOW_INVALID_AS_OF")
        anchor = min(now, datetime.combine(requested_day + timedelta(days=1), time.min, _SHANGHAI))
    lookup = (reader.weekly_snapshot_candidates if frequency is ProductFrequency.WEEKLY
              else reader.historical_snapshot_candidates)
    candidates = lookup(product, as_of=anchor, limit=1, cancelled=cancelled)
    if not candidates or requested_day is not None and candidates[0][0] != requested_day:
        raise ValueError("NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE")
    return candidates[0]


def _composition(session, product, frequency, now, cancelled):
    return NewowComposition(
        build_market_data_service(session, check_cancelled=cancelled),
        build_database_coverage_source(session), load_active_products(),
        candidate_input_quality_policy(product, frequency, candidate_weekly=False), now=lambda: now,
        context_quality_policy=lambda symbol, period: candidate_input_quality_policy(symbol, period, candidate_weekly=False),
        reference_price_policy=FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY,
    )


INDICATOR_BAR_LIMIT = 500


def indicator_window(session, product: str, frequency: ProductFrequency, trading_day: date | None, *,
                     now, cancelled, include_bars: bool = False) -> dict:
    """Project the four display layers from one read, without running a strategy."""
    composition = _composition(session, product, frequency, now, cancelled)
    reader = composition.reader(cancelled=cancelled)
    day, cutoff = selected_close(reader, product, frequency, trading_day, now, cancelled)
    window = reader.resolve_chart_window(product, frequency, INDICATOR_BAR_LIMIT, cutoff)
    query = NewowProductQuery(product, ProductStrategy.TREND, frequency, window.since, window.through,
                              window.since, window.through, cutoff)
    read = reader.load(query, cutoff)
    try:
        if read.as_of != cutoff or read.input_quality_policy != composition.quality_policy:
            raise ValueError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        # Quant Core's display kernels accept the shared product identity. The
        # indicator's input proof and the four kernels are strategy independent.
        identity = build_product_identity(product, ProductStrategy.TREND, frequency,
                                          input_quality_policy=read.input_quality_policy,
                                          reference_price_policy=composition.reference_price_policy)
        revision = _shared_input_proof(read, identity).market_input_sha256
        bars = label_calculation_segments(identity, read.replay_bars, read.data_interruptions)
        visible = [item for item in bars if item.bar.observation_eligible
                   and window.since <= item.bar.trading_day <= window.through][-INDICATOR_BAR_LIMIT:]
        if not visible or visible[-1].bar.trading_day != day or visible[-1].bar.bar_end > cutoff:
            raise ValueError("NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE")

        panes = {}
        for component in INDICATOR_COMPONENTS:
            if cancelled():
                raise NewowProductReadCancelled("NEWOW_READ_CANCELLED")
            layer = calculate_auxiliary_component(identity, bars, component.value, as_of=cutoff)
            panes[component.value] = {"availability": _status(layer.availability),
                                      "formula_version": layer.formula_version,
                                      "value": _json_value(auxiliary_layer_value(layer))}
        result = {"trading_day": day.isoformat(), "cutoff": cutoff.isoformat(),
                  "revision": revision, "pane_data": panes}
        if include_bars:
            result["bars"] = [
                _json_value({**_bar(item), "source_bar_sha256": item.source_bar_sha256, "turnover": None})
                for item in visible
            ]
        return result
    finally:
        read.close()


def historical_chart(session, product: str, strategy: ProductStrategy, frequency: ProductFrequency,
                     trading_day: date | None, *, now, cancelled, status_only: bool = False):
    composition = _composition(session, product, frequency, now, cancelled)
    day, cutoff = selected_close(composition.reader(cancelled=cancelled), product, frequency,
                                 trading_day, now, cancelled)
    service = composition.service(cancelled=cancelled, reuse_read_inputs=True)
    base = dict(product=product, strategy=strategy, frequency=frequency, as_of=cutoff)
    chart = service.query(ProductServiceQuery(**base))
    value = chart.chart.value
    proof = chart.meta.shared_input_proof
    if (not value or not value.bars or value.bars[-1].bar.trading_day != day
            or chart.meta.as_of != cutoff or not chart.meta.snapshot_token or not proof):
        raise ValueError("NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE")
    if status_only:
        # Short-period charts use the public hourly background at the same cutoff.
        # Snapshot tokens belong to one frequency and cannot cross that boundary.
        background = frequency if frequency in LEGACY_PRODUCT_FREQUENCIES else ProductFrequency.HOURLY
        explanation = service.query(ProductServiceQuery(
            product=product, strategy=strategy, frequency=background, as_of=cutoff,
            section=ProductSection.EXPLANATION, decision_v2=True,
            snapshot_token=chart.meta.snapshot_token if background == frequency else None,
        ))
        if explanation.meta.as_of != cutoff:
            raise ValueError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        return {"trading_day": day.isoformat(), "cutoff": cutoff.isoformat(),
                "revision": proof.market_input_sha256,
                "explanation": _product_response(explanation).model_dump(mode="json")}
    chart_dto = _product_response(chart).model_dump(mode="json")
    wire = chart_dto["chart"]["value"]
    # The page navigates with the Canonical bars reader, never a process-local continuation.
    wire["next_before"] = wire["next_older_window"] = None
    actions = {row["signal_id"]: row for row in wire["actions"]}
    hints = {row["hint_id"]: row for row in wire["hints"]}
    frames = []
    for frame in value.replay.frames:
        point = newow_state_point(chart.meta.identity, frame)
        frames.append({
            **point["value"], "trading_day": point["trading_day"],
            "formula_versions": point["formula_versions"],
            "actions": [actions[a.signal_id] for a in frame.actions],
            "hints": [hints[h.hint_id] for h in frame.hints],
        })
    auxiliaries = {}
    for component in INDICATOR_COMPONENTS:
        result = service.query(ProductServiceQuery(
            **base, section=ProductSection.AUXILIARY, component=component,
            snapshot_token=chart.meta.snapshot_token,
        ))
        actual = result.meta.shared_input_proof
        if (not actual or actual.market_input_sha256 != proof.market_input_sha256
                or result.meta.as_of != cutoff or result.meta.input_content_sha256 != chart.meta.input_content_sha256):
            raise ValueError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        auxiliaries[component.value] = _product_response(result).model_dump(mode="json")
    return {"source": "canonical_recompute", "trading_day": day.isoformat(), "cutoff": chart_dto["meta"]["as_of"],
            "revision": proof.market_input_sha256, "chart": chart_dto, "auxiliaries": auxiliaries,
            "frames": frames}
