"""Read-only reference and ordinary page estimates for the requested chart prefix."""

from guiyi_quant.newow.fusion_reference import fusion_reference_comparison
from guiyi_quant.newow.product_adapters import build_product_identity
from guiyi_quant.newow.product_contracts import ProductStrategy, FeatureRuntimeStatus
from guiyi_quant.newow.product_identity import reference_model_version
from guiyi_quant.newow.reference_statistics import PerformanceWindow
from guiyi_quant.newow.reference_trades import ReferenceTradeProjector

from guiyi_quant.newow.escape_d123 import calculate_escape_series
from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2
from guiyi_quant.newow.subplots import calculate_zhaoyao_mirror

from .page_performance_adapter import project_page_performance
from .product_reader import ResolvedPerformanceWindow


def _risk_hits(frames, reduce_ends):
    """Use the full calculation prefix for repainting geometry, not the viewport."""
    tail = frames[-1].bar
    bars = []
    for frame in reversed(frames):
        item = frame.bar
        if (item.calculation_segment_id != tail.calculation_segment_id
                or item.bar.physical_contract != tail.bar.physical_contract
                or item.bar.segment_id != tail.bar.segment_id):
            break
        bars.append(item.bar)
    bars.reverse()
    if len(bars) < 2:
        return None
    mirror = calculate_zhaoyao_mirror(tuple(bars))
    # Last six escape tests need the prior MA120, not an unbounded history.
    escape = calculate_escape_series(tuple(bars[-126:]), profile=NEWOW_TREND_D1_PAGE_V2)
    hits = {}
    for ago, bar in enumerate(reversed(bars[-6:])):
        if not bar.observation_eligible:
            continue
        for label, matched in (
            ("逃顶", bool(escape[-1-ago].markers)),
            ("小心", mirror is not None and mirror.caution[-1-ago] == 50),
            ("J减仓", ago <= 3 and bar.bar_end in reduce_ends),
        ):
            if matched and label not in hits:
                hits[label] = dict(label=label, ago=ago, day=bar.trading_day.isoformat(), end=bar.bar_end.isoformat())
    return list(hits.values())


def project_chart_study(replay, read, cutoff, anchor, *, fusion, replay_strategy, cancelled, reduce_ends):
    """Same owner and cutoff as the chart. Never infer a trade from the visible slice."""
    identity = replay.identity
    end = anchor.bar.bar
    if replay.frames[-1].bar != anchor.bar or not end.observation_eligible or end.bar_end > cutoff:
        return None
    since, through = read.display_window.since, end.trading_day
    versions = {identity.strategy: replay}
    entry = None
    if fusion:
        peer = replay_strategy(
            build_product_identity(identity.product, ProductStrategy.OSCILLATION, identity.frequency,
                                   input_quality_policy=identity.input_quality_policy),
            read.replay_bars, lifecycle_evidence=read.lifecycle_evidence,
            data_interruptions=read.data_interruptions, cancelled=cancelled,
        )
        if not peer.frames or peer.frames[-1].availability.status is not FeatureRuntimeStatus.READY:
            return None
        versions[ProductStrategy.OSCILLATION] = peer
        comparison = fusion_reference_comparison(
            replay, peer, read.boundaries, read.data_interruptions, PerformanceWindow(since, through, cutoff),
            selected_mode="closed", record_limit=1,
        )
        version = comparison["reference_model_version"]
        rows = comparison["items"]
        closed = [{key: row[key] for key in (
            "reference_trade_id", "physical_contract", "segment_id", "calculation_segment_id",
            "entry_source", "entry_bar_end", "entry_reference_price", "exit_source", "exit_bar_end",
            "exit_reference_price", "reference_return_pct",
        )} for row in reversed(comparison["curve"])]
        if rows and rows[0]["status"] == "OPEN":
            row = rows[0]
            if (row["physical_contract"], row["segment_id"], row["calculation_segment_id"]) != (
                end.physical_contract, end.segment_id, anchor.bar.calculation_segment_id
            ):
                return None
            if row["mark_bar_end"] != end.bar_end.isoformat():
                return None
            entry = {k: row[k] for k in ("entry_signal_id", "entry_bar_end", "entry_reference_price",
                                          "entry_source", "mark_bar_end", "mark_change_pct")}
    else:
        version = reference_model_version(identity)
        projection = ReferenceTradeProjector().project(
            replay, read.boundaries, cutoff, data_interruptions=read.data_interruptions,
        )
        closed = [
            dict(reference_trade_id=t.reference_trade_id, physical_contract=t.physical_contract,
                 segment_id=t.segment_id, calculation_segment_id=t.calculation_segment_id,
                 entry_source=identity.strategy.value, entry_bar_end=t.entry_bar_end.isoformat(),
                 entry_reference_price=format(t.entry_reference_price, "f"),
                 exit_source=identity.strategy.value, exit_bar_end=t.exit_bar_end.isoformat(),
                 exit_reference_price=format(t.exit_reference_price, "f"),
                 reference_return_pct=format(t.reference_return_pct, "f"))
            for t in reversed(projection.trades)
            if t.status.value == "CLOSED" and since <= t.entry_trading_day <= through
        ]
        opened = [t for t in projection.trades if t.status.value == "OPEN"]
        if len(opened) > 1:
            return None
        if opened:
            trade = opened[0]
            if (trade.physical_contract, trade.segment_id, trade.calculation_segment_id) != (
                end.physical_contract, end.segment_id, anchor.bar.calculation_segment_id
            ):
                return None
            if trade.mark_bar_end != end.bar_end or trade.mark_change_pct is None:
                return None
            entry = dict(mark_bar_end=trade.mark_bar_end.isoformat(), mark_change_pct=format(trade.mark_change_pct, "f"),
                         entry_signal_id=trade.entry_signal_id, entry_bar_end=trade.entry_bar_end.isoformat(),
                         entry_reference_price=str(trade.entry_reference_price), entry_source=identity.strategy.value)
        if (anchor.main_state.value in ("BUILD", "HOLD")) != bool(entry):
            return None
    page = project_page_performance(
        read, identity, ResolvedPerformanceWindow(since, through, through, cutoff),
        fusion=fusion, replays=versions, selected_mode="ordinary",
    )
    ordinary = page["ordinary"]
    return dict(version="newow_chart_study_v1", executable=False, reference_model_version=version,
                guard_version="newow_signal_guard_v3532_v1", risk_hits=_risk_hits(replay.frames, reduce_ends),
                strategy="dual_fusion" if fusion else identity.strategy.value, frequency=identity.frequency.value,
                physical_contract=end.physical_contract, segment_id=end.segment_id,
                calculation_segment_id=anchor.bar.calculation_segment_id, bar_end=end.bar_end.isoformat(),
                entry=entry, closed=closed, since=since.isoformat(), through=through.isoformat(), page_version=page["version"],
                ordinary=ordinary["summary"] if ordinary else None)
