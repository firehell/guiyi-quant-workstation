"""Live 当日观察的短暂 Redis 存储；不参与 historical Canonical 发布。"""

from __future__ import annotations

import json
from collections import Counter
from collections import deque
from collections.abc import Callable, Iterable, Mapping as MappingABC
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Lock
from typing import Any, ContextManager, Mapping, Protocol
from zoneinfo import ZoneInfo

from app.market_data.aggregation import SessionWindow, aggregate_from_1m, bucket_window_for_bar
from app.runtime_identity import runtime_heartbeat_identity
from app.market_data.domain import BarFrequency, CanonicalBar, normalize_contract_for_symbol
from app.market_data.market_foundation_scope import LIVE_FINALIZATION_DELAY as LIVE_FINALIZATION_DELAY
from app.market_data.market_phase import MarketPhase, ProductMarketPhase


_LIVE_TTL_SECONDS = 3 * 24 * 60 * 60
_HEARTBEAT_TTL_SECONDS = 30
LIVE_SESSION_END_ARRIVAL_GRACE = timedelta(seconds=60)
_MINUTE_RECOVERY_CLOSE_WINDOW = timedelta(minutes=4)
_PROVIDER_RETRY_DELAY = timedelta(seconds=10)
_LIVE_BAR_FRESHNESS = timedelta(minutes=5)
_SHANGHAI = ZoneInfo("Asia/Shanghai")
LIVE_BAR_CHANNEL_PREFIX = "live:bar"
LIVE_STATE_CHANNEL = "market:state"
MINUTE_GAP_FILL_POLICY = "rqdata_minute_gap_fill_v1"


@dataclass(frozen=True, slots=True)
class LiveBarObservation:
    bar: CanonicalBar
    contract: str
    recovery_policy: str | None = None


@dataclass(frozen=True, slots=True)
class LiveRecoveryState:
    revision: int
    recovered_through: datetime


class RedisClient(Protocol):
    def eval(self, script: str, numkeys: int, *args: Any) -> Any: ...

    def zadd(self, key: str, mapping: Mapping[str, int]) -> int: ...

    def zremrangebyscore(self, key: str, minimum: int, maximum: int) -> int: ...

    def zrangebyscore(self, key: str, minimum: str | int, maximum: str | int) -> list[str | bytes]: ...

    def zrevrangebyscore(
        self,
        key: str,
        maximum: str | int,
        minimum: str | int,
        *,
        start: int,
        num: int,
    ) -> list[str | bytes]: ...

    def set(self, key: str, value: str, *, ex: int | None = None) -> bool: ...

    def get(self, key: str) -> str | bytes | None: ...

    def expire(self, key: str, seconds: int) -> bool: ...

    def scan_iter(self, match: str) -> Any: ...

    def delete(self, *keys: str) -> int: ...

    def publish(self, channel: str, message: str) -> int: ...


