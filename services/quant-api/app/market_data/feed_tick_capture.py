"""Optional one-shot evidence from the existing Feed transport."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Event, Lock, Thread

from app.market_data.domain import normalize_contract_for_symbol
from app.market_data.session_clock import SHANGHAI
from app.market_data.tick_market import decode_rqdata_tick
from app.runtime_handover import HandoverError, _read, runtime_directory

_LOG = logging.getLogger(__name__)
_QUEUE_LIMIT = 2048
_FRAME_LIMIT = 16384
_FILE_LIMIT = 16 * 1024 * 1024
_FIELDS = frozenset({
    "action", "channel", "order_book_id", "datetime", "trading_date", "last", "volume",
    "total_turnover", "open_interest", "ask", "ask_vol", "bid", "bid_vol",
})


@dataclass(frozen=True)
class CaptureRequest:
    symbol: str
    contract: str
    trading_day: date
    start: datetime
    end: datetime
    sessions: tuple[tuple[datetime, datetime], ...]
    feed_commit: str

    @classmethod
    def from_document(cls, document):
        try:
            if set(document) != {"symbol", "contract", "trading_day", "start_at", "end_at", "sessions", "feed_commit"}:
                raise ValueError
            symbol, contract = document["symbol"], document["contract"]
            day, commit = date.fromisoformat(document["trading_day"]), document["feed_commit"]
            start, end = (datetime.fromisoformat(document[key]) for key in ("start_at", "end_at"))
            sessions = tuple((datetime.fromisoformat(first), datetime.fromisoformat(last))
                             for first, last in document["sessions"])
            if (not re.fullmatch(r"[a-z]{1,4}", symbol) or normalize_contract_for_symbol(symbol, contract) != contract
                    or not re.fullmatch(r"[a-f0-9]{40}", commit)
                    or start.utcoffset() is None or end.utcoffset() is None
                    or not timedelta(minutes=3) <= end - start <= timedelta(minutes=15)
                    or start.astimezone(SHANGHAI).date() == end.astimezone(SHANGHAI).date()
                    or day != end.astimezone(SHANGHAI).date()
                    or not 1 <= len(sessions) <= 12
                    or any(first.utcoffset() is None or last.utcoffset() is None or first >= last
                           for first, last in sessions)
                    or not any(first <= start < end <= last for first, last in sessions)):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("TICK_CAPTURE_SCOPE_INVALID") from None
        return cls(symbol, contract, day, start, end, sessions, commit)

    def header(self):
        return {
            "symbol": self.symbol, "contract": self.contract, "trading_day": self.trading_day.isoformat(),
            "sessions": [[first.isoformat(), last.isoformat()] for first, last in self.sessions],
            "started_at": self.start.isoformat(), "planned_end_at": self.end.isoformat(),
            "feed_commit": self.feed_commit, "capture_source": "existing_feed_transport",
            "tls_certificate_verification": "required",
        }


class TickCapture:
    """A bounded FIFO. The caller never parses JSON or writes a file."""

    def __init__(self, request, directory, *, clock=lambda: datetime.now(UTC), armed=True):
        self.request, self.directory, self.clock = request, directory, clock
        self.channel = f"tick_{request.contract}"
        self._needle = f'"{self.channel}"'
        self._binary_needle = self._needle.encode("ascii")
        self._queue = Queue(maxsize=_QUEUE_LIMIT)
        self._guard = Lock()
        self._armed = Event()
        if armed:
            self._armed.set()
        self._sealed = False
        self._failure = None

    def offer(self, raw, *, client_id, generation):
        if not self._armed.is_set() or not isinstance(raw, (bytes, str)):
            return
        needle = self._binary_needle if isinstance(raw, bytes) else self._needle
        if needle not in raw:
            return
        with self._guard:
            received = self.clock()
            if self._sealed or self._failure is not None or not self.request.start <= received < self.request.end:
                return
            if len(raw) > _FRAME_LIMIT:
                self._failure = "frame_limit"
                return
            try:
                self._queue.put_nowait((received, (client_id, generation), raw))
            except Full:
                self._failure = "queue_overflow"

    def invalidate(self):
        with self._guard:
            if not self._sealed:
                self._failure = "enqueue_failed"

    def write(self):
        start_key = self.request.start.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        partial = self.directory / f"{self.request.contract}-{start_key}.partial"
        complete = partial.with_suffix(".jsonl")
        try:
            if os.path.lexists(complete):
                return
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                reason, count = self._write_stream(stream)
                stream.flush()
                os.fsync(stream.fileno())
            if reason == "window_elapsed" and count:
                # A complete name is published only after a sealed payload and footer.
                os.link(partial, complete, follow_symlinks=False)
                partial.unlink()
        except (OSError, ValueError, TypeError):
            _LOG.warning("TICK_CAPTURE_UNAVAILABLE")
        finally:
            with self._guard:
                self._sealed = True

    def _write_stream(self, stream):
        def encode(value):
            return (json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n").encode()

        size = stream.write(encode(self.request.header()))
        connections = {}
        observed_days = set()
        prior_receive = None
        count = 0
        reason = None
        while reason is None:
            with self._guard:
                if self.clock() >= self.request.end or self._failure is not None:
                    self._sealed = True
                sealed = self._sealed
                failure = self._failure
            try:
                received, transport, raw = self._queue.get_nowait() if sealed else self._queue.get(timeout=0.25)
            except Empty:
                if sealed:
                    expected_days = {instant.astimezone(SHANGHAI).date()
                                     for instant in (self.request.start, self.request.end)}
                    reason = failure or ("window_elapsed" if expected_days <= observed_days else "midnight_unproven")
                continue
            payload = json.loads(raw)
            if (not isinstance(payload, dict) or payload.get("action") != "feed"
                    or payload.get("channel") != self.channel or payload.get("order_book_id") != self.request.contract):
                continue
            connection = connections.setdefault(transport, len(connections) + 1)
            tick = decode_rqdata_tick(payload, trading_day=self.request.trading_day,
                                      received_at=received, connection=connection)
            if tick is None:
                reason = "invalid_tick"
                continue
            if prior_receive is not None and received < prior_receive:
                reason = "clock_regression"
                continue
            prior_receive = received
            observed_days.add(tick.observed_at.astimezone(SHANGHAI).date())
            encoded = encode({"received_at": received.isoformat(), "connection": connection,
                              "payload": {key: payload[key] for key in payload.keys() & _FIELDS}})
            if size + len(encoded) + 512 > _FILE_LIMIT:
                reason = "file_limit"
                continue
            size += stream.write(encoded)
            count += 1
        stream.write(encode({"capture_end": {"reason": reason, "ended_at": self.clock().isoformat(),
                                             "counts": {self.channel: count}}}))
        return reason, count


def _bound_feed_process():
    from app.core.env import PROJECT_ROOT
    from app.runtime_bindings import resolve_service_binding
    from app.runtime_handover import read_service_state
    from app.runtime_identity import launchd_environments, read_launchd_service, verify_loaded_service

    binding = resolve_service_binding("market-feed")
    if (binding is None or not binding.enabled or Path(binding.root) != PROJECT_ROOT
            or binding.commit != os.environ.get("GUIYI_RUNTIME_COMMIT")
            or binding.tag != os.environ.get("GUIYI_RUNTIME_TAG")
            or str(binding.generation) != os.environ.get("GUIYI_RUNTIME_GENERATION")):
        return False
    state = read_service_state("market-feed")
    if not state or (state.get("pid"), state.get("phase"), state.get("generation")) != (
            os.getpid(), "active", binding.generation):
        return False
    loaded = read_launchd_service(binding.label, root=PROJECT_ROOT)
    if loaded is None:
        return False
    identified = verify_loaded_service(loaded, root=PROJECT_ROOT, commit=binding.commit)
    return identified.get("pid") == str(os.getpid()) and any(
        env.get("GUIYI_RUNTIME_TAG") == binding.tag and env.get("GUIYI_RUNTIME_GENERATION") == str(binding.generation)
        for env in launchd_environments(loaded)
    )


def _run_if_bound(recorder):
    try:
        if not _bound_feed_process() or recorder.clock() >= recorder.request.start:
            raise ValueError
        evidence = recorder.directory
        evidence.mkdir(mode=0o700, exist_ok=True)
        info = evidence.lstat()
        if (evidence.resolve(strict=True) != evidence or not evidence.is_dir()
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError
        recorder._armed.set()
        recorder.write()
    except (HandoverError, OSError, ValueError):
        _LOG.warning("TICK_CAPTURE_UNAVAILABLE")


@lru_cache(maxsize=1)
def open_feed_capture():
    """Read a private capture request only in a bound, explicitly selected Feed build."""
    if os.environ.get("GUIYI_RUNTIME_HANDOVER_ENABLED") != "1" or os.environ.get("GUIYI_MARKET_SOURCE") != "rqdata_tick":
        return None
    directory = runtime_directory()
    try:
        if directory.resolve() != directory:
            raise ValueError
        raw = _read(directory / "feed-tick-capture.json")
        if raw is None:
            return None
        request = CaptureRequest.from_document(raw)
        now = datetime.now(UTC)
        if request.feed_commit != os.environ.get("GUIYI_RUNTIME_COMMIT") or not timedelta(0) < request.start - now <= timedelta(hours=12):
            raise ValueError
        evidence = directory / "feed-tick-captures"
        recorder = TickCapture(request, evidence, armed=False)
        Thread(target=_run_if_bound, args=(recorder,), name="feed-tick-capture", daemon=True).start()
        return recorder
    except (HandoverError, OSError, RuntimeError, ValueError):
        _LOG.warning("TICK_CAPTURE_UNAVAILABLE")
        return None
