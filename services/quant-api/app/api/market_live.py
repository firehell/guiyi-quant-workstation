"""Market Web 的状态与实时 WebSocket 路由。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import partial
import json
from threading import BoundedSemaphore

import anyio
from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.market_data.composition import (
    build_market_read_service,
    open_market_home_live_service,
    open_market_read_service,
)
from app.market_data.domain import (
    BarFrequency,
    CanonicalBar,
    ContractError,
    SeriesKind,
    SeriesPageQuery,
    normalize_contract_for_symbol,
    parse_rfc3339_instant,
)
from app.market_data.live_market import LIVE_STATE_CHANNEL, LiveBarObservation, live_bar_channel
from app.market_data.market_home_live import MarketHomeLiveItem, MarketHomeLiveService, MarketHomeLiveSnapshot
from app.market_data.market_read_service import (
    MarketDisplaySnapshot,
    MarketReadService,
    MarketReadState,
    MarketRetainedTail,
)
from app.market_data.operational_universe import load_operational_products
from app.market_data.product_retirement import ProductRetiredError, assert_not_retired
from app.redis_connections import get_async_redis_connection
from redis.asyncio import Redis as AsyncRedis
from app.schemas.market import MarketProgressResponse, MarketReadStateResponse
from app.schemas.market_home_live import (
    MarketHomeLiveItemResponse,
    MarketHomeLiveQuoteFrame,
    MarketHomeLiveResetFrame,
    MarketHomeLiveSnapshotFrame,
    MarketHomeLiveUnavailableFrame,
)


router = APIRouter(prefix="/api/v1/market", tags=["market"])
# Admission precedes submit: no unbounded executor queue, including cancellation.
_READ_SLOTS = BoundedSemaphore(4)
_READ_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="market-ws-read")
_MARKET_DETAIL_REFRESH_SECONDS = 5.0
_HOME_LIVE_STATUS_REFRESH_SECONDS = 5.0
_HOME_LIVE_AUTHORITY_REFRESH_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class MarketDisplayRuntime:
    """Explicit display composition for an isolated app and its transient sources."""

    open_reader: Callable[[], AbstractContextManager[MarketReadService]]
    socket_redis_factory: Callable[[], AsyncRedis]
    open_home_reader: Callable[[], AbstractContextManager[MarketHomeLiveService]] | None = None
    verify_socket_binding: Callable[[AsyncRedis], Awaitable[None]] | None = None


def _display_runtime(connection: Request | WebSocket) -> MarketDisplayRuntime | None:
    app = getattr(connection, "app", None)
    runtime = getattr(getattr(app, "state", None), "market_display_runtime", None)
    if runtime is not None and not isinstance(runtime, MarketDisplayRuntime):
        raise TypeError("MARKET_DISPLAY_RUNTIME_INVALID")
    return runtime


def _request_reader(request: Request, session: Session) -> AbstractContextManager[MarketReadService]:
    runtime = _display_runtime(request)
    return runtime.open_reader() if runtime is not None else nullcontext(build_market_read_service(session))


def require_market_product(symbol: str) -> None:
    try:
        assert_not_retired(symbol)
    except ProductRetiredError as exc:
        raise HTTPException(status_code=410, detail={"code": exc.code}) from None


@router.get("/state", response_model=MarketReadStateResponse, dependencies=[Depends(require_market_product)])
def market_state(
    request: Request,
    series_kind: str = Query(...),
    symbol: str = Query(...),
    frequency: str = Query(...),
    contract: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> MarketReadStateResponse:
    """读取图表状态；Live Redis 不可用时由 read service 降级为 historical-only。"""
    try:
        identity = _identity(series_kind, symbol, frequency, contract)
        with _request_reader(request, session) as reader:
            state = reader.state(identity, datetime.now(UTC))
    except ContractError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "facts": dict(exc.facts)}) from exc
    return _state_response(state)


@router.get("/chart-progress", response_model=MarketProgressResponse, dependencies=[Depends(require_market_product)])
def market_chart_progress(
    request: Request,
    series_kind: str = Query(...),
    symbol: str = Query(...),
    frequency: str = Query(...),
    contract: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> MarketProgressResponse:
    try:
        identity = _identity(series_kind, symbol, frequency, contract)
        with _request_reader(request, session) as reader:
            progress = reader.chart_progress(identity, datetime.now(UTC))
    except ContractError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "facts": dict(exc.facts)}) from exc
    return MarketProgressResponse(**progress)


@router.websocket("/ws")
async def market_websocket(websocket: WebSocket) -> None:
    """先订阅 Pub/Sub、再读快照，杜绝 REST 到 WebSocket 的 Live bar 空窗。"""
    try:
        identity = _identity(
            websocket.query_params.get("series_kind", ""),
            websocket.query_params.get("symbol", ""),
            websocket.query_params.get("frequency", ""),
            websocket.query_params.get("contract"),
        )
        after = _after(websocket.query_params.get("after"))
    except ProductRetiredError as exc:
        await websocket.close(code=1008, reason=exc.code)
        return
    except ContractError:
        await websocket.close(code=1008, reason="MARKET_DATA_CONTRACT_INVALID")
        return

    runtime = _display_runtime(websocket)
    redis = runtime.socket_redis_factory() if runtime is not None else get_async_redis_connection()
    pubsub = redis.pubsub()
    channels = (live_bar_channel(identity.symbol, identity.frequency), LIVE_STATE_CHANNEL)
    try:
        if runtime is not None and runtime.verify_socket_binding is not None:
            await runtime.verify_socket_binding(redis)
        await pubsub.subscribe(*channels)
        display = await _read_detail_display(identity, after, after, runtime)
        initial_state = display.state
        await websocket.accept()
        await _send_state(websocket, initial_state)

        cutoff = _later(after, initial_state.canonical_end)
        snapshot = _newer_bars(
            display.bars,
            canonical_end=initial_state.canonical_end,
            after=cutoff,
        )
        await websocket.send_json(
            {
                "type": "snapshot",
                "source": display.source,
                "trading_day": (
                    None
                    if display.trading_day is None
                    else display.trading_day.isoformat()
                ),
                "contract": display.contract,
                "bars": [_bar_response(bar) for bar in snapshot],
            }
        )
        extras = _DisplayExtras(recovery_revision=display.recovery_revision)
        await extras.send(websocket, display)
        last_sent = snapshot[-1].bar_end if snapshot else cutoff
        current_state = initial_state
        current_authority = _detail_display_authority(display)
        loop = asyncio.get_running_loop()
        last_refresh = loop.time()

        while True:
            if runtime is not None and runtime.verify_socket_binding is not None:
                await runtime.verify_socket_binding(redis)
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            now_tick = loop.time()
            if now_tick - last_refresh >= _MARKET_DETAIL_REFRESH_SECONDS:
                current_state, current_authority, last_sent = await _refresh_detail_display(
                    websocket,
                    identity,
                    after=after,
                    last_sent=last_sent,
                    current_state=current_state,
                    current_authority=current_authority,
                    runtime=runtime,
                    extras=extras,
                )
                last_refresh = now_tick
            if message is None:
                if await _client_disconnected(websocket):
                    break
                await asyncio.sleep(0.01)
                continue
            channel = _text(message.get("channel"))
            if channel == LIVE_STATE_CHANNEL:
                current_state, current_authority, last_sent = await _refresh_detail_display(
                    websocket,
                    identity,
                    after=after,
                    last_sent=last_sent,
                    current_state=current_state,
                    current_authority=current_authority,
                    runtime=runtime,
                    extras=extras,
                    force_state=True,
                )
                last_refresh = now_tick
                continue
            if channel != channels[0]:
                continue
            observation = _bar_observation_from_message(
                message.get("data"),
                symbol=identity.symbol,
            )
            if not current_state.live_eligible or not current_state.live_available:
                continue
            if (
                observation is None
                or observation.contract != current_authority[1]
                or observation.bar.trading_day != current_authority[0]
            ):
                continue
            bar = observation.bar
            if current_state.canonical_end is not None and bar.bar_end <= current_state.canonical_end:
                continue
            if last_sent is not None and bar.bar_end <= last_sent:
                continue
            await websocket.send_json({"type": "bar", "bar": _bar_response(bar)})
            last_sent = bar.bar_end
    except Exception:  # noqa: BLE001 - Redis/WebSocket transport failures have no historical fallback here
        if websocket.client_state.name != "DISCONNECTED":
            await websocket.close(code=1013, reason="LIVE_UNAVAILABLE")
    finally:
        with anyio.CancelScope(shield=True):
            try:
                await pubsub.unsubscribe(*channels)
            finally:
                try:
                    await pubsub.aclose()
                finally:
                    await redis.aclose()


@router.websocket("/research/home-live/ws")
async def market_home_live_websocket(websocket: WebSocket) -> None:
    """Stream all operational completed-minute quotes through one fixed subscription."""

    redis = None
    pubsub = None
    channels: tuple[str, ...] = ()
    accepted = False
    try:
        if websocket.query_params:
            await websocket.close(code=1008, reason="MARKET_HOME_LIVE_SCOPE_FIXED")
            return
        runtime = _display_runtime(websocket)
        if runtime is None:
            read_snapshot = _read_home_live_snapshot
            read_item = _read_home_live_item
            redis_factory = get_async_redis_connection
        else:
            if runtime.open_home_reader is None:
                raise RuntimeError("MARKET_HOME_LIVE_ISOLATED_READER_REQUIRED")
            read_snapshot = partial(_read_home_live_snapshot, opener=runtime.open_home_reader)
            read_item = partial(_read_home_live_item, opener=runtime.open_home_reader)
            redis_factory = runtime.socket_redis_factory
        products = load_operational_products()
        channels = tuple(live_bar_channel(symbol, BarFrequency.M1) for symbol in products) + (
            LIVE_STATE_CHANNEL,
        )
        redis = redis_factory()
        pubsub = redis.pubsub()
        if runtime is not None and runtime.verify_socket_binding is not None:
            await runtime.verify_socket_binding(redis)
        await pubsub.subscribe(*channels)
        snapshot = await read_snapshot()
        current = {item.symbol: item for item in snapshot.items}
        await websocket.accept()
        accepted = True
        await websocket.send_json(
            MarketHomeLiveSnapshotFrame(
                observed_at=_instant(snapshot.observed_at),
                items=[_home_item_response(item) for item in snapshot.items],
            ).model_dump(mode="json")
        )
        status_signature = await _home_live_status_signature(redis)
        loop = asyncio.get_running_loop()
        last_status_check = loop.time()
        last_authority_check = loop.time()

        while True:
            if runtime is not None and runtime.verify_socket_binding is not None:
                await runtime.verify_socket_binding(redis)
            message = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=1.0,
            )
            now_tick = loop.time()
            if now_tick - last_status_check >= _HOME_LIVE_STATUS_REFRESH_SECONDS:
                next_signature = await _home_live_status_signature(redis)
                if next_signature != status_signature:
                    snapshot, current = await _refresh_home_live(
                        websocket,
                        snapshot,
                        current,
                        read_snapshot=read_snapshot,
                    )
                status_signature = next_signature
                last_status_check = now_tick
            if now_tick - last_authority_check >= _HOME_LIVE_AUTHORITY_REFRESH_SECONDS:
                snapshot, current = await _refresh_home_live(
                    websocket,
                    snapshot,
                    current,
                    read_snapshot=read_snapshot,
                )
                last_authority_check = now_tick
            if message is None:
                if await _client_disconnected(websocket):
                    break
                await asyncio.sleep(0.01)
                continue

            channel = _text(message.get("channel"))
            if channel == LIVE_STATE_CHANNEL:
                snapshot, current = await _refresh_home_live(
                    websocket,
                    snapshot,
                    current,
                    force=True,
                    read_snapshot=read_snapshot,
                )
                status_signature = await _home_live_status_signature(redis)
                last_status_check = now_tick
                last_authority_check = now_tick
                continue
            if not channel.startswith("live:bar:") or not channel.endswith(":1m"):
                continue
            symbol = channel.removeprefix("live:bar:").removesuffix(":1m")
            old_item = current.get(symbol)
            if old_item is None:
                continue
            item = await read_item(symbol, old_item)
            if item == old_item:
                continue
            if _home_item_authority(item) != _home_item_authority(old_item):
                current[symbol] = item
                snapshot = MarketHomeLiveSnapshot(_home_live_now(), tuple(current.values()))
                await websocket.send_json(
                    MarketHomeLiveResetFrame(
                        observed_at=_instant(snapshot.observed_at),
                        items=[_home_item_response(value) for value in current.values()],
                    ).model_dump(mode="json")
                )
            elif (
                item.bar_end is None
                or old_item.bar_end is None
                or item.bar_end >= old_item.bar_end
            ):
                current[symbol] = item
                if _home_item_response(item) == _home_item_response(old_item):
                    continue
                await websocket.send_json(
                    MarketHomeLiveQuoteFrame(
                        observed_at=_instant(_home_live_now()),
                        item=_home_item_response(item),
                    ).model_dump(mode="json")
                )
    except Exception:  # noqa: BLE001 - transport/read failures have one typed WS boundary
        try:
            if not accepted:
                await websocket.accept()
                accepted = True
            if websocket.client_state.name != "DISCONNECTED":
                await websocket.send_json(
                    MarketHomeLiveUnavailableFrame(
                        observed_at=_instant(_home_live_now())
                    ).model_dump(mode="json")
                )
                await websocket.close(code=1013, reason="MARKET_HOME_LIVE_UNAVAILABLE")
        except Exception:  # noqa: BLE001 - peer may already be gone
            pass
    finally:
        with anyio.CancelScope(shield=True):
            try:
                if pubsub is not None:
                    try:
                        if channels:
                            await pubsub.unsubscribe(*channels)
                    finally:
                        await pubsub.aclose()
            finally:
                if redis is not None:
                    await redis.aclose()


async def _read_on_worker[T](read: Callable[[], T]) -> T:
    """Keep admission until the actual worker exits, even if its caller cancels."""
    if not _READ_SLOTS.acquire(blocking=False):
        raise RuntimeError("MARKET_READ_BUSY")
    try:
        future = _READ_EXECUTOR.submit(read)
    except BaseException:
        _READ_SLOTS.release()
        raise
    future.add_done_callback(lambda _: _READ_SLOTS.release())
    return await asyncio.wrap_future(future)


async def _read_in_worker[T](
    operation: Callable[[MarketReadService], T], *,
    opener: Callable[[], AbstractContextManager[MarketReadService]] | None = None,
) -> T:
    def read() -> T:
        with (opener or open_market_read_service)() as service:
            return operation(service)

    return await _read_on_worker(read)


async def _read_home_live_snapshot(
    previous: MarketHomeLiveSnapshot | None = None, *,
    opener: Callable[[], AbstractContextManager[MarketHomeLiveService]] | None = None,
) -> MarketHomeLiveSnapshot:
    def read() -> MarketHomeLiveSnapshot:
        with (opener or open_market_home_live_service)() as service:
            return service.snapshot(_home_live_now(), previous=previous)

    return await _read_on_worker(read)


async def _read_home_live_item(
    symbol: str, previous: MarketHomeLiveItem, *,
    opener: Callable[[], AbstractContextManager[MarketHomeLiveService]] | None = None,
) -> MarketHomeLiveItem:
    def read() -> MarketHomeLiveItem:
        with (opener or open_market_home_live_service)() as service:
            return service.refresh_item(symbol, _home_live_now(), previous=previous)

    return await _read_on_worker(read)


async def _refresh_home_live(
    websocket: WebSocket,
    previous: MarketHomeLiveSnapshot,
    current: dict[str, MarketHomeLiveItem],
    *,
    force: bool = False,
    read_snapshot: Callable[[MarketHomeLiveSnapshot | None], Awaitable[MarketHomeLiveSnapshot]],
) -> tuple[MarketHomeLiveSnapshot, dict[str, MarketHomeLiveItem]]:
    refreshed = await read_snapshot(None if force else previous)
    refreshed_items = {item.symbol: item for item in refreshed.items}
    if _home_snapshot_authority(refreshed_items) != _home_snapshot_authority(current):
        await websocket.send_json(
            MarketHomeLiveResetFrame(
                observed_at=_instant(refreshed.observed_at),
                items=[_home_item_response(item) for item in refreshed.items],
            ).model_dump(mode="json")
        )
    else:
        for item in refreshed.items:
            old_item = current[item.symbol]
            if _home_item_response(item) == _home_item_response(old_item):
                continue
            await websocket.send_json(
                MarketHomeLiveQuoteFrame(
                    observed_at=_instant(refreshed.observed_at),
                    item=_home_item_response(item),
                ).model_dump(mode="json")
            )
    return refreshed, refreshed_items


async def _home_live_status_signature(redis: object) -> tuple[object, ...]:
    try:
        raw = await redis.get("live:heartbeat")  # type: ignore[attr-defined]
        payload = json.loads(_text(raw))
        if not isinstance(payload, dict):
            raise ValueError("heartbeat")
        phase_counts = payload.get("phase_counts")
        return (
            payload.get("available"),
            payload.get("operational_count"),
            payload.get("subscribed_count"),
            tuple(sorted(phase_counts.items())) if isinstance(phase_counts, dict) else None,
        )
    except Exception:  # noqa: BLE001 - invalid/absent status triggers bounded refresh
        return ("unavailable",)


def _home_item_authority(item: MarketHomeLiveItem) -> tuple[object, ...]:
    return (
        item.physical_contract,
        item.trading_day,
    )


def _detail_display_authority(
    snapshot: MarketDisplaySnapshot,
) -> tuple[date | None, str | None]:
    if snapshot.source == "none":
        return (None, None)
    state = snapshot.state
    return (
        snapshot.trading_day or state.trading_day,
        snapshot.contract or state.live_contract,
    )


def _home_snapshot_authority(
    items: dict[str, MarketHomeLiveItem],
) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (symbol, *_home_item_authority(item)) for symbol, item in items.items()
    )


def _home_item_response(item: MarketHomeLiveItem) -> MarketHomeLiveItemResponse:
    return MarketHomeLiveItemResponse(
        symbol=item.symbol,
        physical_contract=item.physical_contract,
        trading_day=None if item.trading_day is None else item.trading_day.isoformat(),
        bar_end=None if item.bar_end is None else _instant(item.bar_end),
        price=None if item.price is None else str(item.price),
        previous_close=(
            None if item.previous_close is None else str(item.previous_close)
        ),
        price_change=None if item.price_change is None else str(item.price_change),
        source=item.source,
        availability=item.availability,
        phase=item.phase,
        reason=item.reason,
    )


def _home_live_now() -> datetime:
    return datetime.now(UTC)


def _instant(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _identity(
    series_kind: str,
    symbol: str,
    frequency: str,
    contract: str | None,
) -> SeriesPageQuery:
    identity = SeriesPageQuery(
        series_kind=cast(SeriesKind, series_kind),
        symbol=symbol,
        contract=contract,
        frequency=cast(BarFrequency, frequency),
        limit=1,
    )
    assert_not_retired(identity.symbol)
    return identity


def _state_response(state: MarketReadState) -> MarketReadStateResponse:
    return MarketReadStateResponse(
        symbol=state.symbol,
        series_kind=state.series_kind,
        frequency=state.frequency,
        operational=state.operational,
        phase=state.phase,
        trading_day=state.trading_day,
        live_eligible=state.live_eligible,
        live_available=state.live_available,
        live_contract=state.live_contract,
        canonical_end=state.canonical_end,
        after_market=dict(state.after_market),
        status_stream=state.status_stream,
        canonical_revision=state.canonical_revision,
        canonical_trading_day=state.canonical_trading_day,
        canonical_contract=state.canonical_contract,
    )


async def _send_state(websocket: WebSocket, state: MarketReadState) -> None:
    await websocket.send_json({"type": "state", "state": _state_response(state).model_dump(mode="json")})


async def _read_detail_display(
    identity: SeriesPageQuery, after: datetime | None, retained_after: datetime | None,
    runtime: MarketDisplayRuntime | None,
) -> MarketDisplaySnapshot:
    if runtime is None:
        return await _read_in_worker(lambda service: service.display_snapshot(identity, after, datetime.now(UTC)))
    return await _read_in_worker(
        lambda service: service.display_snapshot(identity, after, datetime.now(UTC), retained_after=retained_after),
        opener=runtime.open_reader,
    )


@dataclass(slots=True)
class _DisplayExtras:
    retained: MarketRetainedTail | None = None
    recovery_revision: int | None = None

    async def send(
        self, websocket: WebSocket, snapshot: MarketDisplaySnapshot, *, force: bool = False,
    ) -> None:
        retained = snapshot.retained
        if force or retained != self.retained:
            await websocket.send_json({
                "type": "retained",
                "trading_day": retained.trading_day.isoformat() if retained else None,
                "contract": retained.contract if retained else None,
                "bars": [_bar_response(bar) for bar in retained.bars] if retained else [],
            })
            self.retained = retained


async def _refresh_detail_display(
    websocket: WebSocket,
    identity: SeriesPageQuery,
    *,
    after: datetime | None,
    last_sent: datetime | None,
    current_state: MarketReadState,
    current_authority: tuple[date | None, str | None],
    runtime: MarketDisplayRuntime | None,
    extras: _DisplayExtras,
    force_state: bool = False,
) -> tuple[MarketReadState, tuple[date | None, str | None], datetime | None]:
    refreshed = await _read_detail_display(identity, last_sent, after, runtime)
    next_state = refreshed.state
    next_authority = _detail_display_authority(refreshed)
    reset = next_authority != current_authority
    gap_filled = False
    revision = refreshed.recovery_revision
    if not reset and revision is not None and revision != extras.recovery_revision:
        replacement = await _read_detail_display(identity, after, after, runtime)
        if (_detail_display_authority(replacement) == next_authority
                and replacement.recovery_revision is not None
                and replacement.recovery_revision >= revision):
            refreshed = replacement
            next_state = replacement.state
            extras.recovery_revision = replacement.recovery_revision
            gap_filled = True
    state_sent = False
    if reset:
        extras.recovery_revision = revision
        # Give the browser the verified Canonical edge before retiring the same closed tail.
        archive_covers_tail = (
            next_authority == (None, None)
            and current_authority[0] is not None and current_authority[1] is not None
            and current_authority[0] == next_state.trading_day == next_state.canonical_trading_day
            and current_authority[1] == next_state.canonical_contract
            and next_state.phase == "CLOSED"
            and last_sent is not None and next_state.canonical_end is not None
            and last_sent <= next_state.canonical_end
        )
        if archive_covers_tail:
            await _send_state(websocket, next_state)
            state_sent = True
        await websocket.send_json(
            {
                "type": "reset",
                "trading_day": (
                    None if next_authority[0] is None else next_authority[0].isoformat()
                ),
                "contract": next_authority[1],
            }
        )
        last_sent = _later(after, next_state.canonical_end)
    if not state_sent and (force_state or next_state != current_state):
        await _send_state(websocket, next_state)
    await extras.send(websocket, refreshed, force=reset and next_state.status_stream)
    refreshed_bars = _newer_bars(
        refreshed.bars,
        canonical_end=next_state.canonical_end,
        after=after if gap_filled else last_sent,
    )
    if (gap_filled or refreshed.source == "post_close") and refreshed_bars:
        await websocket.send_json(
            {
                "type": "snapshot",
                "source": refreshed.source,
                "trading_day": (
                    None if refreshed.trading_day is None else refreshed.trading_day.isoformat()
                ),
                "contract": refreshed.contract,
                "bars": [_bar_response(bar) for bar in refreshed_bars],
            }
        )
        return next_state, next_authority, _later(last_sent, refreshed_bars[-1].bar_end)
    for bar in refreshed_bars:
        await websocket.send_json({"type": "bar", "bar": _bar_response(bar)})
        last_sent = bar.bar_end
    return next_state, next_authority, last_sent


async def _client_disconnected(websocket: WebSocket) -> bool:
    """在 Pub/Sub 空轮询时探测客户端断连，避免遗留每连接的 Redis subscription。"""
    try:
        message = await asyncio.wait_for(websocket.receive(), timeout=0.01)
    except TimeoutError:
        return False
    return message.get("type") == "websocket.disconnect"


def _bar_response(bar: CanonicalBar) -> dict[str, object]:
    return {
        "bar_end": bar.bar_end.isoformat().replace("+00:00", "Z"),
        "trading_day": bar.trading_day.isoformat(),
        "open": str(bar.open),
        "high": str(bar.high),
        "low": str(bar.low),
        "close": str(bar.close),
        "volume": str(bar.volume),
        "turnover": None if bar.turnover is None else str(bar.turnover),
        "open_interest": None if bar.open_interest is None else str(bar.open_interest),
    }


def _after(value: str | None) -> datetime | None:
    if value is None:
        return None
    return parse_rfc3339_instant(value, field="after")


def _later(first: datetime | None, second: datetime | None) -> datetime | None:
    if first is None:
        return second
    if second is None:
        return first
    return max(first, second)


def _newer_bars(
    bars: tuple[CanonicalBar, ...],
    *,
    canonical_end: datetime | None,
    after: datetime | None,
) -> tuple[CanonicalBar, ...]:
    deduped = {
        bar.bar_end: bar
        for bar in bars
        if (canonical_end is None or bar.bar_end > canonical_end)
        and (after is None or bar.bar_end > after)
    }
    return tuple(deduped[key] for key in sorted(deduped))


def _bar_observation_from_message(
    value: object,
    *,
    symbol: str,
) -> LiveBarObservation | None:
    try:
        payload = json.loads(_text(value))
        if not isinstance(payload, dict):
            return None
        raw_contract = payload.get("contract")
        contract = normalize_contract_for_symbol(symbol, raw_contract)
        if not isinstance(raw_contract, str) or contract is None or raw_contract != contract:
            return None
        bar = CanonicalBar(
            bar_end=datetime.fromisoformat(str(payload["bar_end"])),
            trading_day=datetime.fromisoformat(str(payload["trading_day"])).date(),
            open=payload["open"],
            high=payload["high"],
            low=payload["low"],
            close=payload["close"],
            volume=payload["volume"],
            turnover=payload.get("turnover"),
            open_interest=payload.get("open_interest"),
        )
        return LiveBarObservation(bar=bar, contract=contract)
    except (ContractError, KeyError, TypeError, ValueError):
        return None


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode()
    return value if isinstance(value, str) else ""