class RedisLiveStore:
    """Redis-backed, trading-day-scoped live observation store."""

    def __init__(self, redis: RedisClient) -> None:
        self._redis = redis

    def put_bar(
        self,
        trading_day: date,
        symbol: str,
        frequency: BarFrequency | str,
        bar: CanonicalBar,
        *,
        contract: str,
    ) -> None:
        normalized_contract = normalize_contract_for_symbol(symbol, contract)
        if normalized_contract is None:
            raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
        key = self._bars_key(trading_day, symbol, frequency)
        score = _epoch_millis(bar.bar_end)
        from app.market_data.live_recovery_scripts import PUT_BAR

        result = self._redis.eval(
            PUT_BAR, 1, key, score,
            _compact_json(_bar_payload(bar, contract=normalized_contract)),
            _LIVE_TTL_SECONDS,
        )
        if result == -1:
            raise ValueError("LIVE_BAR_CONFLICT")
        if result not in (0, 1):
            raise ConnectionError("LIVE_REDIS_UNAVAILABLE")

    def recovery_state(
        self, trading_day: date, symbol: str, expected_contract: str,
    ) -> LiveRecoveryState | None:
        raw = self._redis.get(self._recovery_key(trading_day, symbol, expected_contract))
        if raw is None:
            return None
        payload = _decode_mapping(raw)
        revision = payload.get("revision")
        through = datetime.fromisoformat(payload["recovered_through"])
        if type(revision) is not int or revision < 1 or through.tzinfo is None:
            raise ValueError("LIVE_RECOVERY_STATE_INVALID")
        return LiveRecoveryState(revision, through.astimezone(UTC))

    @staticmethod
    def _recovery_key(trading_day: date, symbol: str, contract: str) -> str:
        if normalize_contract_for_symbol(symbol, contract) != contract:
            raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
        return f"live:recovery:{trading_day.isoformat()}:{symbol}:{contract}"

    def bars_after(
        self,
        trading_day: date,
        symbol: str,
        frequency: BarFrequency | str,
        after: datetime | None,
    ) -> tuple[CanonicalBar, ...]:
        minimum: str | int = "-inf" if after is None else f"({_epoch_millis(after)}"
        return self._read_bars(self._bars_key(trading_day, symbol, frequency), minimum, "+inf")

    def bars_between(
        self,
        trading_day: date,
        symbol: str,
        frequency: BarFrequency | str,
        start: datetime,
        end: datetime,
    ) -> tuple[CanonicalBar, ...]:
        return self._read_bars(
            self._bars_key(trading_day, symbol, frequency),
            _epoch_millis(start),
            _epoch_millis(end),
        )

    def bar_observations(
        self,
        trading_day: date,
        symbol: str,
        frequency: BarFrequency | str,
        after: datetime | None,
        until: datetime,
        *,
        inclusive_after: bool,
        expected_contract: str,
    ) -> tuple[LiveBarObservation, ...]:
        normalized_expected = normalize_contract_for_symbol(symbol, expected_contract)
        if normalized_expected is None or expected_contract != normalized_expected:
            raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
        if after is None:
            minimum: str | int = "-inf"
        elif inclusive_after:
            minimum = _epoch_millis(after)
        else:
            minimum = f"({_epoch_millis(after)}"
        members = self._redis.zrangebyscore(
            self._bars_key(trading_day, symbol, frequency),
            minimum,
            _epoch_millis(until),
        )
        return tuple(
            _bar_observation_from_payload(
                _as_text(member),
                symbol=symbol,
                expected_contract=normalized_expected,
            )
            for member in members
        )

    def latest_observation(
        self,
        trading_day: date,
        symbol: str,
        frequency: BarFrequency | str,
        *,
        until: datetime,
        expected_contract: str,
    ) -> LiveBarObservation | None:
        """Read at most one completed observation under an exact contract authority."""

        normalized_expected = normalize_contract_for_symbol(symbol, expected_contract)
        if normalized_expected is None or expected_contract != normalized_expected:
            raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
        members = self._redis.zrevrangebyscore(
            self._bars_key(trading_day, symbol, frequency),
            _epoch_millis(until),
            "-inf",
            start=0,
            num=1,
        )
        if not members:
            return None
        return _bar_observation_from_payload(
            _as_text(members[0]),
            symbol=symbol,
            expected_contract=normalized_expected,
        )

    def set_subscriptions(self, trading_day: date, mapping: Mapping[str, Any]) -> None:
        key = self._subscription_key(trading_day)
        self._redis.set(key, _compact_json(dict(mapping)))
        self._redis.expire(key, _LIVE_TTL_SECONDS)

    def subscriptions(self, trading_day: date) -> dict[str, Any] | None:
        raw = self._redis.get(self._subscription_key(trading_day))
        return None if raw is None else _decode_mapping(raw)

    def set_heartbeat(self, payload: Mapping[str, Any]) -> None:
        if self._redis.set(
            "live:heartbeat",
            _compact_json(dict(payload)),
            ex=_HEARTBEAT_TTL_SECONDS,
        ) is not True:
            raise ConnectionError("LIVE_REDIS_UNAVAILABLE")

    def feed_heartbeat(self) -> dict[str, Any] | None:
        raw = self._redis.get("live:feed:heartbeat")
        return None if raw is None else _decode_mapping(raw)

    def heartbeat(self) -> dict[str, Any] | None:
        raw = self._redis.get("live:heartbeat")
        return None if raw is None else _decode_mapping(raw)

    def cleanup_bars_for_trading_day(self, trading_day: date) -> None:
        keys = self._bar_keys_for_trading_day(trading_day)
        if keys:
            self._redis.delete(*keys)

    def cleanup_trading_day(self, trading_day: date) -> None:
        keys = self._bar_keys_for_trading_day(trading_day)
        keys.append(self._subscription_key(trading_day))
        self._redis.delete(*keys)

    def cleanup_readback(self, trading_day: date) -> dict[str, object]:
        """Read the exact day namespace after cleanup; never infer deletion from DEL."""
        return {
            "remaining_bar_keys": len(self._bar_keys_for_trading_day(trading_day)),
            "subscription_present": self._redis.get(self._subscription_key(trading_day)) is not None,
        }

    def publish_bar(
        self,
        symbol: str,
        frequency: BarFrequency | str,
        bar: CanonicalBar,
        *,
        contract: str,
    ) -> None:
        normalized_contract = normalize_contract_for_symbol(symbol, contract)
        if normalized_contract is None or normalized_contract != contract:
            raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
        self._redis.publish(
            live_bar_channel(symbol, frequency),
            _compact_json(_bar_payload(bar, contract=normalized_contract)),
        )

    def publish_state(self, payload: Mapping[str, Any]) -> None:
        self._redis.publish(LIVE_STATE_CHANNEL, _compact_json(dict(payload)))

    def _read_bars(self, key: str, minimum: str | int, maximum: str | int) -> tuple[CanonicalBar, ...]:
        return tuple(_bar_from_payload(_as_text(member)) for member in self._redis.zrangebyscore(key, minimum, maximum))

    @staticmethod
    def _bars_key(trading_day: date, symbol: str, frequency: BarFrequency | str) -> str:
        return f"live:bars:{trading_day.isoformat()}:{symbol}:{BarFrequency(frequency).value}"

    def _bar_keys_for_trading_day(self, trading_day: date) -> list[str]:
        return [
            _as_text(key)
            for key in self._redis.scan_iter(
                match=f"live:bars:{trading_day.isoformat()}:*"
            )
        ]

    @staticmethod
    def _subscription_key(trading_day: date) -> str:
        return f"live:subscription:{trading_day.isoformat()}"


def _epoch_millis(value: datetime) -> int:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("LIVE_TIMEZONE_REQUIRED")
    normalized = value.astimezone(UTC)
    return int(normalized.timestamp()) * 1000 + normalized.microsecond // 1000


def live_bar_channel(symbol: str, frequency: BarFrequency | str) -> str:
    """返回单一、稳定的 live bar PubSub channel 名。"""
    return f"{LIVE_BAR_CHANNEL_PREFIX}:{symbol}:{BarFrequency(frequency).value}"


def _bar_payload(
    bar: CanonicalBar,
    *,
    contract: str | None = None,
) -> dict[str, str | None]:
    payload = {
        "bar_end": bar.bar_end.isoformat(),
        "trading_day": bar.trading_day.isoformat(),
        "open": str(bar.open),
        "high": str(bar.high),
        "low": str(bar.low),
        "close": str(bar.close),
        "volume": str(bar.volume),
        "turnover": None if bar.turnover is None else str(bar.turnover),
        "open_interest": None if bar.open_interest is None else str(bar.open_interest),
    }
    if contract is not None:
        payload["contract"] = contract
    return payload


def _bar_from_payload(raw: str) -> CanonicalBar:
    payload = json.loads(raw)
    return CanonicalBar(
        bar_end=datetime.fromisoformat(payload["bar_end"]),
        trading_day=date.fromisoformat(payload["trading_day"]),
        open=Decimal(payload["open"]),
        high=Decimal(payload["high"]),
        low=Decimal(payload["low"]),
        close=Decimal(payload["close"]),
        volume=Decimal(payload["volume"]),
        turnover=None if payload["turnover"] is None else Decimal(payload["turnover"]),
        open_interest=None if payload["open_interest"] is None else Decimal(payload["open_interest"]),
    )


def _bar_observation_from_payload(
    raw: str,
    *,
    symbol: str,
    expected_contract: str,
) -> LiveBarObservation:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
    stored_contract = payload.get("contract")
    normalized_contract = normalize_contract_for_symbol(symbol, stored_contract)
    recovery_policy = payload.get("recovery_policy")
    if (
        not isinstance(stored_contract, str)
        or normalized_contract is None
        or stored_contract != normalized_contract
        or normalized_contract != expected_contract
        or ("recovery_policy" in payload and recovery_policy != MINUTE_GAP_FILL_POLICY)
    ):
        raise ValueError("LIVE_BAR_PROVENANCE_INVALID")
    return LiveBarObservation(
        bar=_bar_from_payload(raw),
        contract=normalized_contract,
        recovery_policy=recovery_policy,
    )


def _compact_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _decode_mapping(raw: str | bytes) -> dict[str, Any]:
    payload = json.loads(_as_text(raw))
    if not isinstance(payload, dict):
        raise ValueError("LIVE_MAPPING_INVALID")
    return payload


