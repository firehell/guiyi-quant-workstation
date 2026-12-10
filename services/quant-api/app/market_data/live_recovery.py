"""Bounded current-day Live repair; never publishes or touches Canonical.

Authority and the frozen rank1 snapshot are collected on the foreground thread.
The worker owns no SQLAlchemy Session and only consumes that immutable request.
"""

from __future__ import annotations

import json
import logging
from contextlib import nullcontext
from typing import ContextManager
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from threading import Event
from redis.exceptions import RedisError

from app.market_data.aggregation import (
    SessionWindow,
    aggregate_from_1m,
    bucket_window_for_bar,
)
from app.market_data.domain import (
    BarFrequency,
    CanonicalBar,
    normalize_contract_for_symbol,
)
from app.market_data.live_market import (
    RedisLiveStore,
    LiveRecoveryState,
    MINUTE_GAP_FILL_POLICY,
    _LIVE_TTL_SECONDS,
    _as_text,
    _bar_observation_from_payload,
    _bar_payload,
    _compact_json,
    _epoch_millis,
    live_bar_channel,
)
from app.market_data.live_recovery_scripts import CLAIM_ATTEMPT, COMMIT_RECOVERY
from app.market_data.observation_stream import FORWARD_MAX_DELAY, ObservationStream, completed_observation_id

_FREQUENCIES = (
    BarFrequency.M1,
    BarFrequency.M5,
    BarFrequency.M15,
    BarFrequency.M30,
    BarFrequency.H1,
)


