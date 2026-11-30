"""Typed completed Live observation capture through MarketReadService."""

from __future__ import annotations

from app.reference_trading.recording_scope import LIVE_FREQUENCIES

from collections.abc import Callable
from datetime import date, datetime
from hashlib import sha256
import json

from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
from app.market_data.market_read_service import MarketReadService
from app.reference_trading.capture import ForwardCapture
from guiyi_quant.reference_trading import StreamIdentity
from guiyi_quant.reference_trading.htdy import CONTEXT_BARS
from guiyi_quant.newow.product_contracts import ProductFrequency, ProductStrategy
from guiyi_quant.newow.product_identity import InputQualityPolicy


class ForwardInputUnavailable(RuntimeError):
    def __init__(
        self, code: str, *, trading_day: date | None = None,
        endpoints: tuple[datetime, ...] = (),
    ):
        super().__init__(code)
        self.trading_day = trading_day
        self.endpoints = endpoints


def _bar_wire(bar) -> dict[str, object]:
    return {
        "bar_end": bar.bar_end.isoformat(), "trading_day": bar.trading_day.isoformat(),
        "open": str(bar.open), "high": str(bar.high), "low": str(bar.low),
        "close": str(bar.close), "volume": str(bar.volume),
        "turnover": None if bar.turnover is None else str(bar.turnover),
        "open_interest": None if bar.open_interest is None else str(bar.open_interest),
    }