def _as_text(value: str | bytes) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _canonical_bar_from_raw_feed(
    payload: Mapping[str, Any],
) -> tuple[str, CanonicalBar] | None:
    """将已明确完整的 RQData 1m feed 映射为 CanonicalBar；任何歧义均丢弃。"""
    if payload.get("action") != "feed":
        return None
    channel = payload.get("channel")
    contract = payload.get("order_book_id")
    if not isinstance(channel, str) or not channel.startswith("bar_"):
        return None
    if not isinstance(contract, str) or not contract.strip():
        return None
    if channel != f"bar_{contract.strip()}":
        return None
    required = ("datetime", "trading_date", "open", "high", "low", "close", "volume")
    if any(payload.get(field) is None for field in required):
        return None
    try:
        return (
            contract.strip().upper(),
            CanonicalBar(
                bar_end=_raw_datetime(payload["datetime"]),
                trading_day=_raw_date(payload["trading_date"]),
                open=Decimal(str(payload["open"])),
                high=Decimal(str(payload["high"])),
                low=Decimal(str(payload["low"])),
                close=Decimal(str(payload["close"])),
                volume=Decimal(str(payload["volume"])),
                turnover=_optional_raw_decimal(payload.get("turnover", payload.get("total_turnover"))),
                open_interest=_optional_raw_decimal(payload.get("open_interest")),
            ),
        )
    except (ArithmeticError, TypeError, ValueError):
        return None


def _raw_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=_SHANGHAI).astimezone(UTC)
        return value.astimezone(UTC)
    if isinstance(value, str):
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return parsed.replace(tzinfo=_SHANGHAI).astimezone(UTC)
        return parsed.astimezone(UTC)
    digits = str(value)
    if not digits.isdigit() or len(digits) < 14 or any(digit != "0" for digit in digits[14:]):
        raise ValueError("LIVE_RAW_DATETIME_INVALID")
    return datetime.strptime(digits[:14], "%Y%m%d%H%M%S").replace(tzinfo=_SHANGHAI).astimezone(UTC)


def _raw_date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    digits = str(value).replace("-", "")
    if not digits.isdigit() or len(digits) != 8:
        raise ValueError("LIVE_RAW_TRADING_DATE_INVALID")
    return datetime.strptime(digits, "%Y%m%d").date()


