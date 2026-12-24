"""Display-only SuBing crosses on verified, completed chart rows."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from guiyi_quant.compute.owned import SUBING_THS_OBSERVATION_USE, subing_ths_state_step
from guiyi_quant.indicators.subing_macd import cross_point

from app.market_data.chart_indicators import ChartStudyBlock, OwnedChartBar
from app.market_data.domain import canonical_bar_source_sha256
from app.schemas.market import MarketSubingDisplayOut, MarketSubingEventOut, MarketSubingPeriodOut

PERIODS = ("15m", "30m", "60m", "1d")
VERSION = "subing_cross_volume_v1"


@dataclass(frozen=True, slots=True)
class Frame:
    row: OwnedChartBar
    dif: float | None
    dea: float | None
    cross: Literal["GOLDEN", "DEATH"] | None = None
    previous_volume: Decimal | None = None

    @property
    def end(self) -> datetime:
        return self.row.bar.bar_end


def _same_owner(a: OwnedChartBar, b: OwnedChartBar) -> bool:
    return a.contract == b.contract and a.owner_segment == b.owner_segment


def _owned_prefix(previous: OwnedChartBar, output: list[Frame]) -> bool:
    # The chart may warm a newly dominant contract with its pre-rank physical
    # closes. They seed the lines but cannot serve as the previous owned bar.
    if output:
        return output[-1].row == previous
    if previous.owner_segment == f"contract:{previous.contract}":
        return True
    contract, _, start = previous.owner_segment.partition(":")
    try:
        return contract == previous.contract and previous.bar.trading_day >= date.fromisoformat(start)
    except ValueError:
        return False


def frames(
    frequency: str, blocks: tuple[ChartStudyBlock, ...], *, check_cancelled=None, crosses: bool = True,
) -> tuple[Frame, ...]:
    """Warm each chart block independently. Emit its owned portion exactly once."""
    initial, step = subing_ths_state_step(frequency, use=SUBING_THS_OBSERVATION_USE)
    output: list[Frame] = []
    for block in blocks:
        state = initial()
        previous: Frame | None = None
        for index, row in enumerate(block.rows):
            if check_cancelled is not None and index % 64 == 0:
                check_cancelled()
            if previous is not None and not _same_owner(previous.row, row):
                state, previous = initial(), None
            if not row.quality_ok:
                state, previous = initial(), None
                if index >= block.output_start:
                    output.append(Frame(row, None, None))
                continue
            state, point = step(state, float(row.bar.close), bar_end=row.bar.bar_end.isoformat())
            cross = volume = None
            ready = point.ready and point.valid
            if crosses and previous is not None and (
                index > block.output_start or (index == block.output_start and _owned_prefix(previous.row, output))
            ):
                volume = previous.row.bar.volume
                if ready and previous.dif is not None and previous.dea is not None:
                    # Use the raw cross, including those suppressed by the original MA filter.
                    side = cross_point((previous.dif, previous.dea), point.dif, point.dea).cross
                    if side in ("GOLDEN", "DEATH"):
                        cross = side
            previous = Frame(row, point.dif if ready else None, point.dea if ready else None, cross, volume)
            if index >= block.output_start:
                output.append(previous)
    return tuple(output)


def _period(period, frequency, current, others):
    if period == frequency:
        match = current
    else:
        index = bisect_left(others, current.end, key=lambda frame: frame.end)
        match = others[index - 1] if index else None
    if match is None or not _same_owner(current.row, match.row):
        return MarketSubingPeriodOut(frequency=period, direction="UNKNOWN", bar_end=None)
    # Never jump over a warming or interrupted row to an older direction.
    direction = "UNKNOWN"
    if match.dif is not None and match.dea is not None:
        direction = "UP" if match.dif > match.dea else "DOWN" if match.dif < match.dea else "FLAT"
    return MarketSubingPeriodOut(frequency=period, direction=direction, bar_end=match.end)


def _action(frame: Frame, ema21: float | None) -> str:
    if ema21 is None:
        return "NEUTRAL"
    close, line = frame.row.bar.close, Decimal(str(ema21))
    if close > line:
        return "LONG" if frame.cross == "GOLDEN" else "REDUCE_LONG"
    if close < line:
        return "SHORT" if frame.cross == "DEATH" else "REDUCE_SHORT"
    return "NEUTRAL"


def _volume(current: Decimal, previous: Decimal | None) -> tuple[float | None, int | None]:
    if previous is None or previous <= 0:
        return None, None
    tier = 3 if current >= previous * 3 else 2 if current >= previous * 2 else int(current >= previous)
    return float(current / previous), tier


def build_display(
    frequency: str, current: tuple[Frame, ...], ema: dict[datetime, float | None],
    peers: dict[str, tuple[Frame, ...]], *, first: datetime,
    verified_through: dict[tuple[str, str], datetime] | None = None,
) -> MarketSubingDisplayOut:
    events = []
    for frame in current:
        if frame.end < first or frame.cross is None:
            continue
        periods = []
        for period in PERIODS:
            through = (verified_through or {}).get((period, frame.row.owner_segment))
            rows = () if through is not None and frame.end > through else peers.get(period, ())
            periods.append(_period(period, frequency, frame, rows))
        target = "UP" if frame.cross == "GOLDEN" else "DOWN"
        ratio, tier = _volume(frame.row.bar.volume, frame.previous_volume)
        line = ema.get(frame.end)
        events.append(MarketSubingEventOut(
            bar_end=frame.end, physical_contract=frame.row.contract, segment_id=frame.row.owner_segment,
            trading_day=frame.row.bar.trading_day, open=frame.row.bar.open, high=frame.row.bar.high,
            low=frame.row.bar.low, close=frame.row.bar.close,
            source_bar_sha256=canonical_bar_source_sha256(frame.row.bar), cross=frame.cross,
            action=_action(frame, line), volume=frame.row.bar.volume, previous_volume=frame.previous_volume,
            volume_ratio=ratio, volume_tier=tier, ema21=line, dif=frame.dif, dea=frame.dea,
            same_count=sum(item.direction == target for item in periods), periods=periods,
        ))
    status = "UNKNOWN"
    if current and current[-1].end >= first and current[-1].row.quality_ok:
        status = "READY" if current[-1].dea is not None else "WARMING"
    return MarketSubingDisplayOut(formula_version=VERSION, status=status, events=events)
