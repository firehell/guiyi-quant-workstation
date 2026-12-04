"""Project classic patterns from the same verified Market bars as chart studies."""

from datetime import datetime
from typing import TYPE_CHECKING

from guiyi_quant.compute import CompletedBar, PatternEngine, SeriesIdentity, Status
from guiyi_quant.compute.patterns import (
    BACKEND_VERSION, DEFAULT_PIVOT_WINDOW, FORMULA_VERSION, PatternFrame, PatternState,
)
from guiyi_quant.compute.contracts import hash_parameters

from app.schemas.market import MarketPatternBoundaryOut, MarketPatternDisplayOut, MarketPatternEventOut

if TYPE_CHECKING:
    from app.market_data.chart_indicators import OwnedChartBar
    from app.market_data.domain import SeriesPageQuery


class ChartPatternStream:
    def __init__(self, scope: 'SeriesPageQuery', revision: str) -> None:
        self.scope = scope
        self.revision = revision
        self.engine: PatternEngine | None = None
        self.last_quality = True

    def advance(self, row: 'OwnedChartBar', *, available_at: datetime | None = None) -> PatternFrame:
        source = SeriesIdentity(
            self.scope.symbol, row.contract, row.owner_segment, self.scope.frequency.value, self.revision,
        )
        if self.engine is None or self.engine.source != source or not self.last_quality:
            self.engine = PatternEngine(source)
        bar = row.bar
        self.last_quality = row.quality_ok
        return self.engine.advance(CompletedBar(
            row.contract, row.owner_segment, bar.trading_day, f"chart:{bar.trading_day}",
            bar.bar_end, bar.bar_end, available_at or bar.bar_end, float(bar.open), float(bar.high),
            float(bar.low), float(bar.close), float(bar.volume), "VALID" if row.quality_ok else "MISSING",
        ))


def pattern_frames(scope: 'SeriesPageQuery', rows: tuple['OwnedChartBar', ...], *, revision: str,
                   check_cancelled=None) -> list[PatternFrame]:
    stream = ChartPatternStream(scope, revision)
    output = []
    for row in rows:
        if check_cancelled is not None:
            check_cancelled()
        output.append(stream.advance(row))
    return output


def pattern_display(frames, source, *, since=None) -> MarketPatternDisplayOut:
    events = []
    before = {}
    for frame in frames:
        for event in frame.events:
            if since is None or event.bar_end >= since:
                events.append(event)
            elif event.state is PatternState.INVALID:
                before.pop(event.pattern_id, None)
            else:
                before[event.pattern_id] = event
    return MarketPatternDisplayOut(
        formula_version=FORMULA_VERSION, backend_version=BACKEND_VERSION,
        parameters_hash=hash_parameters({"left": DEFAULT_PIVOT_WINDOW, "right": DEFAULT_PIVOT_WINDOW}),
        status=frames[-1].point.status if frames else Status.WARMING,
        events=[
            MarketPatternEventOut(
                pattern_id=event.pattern_id, kind=event.geometry.kind, state=event.state, reason=event.reason,
                bar_end=event.bar_end, confirmed_at=event.confirmed_at, available_at=event.available_at,
                first_available_at=event.first_available_at, physical_contract=event.source.physical_contract,
                segment_id=event.source.segment_id, source_revision=event.source.source_revision, source=source,
                points=list(event.geometry.points), boundaries=[
                    MarketPatternBoundaryOut(
                        role=line.role, side=line.side, start=line.start, end_price=line.price_at(event.bar_index),
                        end_bar=event.bar_end, end_trading_day=event.trading_day,
                    ) for line in event.geometry.boundaries
                ],
                boundary_role=event.boundary.role if event.boundary else None,
            ) for event in (*before.values(), *events)
        ],
    )