def _optional_raw_decimal(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


class LiveProvider(Protocol):
    """最小 provider 边界；service 不持有 RQData 全局客户端。"""

    def subscribe(self, channels: tuple[str, ...]) -> None: ...

    def unsubscribe(self, channels: tuple[str, ...]) -> None: ...

    def poll(self) -> Iterable[tuple[str, CanonicalBar]]: ...

    def poll_buffered(self) -> Iterable[tuple[str, CanonicalBar]]: ...

    def close(self) -> None: ...


class RawLiveMarketClient(Protocol):
    """RQData 的最小 raw Live 接口；构造仍留在调用方的延迟 factory 中。"""

    def subscribe(self, channels: list[str]) -> Any: ...

    def unsubscribe(self, channels: list[str]) -> Any: ...

    def listen(self, *, handler: Callable[[Mapping[str, Any]], Any]) -> LiveListener: ...

    def close(self) -> Any: ...


class LiveListener(Protocol):
    """Minimal listener-thread boundary returned by RQData handler mode."""

    def is_alive(self) -> bool: ...


class ProviderRetirementPending(ValueError):
    """External close succeeded; retirement evidence may be checked again."""


class RQDataLiveProvider:
    """唯一的 RQData raw-feed adapter：注册 handler、缓冲 raw dict、输出 CanonicalBar。

    仅接受完整的 1m OHLCV feed；其他通道或不完整数据不进入服务层。
    """

    def __init__(self, client: RawLiveMarketClient, *, clock: Callable[[], datetime] | None = None) -> None:
        self._client = client
        self._clock = clock or (lambda: datetime.now(UTC))
        self._messages: deque[tuple[Mapping[str, Any], datetime, str | None]] = deque()
        self._received: dict[tuple[str, CanonicalBar], tuple[datetime, str | None]] = {}
        self._message_lock = Lock()
        self._listener: LiveListener | None = None
        self._closed = False
        self._retired_listener: LiveListener | None = None
        self._close_succeeded = False
        self._close_failed = False

    def subscribe(self, channels: tuple[str, ...]) -> None:
        self._client.subscribe(list(channels))

    def unsubscribe(self, channels: tuple[str, ...]) -> None:
        self._client.unsubscribe(list(channels))

    def start_listening(self) -> None:
        if self._closed:
            raise ConnectionError("LIVE_PROVIDER_CLOSED")
        if self._listener is None:
            # RQData handler mode owns its background socket reader; this method only drains memory.
            self._listener = self._client.listen(handler=self._buffer_message)

    def poll(self) -> tuple[tuple[str, CanonicalBar], ...]:
        self.start_listening()
        return self.poll_buffered()

    def poll_buffered(self) -> tuple[tuple[str, CanonicalBar], ...]:
        with self._message_lock:
            messages = self._messages
            self._messages = deque()
            listener_stopped = (
                self._listener is not None and not self._listener.is_alive()
            )
        buffered_items = []
        self._received.clear()
        for message, received_at, generation in messages:
            item = _canonical_bar_from_raw_feed(message)
            if item is not None:
                buffered_items.append(item)
                self._received.setdefault(item, (received_at, generation))
        buffered = tuple(buffered_items)
        # Preserve a valid final Bar that the handler accepted immediately before
        # its listener stopped. The next poll reports the dead provider.
        if buffered:
            return buffered
        if listener_stopped:
            self.close()
            raise ConnectionError("LIVE_PROVIDER_LISTENER_STOPPED")
        return ()

    def close(self) -> None:
        """Invoke external close once; an unknown result is never retried."""
        if self._close_failed:
            raise ValueError('LIVE_PROVIDER_CLOSE_UNKNOWN')
        if self._close_succeeded:
            return
        self._retired_listener = self._listener or self._retired_listener
        try:
            self._client.close()
        except Exception:
            self._close_failed = True
            raise ValueError('LIVE_PROVIDER_CLOSE_UNKNOWN') from None
        self._close_succeeded = True
        self._closed = True

    def close_verified(self, *, timeout: float = 5, clock=None, sleep=None) -> None:
        """Close once, then permit bounded read-only listener rechecks."""
        from time import monotonic, sleep as real_sleep
        clock = clock or monotonic
        sleep = sleep or real_sleep
        if not 0 <= timeout <= 5 or self._close_failed:
            raise ValueError('LIVE_PROVIDER_CLOSE_UNKNOWN')
        listener = self._listener or self._retired_listener
        self.close()
        deadline = clock() + timeout
        while listener is not None and listener.is_alive():
            if clock() >= deadline:
                raise ProviderRetirementPending('LIVE_PROVIDER_LISTENER_PENDING')
            sleep(0.01)
        self._retired_listener = listener
        self._listener = None

    def buffered_message_count(self) -> int:
        """Read the raw callback count without parsing, moving or acknowledging it."""
        with self._message_lock:
            return len(self._messages)

    def source_observed_at(self, contract: str, bar: CanonicalBar) -> datetime | None:
        return self._received.get((contract, bar), (None, None))[0]

    def source_generation(self, contract: str, bar: CanonicalBar) -> str | None:
        return self._received.get((contract, bar), (None, None))[1]

    def _buffer_message(self, message: object) -> None:
        if not isinstance(message, MappingABC):
            return
        received_at = self._clock()
        connection = getattr(self._client, "_client", None)
        generation = getattr(connection, "market_source_generation", None)
        with self._message_lock:
            self._messages.append((dict(message), received_at, generation))


class DominantSource(Protocol):
    def dominant_for_day(self, symbol: str, trading_day: date) -> str: ...


class PhaseResolver(Protocol):
    def resolve(self, symbol: str, now: datetime) -> ProductMarketPhase: ...


class _ProviderUnavailable(RuntimeError):
    """将 provider 建连/订阅错误与 Redis 写入错误分开处理。"""


class LiveMarketService:
    """当日 rank1 合约观察服务，仅使用瞬态 Redis 与已知 Session facts。

    本类不写 Catalog/MainContractMap/Parquet，也不会在 Redis 失败时读取本地文件。
    """

    def __init__(
        self,
        *,
        provider_factory: Callable[[], LiveProvider],
        dominant_source: DominantSource,
        phase_resolver: PhaseResolver,
        store: RedisLiveStore,
        operational_products: tuple[str, ...],
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        recovery_fetch_factory: Callable | None = None,
        recovery_sessions: Callable[[str, date], tuple[SessionWindow, ...]] | None = None,
        coverage_sessions: Callable[[str, date], tuple[SessionWindow, ...]] | None = None,
        recovery_guard_factory: Callable[[str], ContextManager] | None = None,
        minute_gap_fill: bool = False,
        prepare_trading_day: Callable[[datetime], str | None] | None = None,
        authoritative_dominants: bool = False,
        history_preparation=None,
    ) -> None:
        self._prepare_trading_day = prepare_trading_day
        self._history_preparation = history_preparation
        self._metadata_preparation_error: str | None = None
        self._authoritative_dominants = authoritative_dominants
        self._provider_factory = provider_factory
        self._dominant_source = dominant_source
        self._phase_resolver = phase_resolver
        self._store = store
        self._products = tuple(item.strip().lower() for item in operational_products)
        self._sleep = sleep
        self._clock = clock or (lambda: datetime.now(UTC))
        self._provider: LiveProvider | None = None
        self._trading_day: date | None = None
        self._contracts: dict[str, str] = {}
        self._channels: set[str] = set()
        self._pending: dict[
            tuple[str, datetime],
            tuple[CanonicalBar, SessionWindow, str],
        ] = {}
        self._finalized: set[tuple[str, datetime]] = set()
        self._known_sessions: dict[tuple[str, date], tuple[SessionWindow, ...]] = {}
        self._coverage_session_source = coverage_sessions
        self._coverage_session_cache: dict[tuple[str, date], tuple[SessionWindow, ...]] = {}
        self._coverage_cache: dict[str, dict[str, object]] = {}
        self._coverage_cache_minute: datetime | None = None
        self._coverage_phase_cache: dict[str, MarketPhase] = {}
        self._coverage_dirty: set[str] = set()
        self._last_bar_at: datetime | None = None
        self._last_flush_failed = False
        self._available = True
        self._provider_available = True
        self.next_provider_retry_at: datetime | None = None
        self.rejections: list[str] = []
        self._recovery_sessions = recovery_sessions
        self._minute_gap_fill = minute_gap_fill
        self._recovery_guard_factory = recovery_guard_factory
        self._recovery_guard_enabled = (
            recovery_fetch_factory is not None and recovery_guard_factory is not None
        )
        self._recovery_worker = None
        if recovery_fetch_factory is not None:
            if recovery_sessions is None:
                raise ValueError("LIVE_RECOVERY_AUTHORITY_REQUIRED")
            from app.market_data.live_recovery import LiveRecoveryWorker
            self._recovery_worker = LiveRecoveryWorker(
                store, recovery_fetch_factory, clock=self._clock,
                guard_factory=self._recovery_commit_guard if recovery_guard_factory is not None else None,
                minute_gap_fill=minute_gap_fill,
            )

    def _recovery_commit_guard(self, symbol: str) -> ContextManager:
        assert self._recovery_guard_factory is not None
        return self._recovery_guard_factory(symbol)

    def _prepare_metadata(self, now: datetime) -> str | None:
        if self._prepare_trading_day is None:
            return None
        failure = self._prepare_trading_day(now)
        self._metadata_preparation_error = failure
        if failure is not None:
            try:
                self._publish_heartbeat(now, self._phases(now))
            except Exception:  # noqa: BLE001 - failed readiness must not hide Redis failure
                self._available = False
            if not self.rejections or self.rejections[-1] != failure:
                self._reject(failure)
        return failure

    def reconcile(self, now: datetime) -> str | None:
        """按当前交易日一次性解析 rank1，并与 provider 订阅作差量同步。"""
        preparation_failure = self._prepare_metadata(now)
        if preparation_failure is not None:
            return preparation_failure
        return self._reconcile_prepared(now)

    def _restore_break_identity(self, phases: Mapping[str, ProductMarketPhase]) -> str | None:
        days = {item.trading_day for item in phases.values()
                if item.phase is MarketPhase.BREAK and item.trading_day is not None}
        if len(days) > 1:
            return "LIVE_TRADING_DAY_INCONSISTENT"
        if days:
            return self._restore_frozen_day(next(iter(days)))
        return None

    def _restore_frozen_day(self, trading_day: date) -> str | None:
        if trading_day != self._trading_day:
            self._coverage_session_cache = {
                key: value for key, value in self._coverage_session_cache.items()
                if key[1] == trading_day
            }
            self._coverage_cache_minute = None
            stored_contracts = self._store.subscriptions(trading_day)
            current_contracts: dict[str, str] = {}
            if stored_contracts is not None:
                for symbol, contract in stored_contracts.items():
                    if symbol not in self._products:
                        return "LIVE_RANK1_CONTRACT_INVALID"
                    normalized = normalize_contract_for_symbol(symbol, contract)
                    if normalized is None:
                        return "LIVE_RANK1_CONTRACT_INVALID"
                    if self._authoritative_dominants:
                        try:
                            expected = self._dominant_source.dominant_for_day(symbol, trading_day)
                        except Exception:
                            return "LIVE_RANK1_CATALOG_UNAVAILABLE"
                        if normalized != expected:
                            return "LIVE_RANK1_CATALOG_CONFLICT"
                    current_contracts[symbol] = normalized
            self._trading_day = trading_day
            self._contracts = current_contracts
        return None

    def _reconcile_prepared(self, now: datetime) -> str | None:
        phases = self._phases(now)
        trading_days = {
            phase.trading_day
            for phase in phases.values()
            if phase.phase is MarketPhase.TRADING and phase.trading_day is not None
        }
        if not trading_days:
            failure = self._restore_break_identity(phases)
            if failure is not None:
                return failure
            self.next_provider_retry_at = None
            self._sync_provider_channels(
                self._channels_in_session_grace(now),
                create_if_missing=False,
            )
            self._publish_heartbeat(now, phases)
            return None
        if len(trading_days) != 1:
            return "LIVE_TRADING_DAY_INCONSISTENT"
        trading_day = next(iter(trading_days))
        assert trading_day is not None
        active_symbols = tuple(
            symbol
            for symbol in self._products
            if phases[symbol].phase is MarketPhase.TRADING
            and phases[symbol].trading_day == trading_day
        )
        failure = self._restore_frozen_day(trading_day)
        if failure is not None:
            return failure
        current_contracts = dict(self._contracts)
        # Freeze one complete operational-universe rank1 snapshot for the day.
        # Provider channels remain phase-scoped below; the snapshot is also the
        # immutable reconciliation input consumed by the after-market runner.
        unresolved = tuple(symbol for symbol in self._products if symbol not in current_contracts)
        if unresolved:
            raw_snapshot = {
                symbol: self._dominant_source.dominant_for_day(symbol, trading_day)
                for symbol in unresolved
            }
            snapshot = {
                symbol: normalize_contract_for_symbol(symbol, contract)
                for symbol, contract in raw_snapshot.items()
            }
            if any(contract is None for contract in snapshot.values()):
                return "LIVE_RANK1_CONTRACT_INVALID"
            current_contracts.update(
                (symbol, contract)
                for symbol, contract in snapshot.items()
                if contract is not None
            )
            self._store.set_subscriptions(trading_day, current_contracts)
            self._store.publish_state({"trading_day": trading_day.isoformat()})
            self._trading_day = trading_day
            self._contracts = current_contracts
        desired = {
            f"bar_{self._contracts[symbol]}" for symbol in active_symbols
        } | self._channels_in_session_grace(now)
        self._sync_provider_channels(desired, create_if_missing=True)
        self._publish_heartbeat(now, phases)
        return None

    def _schedule_recovery(self, now: datetime, phases: Mapping[str, ProductMarketPhase]) -> None:
        if self._recovery_worker is None or self._recovery_sessions is None or not self._recovery_worker.due(now):
            return
        from app.market_data.live_recovery import LiveRecoveryRequest
        # All DB-bound authority calls stay on this foreground thread. Unknown
        # or other-day products are excluded before any worker/provider activity.
        requests = []
        pending_symbols = {
            symbol for (symbol, _), (bar, _, _) in self._pending.items()
            if bar.bar_end + LIVE_FINALIZATION_DELAY <= now
        }
        for symbol in self._products:
            # A completed normal observation waiting for its lock is not a gap.
            if symbol in pending_symbols:
                continue
            phase = phases[symbol]
            day = self._trading_day
            if day is None or symbol not in self._contracts:
                continue
            active = phase.trading_day == day and phase.phase in (MarketPhase.TRADING, MarketPhase.BREAK)
            if not active and not self._recent_minute_close(symbol, phase, now):
                continue
            requests.append(LiveRecoveryRequest(
                day, symbol, self._contracts[symbol],
                tuple(self._contracts.items()), self._recovery_sessions(symbol, day), now,
            ))
        self._recovery_worker.schedule(tuple(requests), now)

    def _recent_minute_close(self, symbol: str, phase: ProductMarketPhase, now: datetime) -> bool:
        day = self._trading_day
        if (not self._minute_gap_fill or self._recovery_worker is None or day is None
                or phase.phase is not MarketPhase.CLOSED
                or (phase.trading_day is not None and phase.trading_day > day)):
            return False
        # CLOSED can carry the civil calendar date after a night session.
        # Use only the frozen day and its known Session, never that civil date.
        return any(
            LIVE_FINALIZATION_DELAY <= now - window.end <= _MINUTE_RECOVERY_CLOSE_WINDOW
            for window in self._known_sessions.get((symbol, day), ())
        )

    def ingest(self, contract: str, bar: CanonicalBar, *, now: datetime) -> str | None:
        """保留最新未完成 payload；完成后不允许覆盖。"""
        symbol = next(
            (item for item, current in self._contracts.items() if current == contract.strip().upper()),
            None,
        )
        if symbol is None:
            return self._reject("LIVE_CONTRACT_NOT_SUBSCRIBED")
        frozen_contract = normalize_contract_for_symbol(symbol, contract)
        if frozen_contract is None or frozen_contract != self._contracts[symbol]:
            return self._reject("LIVE_CONTRACT_NOT_SUBSCRIBED")
        phase = self._phase_resolver.resolve(symbol, now)
        window = self._session_for_bar(symbol, bar, phase, now)
        if window is None:
            return self._reject("LIVE_BAR_OUTSIDE_SESSION")
        elapsed = (bar.bar_end - window.start).total_seconds()
        if (
            not window.start < bar.bar_end <= window.end
            or bar.bar_end.second != 0
            or bar.bar_end.microsecond != 0
            or elapsed % 60 != 0
        ):
            return self._reject("LIVE_BAR_OUTSIDE_SESSION")
        key = (symbol, bar.bar_end)
        if key in self._finalized:
            return self._reject("LIVE_BAR_FINALIZED")
        self._pending[key] = (bar, window, frozen_contract)
        return None

    def flush_due(
        self,
        now: datetime,
        *,
        phases: Mapping[str, ProductMarketPhase] | None = None,
    ) -> tuple[CanonicalBar, ...]:
        """仅在 ready heartbeat 确认后发布一次 completed 1m，并增量生成派生频率。"""
        self._last_flush_failed = False
        pending = tuple(self._pending.items())
        if self._recovery_guard_factory is None:
            return self._flush_pending(now, phases, pending)
        grouped: dict[str, list[tuple[tuple[str, datetime], tuple[CanonicalBar, SessionWindow, str]]]] = {}
        for item in pending:
            if now >= item[1][0].bar_end + LIVE_FINALIZATION_DELAY:
                grouped.setdefault(item[0][0], []).append(item)
        finalized: list[CanonicalBar] = []
        for symbol, items in grouped.items():
            guard_entered = False
            try:
                with self._recovery_guard_factory(symbol):
                    guard_entered = True
                    finalized.extend(self._flush_pending(now, phases, items))
            except Exception as exc:  # noqa: BLE001 - includes body and lock release failures
                if not guard_entered and isinstance(exc, RuntimeError) and str(exc) == "LIVE_RECOVERY_BUSY":
                    # Keep this symbol pending; unrelated products still flush.
                    continue
                # Published facts remain finalized even if lock release failed.
                self._mark_redis_unavailable(now, phases)
                self._last_flush_failed = True
            if self._last_flush_failed:
                break
        return tuple(finalized)

    def _flush_pending(self, now, phases, pending) -> tuple[CanonicalBar, ...]:
        """One symbol's completed writes and publications share the recovery lock."""
        due: list[tuple[tuple[str, datetime], CanonicalBar, SessionWindow, str]] = []
        for key, (bar, window, frozen_contract) in pending:
            if now < bar.bar_end + LIVE_FINALIZATION_DELAY:
                continue
            symbol, _ = key
            try:
                self._store.put_bar(
                    bar.trading_day,
                    symbol,
                    BarFrequency.M1,
                    bar,
                    contract=frozen_contract,
                )
            except Exception:  # noqa: BLE001 - Redis is an explicit unavailable boundary
                self._mark_redis_unavailable(now, phases)
                self._last_flush_failed = True
                return ()
            self._coverage_dirty.add(symbol)
            due.append((key, bar, window, frozen_contract))

        if not due:
            return ()

        previous_last_bar_at = self._last_bar_at
        self._available = True
        self._last_bar_at = max(
            (bar.bar_end for _, bar, _, _ in due),
            default=previous_last_bar_at,
        )
        if previous_last_bar_at is not None and self._last_bar_at is not None:
            self._last_bar_at = max(previous_last_bar_at, self._last_bar_at)
        try:
            self._publish_heartbeat(now, phases or self._phases(now))
        except Exception:  # noqa: BLE001 - Redis readiness must precede PubSub visibility
            self._available = False
            self._last_bar_at = previous_last_bar_at
            self._reject("LIVE_REDIS_UNAVAILABLE")
            self._last_flush_failed = True
            return ()

        finalized: list[CanonicalBar] = []
        for key, bar, window, frozen_contract in due:
            symbol, _ = key
            try:
                self._store.publish_bar(
                    symbol,
                    BarFrequency.M1,
                    bar,
                    contract=frozen_contract,
                )
            except Exception:  # noqa: BLE001 - Redis is an explicit unavailable boundary
                self._mark_redis_unavailable(now, phases)
                self._last_flush_failed = True
                return tuple(finalized)
            self._pending.pop(key)
            self._finalized.add(key)
            finalized.append(bar)
            try:
                self._derive(symbol, bar, window, contract=frozen_contract)
            except Exception:  # noqa: BLE001 - Derived only reads/writes transient Redis state
                self._mark_redis_unavailable(now, phases)
                self._last_flush_failed = True
                return tuple(finalized)
        return tuple(finalized)

    def poll(self, now: datetime) -> str | None:
        """执行单个前台 poll cycle；TRADING provider 故障固定十秒重试。"""
        preparation_failure = self._prepare_metadata(now)
        if preparation_failure is not None:
            return preparation_failure
        phases = self._phases(now)
        if not any(item.phase is MarketPhase.TRADING for item in phases.values()):
            self.next_provider_retry_at = None
            try:
                failure = self._restore_break_identity(phases)
                if failure is not None:
                    return self._reject(failure)
                self._drain_session_grace(now)
                self.flush_due(now, phases=phases)
                if self._last_flush_failed:
                    return "LIVE_REDIS_UNAVAILABLE"
                self._sync_provider_channels(
                    self._channels_in_session_grace(now),
                    create_if_missing=False,
                )
                self._publish_heartbeat(now, phases)
            except _ProviderUnavailable:
                self._discard_provider()
                self._provider_available = False
                try:
                    self._publish_heartbeat(now, phases)
                except Exception:  # noqa: BLE001 - Redis remains the explicit state boundary
                    self._available = False
                    return self._reject("LIVE_REDIS_UNAVAILABLE")
                return self._reject("LIVE_PROVIDER_UNAVAILABLE")
            except Exception:  # noqa: BLE001 - Live has no local fallback path
                self._available = False
                return self._reject("LIVE_REDIS_UNAVAILABLE")
            return None
        if self.next_provider_retry_at is not None and now < self.next_provider_retry_at:
            self.flush_due(now, phases=phases)
            if self._last_flush_failed:
                return "LIVE_REDIS_UNAVAILABLE"
            return None
        try:
            result = self._reconcile_prepared(now)
        except _ProviderUnavailable:
            return self._schedule_provider_retry(now, phases)
        except Exception:  # noqa: BLE001 - Redis is a fail-closed Live boundary
            self._available = False
            return self._reject("LIVE_REDIS_UNAVAILABLE")
        self.flush_due(now, phases=phases)
        if self._last_flush_failed:
            return "LIVE_REDIS_UNAVAILABLE"
        if result is not None:
            return result
        if not self._channels:
            return self._schedule_recovery_safely(now, phases)
        try:
            provider = self._provider_or_create()
            for contract, bar in provider.poll():
                self.ingest(contract, bar, now=now)
            self.flush_due(now, phases=phases)
            if self._last_flush_failed:
                return "LIVE_REDIS_UNAVAILABLE"
            if not self._provider_available:
                self._provider_available = True
                self._publish_heartbeat(now, phases)
        except Exception:  # noqa: BLE001 - provider exception is normalized at boundary
            result = self._schedule_provider_retry(now, phases)
            return self._schedule_recovery_safely(now, phases) or result
        return self._schedule_recovery_safely(now, phases)

    def _schedule_recovery_safely(
        self, now: datetime, phases: Mapping[str, ProductMarketPhase],
    ) -> str | None:
        try:
            self._schedule_recovery(now, phases)
        except Exception:  # noqa: BLE001 - authority/worker failure is not a provider failure
            self._mark_redis_unavailable(now, phases)
            return "LIVE_REDIS_UNAVAILABLE"
        return None

    def _can_start_history_preparation(self) -> bool:
        return True

    def run_forever(self, *, should_stop: Callable[[], bool] | None = None) -> None:
        """前台循环；由 CLI/launchd 管理进程，不在 Python 内 daemonize。"""
        if self._sleep is None:
            from time import sleep

            self._sleep = sleep
        history_started = False
        try:
            while should_stop is None or not should_stop():
                if (self._history_preparation is not None and not history_started
                        and self._can_start_history_preparation()):
                    self._history_preparation.start()
                    history_started = True
                self.poll(self._clock())
                self._sleep(1)
        finally:
            try:
                if self._recovery_worker is not None:
                    self._recovery_worker.close()
            finally:
                try:
                    if self._history_preparation is not None:
                        self._history_preparation.stop()
                finally:
                    self._discard_provider()

    def _derive(
        self,
        symbol: str,
        bar: CanonicalBar,
        session: SessionWindow,
        *,
        contract: str,
    ) -> None:
        publications: list[tuple[BarFrequency, CanonicalBar]] = []
        for frequency in (BarFrequency.M5, BarFrequency.M15, BarFrequency.M30, BarFrequency.H1):
            bucket = bucket_window_for_bar(session, frequency, bar.bar_end)
            if bar.bar_end != bucket.end:
                continue
            source = tuple(
                item.bar
                for item in self._store.bar_observations(
                    bar.trading_day,
                    symbol,
                    BarFrequency.M1,
                    bucket.start,
                    bucket.end,
                    inclusive_after=False,
                    expected_contract=contract,
                )
            )
            expected_ends = tuple(
                bucket.start + timedelta(minutes=minute)
                for minute in range(1, int((bucket.end - bucket.start).total_seconds() // 60) + 1)
            )
            if tuple(item.bar_end for item in source) != expected_ends:
                continue
            derived = aggregate_from_1m(
                source, target_frequency=frequency, sessions=(bucket,)
            )[0]
            self._store.put_bar(
                bar.trading_day,
                symbol,
                frequency,
                derived,
                contract=contract,
            )
            publications.append((frequency, derived))
        # Cross-period consumers may run immediately after the first message.
        # Make every due completed observation readable before exposing any.
        for frequency, derived in publications:
            self._store.publish_bar(symbol, frequency, derived, contract=contract)

    def _phases(self, now: datetime) -> dict[str, ProductMarketPhase]:
        phases = {symbol: self._phase_resolver.resolve(symbol, now) for symbol in self._products}
        for symbol, phase in phases.items():
            if phase.trading_day is not None and phase.current_session is not None:
                key = (symbol, phase.trading_day)
                known = self._known_sessions.get(key, ())
                if phase.current_session not in known:
                    self._known_sessions[key] = tuple(sorted((*known, phase.current_session), key=lambda item: item.start))
        return phases

    def _session_for_bar(
        self,
        symbol: str,
        bar: CanonicalBar,
        phase: ProductMarketPhase,
        now: datetime,
    ) -> SessionWindow | None:
        if phase.trading_day == bar.trading_day and phase.current_session is not None:
            return phase.current_session
        for window in self._known_sessions.get((symbol, bar.trading_day), ()):
            if (
                bar.bar_end == window.end
                and window.end <= now <= window.end + LIVE_SESSION_END_ARRIVAL_GRACE
            ):
                return window
        return None

    def _drain_session_grace(self, now: datetime) -> None:
        """休市边界只 drain 已启动 listener 的 final 1m，不创建、订阅或重连 provider。"""
        if self._provider is None:
            return
        try:
            buffered = self._provider.poll_buffered()
        except Exception as exc:  # noqa: BLE001 - provider failures stay outside Redis semantics
            raise _ProviderUnavailable() from exc
        for contract, bar in buffered:
            self.ingest(contract, bar, now=now)

    def _channels_in_session_grace(self, now: datetime) -> set[str]:
        """仅保留已经订阅、且仍可接收 Session final bar 的通道。"""
        grace_symbols = {
            symbol
            for (symbol, _trading_day), windows in self._known_sessions.items()
            if any(
                window.end <= now <= window.end + LIVE_SESSION_END_ARRIVAL_GRACE
                for window in windows
            )
        }
        return {
            channel
            for symbol, contract in self._contracts.items()
            if symbol in grace_symbols
            and (channel := f"bar_{contract}") in self._channels
        }

    def _sync_provider_channels(
        self,
        desired: set[str],
        *,
        create_if_missing: bool,
    ) -> None:
        """应用真实 provider 差量；失败时不伪造本地 channel 已收敛。"""
        removed = tuple(sorted(self._channels - desired))
        added = tuple(sorted(desired - self._channels))
        if not removed and not added:
            return
        if self._provider is None and not create_if_missing:
            return
        try:
            provider = self._provider_or_create()
            if removed:
                provider.unsubscribe(removed)
            if added:
                provider.subscribe(added)
        except Exception as exc:  # noqa: BLE001 - provider boundary is intentionally minimal
            raise _ProviderUnavailable() from exc
        self._channels = desired
        self._provider_available = True

    def _provider_or_create(self) -> LiveProvider:
        if self._provider is None:
            self._provider = self._provider_factory()
        return self._provider

    def _discard_provider(self) -> None:
        """Forget failed provider state so no closed client or stale channel can be reused."""
        provider = self._provider
        self._provider = None
        self._channels = set()
        if provider is None:
            return
        try:
            provider.close()
        except Exception:  # noqa: BLE001 - provider is discarded regardless of close outcome
            pass

    def _schedule_provider_retry(
        self,
        now: datetime,
        phases: Mapping[str, ProductMarketPhase],
    ) -> str | None:
        if any(item.phase is MarketPhase.TRADING for item in phases.values()):
            # 新 client 没有旧订阅；下一次 reconcile 会重建完整订阅集。
            self._discard_provider()
            self._provider_available = False
            self.next_provider_retry_at = now + _PROVIDER_RETRY_DELAY
            try:
                self._publish_heartbeat(now, phases)
            except Exception:  # noqa: BLE001 - Redis failure supersedes provider retry state
                self._available = False
                return self._reject("LIVE_REDIS_UNAVAILABLE")
            return "LIVE_PROVIDER_RETRY_SCHEDULED"
        self.next_provider_retry_at = None
        return None

    def _mark_redis_unavailable(
        self,
        now: datetime,
        phases: Mapping[str, ProductMarketPhase] | None,
    ) -> None:
        self._available = False
        self._reject("LIVE_REDIS_UNAVAILABLE")
        try:
            self._publish_heartbeat(now, phases or self._phases(now))
        except Exception:  # noqa: BLE001 - Redis is already unavailable; do not publish a Bar
            pass

    def _publish_heartbeat(self, now: datetime, phases: Mapping[str, ProductMarketPhase]) -> None:
        counts = Counter(phase.phase.value for phase in phases.values())
        bar_feed_fresh = True
        if counts[MarketPhase.TRADING.value] > 0:
            bar_feed_fresh = (
                self._last_bar_at is not None
                and timedelta(0) <= now - self._last_bar_at <= _LIVE_BAR_FRESHNESS
            )
        self._store.set_heartbeat(
            {
                "generated_at": now.astimezone(UTC).isoformat(),
                **runtime_heartbeat_identity(),
                "recovery_guard_enabled": self._recovery_guard_enabled,
                "operational_count": len(self._products),
                "subscribed_count": len(self._channels),
                "last_bar_at": None if self._last_bar_at is None else self._last_bar_at.isoformat(),
                "phase_counts": dict(sorted(counts.items())),
                "phase_by_product": {symbol: phase.phase.value for symbol, phase in phases.items()},
                "coverage_schema_version": 1,
                "coverage": self._coverage_snapshot(now, phases),
                "metadata_preparation_error": self._metadata_preparation_error,
                **({"contract_preparation": self._history_preparation.snapshot()}
                   if self._history_preparation is not None else {}),
                **({'closed_cleaned': getattr(self, 'closed_cleaned_proof', None)}
                   if getattr(self, 'closed_cleaned_proof', None) else {}),
                "available": (self._available and self._provider_available and bar_feed_fresh
                              and self._metadata_preparation_error is None
                              and counts[MarketPhase.UNKNOWN.value] < len(self._products)),
            }
        )

    def _coverage_snapshot(
        self, now: datetime, phases: Mapping[str, ProductMarketPhase]
    ) -> dict[str, dict[str, object]]:
        minute = now.replace(second=0, microsecond=0)
        refresh_all = self._coverage_cache_minute != minute
        symbols = self._products if refresh_all else tuple(
            set(self._coverage_dirty) | {
                symbol for symbol, phase in phases.items()
                if phase.phase is MarketPhase.UNKNOWN
                or self._coverage_phase_cache.get(symbol) is not phase.phase
            }
        )
        for symbol in symbols:
            previous = self._coverage_cache.get(symbol)
            current = self._coverage_item(
                symbol, now, phases[symbol]
            )
            if previous is not None:
                if phases[symbol].phase is MarketPhase.UNKNOWN and previous.get("state") == "lagging":
                    current["state"] = "lagging"
                    current["first_missing_bar_end"] = previous.get("first_missing_bar_end")
                unresolved = previous.get("previous_unresolved")
                if previous.get("trading_day") != current.get("trading_day") and previous.get("state") == "lagging":
                    unresolved = unresolved or previous.get("first_missing_bar_end")
                if isinstance(unresolved, str):
                    current["previous_unresolved"] = unresolved
                    current["first_missing_bar_end"] = current.get("first_missing_bar_end") or unresolved
                    current["state"] = "lagging"
            self._coverage_cache[symbol] = current
            self._coverage_phase_cache[symbol] = phases[symbol].phase
        self._coverage_cache_minute = minute
        self._coverage_dirty.clear()
        return dict(self._coverage_cache)

    def _coverage_item(
        self, symbol: str, now: datetime, phase: ProductMarketPhase
    ) -> dict[str, object]:
        day = phase.trading_day or self._trading_day
        contract = self._contracts.get(symbol)
        item: dict[str, object] = {
            "trading_day": day.isoformat() if day else None,
            "contract": contract,
            "sessions": [],
            "expected_bar_end": None,
            "expected_by_frequency": {},
            "last_observed_bar_end": None,
            "first_missing_bar_end": None,
            "state": "unverified",
        }
        # A prior day's Session is historical evidence, not current authority.
        if phase.phase is MarketPhase.UNKNOWN:
            return item
        if day is None or contract is None:
            return item
        key = (symbol, day)
        if self._coverage_session_source is not None:
            if key not in self._coverage_session_cache:
                try:
                    windows = self._coverage_session_source(symbol, day)
                except Exception:
                    return item
                if not windows:
                    return item
                self._coverage_session_cache[key] = windows
            windows = self._coverage_session_cache[key]
        else:
            windows = self._known_sessions.get(key, ())
        if not windows:
            return item
        item["sessions"] = [
            {"start": window.start.isoformat(), "end": window.end.isoformat()}
            for window in windows
        ]
        try:
            subscriptions = self._store.subscriptions(day)
        except Exception:
            return item
        if subscriptions is None:
            return item
        if subscriptions.get(symbol) != contract:
            return item
        expected = tuple(
            window.start + timedelta(minutes=minute)
            for window in windows
            for minute in range(1, int((window.end - window.start).total_seconds() // 60) + 1)
            if window.start + timedelta(minutes=minute) + LIVE_FINALIZATION_DELAY <= now
        )
        if not expected:
            item["state"] = "not_due"
            return item
        item["expected_bar_end"] = expected[-1].isoformat()
        expected_by_frequency: dict[str, str] = {BarFrequency.M1.value: expected[-1].isoformat()}
        for frequency, width in ((BarFrequency.M5, 5), (BarFrequency.M15, 15),
                                 (BarFrequency.M30, 30), (BarFrequency.H1, 60)):
            due = tuple(
                min(window.start + timedelta(minutes=minute), window.end)
                for window in windows
                for minute in range(width, int((window.end - window.start).total_seconds() // 60) + width, width)
                if min(window.start + timedelta(minutes=minute), window.end) + LIVE_FINALIZATION_DELAY <= now
            )
            if due:
                expected_by_frequency[frequency.value] = max(due).isoformat()
        item["expected_by_frequency"] = expected_by_frequency
        try:
            observations = self._store.bar_observations(
                day, symbol, BarFrequency.M1, None, now,
                inclusive_after=True, expected_contract=contract,
            )
        except Exception:
            return item
        seen = {observation.bar.bar_end for observation in observations}
        if observations:
            item["last_observed_bar_end"] = max(seen).isoformat()
        missing = tuple(end for end in expected if end not in seen)
        if missing:
            item["first_missing_bar_end"] = missing[0].isoformat()
            item["state"] = "lagging" if missing[0] + _LIVE_BAR_FRESHNESS <= now else "pending"
        else:
            item["state"] = "ok"
        return item

    def _reject(self, code: str) -> str:
        self.rejections.append(code)
        return code