@dataclass(frozen=True, slots=True)
class LiveRecoveryRequest:
    trading_day: date
    symbol: str
    contract: str
    snapshot: tuple[tuple[str, str], ...]
    sessions: tuple[SessionWindow, ...]
    cutoff: datetime

    def endpoints(self) -> tuple[datetime, ...]:
        if (
            normalize_contract_for_symbol(self.symbol, self.contract) != self.contract
            or dict(self.snapshot).get(self.symbol) != self.contract
            or self.cutoff.tzinfo is None
            or not self.sessions
        ):
            raise ValueError("LIVE_RECOVERY_REQUEST_INVALID")
        ends = tuple(
            window.start + timedelta(minutes=minute)
            for window in self.sessions
            for minute in range(
                1, int((window.end - window.start).total_seconds() // 60) + 1
            )
            if window.start + timedelta(minutes=minute, seconds=2) <= self.cutoff
        )
        if tuple(sorted(set(ends))) != ends:
            raise ValueError("LIVE_RECOVERY_SESSION_INVALID")
        return ends


def _recoverable_minutes(request, ends, existing, *, minute_gap_fill):
    missing = set(ends) - existing.keys()
    if minute_gap_fill:
        # The deadline is inclusive for normal forward publication. Pin this check to the request cutoff.
        return {end for end in missing if request.cutoff - end > FORWARD_MAX_DELAY}
    return missing


def _recovery_additions(request, source, existing, *, minute_gap_fill=False):
    """Keep stored facts and derive only complete buckets from the resulting series."""
    ends = request.endpoints()
    missing = _recoverable_minutes(request, ends, existing[0], minute_gap_fill=minute_gap_fill)
    source_ends = tuple(v.bar_end for v in source)
    if minute_gap_fill:
        if tuple(sorted(set(source_ends))) != source_ends or not set(source_ends) <= set(ends):
            raise ValueError("LIVE_RECOVERY_COVERAGE_INVALID")
    elif source_ends != ends:
        raise ValueError("LIVE_RECOVERY_COVERAGE_INVALID")
    if any(v.trading_day != request.trading_day for v in source):
        raise ValueError("LIVE_RECOVERY_TRADING_DAY_INVALID")
    if not minute_gap_fill and any(v.bar_end in existing[0] and existing[0][v.bar_end] != v for v in source):
        raise ValueError("LIVE_BAR_CONFLICT")
    additions: list[list[CanonicalBar]] = [[v for v in source if v.bar_end in missing]]
    # Derive from the facts the Live reader will actually see after the commit.
    by_end = {**existing[0], **{v.bar_end: v for v in additions[0]}}
    for index, frequency in enumerate(_FREQUENCIES[1:], 1):
        derived = []
        valid_ends = set()
        for session in request.sessions:
            buckets = {
                bucket_window_for_bar(session, frequency, end)
                for end in ends
                if session.start < end <= session.end
            }
            for bucket in sorted(buckets, key=lambda v: v.start):
                bucket_ends = tuple(
                    bucket.start + timedelta(minutes=i)
                    for i in range(
                        1, int((bucket.end - bucket.start).total_seconds() // 60) + 1
                    )
                )
                if any(end not in by_end for end in bucket_ends):
                    continue
                bar = aggregate_from_1m(
                    tuple(by_end[end] for end in bucket_ends),
                    target_frequency=frequency,
                    sessions=(bucket,),
                )[0]
                valid_ends.add(bar.bar_end)
                previous = existing[index].get(bar.bar_end)
                if previous is not None and previous != bar:
                    raise ValueError("LIVE_BAR_CONFLICT")
                if previous is None:
                    derived.append(bar)
        if any(end not in valid_ends for end in existing[index]):
            raise ValueError("LIVE_RECOVERY_SESSION_INVALID")
        additions.append(derived)
    if minute_gap_fill and missing and not any(additions):
        raise ValueError("LIVE_RECOVERY_COVERAGE_INVALID")
    return additions


def _validated_recovery_clock(now: datetime, cutoff: datetime) -> datetime:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("LIVE_RECOVERY_CLOCK_INVALID")
    now = now.astimezone(UTC)
    if not timedelta(0) <= now - cutoff <= timedelta(seconds=60):
        raise ValueError("LIVE_RECOVERY_CLOCK_INVALID")
    return now


@dataclass(frozen=True, slots=True)
class _RecoverySnapshot:
    subscription: str
    state_raw: str | None
    state: LiveRecoveryState | None
    before: tuple[tuple[str, ...], ...]
    existing: tuple[dict[datetime, CanonicalBar], ...]


def _read_recovery_snapshot(store, request, ends) -> _RecoverySnapshot:
    redis = store._redis
    subscription_key = store._subscription_key(request.trading_day)
    subscription = redis.get(subscription_key)
    if subscription is None or json.loads(_as_text(subscription)) != dict(
        request.snapshot
    ):
        raise ValueError("LIVE_RECOVERY_SNAPSHOT_DRIFT")
    subscription = _as_text(subscription)
    state_key = store._recovery_key(
        request.trading_day, request.symbol, request.contract
    )
    raw_state = redis.get(state_key)
    state_raw = None if raw_state is None else _as_text(raw_state)
    state = store.recovery_state(request.trading_day, request.symbol, request.contract)
    before = []
    existing = []
    for frequency in _FREQUENCIES:
        raw = tuple(
            _as_text(v)
            for v in redis.zrangebyscore(
                store._bars_key(request.trading_day, request.symbol, frequency),
                "-inf",
                _epoch_millis(ends[-1]),
            )
        )
        observations = tuple(
            _bar_observation_from_payload(
                v,
                symbol=request.symbol,
                expected_contract=request.contract,
            ).bar
            for v in raw
        )
        if len({v.bar_end for v in observations}) != len(observations):
            raise ValueError("LIVE_RECOVERY_DUPLICATE")
        if any(v.trading_day != request.trading_day for v in observations):
            raise ValueError("LIVE_RECOVERY_TRADING_DAY_INVALID")
        before.append(raw)
        existing.append({v.bar_end: v for v in observations})
    expected = set(ends)
    if any(end not in expected for end in existing[0]):
        raise ValueError("LIVE_RECOVERY_SESSION_INVALID")
    return _RecoverySnapshot(subscription, state_raw, state, tuple(before), tuple(existing))


def recover_product(
    store: RedisLiveStore,
    request: LiveRecoveryRequest,
    fetch: Callable[[LiveRecoveryRequest], tuple[CanonicalBar, ...]],
    *,
    clock: Callable[[], datetime],
    commit_guard: Callable[[], ContextManager] = nullcontext,
    minute_gap_fill: bool = False,
) -> str:
    """Validate the recovery input against the completed prefix and add only absent facts."""
    return _recover_product(
        store, request, fetch, clock=clock, commit_guard=commit_guard,
        claim_attempt=_claim_regular_attempt, minute_gap_fill=minute_gap_fill,
    )


def _claim_regular_attempt(redis, budget_key, circuit_key, cutoff):
    return redis.eval(
        CLAIM_ATTEMPT, 2, budget_key, circuit_key,
        _epoch_millis(cutoff), _LIVE_TTL_SECONDS,
    ) == 1


def _minute_source_frontier(stream: ObservationStream, request: LiveRecoveryRequest,
                            missing: set[datetime]) -> tuple[str, str]:
    """Leave already recorded originals to Live before creating display-only bars."""
    day = request.trading_day
    try:
        if stream.registered_day("live") != day:
            raise RuntimeError("LIVE_RECOVERY_BUSY")
        cursor = stream.cursor("live", day)
        tail = stream.tail(day)
        if cursor == tail:
            return cursor, tail
        pending = stream.read("live", day, count=1024, after=cursor, through=tail)
        if not pending or pending[-1].stream_id != tail:
            raise RuntimeError("LIVE_RECOVERY_BUSY")
        channel = live_bar_channel(request.symbol, BarFrequency.M1.value)
        if any(event.channel == channel and event.data.get("contract") == request.contract
               and datetime.fromisoformat(event.data["bar_end"]) in missing for event in pending):
            raise RuntimeError("LIVE_RECOVERY_BUSY")
    except (KeyError, TypeError, ValueError):
        raise ValueError("LIVE_RECOVERY_SOURCE_INVALID") from None
    return cursor, tail


def _recover_product(store, request, fetch, *, clock, commit_guard, claim_attempt, minute_gap_fill=False):
    """Shared validation/CAS path; public callers retain the ordinary three claims."""
    ends = request.endpoints()
    if not ends:
        return "NO_GAP"
    redis = store._redis
    subscription_key = store._subscription_key(request.trading_day)
    state_key = store._recovery_key(request.trading_day, request.symbol, request.contract)
    minute_source = ObservationStream(redis, kind="source") if minute_gap_fill else None
    with commit_guard():
        initial = _read_recovery_snapshot(store, request, ends)
        missing = _recoverable_minutes(request, ends, initial.existing[0], minute_gap_fill=minute_gap_fill)
        if missing and minute_source is not None:
            _minute_source_frontier(minute_source, request, missing)
        if not missing:
            source = tuple(initial.existing[0][end] for end in ends if end in initial.existing[0])
            if not any(_recovery_additions(request, source, initial.existing, minute_gap_fill=minute_gap_fill)):
                if len(source) != len(ends):
                    raise RuntimeError("LIVE_RECOVERY_BUSY")
                return "NO_GAP"
    if missing:
        # A stale queued request cannot commit; leave its provider budget intact
        # for the next normally scheduled foreground request with a fresh cutoff.
        _validated_recovery_clock(clock(), request.cutoff)
        # Budget is persisted before the provider call, including failures/restarts.
        active_session = next(
            (w for w in reversed(request.sessions) if w.start <= request.cutoff), None
        )
        if active_session is None:
            raise ValueError("LIVE_RECOVERY_SESSION_INVALID")
        budget_key = f"{state_key}:attempt:{active_session.start.isoformat()}"
        circuit_key = f"live:recovery:circuit:{request.trading_day.isoformat()}"
        if not claim_attempt(redis, budget_key, circuit_key, request.cutoff):
            return "RETRY_BUDGET_BLOCKED"
        try:
            source = fetch(request)
        except Exception as exc:
            # Only stable public classifications are recorded; never provider text.
            if str(exc) in ("PROVIDER_QUOTA_EXHAUSTED", "PROVIDER_ACCESS_DENIED"):
                redis.set(circuit_key, "STOPPED", ex=_LIVE_TTL_SECONDS)
            raise
    with commit_guard():
        current = _read_recovery_snapshot(store, request, ends)
        if (
            current.subscription != initial.subscription
            or current.state_raw != initial.state_raw
            or any(
                not set(old).issubset(new)
                for old, new in zip(initial.before, current.before, strict=True)
            )
        ):
            raise ValueError("LIVE_RECOVERY_SNAPSHOT_DRIFT")
        # Normal completed writes may have filled part or all of the request
        # while the provider was outside the lock. Never overwrite their facts.
        additions = _recovery_additions(request, source, current.existing, minute_gap_fill=minute_gap_fill)
        if not any(additions):
            if len(current.existing[0]) != len(ends):
                raise RuntimeError("LIVE_RECOVERY_BUSY")
            return "NO_GAP"
        source_fence = ()
        if minute_source is not None and additions[0]:
            cursor, tail = _minute_source_frontier(minute_source, request, {bar.bar_end for bar in additions[0]})
            source_fence = ("", request.trading_day.isoformat(), cursor, tail)
        state = current.state
        committed_at = _validated_recovery_clock(clock(), request.cutoff)
        through = max(committed_at, state.recovered_through) if state else committed_at
        payload = _compact_json(
            {
                "revision": state.revision + 1 if state else 1,
                "recovered_through": through.isoformat(),
            }
        )
        provenance = {"recovery_policy": MINUTE_GAP_FILL_POLICY} if minute_gap_fill else {}
        plan = json.dumps(
            [
                {
                    "before": raw,
                    "add": [
                        {
                            "score": _epoch_millis(v.bar_end),
                            "payload": _compact_json(
                                {**_bar_payload(v, contract=request.contract), **provenance}
                            ),
                            **({"identity": completed_observation_id(
                                request.trading_day, request.contract, frequency.value, v.bar_end,
                            )} if minute_gap_fill else {}),
                        }
                        for v in bars
                    ],
                }
                for raw, bars, frequency in zip(current.before, additions, _FREQUENCIES, strict=True)
            ],
            separators=(",", ":"),
        )
        keys = [
            subscription_key,
            state_key,
            *(
                store._bars_key(request.trading_day, request.symbol, f)
                for f in _FREQUENCIES
            ),
        ]
        if minute_gap_fill:
            keys.append(ObservationStream(redis, kind="completed").identity_key(request.trading_day))
        if source_fence:
            keys.extend((minute_source.registration_key("live"), minute_source.cursor_key("live", request.trading_day),
                         minute_source.key(request.trading_day)))
        try:
            result = redis.eval(
                COMMIT_RECOVERY,
                len(keys),
                *keys,
                current.subscription,
                current.state_raw or "",
                plan,
                _epoch_millis(ends[-1]),
                payload,
                _LIVE_TTL_SECONDS,
                *source_fence,
            )
        except RedisError:
            raise RuntimeError("LIVE_RECOVERY_COMMIT_UNKNOWN") from None
        if result == -5:
            raise ValueError("LIVE_RECOVERY_ORIGINAL_EXISTS")
        if result == -6:
            raise RuntimeError("LIVE_RECOVERY_BUSY")
        if result != 1:
            raise ValueError("LIVE_RECOVERY_SNAPSHOT_DRIFT")
        return "RECOVERED"


class LiveRecoveryWorker:
    """One grouped background job, at least 60 seconds apart; lazy provider factory."""

    def __init__(
        self,
        store: RedisLiveStore,
        fetch_factory,
        *,
        clock: Callable[[], datetime],
        guard_factory: Callable[[str], ContextManager] | None = None,
        minute_gap_fill: bool = False,
    ):
        self._store = store
        self._fetch_factory = fetch_factory
        self._clock = clock
        self._guard_factory = guard_factory
        self._minute_gap_fill = minute_gap_fill
        self._stopping = Event()
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="live-recovery"
        )
        self._future: Future | None = None
        self._next_at: datetime | None = None
        self.outcomes: tuple[tuple[str, str], ...] = ()

    def due(self, now: datetime) -> bool:
        return not self._stopping.is_set() and (self._future is None or self._future.done()) and (
            self._next_at is None or now >= self._next_at
        )

    def schedule(
        self, requests: tuple[LiveRecoveryRequest, ...], now: datetime
    ) -> None:
        if self._stopping.is_set() or (self._future is not None and not self._future.done()):
            return
        if self._next_at is not None and now < self._next_at:
            return
        if not requests:
            return
        self._next_at = now + timedelta(seconds=60)
        self._future = self._executor.submit(self._run, requests)

    def close(self) -> None:
        self._stopping.set()
        self._executor.shutdown(wait=True, cancel_futures=True)

    def _run(self, requests: tuple[LiveRecoveryRequest, ...]) -> None:
        fetch = None

        def lazy_fetch(request):
            nonlocal fetch
            if fetch is None:
                fetch = self._fetch_factory()
            return fetch(request)

        outcomes = []
        guard_factory = self._guard_factory
        for request in requests:
            if self._stopping.is_set():
                break
            try:
                result = recover_product(
                    self._store,
                    request,
                    lazy_fetch,
                    clock=self._clock,
                    commit_guard=(lambda: guard_factory(request.symbol))
                    if guard_factory
                    else nullcontext,
                    minute_gap_fill=self._minute_gap_fill,
                )
            except (
                Exception
            ) as exc:  # provider/Redis boundary: never emit raw error text
                allowed = {
                    "LIVE_RECOVERY_SNAPSHOT_DRIFT",
                    "LIVE_RECOVERY_CLOCK_INVALID",
                    "LIVE_RECOVERY_COMMIT_UNKNOWN",
                    "LIVE_RECOVERY_BUSY",
                    "PROVIDER_QUOTA_EXHAUSTED",
                    "PROVIDER_ACCESS_DENIED",
                    "LIVE_BAR_CONFLICT",
                    "LIVE_RECOVERY_COVERAGE_INVALID",
                    "LIVE_RECOVERY_SESSION_INVALID",
                    "LIVE_RECOVERY_SOURCE_INVALID",
                    "LIVE_RECOVERY_CONTRACT_INVALID",
                    "LIVE_RECOVERY_ORIGINAL_EXISTS",
                    "LIVE_RECOVERY_TRADING_DAY_INVALID",
                    "PROVIDER_UNAVAILABLE",
                    "RQDATA_TURNOVER_INVALID",
                }
                result = str(exc) if str(exc) in allowed else "LIVE_RECOVERY_FAILED"
            if result != "NO_GAP":
                logging.getLogger(__name__).info(
                    result,
                    extra={
                        "diagnostic_fields": {
                            "symbol": request.symbol,
                            "contract": request.contract,
                            "trading_day": request.trading_day.isoformat(),
                        }
                    },
                )
            outcomes.append((request.symbol, result))
            if result == "LIVE_RECOVERY_COMMIT_UNKNOWN":
                self._stopping.set()
                break
        self.outcomes = tuple(outcomes)
