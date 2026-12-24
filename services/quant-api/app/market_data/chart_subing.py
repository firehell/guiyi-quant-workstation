"""Free-chart projection. Keep physical warm-up, rank ownership and completion separate."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import groupby

from app.market_data.chart_ema import physical_prefix
from app.market_data.chart_indicators import ChartStudyBlock, OwnedChartBar, calculation_blocks, source_revision
from app.market_data.chart_study_live import ChartStudySeed, PeerRange, peer_evidence
from app.market_data.chart_subing_factors import PERIODS, VERSION, Frame, build_display, frames
from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind, SeriesKind, SeriesPageQuery
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.market_read_service import MarketReadWindowError
from app.schemas.market import MarketChartStudyDisplayOut

STUDIES = ("subing_cross_volume",)


@dataclass(frozen=True, slots=True)
class PeerWindow:
    blocks: tuple[ChartStudyBlock, ...]
    through: datetime


PeerBlocks = dict[tuple[str, str], PeerWindow]


def _read_period(
    market: MarketDataService, scope: SeriesPageQuery, period: BarFrequency, targets: tuple[Frame, ...],
    since: date, check, *, reader, now: datetime | None,
) -> tuple[ChartStudyBlock, ...]:
    """Prove the last strictly prior endpoint, including overnight and short sessions."""
    owner, last = targets[0].row, targets[-1]
    day = last.row.bar.trading_day
    expected = market.expected_contract_replay_endpoints(
        symbol=scope.symbol, contract=owner.contract, frequency=period, trading_day=day,
        cutoff=last.end - timedelta(microseconds=1), since=since,
    )
    if not expected:
        return ()
    query = SeriesPageQuery(scope.series_kind, scope.symbol, period, limit=1, contract=scope.contract)
    split = len(expected)
    if reader is not None:
        while split and expected[split - 1][1] == day:
            split -= 1
    bars = []
    for start in range(0, split, 2000):
        check()
        chunk = expected[start:min(start + 2000, split)]
        page = market.query_page_inclusive(SeriesPageQuery(
            SeriesKind.CONTRACT, scope.symbol, period, chunk[-1][0], len(chunk), owner.contract,
        ))
        bars.extend(page.bars)
    if split < len(expected):
        check()
        boundary = expected[split - 1][0] if split else None
        display = reader.display_snapshot(query, boundary, now)
        if (display.source != "realtime" or display.state.phase in ("UNKNOWN", "CLOSED")
                or display.trading_day != day or display.state.trading_day != day
                or display.contract != owner.contract or display.state.frequency != period.value):
            raise MarketDataError("MARKET_CHART_STUDY_LIVE_GAP")
        bars.extend(bar for bar in display.bars if bar.bar_end < last.end)
    if tuple((bar.bar_end, bar.trading_day) for bar in bars) != expected:
        raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
    # Prior physical closes can warm a new rank-1 segment, never cast a vote.
    start_day = None if scope.contract else date.fromisoformat(owner.owner_segment.split(":", 1)[1])
    rows = tuple(OwnedChartBar(bar, owner.contract, owner.owner_segment) for bar in bars)
    owned = tuple(row for row in rows if start_day is None or row.bar.trading_day >= start_day)
    if not owned:
        return ()
    prefix = physical_prefix(market, query, rows, owned[0].bar.bar_end, check)
    warm = prefix + rows[:len(rows) - len(owned)]
    for i in range(len(warm) - 1, -1, -1):
        if not warm[i].quality_ok:
            warm = warm[i + 1:]
            break
    return calculation_blocks(owned, {owner.owner_segment: warm})


def read_peers(
    market: MarketDataService, scope: SeriesPageQuery, current: tuple[Frame, ...], first: datetime, check,
    *, reader=None, now: datetime | None = None,
) -> PeerBlocks:
    events = (f for f in current if f.cross and f.end >= first)
    peers: PeerBlocks = {}
    for owner, group in groupby(events, key=lambda frame: frame.row.owner_segment):
        targets = tuple(group)
        try:
            since = market.previous_trading_day(scope.symbol, targets[0].row.bar.trading_day)
        except MarketDataError:
            continue
        for period in PERIODS:
            if period == scope.frequency.value:
                continue
            # Try the whole span once. If coverage breaks, find the longest
            # provable prefix. Never reuse its last vote past that boundary.
            low, high = 0, len(targets)
            count = high
            while low < high:
                check()
                try:
                    blocks = _read_period(market, scope, BarFrequency(period), targets[:count],
                                          since, check, reader=reader, now=now)
                except (MarketDataError, MarketReadWindowError):
                    high = count - 1
                else:
                    low = count
                    if blocks:
                        peers[period, owner] = PeerWindow(blocks, targets[count - 1].end)
                count = (low + high + 1) // 2
    return peers


def peer_ranges(scope: SeriesPageQuery, peers: PeerBlocks) -> tuple[PeerRange, ...]:
    ranges = []
    for (period, _), window in peers.items():
        first = window.blocks[0].rows[0]
        last = window.blocks[-1].rows[-1]
        key = DatasetKey(DatasetKind.CONTRACT, scope.symbol, first.contract, BarFrequency(period))
        ranges.append(PeerRange(key, first.bar.bar_end, last.bar.bar_end,
                                first.bar.trading_day, last.bar.trading_day))
    return tuple(ranges)


def revision_with_peers(base: str, peers: PeerBlocks) -> str:
    digest = sha256((VERSION + base).encode())
    for (period, _), window in peers.items():
        digest.update(f"{period}:{window.through.isoformat()}".encode())
        for block in window.blocks:
            digest.update(f"{block.output_start}:{source_revision(block.rows)}".encode())
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class History:
    current: tuple[Frame, ...]
    peers: PeerBlocks
    ranges: tuple[PeerRange, ...]
    proof: str
    primary_revision: str
    revision: str

    def verify(self, market: MarketDataService, primary_revision: str):
        if primary_revision != self.primary_revision or peer_evidence(market, self.ranges) != self.proof:
            raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")


def history(market: MarketDataService, scope: SeriesPageQuery, rows, prefixes, first, revision, check) -> History:
    current = frames(scope.frequency.value, calculation_blocks(rows, prefixes), check_cancelled=check)
    peers = read_peers(market, scope, current, first, check)
    ranges = peer_ranges(scope, peers)
    return History(current, peers, ranges, peer_evidence(market, ranges), revision, revision_with_peers(revision, peers))


def live_frames(scope: SeriesPageQuery, seed: ChartStudySeed, response: MarketChartStudyDisplayOut, check):
    size = sum(len(segment.bars) for segment in response.segments)
    if not size:
        return ()
    live = tuple(item.row for item in seed.live_rows[:size])
    if live[0].owner_segment != seed.block.rows[-1].owner_segment:
        blocks = calculation_blocks(live, {live[0].owner_segment: seed.roll_prefix or ()})
    else:
        blocks = calculation_blocks(seed.block.rows + live)
    return frames(scope.frequency.value, blocks, check_cancelled=check)[-size:]


def attach_display(
    response: MarketChartStudyDisplayOut, current: tuple[Frame, ...], peers: PeerBlocks,
    first: datetime, check,
) -> MarketChartStudyDisplayOut:
    # The free chart's actual EMA21 projection is the only authority for side.
    ema = {
        bar.bar_end: point.values["value"] if point.status == "READY" and point.values else None
        for segment in response.segments
        for bar, point in zip(segment.bars, segment.features[0].points, strict=True)
    }
    directions: dict[str, tuple[Frame, ...]] = {}
    for (period, _), window in peers.items():
        directions[period] = directions.get(period, ()) + frames(
            period, window.blocks, crosses=False, check_cancelled=check,
        )
    response.subing_cross_volume = build_display(
        response.frequency, current, ema, directions, first=first,
        verified_through={key: window.through for key, window in peers.items()},
    )
    for segment in response.segments:
        for bar in segment.bars:
            if bar.source == "completed_live":
                response.subing_cross_volume.live_bars.append(bar)
            else:
                response.subing_cross_volume.bar_hashes.append(bar.source_bar_sha256)
    response.segments = []
    return response