def capture_htdy_live(
    market_read: MarketReadService, identity: StreamIdentity, *,
    revision_id: str, generation: int, after: datetime | None,
    now: datetime, wake_kind: str, event_bar_end: datetime | None = None,
    owner_segments: Callable[[StreamIdentity, str, date, datetime], tuple[str, str]],
    observation=None, expected_endpoints=None, check_cancelled=lambda: None,
) -> ForwardCapture | None:
    """Capture one genuine live wake; scanning a missed Bar never invents first_seen."""
    check_cancelled()
    if (identity.strategy_code != "htdy" or identity.frequency not in {"15m", "60m"}
            or wake_kind not in {"live_event", "scan"}):
        raise ValueError("FORWARD_INPUT_IDENTITY_INVALID")
    # The accepted 60m route requires a durable original. A scanner or a current
    # snapshot cannot establish the first-seen knowledge time of an earlier Bar.
    if identity.frequency == "60m" and (wake_kind != "live_event" or observation is None):
        raise ForwardInputUnavailable("FIRST_SEEN_NOT_PROVEN")
    query = SeriesPageQuery(
        SeriesKind.ACTUAL_DOMINANT, identity.product.upper(),
        BarFrequency(identity.frequency), limit=CONTEXT_BARS,
    )
    journal_proof = {}
    if observation is not None:
        from app.market_data.live_market import _bar_from_payload
        from app.market_data.domain import normalize_contract_for_symbol
        from app.market_data.market_read_service import MarketObservationSnapshot
        try:
            raw = observation.data
            original = _bar_from_payload(json.dumps(raw, allow_nan=False))
            contract = raw["contract"]
            received = observation.raw_received_at or observation.source_observed_at
            if (observation.channel != f"live:bar:{identity.product.lower()}:{identity.frequency}"
                    or observation.trading_day != original.trading_day
                    or not observation.notification_eligible or not observation.stream_id
                    or observation.confirmed_at != now or original.bar_end >= now
                    or received > now
                    or normalize_contract_for_symbol(identity.product.lower(), contract) != contract):
                raise ValueError("identity")
        except (KeyError, TypeError, ValueError) as exc:
            raise ForwardInputUnavailable("LIVE_EVENT_IDENTITY_CONFLICT") from exc
        if after is not None and original.bar_end <= after:
            return None
        snapshot = MarketObservationSnapshot(state=None, source="realtime",
            trading_day=original.trading_day, contract=contract, bars=(original,))
        journal_proof = {"observation_id": observation.observation_id,
            "journal_id": observation.stream_id, "raw_received_at": received.isoformat(),
            "confirmed_at": now.isoformat()}
    else:
        snapshot = market_read.observation_snapshot(query, after, now)
    if snapshot.source == "unavailable":
        raise ForwardInputUnavailable("LIVE_SOURCE_UNAVAILABLE")
    if snapshot.source == "none" or not snapshot.bars:
        return None
    if snapshot.source != "realtime":
        raise ForwardInputUnavailable("LIVE_SOURCE_UNAVAILABLE")
    if wake_kind != "live_event" or len(snapshot.bars) != 1:
        raise ForwardInputUnavailable(
            "FIRST_SEEN_NOT_PROVEN", trading_day=snapshot.trading_day,
            endpoints=tuple(bar.bar_end for bar in snapshot.bars),
        )
    latest = snapshot.bars[0]
    if wake_kind == "live_event" and latest.bar_end != event_bar_end:
        raise ForwardInputUnavailable(
            "LIVE_EVENT_IDENTITY_CONFLICT", trading_day=latest.trading_day,
        )
    if identity.frequency == "60m" and expected_endpoints is None:
        raise ForwardInputUnavailable("HTDY_ENDPOINT_AUTHORITY_REQUIRED")
    if expected_endpoints is not None:
        endpoints = expected_endpoints(identity, snapshot.contract, latest.trading_day, after, latest.bar_end)
        if endpoints != (latest.bar_end,):
            raise ForwardInputUnavailable("OBSERVATION_GAP", trading_day=latest.trading_day,
                endpoints=endpoints or (latest.bar_end,))
    check_cancelled()
    window = market_read.bars_until(
        query, trading_day=latest.trading_day, end=latest.bar_end,
        limit=CONTEXT_BARS,
    )
    if (
        len(window.bars) != CONTEXT_BARS
        # H1 eligibility was frozen in the validated completed original above.
        # A later recovery watermark cannot revoke that first-seen evidence.
        # Snapshot/legacy readers still need current-window eligibility.
        or (not window.notification_eligible
            and not (identity.frequency == "60m" and observation is not None))
        or window.contract != snapshot.contract
        or window.cutoff != latest.bar_end
        or window.bars[-1] != latest
    ):
        raise ForwardInputUnavailable("HTDY_WINDOW_UNAVAILABLE")
    market_read.validate_observation_window(window, context_bars=CONTEXT_BARS)
    if observation is not None:
        market_read.assert_window_current(window)
    check_cancelled()
    owner_id, calculation_id = owner_segments(
        identity, window.contract, latest.trading_day, latest.bar_end,
    )
    if not owner_id or not calculation_id:
        raise ForwardInputUnavailable("OWNER_UNAVAILABLE")
    # Equality proves the market tail, but Decimal scale can differ from the
    # original. Bind the capture and window hash to the original encoding.
    context = (*window.bars[:-1], latest) if observation is not None else window.bars
    bars = [_bar_wire(bar) for bar in context]
    window_hash = sha256(json.dumps(bars, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return ForwardCapture(
        stream_id=identity.stream_id, revision_id=revision_id, generation=generation,
        source_key=f"{window.contract}:{latest.bar_end.isoformat()}",
        bar_end=latest.bar_end, observed_at=now, source_kind="completed_live",
        input_payload={"bars": bars, "bar_contracts": list(window.bar_contracts),
                       "contract": window.contract,
                       "trading_day": latest.trading_day.isoformat(),
                       **({"bar": bars[-1]} if observation is not None else {})},
        source_proof={"window_sha256": window_hash, "owner_segment_id": owner_id,
                      "calculation_segment_id": calculation_id,
                      "source": snapshot.source, "frequency": identity.frequency,
                      "event_bar_end": latest.bar_end.isoformat(), **journal_proof},
        eligibility="first_seen",
    )


def capture_subing_live(
    market_read: MarketReadService, identity: StreamIdentity, *,
    revision_id: str, generation: int, after: datetime | None,
    now: datetime, wake_kind: str, event_bar_end: datetime | None = None,
    owner_segments: Callable[[StreamIdentity, str, date, datetime], tuple[str, str]],
    expected_endpoints: Callable[[StreamIdentity, str, date, datetime | None, datetime], tuple[datetime, ...]],
    owner_started_at=None, prior_owner_segment_id=None, prior_calculation_segment_id=None, observation=None, checkpoint_watermark=...,
    retained_observations=(), check_cancelled=lambda: None,
) -> ForwardCapture | None:
    """Capture one completed SuBing Bar only when Session continuity is proven."""
    if identity.strategy_code.replace("-", "_") != "subing_reference" or identity.frequency not in {"5m", "15m", "30m", "60m"}:
        raise ValueError("FORWARD_INPUT_IDENTITY_INVALID")
    if wake_kind not in {"live_event", "scan"}:
        raise ValueError("FORWARD_INPUT_WAKE_INVALID")
    query = SeriesPageQuery(
        SeriesKind.ACTUAL_DOMINANT, identity.product.upper(),
        BarFrequency(identity.frequency), limit=2,
    )
    journal_proof = {}
    if observation is not None:
        from app.market_data.live_market import _bar_from_payload
        from app.market_data.market_read_service import MarketObservationSnapshot
        from app.market_data.domain import normalize_contract_for_symbol
        try:
            raw = observation.data
            original = _bar_from_payload(json.dumps(raw, allow_nan=False))
            contract = raw["contract"]
            if (observation.channel != f"live:bar:{identity.product.lower()}:{identity.frequency}"
                    or observation.trading_day != original.trading_day
                    or not observation.notification_eligible or not observation.stream_id
                    or observation.confirmed_at != now or original.bar_end > now
                    or normalize_contract_for_symbol(identity.product.lower(), contract) != contract):
                raise ValueError("identity")
        except (KeyError, TypeError, ValueError) as exc:
            raise ForwardInputUnavailable("LIVE_EVENT_IDENTITY_CONFLICT") from exc
        if after is not None and original.bar_end <= after:
            return None
        snapshot = MarketObservationSnapshot(state=None, source="realtime",
            trading_day=original.trading_day, contract=contract, bars=(original,))
        received = observation.raw_received_at or observation.source_observed_at
        if received > now:
            raise ForwardInputUnavailable("LIVE_EVENT_IDENTITY_CONFLICT")
        journal_proof = {"journal_id": observation.stream_id, "raw_received_at": received.isoformat(),
                         "confirmed_at": now.isoformat()}
    else:
        snapshot = market_read.observation_snapshot(query, after, now)
    if snapshot.source == "unavailable":
        raise ForwardInputUnavailable("LIVE_SOURCE_UNAVAILABLE")
    if snapshot.source == "none" or not snapshot.bars:
        return None
    if snapshot.source != "realtime" or not snapshot.contract:
        raise ForwardInputUnavailable("LIVE_SOURCE_UNAVAILABLE")
    if len(snapshot.bars) != 1:
        raise ForwardInputUnavailable(
            "OBSERVATION_GAP", trading_day=snapshot.trading_day,
            endpoints=tuple(item.bar_end for item in snapshot.bars),
        )
    bar = snapshot.bars[0]
    if wake_kind == "live_event" and bar.bar_end != event_bar_end:
        raise ForwardInputUnavailable("LIVE_EVENT_IDENTITY_CONFLICT")
    endpoints = expected_endpoints(identity, snapshot.contract, bar.trading_day, after, bar.bar_end)
    if endpoints != (bar.bar_end,):
        raise ForwardInputUnavailable(
            "OBSERVATION_GAP", trading_day=bar.trading_day,
            endpoints=endpoints,
        )
    owner_id, calculation_id = owner_segments(identity, snapshot.contract, bar.trading_day, bar.bar_end)
    if not owner_id or not calculation_id:
        raise ForwardInputUnavailable("OWNER_UNAVAILABLE")
    warmup_payload = {}
    check_cancelled()
    if identity.observation_policy_version == "subing_physical_prefix_forward_v2" and (
        after is None or (prior_owner_segment_id, prior_calculation_segment_id) != (owner_id, calculation_id)
    ):
        if callable(retained_observations):
            retained_observations = retained_observations()
        from app.market_data.market_read_service import MarketReadWindow, MarketReadWindowError
        from app.reference_trading.subing_forward import subing_warmup_checkpoint
        window = MarketReadWindow(symbol=identity.product.lower(), series_kind="actual_dominant",
            frequency=identity.frequency, trading_day=bar.trading_day, contract=snapshot.contract,
            cutoff=bar.bar_end, bars=(bar,), bar_contracts=(snapshot.contract,))
        try:
            replay = (market_read.retained_contract_replay_window(window, observations=retained_observations)
                      if retained_observations else market_read.current_contract_replay_window(window, after=None))
        except MarketReadWindowError as exc:
            if retained_observations:
                cause = exc.__cause__
                code = getattr(cause, "code", None)
                if str(exc) == "MARKET_READ_RETAINED_ORIGINAL_INVALID":
                    raise ForwardInputUnavailable("SUBING_RETAINED_ORIGINAL_CONFLICT") from exc
                if code == "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE":
                    missing_day = getattr(cause, "context", {}).get("first_missing_day")
                    try:
                        missing_day = date.fromisoformat(str(missing_day))
                    except (ValueError, TypeError):
                        raise ForwardInputUnavailable("SUBING_HISTORY_INPUT_INVALID") from exc
                    if missing_day >= bar.trading_day:
                        raise ForwardInputUnavailable("OBSERVATION_GAP", trading_day=bar.trading_day) from exc
                elif code not in {"DATASET_OR_PARTITION_MISSING", "MAPPED_CONTRACT_DATASET_MISSING"}:
                    raise ForwardInputUnavailable("SUBING_HISTORY_INPUT_INVALID") from exc
            raise ForwardInputUnavailable("SUBING_PHYSICAL_PREFIX_UNAVAILABLE") from exc
        if not replay.bars or replay.bars[-1] != bar:
            raise ForwardInputUnavailable("SUBING_SOURCE_IDENTITY_INVALID")
        warmup_payload["warmup_checkpoint"] = subing_warmup_checkpoint(
            identity, snapshot.contract, owner_id, calculation_id, replay.bars[:-1],
            check_cancelled=check_cancelled)
    watermark = after if checkpoint_watermark is ... else checkpoint_watermark
    owner_start = None if owner_started_at is None else owner_started_at(identity, snapshot.contract, bar.trading_day)
    wire = _bar_wire(bar)
    source_hash = sha256(json.dumps(wire, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return ForwardCapture(
        stream_id=identity.stream_id, revision_id=revision_id, generation=generation,
        source_key=f"{snapshot.contract}:{bar.bar_end.isoformat()}",
        bar_end=bar.bar_end, observed_at=now, source_kind="completed_live",
        input_payload={"bar": wire, "contract": snapshot.contract, **warmup_payload},
        source_proof={
            "source_sha256": source_hash, **journal_proof, "owner_started_at": None if owner_start is None else owner_start.isoformat(), "owner_segment_id": owner_id,
            "calculation_segment_id": calculation_id,
            "previous_watermark": None if watermark is None else watermark.isoformat(),
            "expected_endpoints": [item.isoformat() for item in endpoints],
            "frequency": identity.frequency, "source": snapshot.source,
        },
        eligibility="completed_live",
    )


def _newow_strategy(identity: StreamIdentity) -> ProductStrategy:
    code = identity.strategy_code.replace("-", "_")
    if not code.startswith("newow_"):
        raise ValueError("FORWARD_INPUT_IDENTITY_INVALID")
    return ProductStrategy(code.removeprefix("newow_"))


def _newow_capture(
    identity: StreamIdentity, *, revision_id: str, generation: int,
    now: datetime, after: datetime | None, bar: dict[str, object],
    contract: str, owner_id: str, calculation_id: str,
    source_kind: str, source_identity: str, source_bar_sha256: str,
    input_quality_policy: InputQualityPolicy,
) -> ForwardCapture:
    end = datetime.fromisoformat(str(bar["bar_end"]))
    if (
        end.tzinfo is None or now.tzinfo is None or end > now
        or after is not None and end <= after
        or not contract or not owner_id or not calculation_id
        or not source_identity or len(source_bar_sha256) != 64
    ):
        raise ForwardInputUnavailable("NEWOW_SOURCE_IDENTITY_INVALID")
    source_hash = sha256(json.dumps(bar, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return ForwardCapture(
        stream_id=identity.stream_id, revision_id=revision_id, generation=generation,
        source_key=f"{contract}:{end.isoformat()}", bar_end=end,
        observed_at=now, source_kind=source_kind,
        input_payload={
            "bar": bar, "contract": contract, "product": identity.product,
            "source_identity": source_identity,
            "source_bar_sha256": source_bar_sha256,
            "input_quality_policy": input_quality_policy.value,
        },
        source_proof={
            "source_sha256": source_hash, "owner_segment_id": owner_id,
            "calculation_segment_id": calculation_id,
            "previous_watermark": None if after is None else after.isoformat(),
            "expected_endpoints": [end.isoformat()],
            "frequency": identity.frequency, "source": source_kind,
        }, eligibility="completed_observation",
    )


def capture_newow_live(
    market_read: MarketReadService, identity: StreamIdentity, *,
    revision_id: str, generation: int, after: datetime | None,
    now: datetime, wake_kind: str, event_bar_end: datetime | None = None,
    owner_segments: Callable[[StreamIdentity, str, date, datetime], tuple[str, str]],
    expected_endpoints: Callable[[StreamIdentity, str, date, datetime | None, datetime], tuple[datetime, ...]],
    capability_ready: Callable[[StreamIdentity], bool],
) -> ForwardCapture | None:
    """Capture one intraday completed Live Bar without opening the product capability."""
    _newow_strategy(identity)
    if identity.frequency not in LIVE_FREQUENCIES or wake_kind not in {"live_event", "scan"}:
        raise ValueError("FORWARD_INPUT_IDENTITY_INVALID")
    if not capability_ready(identity):
        raise ForwardInputUnavailable("NEWOW_CAPABILITY_CLOSED")
    query = SeriesPageQuery(
        SeriesKind.ACTUAL_DOMINANT, identity.product.upper(), BarFrequency(identity.frequency),
        limit=2,
    )
    snapshot = market_read.newow_completed_observation_snapshot(query, after, now)
    if snapshot.source == "unavailable":
        raise ForwardInputUnavailable("LIVE_SOURCE_UNAVAILABLE")
    if snapshot.source == "none" or not snapshot.bars:
        return None
    if snapshot.source != "realtime" or not snapshot.contract:
        raise ForwardInputUnavailable("LIVE_SOURCE_UNAVAILABLE")
    if len(snapshot.bars) != 1:
        raise ForwardInputUnavailable(
            "OBSERVATION_GAP", trading_day=snapshot.trading_day,
            endpoints=tuple(item.bar_end for item in snapshot.bars),
        )
    bar = snapshot.bars[0]
    if wake_kind == "live_event" and bar.bar_end != event_bar_end:
        raise ForwardInputUnavailable("LIVE_EVENT_IDENTITY_CONFLICT")
    endpoints = expected_endpoints(identity, snapshot.contract, bar.trading_day, after, bar.bar_end)
    if endpoints != (bar.bar_end,):
        raise ForwardInputUnavailable(
            "OBSERVATION_GAP", trading_day=bar.trading_day,
            endpoints=endpoints or (bar.bar_end,),
        )
    owner_id, calculation_id = owner_segments(identity, snapshot.contract, bar.trading_day, bar.bar_end)
    wire = _bar_wire(bar)
    source_bar_sha = sha256(json.dumps(wire, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return _newow_capture(
        identity, revision_id=revision_id, generation=generation, now=now,
        after=after, bar=wire, contract=snapshot.contract, owner_id=owner_id,
        calculation_id=calculation_id, source_kind="completed_live",
        source_identity="market_read_service:completed_live:v1",
        source_bar_sha256=source_bar_sha,
        input_quality_policy=InputQualityPolicy.V1,
    )


def capture_newow_envelope(
    observation, identity: StreamIdentity, *, revision_id: str, generation: int,
    after: datetime | None, now: datetime, owner_segments, expected_endpoints,
    capability_ready,
) -> ForwardCapture | None:
    """Consume a frozen journal observation; current Live/cache cleanup is irrelevant."""
    from dataclasses import replace
    from app.market_data.live_market import _bar_from_payload
    from app.market_data.domain import normalize_contract_for_symbol

    _newow_strategy(identity)
    if identity.frequency not in LIVE_FREQUENCIES or not capability_ready(identity):
        raise ForwardInputUnavailable("NEWOW_CAPABILITY_CLOSED")
    raw = observation.data
    confirmed = observation.confirmed_at
    received = observation.raw_received_at or observation.source_observed_at
    try:
        bar = _bar_from_payload(json.dumps(raw, allow_nan=False))
        contract = raw["contract"]
        if (observation.channel != f"live:bar:{identity.product}:{identity.frequency}"
                or observation.trading_day != bar.trading_day
                or not observation.notification_eligible or not observation.stream_id
                or confirmed != now or confirmed is None or received > confirmed
                or bar.bar_end > confirmed
                or normalize_contract_for_symbol(identity.product, contract) != contract):
            raise ValueError("identity")
    except (KeyError, TypeError, ValueError) as error:
        raise ForwardInputUnavailable("LIVE_EVENT_IDENTITY_CONFLICT") from error
    # Validate physical owner and Session even for an already committed prefix.
    owner_id, calculation_id = owner_segments(identity, contract, bar.trading_day, bar.bar_end)
    if after is not None and bar.bar_end <= after:
        return None
    endpoints = expected_endpoints(identity, contract, bar.trading_day, after, bar.bar_end)
    if endpoints != (bar.bar_end,):
        raise ForwardInputUnavailable("OBSERVATION_GAP", trading_day=bar.trading_day,
                                      endpoints=endpoints or (bar.bar_end,))
    wire = _bar_wire(bar)
    digest = sha256(json.dumps(wire, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    capture = _newow_capture(
        identity, revision_id=revision_id, generation=generation, now=confirmed,
        after=after, bar=wire, contract=contract, owner_id=owner_id,
        calculation_id=calculation_id, source_kind="completed_live",
        source_identity="market_read_service:completed_live:v1",
        source_bar_sha256=digest, input_quality_policy=InputQualityPolicy.V1,
    )
    return replace(capture, source_proof={**capture.source_proof,
        "journal_observation_id": observation.observation_id,
        "journal_stream_id": observation.stream_id,
        "journal_envelope_sha256": sha256(observation.to_json().encode()).hexdigest(),
        "raw_received_at": received.isoformat(), "confirmed_at": confirmed.isoformat()})


def capture_newow_canonical(
    reader, identity: StreamIdentity, *,
    revision_id: str, generation: int, after: datetime | None,
    recording_start: datetime, now: datetime,
    capability_ready: Callable[[StreamIdentity], bool],
    prior_owner_segment_id: str | None = None,
    prior_calculation_segment_id: str | None = None,
) -> ForwardCapture | None:
    """Capture only a newly available authoritative completed D1/W1 input."""
    from app.market_data.newow.product_query import NewowProductQuery

    strategy = _newow_strategy(identity)
    if identity.frequency not in {ProductFrequency.DAILY.value, ProductFrequency.WEEKLY.value}:
        raise ValueError("FORWARD_INPUT_IDENTITY_INVALID")
    if not capability_ready(identity):
        raise ForwardInputUnavailable("NEWOW_CAPABILITY_CLOSED")
    if recording_start.tzinfo is None or now.tzinfo is None or recording_start > now:
        raise ValueError("FORWARD_INPUT_TIME_INVALID")
    frequency = ProductFrequency(identity.frequency)
    incremental = getattr(reader, "forward_incremental_bar", None)
    if after is not None and incremental is not None:
        from app.market_data.newow.product_reader import (
            NewowForwardInputGap, NewowProductReadError,
        )

        try:
            result = incremental(
                product=identity.product, frequency=frequency, after=after,
                as_of=now, prior_owner_segment_id=prior_owner_segment_id,
                prior_calculation_segment_id=prior_calculation_segment_id,
            )
        except NewowForwardInputGap as error:
            raise ForwardInputUnavailable(
                "OBSERVATION_GAP", trading_day=error.trading_day,
                endpoints=error.endpoints,
            ) from error
        except NewowProductReadError as error:
            code = {
                "NEWOW_DATA_INTERRUPTED": "DATA_INTERRUPTED",
            }.get(error.code)
            if code is None:
                raise
            raise ForwardInputUnavailable(code) from error
        if result is None:
            return None
        item, quality_policy = result
    else:
        start_day = recording_start.date()
        query = NewowProductQuery(
            identity.product, strategy, frequency, start_day, now.date(),
            performance_since=start_day, performance_through=now.date(), as_of=now,
        )
        read = reader.load(query, now)
        if read.frequency is not frequency or read.as_of != now:
            raise ForwardInputUnavailable("NEWOW_SOURCE_IDENTITY_INVALID")
        boundary = after if after is not None else recording_start
        if any(
            gap.effective_at >= boundary
            for gap in read.data_interruptions_by_frequency.get(frequency, ())
        ):
            raise ForwardInputUnavailable("DATA_INTERRUPTED")
        unseen = tuple(item for item in read.replay_bars if (
            item.bar.bar_end > after if after is not None
            else item.bar.bar_end >= recording_start
        ) and item.bar.observation_eligible)
        if not unseen:
            return None
        if len(unseen) != 1:
            raise ForwardInputUnavailable(
                "OBSERVATION_GAP", trading_day=unseen[-1].bar.trading_day,
                endpoints=tuple(item.bar.bar_end for item in unseen),
            )
        item = unseen[0]
        quality_policy = read.input_quality_policy
        source = read.sources.get(frequency)
        if source is None or not item.bar.source_identity.startswith(source.source_identity + ":"):
            raise ForwardInputUnavailable("NEWOW_SOURCE_IDENTITY_INVALID")
    if (
        item.frequency is not frequency or not item.source_bar_sha256
        or item.bar.bar_end > now or not item.bar.completed
        or not item.calculation_segment_id
    ):
        raise ForwardInputUnavailable("NEWOW_SOURCE_IDENTITY_INVALID")
    wire = {
        "bar_end": item.bar.bar_end.isoformat(),
        "trading_day": item.bar.trading_day.isoformat(),
        "open": str(item.bar.open), "high": str(item.bar.high),
        "low": str(item.bar.low), "close": str(item.bar.close),
        "volume": str(item.bar.volume),
        "open_interest": None if item.bar.open_interest is None else str(item.bar.open_interest),
    }
    return _newow_capture(
        identity, revision_id=revision_id, generation=generation, now=now,
        after=after, bar=wire, contract=item.bar.physical_contract,
        owner_id=item.bar.segment_id,
        calculation_id=item.calculation_segment_id,
        source_kind="canonical_completed", source_identity=item.bar.source_identity,
        source_bar_sha256=item.source_bar_sha256,
        input_quality_policy=quality_policy,
    )


def capture_subing_canonical(
    service, identity: StreamIdentity, *, revision_id: str, generation: int,
    after: datetime | None, recording_start: datetime, now: datetime, check_cancelled=lambda: None,
    prove_classified_weekly_unavailable: bool = False,
) -> ForwardCapture | None:
    """Capture a single newly confirmed D1/W1 Bar through SuBing's MDS authority.

    Historical prefixes prove ownership/continuity only: they are never emitted
    as new forward observations. Missing more than one endpoint is a gap.
    """
    from app.market_data.subing_reference import SubingReferenceQuery, SubingReferenceError
    if identity.strategy_code.replace('-', '_') != 'subing_reference' or identity.frequency not in {'1d', '1w'}:
        raise ValueError('FORWARD_INPUT_IDENTITY_INVALID')
    if now.tzinfo is None or recording_start.tzinfo is None or recording_start > now:
        raise ValueError('FORWARD_INPUT_TIME_INVALID')
    window_resolved = False
    try:
        query = SubingReferenceQuery(identity.product.lower(), frequency=identity.frequency, as_of=now)
        _since, through, cutoff, _as_of = service.resolve_forward_read_window(query)
        if cutoff < recording_start or after is not None and cutoff <= after:
            return None
        boundary = after or recording_start
        since = min(boundary.date(), through)
        window_resolved = True
        segments, inputs, quality, loaded_cutoff = service.load_historical_inputs(
            symbol=identity.product.lower(), frequency=BarFrequency(identity.frequency),
            since=since, through=through, as_of=now,
        )
    except SubingReferenceError as exc:
        if (prove_classified_weekly_unavailable and window_resolved
                and identity.frequency == '1w' and exc.code == 'SUBING_REFERENCE_DATA_UNAVAILABLE'):
            from app.reference_trading.prewarm_quality import ClassifiedWeeklyUnavailable, prove_weekly_unavailable
            check_cancelled()
            proof = prove_weekly_unavailable(service, identity, since=since, through=through, cutoff=cutoff)
            check_cancelled()
            raise ClassifiedWeeklyUnavailable(proof) from exc
        raise ForwardInputUnavailable(exc.code) from exc
    if loaded_cutoff != cutoff or cutoff > now:
        raise ForwardInputUnavailable('SUBING_SOURCE_IDENTITY_INVALID')
    if any((row['bar_end'] if isinstance(row['bar_end'], datetime) else datetime.fromisoformat(row['bar_end'])) >= boundary for row in quality.get('quality_interruptions', ())):
        raise ForwardInputUnavailable('DATA_INTERRUPTED')
    unseen = [(segment, bar) for segment in segments for bar in segment.bars
        if segment.owner_since <= bar.trading_day <= segment.owner_through
        and (bar.bar_end > after if after is not None else bar.bar_end >= recording_start)]
    if not unseen:
        raise ForwardInputUnavailable('SUBING_SOURCE_IDENTITY_INVALID')
    if len(unseen) != 1:
        raise ForwardInputUnavailable('OBSERVATION_GAP', trading_day=unseen[-1][1].trading_day,
            endpoints=tuple(bar.bar_end for _, bar in unseen))
    segment, bar = unseen[0]
    if bar.bar_end != cutoff or bar.close <= 0:
        raise ForwardInputUnavailable('SUBING_SOURCE_IDENTITY_INVALID')
    wire = {'bar_end': bar.bar_end.isoformat(), 'trading_day': bar.trading_day.isoformat(), 'close': str(bar.close)}
    digest = sha256(json.dumps(wire, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    # Historical inputs include the exact Canonical records used to prove this
    # endpoint; bind them without persisting a second market-data store.
    from app.market_data.subing_reference import _wire
    prefix = sha256(json.dumps(_wire(inputs), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    warmup_payload = {}
    if identity.observation_policy_version == "subing_physical_prefix_forward_v2":
        from app.reference_trading.subing_forward import subing_warmup_checkpoint
        warmup_payload["warmup_checkpoint"] = subing_warmup_checkpoint(identity,
            segment.physical_contract, segment.segment_id,
            segment.calculation_segment_id or segment.segment_id,
            tuple(item for item in segment.bars if item.bar_end < bar.bar_end), check_cancelled=check_cancelled)
    return ForwardCapture(identity.stream_id, revision_id, generation,
        f'{segment.physical_contract}:{bar.bar_end.isoformat()}', bar.bar_end, now,
        'canonical_completed', {'bar': wire, 'contract': segment.physical_contract, **warmup_payload},
        {'source_sha256': digest, 'canonical_prefix_sha256': prefix,
         'frequency': identity.frequency,
         'owner_started_at': min(window.start for window in service._session_windows(identity.product.lower(), segment.owner_since)).isoformat(),
         'owner_segment_id': segment.segment_id,
         'calculation_segment_id': segment.calculation_segment_id or segment.segment_id,
         'previous_watermark': None if after is None else after.isoformat(),
         'expected_endpoints': [bar.bar_end.isoformat()]}, 'first_seen')
