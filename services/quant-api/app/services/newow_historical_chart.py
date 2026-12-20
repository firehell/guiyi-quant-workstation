"""Project Newow observations from a single historical read, outside the data publisher."""
from datetime import date

from guiyi_quant.newow.auxiliary_reference import auxiliary_reference
from guiyi_quant.newow.product_contracts import LEGACY_PRODUCT_FREQUENCIES, ProductFrequency, ProductStrategy

from app.api.newow_presentation import _product_response
from app.market_data.newow.product_service import ProductSection, ProductServiceQuery
from app.market_data.newow.workstation_history import INDICATOR_COMPONENTS, _composition, selected_close
from app.reference_trading.presentation import newow_state_point


def historical_chart(session, product: str, strategy: ProductStrategy, frequency: ProductFrequency,
                     trading_day: date | None, *, now, cancelled, status_only: bool = False, fusion: bool = False,
                     compare=None, chart_run=None, load_run=None):
    composition = _composition(session, product, frequency, now, cancelled)
    reader = composition.reader(cancelled=cancelled)
    day, cutoff = selected_close(reader, product, frequency, trading_day, now, cancelled)
    # Only the latest, undated workstation request can capture today's proof.
    # Never manufacture a past snapshot's proof by reading today's calendar.
    calendar_identity = None
    if status_only and trading_day is None:
        context = reader.path_calendar_context(product=product, origin=day, as_of=cutoff)
        if context and not context.get("reason"):
            calendar_identity = context["identity"]
    service = composition.service(cancelled=cancelled, reuse_read_inputs=True)
    base = dict(product=product, strategy=strategy, frequency=frequency, as_of=cutoff)
    study = ("fusion" if fusion else "single") if status_only else None
    chart = service.query(ProductServiceQuery(**base, chart_study=study))
    value = chart.chart.value
    proof = chart.meta.shared_input_proof
    if (not value or not value.bars or value.bars[-1].bar.trading_day != day
            or chart.meta.as_of != cutoff or not chart.meta.snapshot_token or not proof):
        raise ValueError("NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE")
    if compare is not None:
        return {"trading_day": day.isoformat(), "revision": proof.market_input_sha256,
                "comparison": compare(day.isoformat(), cutoff)}
    if status_only:
        from app.backtest_center.newow_chart import READ_ERRORS, chart_account
        from app.market_data.newow.chart_study import WorkstationPath

        account = None
        if chart_run and value.study:
            try:
                account = chart_account(load_run(chart_run), chart_run, product, value.study, value.bars[-1].bar.bar_end)
            except READ_ERRORS:
                account = {"status": "unverified"}
        study = {**value.study, "account": account} if value.study else None
        frame = {"trading_day": day.isoformat(), "cutoff": cutoff.isoformat(),
                 "revision": proof.market_input_sha256, "study": study}
        # Short-period charts use the public hourly background at the same cutoff.
        # Snapshot tokens belong to one frequency and cannot cross that boundary.
        background = frequency if frequency in LEGACY_PRODUCT_FREQUENCIES else ProductFrequency.HOURLY
        explanation = service.query(ProductServiceQuery(
            product=product, strategy=strategy, frequency=background, as_of=cutoff,
            section=ProductSection.EXPLANATION, decision_v2=True,
            workstation_path=WorkstationPath(study, value.bars, account),
            workstation_calendar_identity=calendar_identity,
            path_strategy="fusion" if fusion else strategy.value,
            snapshot_token=chart.meta.snapshot_token if background == frequency else None,
        ))
        if explanation.meta.as_of != cutoff:
            raise ValueError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        return {**frame, "explanation": _product_response(explanation).model_dump(mode="json")}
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
            "auxiliary_reference": auxiliary_reference(value.bars, cutoff), "frames": frames}
