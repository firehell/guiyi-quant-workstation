"""Bounded, transient Web calculation state over Market display snapshots."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import groupby
from threading import RLock

from guiyi_quant.compute import (
    REGISTRY, BarSeries, FeaturePoint, FeatureRequest, IncrementalState, SeriesIdentity, advance, open_incremental,
)
from guiyi_quant.compute.contracts import hash_parameters
from guiyi_quant.compute.patterns import PatternFrame

from app.market_data.chart_indicators import (
    ANCHOR_POLICY, ChartStudyBlock, OwnedChartBar, WARM_PREFIX, bar_output, block_segment_id, block_series,
    calculation_blocks, chart_scope, point_output, source_revision, study_bar,
)
from app.market_data.chart_ema import physical_prefix
from app.market_data.chart_patterns import ChartPatternStream, pattern_display
from app.market_data.domain import (
    DatasetKey, DatasetKind, SeriesKind, SeriesPageQuery,
)
from app.market_data.market_data_service import DominantContractSegmentSummary, MarketDataError, MarketDataService
from app.market_data.market_read_service import MarketDisplaySnapshot
from app.schemas.market import (
    MarketChartStudyDisplayOut, MarketChartStudyFeatureOut, MarketChartStudyId,
    MarketChartStudySegmentOut,
)

_MAX_SEEDS = 12
_MAX_LIVE_BARS = 800
_CACHE: OrderedDict[tuple, ChartStudySeed] = OrderedDict()
_LOCK = RLock()


@dataclass(frozen=True, slots=True)
class _StudyState:
    identity: SeriesIdentity
    month: tuple[int, int]
    anchor: datetime
    recent: tuple[OwnedChartBar, ...]
    features: tuple[IncrementalState, ...]


@dataclass(frozen=True, slots=True)
class _ComputedRow:
    row: OwnedChartBar
    segment: str
    anchor: datetime
    points: tuple[FeaturePoint, ...]


@dataclass(frozen=True, slots=True)
class PeerRange:
    key: DatasetKey
    first: datetime
    last: datetime
    first_day: date
    last_day: date


def peer_evidence(market: MarketDataService, ranges: tuple[PeerRange, ...]) -> str:
    """Recheck auxiliary partitions and sessions without replaying every bar."""
    if not ranges:
        return ""
    digest = sha256()
    for span in ranges:
        parts = market.catalog.partitions(span.key, span.first - timedelta(microseconds=1), span.last)
        if not parts:
            raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
        digest.update(repr((span, parts)).encode())
    metadata = market.historical_metadata_evidence(
        symbol=ranges[0].key.symbol, since=min(r.first_day for r in ranges), through=max(r.last_day for r in ranges),
    )
    digest.update(repr(metadata).encode())
    return digest.hexdigest()


@dataclass(slots=True)
class ChartStudySeed:
    block: ChartStudyBlock
    recent: tuple[OwnedChartBar, ...]
    evidence: str
    physical_ema: bool = False
    peer_ranges: tuple[PeerRange, ...] = ()
    roll_prefix: tuple[OwnedChartBar, ...] | None = None
    base: _StudyState | None = None
    live: _StudyState | None = None
    live_rows: tuple[_ComputedRow, ...] = ()
    pattern_live_rows: tuple[OwnedChartBar, ...] = ()
    pattern_stream: ChartPatternStream | None = None
    pattern_live_frames: tuple[PatternFrame, ...] = ()


def _cache_key(market: MarketDataService, identity: SeriesPageQuery, canonical_end: datetime,
               revision: str, studies: tuple[MarketChartStudyId, ...]) -> tuple:
    return (market.catalog.canonical_root, market.catalog.session.get_bind().url, identity.symbol,
            identity.series_kind, identity.contract, identity.frequency, canonical_end, revision, studies)


def _evidence(market: MarketDataService, identity: SeriesPageQuery,
              block: ChartStudyBlock, recent: tuple[OwnedChartBar, ...]) -> str:
    """Proof of the applicable active partition and metadata identities, without decoding a prefix."""
    first, last = min(block.rows[0].bar, recent[0].bar, key=lambda bar: bar.bar_end), block.rows[-1]
    key = DatasetKey(DatasetKind.CONTRACT, identity.symbol, last.contract, identity.frequency)
    partitions = market.catalog.partitions(key, first.bar_end - timedelta(microseconds=1), last.bar.bar_end)
    if not partitions:
        raise MarketDataError("MARKET_CHART_STUDY_ANCHOR_UNAVAILABLE")
    metadata = market.historical_metadata_evidence(
        symbol=identity.symbol, since=first.trading_day, through=last.bar.trading_day,
    )
    owner = (
        market.dominant_segment_for_day(identity.symbol, last.bar.trading_day)
        if identity.series_kind is SeriesKind.ACTUAL_DOMINANT else None
    )
    owner_anchor = None if owner is None else (owner.contract, owner.start_trading_day)
    identity_parts = (partitions, metadata, owner_anchor)
    return sha256(repr(identity_parts).encode()).hexdigest()


def retain_chart_study_seed(
    market: MarketDataService, identity: SeriesPageQuery, rows: tuple[OwnedChartBar, ...], revision: str,
    studies: tuple[MarketChartStudyId, ...], *, prefixes=None, peer_ranges: tuple[PeerRange, ...] = (),
    peer_proof: str = "",
) -> None:
    block = calculation_blocks(rows, prefixes)[-1]
    last = rows[-1]
    recent = []
    for row in reversed(block.rows[-WARM_PREFIX:]):
        if row.owner_segment != last.owner_segment or not row.quality_ok:
            break
        recent.append(row)
    prefix = tuple(reversed(recent)) or (last,)
    evidence = _evidence(market, identity, block, prefix) + peer_proof
    key = _cache_key(market, identity, last.bar.bar_end, revision, studies)
    with _LOCK:
        existing = _CACHE.get(key)
        if existing is None or existing.evidence != evidence:
            _CACHE[key] = ChartStudySeed(block, prefix, evidence, physical_ema=prefixes is not None,
                                         peer_ranges=peer_ranges)
        _CACHE.move_to_end(key)
        while len(_CACHE) > _MAX_SEEDS:
            _CACHE.popitem(last=False)


def read_chart_study_seed(
    market: MarketDataService, identity: SeriesPageQuery, canonical_end: datetime, revision: str,
    studies: tuple[MarketChartStudyId, ...],
) -> ChartStudySeed:
    key = _cache_key(market, identity, canonical_end, revision, studies)
    with _LOCK:
        seed = _CACHE.get(key)
        if seed is not None:
            _CACHE.move_to_end(key)
    if seed is None:
        raise MarketDataError("MARKET_CHART_STUDY_BASE_EXPIRED")
    if seed.evidence != _evidence(market, identity, seed.block, seed.recent) + peer_evidence(market, seed.peer_ranges):
        with _LOCK:
            _CACHE.pop(key, None)
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
    return seed


def _month(row: OwnedChartBar) -> tuple[int, int]:
    return row.bar.trading_day.year, row.bar.trading_day.month


def _open(
    series: BarSeries, requests: tuple[FeatureRequest, ...], *, as_of: datetime,
) -> tuple[IncrementalState, ...]:
    return tuple(open_incremental(series, request, as_of=as_of, mode="incremental", use="web")
                 for request in requests)


def _step(
    scope: SeriesPageQuery, current: _StudyState, row: OwnedChartBar, requests: tuple[FeatureRequest, ...],
    roll_prefix: tuple[OwnedChartBar, ...] = (),
) -> tuple[_StudyState, _ComputedRow]:
    previous = current.recent[-1]
    if (row.owner_segment != previous.owner_segment or _month(row) != current.month
            or not previous.quality_ok or not row.quality_ok):
        warm = (
            current.recent
            if row.owner_segment == previous.owner_segment and previous.quality_ok and row.quality_ok
            else roll_prefix if row.quality_ok and row.owner_segment != previous.owner_segment else ()
        )
        first = warm[0] if warm else row
        segment = block_segment_id(first, row.bar.trading_day)
        identity = SeriesIdentity(
            scope.symbol, row.contract, segment, scope.frequency.value, source_revision(warm),
        )
        prefix = BarSeries(identity, tuple(study_bar(item, segment) for item in warm))
        current = _StudyState(identity, _month(row), first.bar.bar_end, warm,
                              _open(prefix, requests, as_of=row.bar.bar_end))
    updates = tuple(advance(state, current.identity, study_bar(row, current.identity.segment_id))
                    for state in current.features)
    states, points = zip(*updates, strict=True)
    return (
        _StudyState(
            current.identity, current.month, current.anchor,
            (*current.recent, row)[-WARM_PREFIX:], states,
        ),
        _ComputedRow(row, current.identity.segment_id, current.anchor, points),
    )


def _segments(
    rows: tuple[_ComputedRow, ...], studies: tuple[MarketChartStudyId, ...],
) -> list[MarketChartStudySegmentOut]:
    result = []
    for segment, pool in groupby(rows, key=lambda item: item.segment):
        group = tuple(pool)
        first = group[0]
        features = []
        for index, study in enumerate(studies):
            definition = REGISTRY.definition(study)
            features.append(MarketChartStudyFeatureOut(
                study=study, formula_version=definition.formula_version, backend_version=definition.backend_version,
                parameters_hash=hash_parameters(definition.resolve(FeatureRequest(study))),
                points=[point_output(item.points[index]) for item in group],
            ))
        result.append(MarketChartStudySegmentOut(
            physical_contract=first.row.contract, segment_id=segment, calculation_anchor=first.anchor,
            bars=[bar_output(item.row.bar, "completed_live") for item in group],
            features=features,
        ))
    return result


def _owner_segment(scope: SeriesPageQuery, rank: DominantContractSegmentSummary) -> str:
    return f"contract:{rank.contract}" if scope.contract else f"{rank.contract}:{rank.start_trading_day}"


def verify_tail_reconciliation(
    market: MarketDataService, scope: SeriesPageQuery, display: MarketDisplaySnapshot,
    response: MarketChartStudyDisplayOut,
) -> None:
    latest = market.query_page(scope, mapping_cache={})
    if not latest.bars or latest.bars[-1].bar_end != response.as_of:
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
    segments = response.segments
    if not segments and not (response.patterns and response.patterns.events):
        return
    day = display.state.trading_day
    assert day is not None
    rank = market.dominant_segment_for_day(scope.symbol, day)
    if response.patterns and any(
        event.physical_contract != rank.contract or event.segment_id != _owner_segment(scope, rank)
        for event in response.patterns.events
    ):
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
    prefix = f"{ANCHOR_POLICY}:{_owner_segment(scope, rank)}:"
    if any(segment.physical_contract != rank.contract or not segment.segment_id.startswith(prefix)
           for segment in segments):
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")


def _verified_tail(
    market: MarketDataService, scope: SeriesPageQuery, display: MarketDisplaySnapshot, seed: ChartStudySeed,
    through: datetime | None,
):
    last = seed.block.rows[-1]
    state = display.state
    if state.canonical_end != last.bar.bar_end:
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
    if state.phase == "CLOSED" or through is None:
        return (), None
    day = state.trading_day
    if day is None or state.phase == "UNKNOWN":
        raise MarketDataError("MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE")
    if display.source == "none" or display.trading_day != day or display.contract is None:
        raise MarketDataError("MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE")

    rank = market.dominant_segment_for_day(scope.symbol, day)
    contract = rank.contract
    if (
        scope.contract is not None and scope.contract != contract
        or display.contract is not None and display.contract != contract
    ):
        raise MarketDataError("MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE")
    owner = _owner_segment(scope, rank)
    rolled = owner != last.owner_segment
    # A newly dominant contract still needs all intervening physical closes
    # between the prior Canonical cutoff and its first observed completion.
    since = rank.start_trading_day if rolled and not seed.physical_ema else last.bar.trading_day
    # A retained price-only tail cannot be used to bridge an unproven day.
    if day < since or day - since > timedelta(days=32):
        raise MarketDataError("MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE")

    bars = tuple(bar for bar in display.bars if bar.bar_end <= through)
    if len(bars) > _MAX_LIVE_BARS:
        raise MarketDataError("MARKET_CHART_STUDY_LIVE_GAP")
    expected = market.expected_contract_replay_endpoints(
        symbol=scope.symbol, contract=contract, frequency=scope.frequency, trading_day=day,
        cutoff=through, after=last.bar.bar_end, since=since,
    )
    completed_endpoints = tuple((bar.bar_end, bar.trading_day) for bar in bars)
    # Keep only the prefix before the first disagreement. A later observed Bar
    # cannot supply the missing input for EMA or any other anchored study.
    prefix_length = 0
    for scheduled, observed in zip(expected, completed_endpoints):
        if scheduled != observed or observed[1] < rank.start_trading_day:
            break
        prefix_length += 1
    prefix = tuple(OwnedChartBar(bar, contract, owner) for bar in bars[:prefix_length])
    if expected != completed_endpoints or not bars or bars[-1].bar_end != through:
        return prefix, "MARKET_CHART_STUDY_LIVE_GAP"
    return prefix, None


def _project_classic_pattern_tail(
    market: MarketDataService, scope: SeriesPageQuery, display: MarketDisplaySnapshot,
    seed: ChartStudySeed, *, canonical_end: datetime, revision: str, through: datetime | None,
    now: datetime, check_cancelled,
) -> MarketChartStudyDisplayOut:
    response = dict(**chart_scope(scope, canonical_end), source_revision=revision, unavailable_reason=None)
    try:
        rows, reason = _verified_tail(market, scope, display, seed, through)
    except MarketDataError as exc:
        if exc.code == "MARKET_CHART_STUDY_WINDOW_MISMATCH":
            raise
        reason = exc.code if exc.code.startswith("MARKET_CHART_STUDY_") else "MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE"
        return MarketChartStudyDisplayOut(**response, segments=[], tail_unavailable_reason=reason)
    if not rows:
        return MarketChartStudyDisplayOut(**response, segments=[], tail_unavailable_reason=reason)
    with _LOCK:
        common = min(len(rows), len(seed.pattern_live_rows))
        if rows[:common] != seed.pattern_live_rows[:common]:
            raise MarketDataError("MARKET_CHART_STUDY_LIVE_REVISION_CONFLICT")
        if seed.pattern_stream is None:
            stream = ChartPatternStream(scope, revision)
            for row in seed.block.rows:
                check_cancelled()
                stream.advance(row)
            seed.pattern_stream = stream
        if len(rows) > common:
            check_cancelled()
            new_frames = []
            for row in rows[common:]:
                # Time at which this process first proved the completed tail.
                new_frames.append(seed.pattern_stream.advance(row, available_at=now))
            seed.pattern_live_rows = rows
            seed.pattern_live_frames += tuple(new_frames)
        frames = seed.pattern_live_frames[:len(rows)]
    return MarketChartStudyDisplayOut(
        **response, segments=[], patterns=pattern_display(frames, "completed_live"),
        tail_unavailable_reason=reason,
    )


def check_roll_prefix(seed: ChartStudySeed, current: tuple[OwnedChartBar, ...]) -> None:
    with _LOCK:
        if seed.roll_prefix is not None and seed.roll_prefix != current:
            # The old dominant partition may be unchanged. Expire this exact
            # seed so refreshing the window cannot inherit its stale live state.
            for key, saved in tuple(_CACHE.items()):
                if saved is seed:
                    del _CACHE[key]
            raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
        seed.roll_prefix = current


def project_chart_study_tail(
    market: MarketDataService, scope: SeriesPageQuery, display: MarketDisplaySnapshot, seed: ChartStudySeed,
    *, canonical_end: datetime, revision: str, studies: tuple[MarketChartStudyId, ...],
    through: datetime | None, now: datetime, check_cancelled,
) -> MarketChartStudyDisplayOut:
    if studies == ("classic_patterns",):
        return _project_classic_pattern_tail(
            market, scope, display, seed, canonical_end=canonical_end, revision=revision, through=through,
            now=now, check_cancelled=check_cancelled,
        )
    response = dict(**chart_scope(scope, canonical_end), source_revision=revision, unavailable_reason=None)
    try:
        rows, reason = _verified_tail(market, scope, display, seed, through)
    except MarketDataError as exc:
        if exc.code == "MARKET_CHART_STUDY_WINDOW_MISMATCH":
            raise
        reason = exc.code if exc.code.startswith("MARKET_CHART_STUDY_") else "MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE"
        return MarketChartStudyDisplayOut(**response, segments=[],
                                          tail_unavailable_reason=reason)
    if not rows:
        return MarketChartStudyDisplayOut(**response, segments=[], tail_unavailable_reason=reason)

    requests = tuple(FeatureRequest(study) for study in studies)
    rolled = seed.physical_ema and rows[0].owner_segment != seed.block.rows[-1].owner_segment
    roll_prefix = ()
    if rolled:
        roll_prefix = physical_prefix(market, scope, rows, rows[0].bar.bar_end, check_cancelled,
                                      live_boundary=canonical_end)
        check_roll_prefix(seed, roll_prefix)
    with _LOCK:
        if seed.base is None:
            series = block_series(scope, seed.block)
            seed.base = _StudyState(
                series.identity, _month(seed.block.rows[-1]), seed.block.anchor, seed.recent,
                _open(series, requests, as_of=canonical_end),
            )
        observed = tuple(item.row for item in seed.live_rows)
        common = min(len(rows), len(observed))
        if rows[:common] != observed[:common]:
            raise MarketDataError("MARKET_CHART_STUDY_LIVE_REVISION_CONFLICT")
        current = seed.base
        if len(rows) >= len(observed) and seed.live is not None:
            current = seed.live
            computed = list(seed.live_rows)
        else:
            computed = []
        for row in rows[len(computed):]:
            check_cancelled()
            current, result = _step(scope, current, row, requests, roll_prefix)
            computed.append(result)
        finished = tuple(computed)
        if len(finished) > len(seed.live_rows):
            seed.live, seed.live_rows = current, finished

    return MarketChartStudyDisplayOut(
        **response, segments=_segments(finished, studies), tail_unavailable_reason=reason,
    )
