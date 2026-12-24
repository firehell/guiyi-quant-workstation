"""Physical-contract warm-up for the Free chart only. Never extend rank-1 ownership."""

from datetime import datetime
from itertools import groupby

from app.market_data.chart_indicators import (
    OwnedChartBar, WARM_PREFIX, _MAX_PREFIX_PAGES, _required_prefix, read_prefix_page,
)
from app.market_data.domain import SeriesKind, SeriesPageQuery
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.schemas.market import MarketChartStudyDisplayOut, MarketChartStudyId

EMA_POLICY = "free_physical_ema_month_256_v1"
EMA = frozenset(("ema10", "ema21", "ema60"))


def study_groups(profile: str | None, query: SeriesPageQuery, studies: tuple[MarketChartStudyId, ...]):
    """A mixed request keeps the original inputs of every non-EMA feature."""
    if profile == "free" and query.series_kind is SeriesKind.ACTUAL_DOMINANT:
        if studies == ("subing_cross_volume",):
            return ((studies, True),)
        ema = tuple(s for s in studies if s in EMA)
        rest = tuple(s for s in studies if s not in EMA)
        if ema:
            return ((ema, True), (rest, False)) if rest else ((ema, True),)
    return ((studies, False),)


def physical_prefix(
    service: MarketDataService, scope: SeriesPageQuery, group: tuple[OwnedChartBar, ...],
    first: datetime, check, *, live_boundary: datetime | None = None,
) -> tuple[OwnedChartBar, ...]:
    """Read only missing input back to the target month head + 256 or a proved boundary."""
    owner = group[0]
    rows = group
    for _ in range(_MAX_PREFIX_PAGES):
        count, head = _required_prefix(rows, first)
        if not count:
            break
        cursor = live_boundary or rows[0].bar.bar_end

        def read(limit):
            query = SeriesPageQuery(SeriesKind.CONTRACT, scope.symbol, scope.frequency, cursor, limit, owner.contract)
            return service.query_page_inclusive(query) if live_boundary else service.query_page(query)

        try:
            page = read_prefix_page(scope.frequency, count, head, read, check)
        except MarketDataError as exc:
            if exc.code not in {"QUERY_WINDOW_EMPTY", "DATASET_OR_PARTITION_MISSING"}:
                raise
            earliest = rows[0].bar
            endpoints = service.expected_contract_replay_endpoints(
                symbol=scope.symbol, contract=owner.contract, frequency=scope.frequency,
                trading_day=earliest.trading_day, cutoff=earliest.bar_end,
            )
            if endpoints != ((earliest.bar_end, earliest.trading_day),):
                raise
            break
        if not page.bars or page.bars[-1].bar_end >= rows[0].bar.bar_end:
            raise MarketDataError("MARKET_CHART_STUDY_ANCHOR_UNAVAILABLE")
        if live_boundary and page.bars[-1].bar_end != live_boundary:
            raise MarketDataError("MARKET_CHART_STUDY_ANCHOR_UNAVAILABLE")
        live_boundary = None
        rows = tuple(OwnedChartBar(b, owner.contract, owner.owner_segment) for b in page.bars) + rows
        if not page.has_more_before:
            break
    else:
        if _required_prefix(rows, first)[0]:
            raise MarketDataError("MARKET_CHART_STUDY_ANCHOR_UNAVAILABLE")

    # Drop any over-read, including everything at and before a known quality reset.
    target = next(r for r in group if r.bar.bar_end == first)
    month = target.bar.trading_day.replace(day=1)
    prior = sum(r.bar.trading_day < month for r in group)
    prefix = []
    for row in reversed(rows[:-len(group)]):
        if not row.quality_ok or prior >= WARM_PREFIX:
            break
        prefix.append(row)
        prior += row.bar.trading_day < month
    return tuple(reversed(prefix))


def ema_prefixes(service, scope, rows, first, check):
    prefixes = {}
    for owner, pool in groupby(rows, key=lambda r: r.owner_segment):
        group = tuple(pool)
        target = next((r for r in group if r.bar.bar_end >= first), None)
        if target is not None:
            prefixes[owner] = physical_prefix(service, scope, group, target.bar.bar_end, check)
    return prefixes


def combine_studies(results: list[MarketChartStudyDisplayOut], studies):
    primary = results[0]
    if len(results) == 1:
        return primary
    other = results[1]
    # A missing physical close before the new rank-1 interval prevents
    # publishing any common prefix, even when the other studies could start.
    if not primary.segments and primary.tail_unavailable_reason == "MARKET_CHART_STUDY_LIVE_GAP":
        return primary
    if (other.tail_unavailable_reason != primary.tail_unavailable_reason
            or len(primary.segments) != len(other.segments)):
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
    for segment, peer in zip(primary.segments, other.segments, strict=True):
        if segment.physical_contract != peer.physical_contract or segment.bars != peer.bars:
            raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
        for feature in peer.features:
            feature.calculation_anchor = peer.calculation_anchor
        combined = {f.study: f for f in segment.features + peer.features}
        segment.features = [combined[s] for s in studies]
    return primary
