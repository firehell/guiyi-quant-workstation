"""Sectioned, read-only Newow product orchestration."""

from __future__ import annotations

from app.read_timings import timed

from guiyi_quant.newow.product_contracts import LEGACY_PRODUCT_FREQUENCIES, INTRADAY_PRODUCT_FREQUENCIES

from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from enum import StrEnum
from hashlib import sha256
from itertools import groupby
import json
from secrets import token_urlsafe
from threading import Lock
from typing import TYPE_CHECKING, Literal, TypeVar

if TYPE_CHECKING:
    from .chart_study import WorkstationPath

from guiyi_quant.newow.composite_explanation import calculate_composite_explanation
from guiyi_quant.newow.context_alignment import ContextSnapshot
from guiyi_quant.newow.page_comparator import (
    ComparatorOwnerSegment,
    PageComparatorResult,
    VerifiedPageComparatorEvidence,
    compare_page_windows,
)
from guiyi_quant.newow.product_adapters import (
    build_product_identity, label_calculation_segments,
)
from guiyi_quant.newow.caution_display import CAUTION_DISPLAY_VERSION
from .auxiliary_dispatch import calculate_auxiliary_component
from .home_cards import project_caution_events
from .page_performance_adapter import project_page_performance
from .product_macd import MACD_CACHE_IDENTITY, calculate_macd_display
from guiyi_quant.newow.product_contracts import (
    DataInterruption,
    EvidenceStatus,
    FeatureRuntimeStatus,
    FeatureStatus,
    ProductBar,
    ProductFrequency,
    ProductIdentity,
    ProductStrategy,
    StrategyReplay,
    lifecycle_input_sha256,
)
from guiyi_quant.newow.chart_price_reference import ChartPriceReference, project_chart_price_reference
from guiyi_quant.newow.product_identity import (
    FUTURES_ADAPTATION_VERSION,
    InputQualityPolicy,
    REFERENCE_MODEL_VERSION, reference_model_version,
    futures_adaptation_version,
    input_policy_version,
    input_quality_policy,
    utc_timestamp,
)
from guiyi_quant.newow.trend_channel_display import (
    TrendChannelLayer,
    build_trend_channel_layer,
)
from guiyi_quant.newow.reference_statistics import (
    PerformanceWindow,
    ReferenceSummary,
    summarize_reference,
)
from guiyi_quant.newow.reference_trades import (
    ReferenceProjection,
    ReferenceTrade,
    ReferenceTradeProjector,
)
from guiyi_quant.newow.target_absorb_display import calculate_target_absorb

from app.market_data.market_data_service import MarketDataError

from .product_query import NewowProductQuery, ProductReadWindow
from .product_reader import (
    NewowProductReadCancelled,
    NewowProductReader,
    ProductReadSet,
    ResolvedPerformanceWindow,
    has_unresolved_source_tail,
)
from .inflight import InFlightCoordinator, NewowComputationCancelled
from .resource_gate import HeavyResourceGate
from .snapshot_cache import SnapshotCache
from .replay_cache import verified_replay
from .source_facts import (
    SOURCE_FACT_ADAPTER_VERSION,
    SourceFact,
    build_composite_inputs,
    target_absorb_available_sources,
    target_absorb_gap_sources,
)


SCHEMA_VERSION = "newow_product_detail_v4"
_K = TypeVar("_K")
_V = TypeVar("_V")


class ProductSection(StrEnum):
    CHART = "chart"
    AUXILIARY = "auxiliary"
    REFERENCE = "reference"
    EXPLANATION = "explanation"
    COMPARATOR = "comparator"


class ReferencePart(StrEnum):
    PANEL = "panel"
    OVERVIEW = "overview"
    CURVE = "curve"
    HISTORY = "history"


class ReferenceMode(StrEnum):
    PAGE_ORDINARY = "page_ordinary"
    PAGE_IDEAL = "page_ideal"
    CLOSED = "closed"
    HOLDING = "holding"
    THEORETICAL = "theoretical"
    FUSION_PAGE_ORDINARY = "fusion_page_ordinary"
    FUSION_PAGE_IDEAL = "fusion_page_ideal"
    FUSION_CLOSED = "fusion_closed"
    FUSION_HOLDING = "fusion_holding"
    FUSION_THEORETICAL = "fusion_theoretical"


class AuxiliaryComponent(StrEnum):
    MACD = "macd"
    MAIN_FORCE_CONTROL = "main_force_control"
    UP_DOWN_ENERGY = "up_down_energy"
    TREND_REVERSAL = "trend_reversal"
    ZHAOYAO_MIRROR = "zhaoyao_mirror"
    CUP_HANDLE = "cup_handle"


@dataclass(frozen=True, slots=True)
class ProductServiceQuery:
    product: str
    strategy: ProductStrategy
    frequency: ProductFrequency
    section: ProductSection = ProductSection.CHART
    since: date | None = None
    through: date | None = None
    performance_since: date | None = None
    performance_through: date | None = None
    as_of: datetime | None = None
    series_kind: str = "actual_dominant"
    chart_limit: int = 500
    chart_before: str | None = None
    chart_older_window: str | None = None
    component: AuxiliaryComponent | None = None
    history_limit: int = 50
    history_before: str | None = None
    reference_part: ReferencePart | None = None
    reference_mode: ReferenceMode | None = None
    snapshot_token: str | None = None
    include_fusion: bool = False
    fusion_before: str | None = None
    decision_v2: bool = False
    path_strategy: str | None = None
    chart_reference_trades: bool = False
    workstation_path: WorkstationPath | None = None
    chart_study: Literal["single", "fusion"] | None = None
    # Server-only proof from selected_close on the undated workstation route.
    workstation_calendar_identity: str | None = None

    def __post_init__(self) -> None:
        if self.workstation_calendar_identity is not None and (
            not self.decision_v2 or self.as_of is None or len(self.workstation_calendar_identity) != 64
            or any(c not in "0123456789abcdef" for c in self.workstation_calendar_identity)
        ):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.path_strategy is not None and (not self.decision_v2 or self.path_strategy not in ('trend','oscillation','main_rise','fusion','osc-test','osc-test2','osc-test3','osc-test4','osc-test5')):
            raise ValueError('NEWOW_SECTION_PARAMETER_INVALID')
        if self.decision_v2 and (self.section != "explanation" or self.frequency not in ("1d", "1w", "60m")):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.fusion_before is not None and not self.include_fusion:
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.include_fusion and (self.section != "reference" or self.strategy not in ("trend", "oscillation") or self.history_before is not None):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        object.__setattr__(self, "strategy", ProductStrategy(self.strategy))
        object.__setattr__(self, "frequency", ProductFrequency(self.frequency))
        object.__setattr__(self, "section", ProductSection(self.section))
        if self.chart_study is not None and (
            self.section is not ProductSection.CHART or self.chart_before or self.chart_older_window
            or self.chart_study not in ("single", "fusion")
            or self.chart_study == "fusion" and self.strategy is not ProductStrategy.TREND
        ):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.chart_reference_trades and self.section is not ProductSection.CHART:
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.reference_part is not None:
            object.__setattr__(self, "reference_part", ReferencePart(self.reference_part))
        if self.reference_mode is not None:
            object.__setattr__(self, "reference_mode", ReferenceMode(self.reference_mode))
        if ((self.reference_part is not None and self.section is not ProductSection.REFERENCE)
            or (self.reference_mode is not None and self.reference_part is None)
            or (self.reference_part is not None and self.reference_mode is None)
            or (self.reference_mode is not None and self.reference_mode.value.startswith("fusion_")
                and not self.include_fusion)
            or (self.reference_part is not None and self.reference_part is not ReferencePart.HISTORY and self.history_before is not None)
            or (self.reference_part is not None and self.history_limit != 50)
            or (self.reference_part is not None and self.reference_part is not ReferencePart.HISTORY
                and self.fusion_before is not None)):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.strategy is ProductStrategy.MAIN_RISE and self.frequency.value == "1m":
            raise ValueError("NEWOW_STRATEGY_NOT_OPEN")
        if self.component is not None:
            object.__setattr__(self, "component", AuxiliaryComponent(self.component))
        if self.series_kind != "actual_dominant":
            raise ValueError("NEWOW_INVALID_SERIES")
        if (self.since is None) != (self.through is None):
            raise ValueError("NEWOW_INVALID_RANGE")
        if (
            self.since is not None
            and self.through is not None
            and self.since > self.through
        ):
            raise ValueError("NEWOW_INVALID_RANGE")
        if (self.performance_since is None) != (self.performance_through is None):
            raise ValueError("NEWOW_INVALID_PERFORMANCE_WINDOW")
        if (
            self.performance_since is not None
            and self.performance_through is not None
            and self.performance_since > self.performance_through
        ):
            raise ValueError("NEWOW_INVALID_PERFORMANCE_WINDOW")
        if type(self.chart_limit) is not int or not 1 <= self.chart_limit <= 2000:
            raise ValueError("NEWOW_INVALID_CHART_LIMIT")
        if type(self.history_limit) is not int or not 1 <= self.history_limit <= 200:
            raise ValueError("NEWOW_INVALID_HISTORY_LIMIT")
        if self.as_of is not None:
            object.__setattr__(self, "as_of", utc_timestamp(self.as_of))
        if self.section is ProductSection.AUXILIARY:
            if self.component is None:
                raise ValueError("NEWOW_AUXILIARY_COMPONENT_REQUIRED")
        elif self.component is not None:
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.section is not ProductSection.CHART and self.chart_before is not None:
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.chart_older_window is not None and (
            self.section is not ProductSection.CHART
            or self.chart_before is not None or self.since is not None
            or self.snapshot_token is None
        ):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.section is not ProductSection.CHART and self.chart_limit != 500:
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if self.section is not ProductSection.REFERENCE and (
            self.performance_since is not None
            or self.history_before is not None
            or self.history_limit != 50
        ):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")
        if (
            self.section
            in {
                ProductSection.REFERENCE,
                ProductSection.EXPLANATION,
                ProductSection.COMPARATOR,
            }
            and self.since is not None
        ):
            raise ValueError("NEWOW_SECTION_PARAMETER_INVALID")


@dataclass(frozen=True, slots=True)
class ChartSectionValue:
    bars: tuple[ProductBar, ...]
    replay: StrategyReplay
    next_before: str | None
    diagnostics: tuple[str, ...]
    actual_window: ProductReadWindow
    page_identity: str
    trend_channel: TrendChannelLayer | None
    price_reference: ChartPriceReference | None
    next_older_window: str | None = None
    price_unavailable_days: tuple[tuple[date, str, str], ...] = ()
    home_summary: dict[str, object] | None = None
    caution_events: tuple[dict, ...] = ()
    display_events: tuple[dict, ...] = ()
    breakout_events: tuple[dict, ...] = ()
    closed_trades: tuple[ReferenceTrade, ...] = ()
    reduce_ends: tuple[datetime, ...] = ()
    study: dict | None = None


@dataclass(frozen=True, slots=True)
class _ChartNavigation:
    window: ProductReadWindow
    limit: int
    fingerprint: str
    oldest_bar_end: datetime | None


@dataclass(frozen=True, slots=True)
class ReferenceSectionValue:
    projection: ReferenceProjection
    summary: ReferenceSummary
    items: tuple[ReferenceTrade, ...]
    next_before: str | None
    requested_window: ProductReadWindow
    actual_available_through: date
    reference_cutoff: datetime
    reference_input_sha256: str
    entry_sequences: tuple[tuple[str, int], ...]
    history_coverage: str = "FULL"
    unavailable_days: tuple[date, ...] = ()
    coverage_intervals: tuple[ReferenceCoverageInterval, ...] = ()
    fusion_comparison: dict[str, object] | None = None
    theoretical: dict[str, object] | None = None
    holding_curve: dict[str, object] | None = None
    page_performance: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class PersistedReferenceSectionValue:
    """Already serialized read-only projection; no strategy replay object."""

    payload: dict[str, object]
    saved_generation: tuple[str, str, int] | None = None


@dataclass(frozen=True, slots=True)
class ReferenceCoverageInterval:
    since: date
    through: date
    status: str
    physical_contract: str
    segment_id: str
    calculation_segment_id: str | None


@dataclass(frozen=True, slots=True)
class ExplanationSectionValue:
    context: ContextSnapshot
    composite: object
    target_absorb: object
    sources: tuple[SourceFact, ...]
    decision_v2: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class SectionDelivery:
    delivery: str
    status: FeatureStatus | None
    value: object | None


@dataclass(frozen=True, slots=True)
class SharedInputProof:
    schema_version: str
    market_input_sha256: str
    auxiliary_input_sha256: str | None


@dataclass(frozen=True, slots=True)
class ProductResultMeta:
    schema_version: str
    identity: ProductIdentity
    as_of: datetime
    read_at: datetime
    input_content_sha256: str
    data_revision_identity: None
    snapshot_token: str | None
    reference_model_version: str = REFERENCE_MODEL_VERSION
    futures_adaptation_version: str = FUTURES_ADAPTATION_VERSION
    shared_input_proof: SharedInputProof | None = None


@dataclass(frozen=True, slots=True)
class NewowProductResult:
    meta: ProductResultMeta
    section: ProductSection
    chart: SectionDelivery
    auxiliary: SectionDelivery
    reference: SectionDelivery
    explanation: SectionDelivery
    comparator: SectionDelivery


class NewowProductServiceError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


ReaderFactory = Callable[
    [tuple[ProductFrequency, ...], Callable[[], bool] | None], NewowProductReader
]


def _ready(
    evidence: EvidenceStatus = EvidenceStatus.ACTIVE_CODE_VERIFIED,
) -> FeatureStatus:
    return FeatureStatus(FeatureRuntimeStatus.READY, evidence)


def _has_unresolved_tail_gap(read: ProductReadSet) -> bool:
    """A stale pre-gap frame cannot represent the current completed D1 state."""
    latest_bar = max((item.bar.bar_end for item in read.replay_bars), default=None)
    return has_unresolved_source_tail(read.data_interruptions,
        as_of=read.as_of, latest_bar_end=latest_bar)


def _owned_display_interruptions(read: ProductReadSet) -> tuple[DataInterruption, ...]:
    """Use the owning segment once for display; replay keeps every prefix gap."""
    if not read.owners:
        return read.data_interruptions
    owner_segments: tuple[str, ...] | None = None
    if len(read.boundaries) == len(read.owners) - 1 and read.boundaries:
        owner_segments = (
            read.boundaries[0].old_segment_id,
            *(boundary.new_segment_id for boundary in read.boundaries),
        )
    selected: list[DataInterruption] = []
    seen: set[tuple[str, date]] = set()
    for gap in read.data_interruptions:
        matching = tuple(
            index for index, owner in enumerate(read.owners)
            if owner.contract == gap.physical_contract
            and owner.start_trading_day <= gap.trading_day <= owner.end_trading_day
        )
        if not matching:
            continue
        if len(matching) != 1:
            raise NewowProductServiceError("NEWOW_COVERAGE_IDENTITY_CONFLICT")
        if owner_segments is not None and gap.segment_id != owner_segments[matching[0]]:
            continue
        key = (gap.physical_contract, gap.trading_day)
        if key in seen:
            raise NewowProductServiceError("NEWOW_COVERAGE_IDENTITY_CONFLICT")
        seen.add(key)
        selected.append(gap)
    return tuple(selected)


def _reference_coverage_intervals(
    read: ProductReadSet,
    replay: StrategyReplay,
    since: date,
    through: date,
) -> tuple[ReferenceCoverageInterval, ...]:
    """Describe observed valid and excluded D1 stretches without inferring prices."""
    mapped_gaps = tuple(
        gap for gap in _owned_display_interruptions(read)
        if since <= gap.trading_day <= through
    )
    events = [
        (
            frame.bar.bar.trading_day,
            "VALID" if frame.availability.status is FeatureRuntimeStatus.READY else "WARMING",
            frame.bar.bar.physical_contract,
            frame.bar.bar.segment_id,
            frame.bar.calculation_segment_id,
        )
        for frame in replay.frames
        if frame.bar.bar.observation_eligible
        and since <= frame.bar.bar.trading_day <= through
    ]
    events.extend(
        (
            gap.trading_day, "PRICE_UNAVAILABLE", gap.physical_contract,
            gap.segment_id, None,
        )
        for gap in mapped_gaps
    )
    events.sort(key=lambda item: item[0])
    daily_events = []
    for day, grouped in groupby(events, key=lambda item: item[0]):
        same_day = tuple(grouped)
        if len(same_day) > 1:
            if read.frequency not in (*INTRADAY_PRODUCT_FREQUENCIES, ProductFrequency.MINUTE) or len({item[2:] for item in same_day}) != 1:
                raise NewowProductServiceError("NEWOW_COVERAGE_IDENTITY_CONFLICT")
            if any(item[1] == "PRICE_UNAVAILABLE" for item in same_day):
                raise NewowProductServiceError("NEWOW_COVERAGE_IDENTITY_CONFLICT")
        status = "WARMING" if any(item[1] == "WARMING" for item in same_day) else same_day[0][1]
        daily_events.append((day, status, *same_day[0][2:]))
    intervals: list[ReferenceCoverageInterval] = []
    previous_day: date | None = None
    for day, status, contract, segment_id, calculation_segment_id in daily_events:
        if previous_day is not None and day <= previous_day:
            raise NewowProductServiceError("NEWOW_COVERAGE_IDENTITY_CONFLICT")
        previous_day = day
        if intervals and (
            intervals[-1].status,
            intervals[-1].physical_contract,
            intervals[-1].segment_id,
            intervals[-1].calculation_segment_id,
        ) == (status, contract, segment_id, calculation_segment_id):
            intervals[-1] = replace(intervals[-1], through=day)
        else:
            intervals.append(ReferenceCoverageInterval(
                day, day, status, contract, segment_id, calculation_segment_id,
            ))
    return tuple(intervals)


def _not_requested() -> SectionDelivery:
    return SectionDelivery("not_requested", None, None)


def _market_input_payload(read: ProductReadSet) -> dict[str, object]:
    """Existing full read facts, shared without changing the legacy fingerprint."""
    bars = []
    for frequency in sorted(read.bars_by_frequency, key=str):
        for item in read.bars_by_frequency[frequency]:
            bar = item.bar
            bars.append(
                (
                    frequency.value,
                    bar.physical_contract,
                    bar.segment_id,
                    bar.trading_day.isoformat(),
                    bar.bar_end.isoformat(),
                    str(bar.open),
                    str(bar.high),
                    str(bar.low),
                    str(bar.close),
                    bar.volume,
                    bar.open_interest,
                    bar.source_identity,
                    bar.observation_eligible,
                    item.source_bar_sha256,
                )
            )
    owners = tuple(
        (
            owner.contract,
            owner.start_trading_day.isoformat(),
            owner.end_trading_day.isoformat(),
        )
        for owner in read.owners
    )
    boundaries = tuple(
        (
            item.old_contract,
            item.new_contract,
            item.old_segment_id,
            item.new_segment_id,
            item.effective_trading_day.isoformat(),
            item.effective_at.isoformat(),
            item.source_identity,
        )
        for item in read.boundaries
    )
    sources = tuple(
        (
            frequency.value,
            source.source_identity,
            None if source.bar_end is None else source.bar_end.isoformat(),
            source.input_policy_version,
            source.raw_bar_count,
            source.effective_bar_count,
            source.no_trade_bar_count,
            source.price_unavailable_count,
        )
        for frequency, source in sorted(
            read.sources.items(), key=lambda item: str(item[0])
        )
    )
    interruptions = tuple(
        (
            frequency.value, item.physical_contract, item.segment_id,
            item.trading_day.isoformat(), item.effective_at.isoformat(),
            item.source_identity,
        )
        for frequency, values in sorted(
            read.data_interruptions_by_frequency.items(), key=lambda item: str(item[0])
        )
        for item in values
    )
    return {
        **({"reference_source_evidence_sha256": read.reference_source_evidence_sha256}
           if read.reference_source_evidence_sha256 is not None else {}),
        "as_of": read.as_of.isoformat(),
        "bars": bars,
        "owners": owners,
        "boundaries": boundaries,
        "sources": sources,
        "interruptions": interruptions,
    }


@timed("verify")
def _fingerprint(read: ProductReadSet, identity: ProductIdentity) -> str:
    identity_fields: tuple[object, ...] = (
        identity.product,
        identity.strategy.value,
        identity.frequency.value,
        identity.formula_versions,
        identity.profile_id,
    )
    if identity.input_quality_policy is not InputQualityPolicy.V1:
        identity_fields = (*identity_fields, identity.input_quality_policy.value)
    payload = json.dumps(
        {
            "identity": identity_fields,
            **_market_input_payload(read),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return sha256(payload.encode()).hexdigest()


def _shared_input_proof(
    read: ProductReadSet,
    identity: ProductIdentity,
    component: AuxiliaryComponent | None = None,
    formula_version: str | None = None,
) -> SharedInputProof:
    """Prove all warm-up, owner and quality inputs; never authorize a snapshot."""
    schema = "newow_shared_input_proof_v1"
    payload = {
        **_market_input_payload(read),
        "schema_version": schema,
        "product": identity.product,
        "frequency": read.frequency.value,
        "series_kind": identity.series_kind,
        "input_quality_policy": read.input_quality_policy.value,
        "input_quality_policies_by_frequency": {
            frequency.value: policy.value
            for frequency, policy in read.input_quality_policies_by_frequency.items()
        },
        "source_cutoffs": {
            frequency.value: source.as_of.isoformat()
            for frequency, source in read.sources.items()
        },
        "display_window": (read.display_window.since.isoformat(), read.display_window.through.isoformat()),
        "performance_window": (read.performance_window.since.isoformat(), read.performance_window.through.isoformat()),
        "calculation_segments": tuple(
            (frequency.value, item.bar.bar_end.isoformat(), item.calculation_segment_id)
            for frequency in sorted(read.bars_by_frequency, key=str)
            for item in read.bars_by_frequency[frequency]
        ),
        "lifecycle_evidence": tuple(
            (
                frequency.value, item.product, item.physical_contract, item.segment_id,
                item.first_bar_end.isoformat(), item.last_bar_end.isoformat(),
                item.bar_count, item.input_sha256, item.source_identity,
                item.verified_cutoff.isoformat(),
            )
            for frequency in sorted(read.lifecycle_evidence_by_frequency, key=str)
            for item in read.lifecycle_evidence_by_frequency[frequency]
        ),
    }
    market_hash = sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    auxiliary_hash = None
    if component is not None:
        if formula_version is None:
            raise ValueError("NEWOW_AUXILIARY_PROOF_FORMULA_REQUIRED")
        auxiliary_payload = {
            "schema_version": schema,
            "market_input_sha256": market_hash,
            "component": component.value,
            "formula_version": formula_version,
            "macd_cache_identity": MACD_CACHE_IDENTITY if component is AuxiliaryComponent.MACD else None,
            # Cup-handle is applicable only to trend; the other kernels share
            # market inputs and their own formula independently of strategy.
            "cup_handle_strategy": identity.strategy.value if component is AuxiliaryComponent.CUP_HANDLE else None,
        }
        auxiliary_hash = sha256(json.dumps(auxiliary_payload, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    return SharedInputProof(schema, market_hash, auxiliary_hash)


def _cursor(payload: Mapping[str, object]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(
    value: str, expected_kind: str, fingerprint: str, page_identity: str
) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise NewowProductServiceError("NEWOW_CURSOR_INVALID")
    try:
        raw = urlsafe_b64decode(value + "=" * (-len(value) % 4))
        payload = json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError) as error:
        raise NewowProductServiceError("NEWOW_CURSOR_INVALID") from error
    if (
        not isinstance(payload, dict)
        or payload.get("v") != 1
        or payload.get("kind") != expected_kind
        or payload.get("fingerprint") != fingerprint
        or payload.get("page_identity") != page_identity
        or not isinstance(payload.get("before"), str)
    ):
        raise NewowProductServiceError("NEWOW_CURSOR_GENERATION_CONFLICT")
    return payload["before"]


def _reference_cursor_marker(item: ReferenceTrade, entry_sequence: int) -> str:
    return json.dumps(
        [item.entry_bar_end.isoformat(), entry_sequence, item.reference_trade_id],
        separators=(",", ":"),
    )


def _snapshot_namespace(identity: ProductIdentity, as_of: datetime) -> str:
    identity_fields: tuple[object, ...] = (
        identity.product,
        identity.strategy.value,
        identity.frequency.value,
        identity.profile_id,
        identity.formula_versions,
    )
    from .display_events import DISPLAY_VERSION
    from .breakout_events import DISPLAY_VERSION as BREAKOUT_DISPLAY_VERSION
    contract: tuple[object, ...] = (
        DISPLAY_VERSION,
        BREAKOUT_DISPLAY_VERSION,
        SCHEMA_VERSION,
        reference_model_version(identity),
        futures_adaptation_version(
            identity.frequency, identity.input_quality_policy
        ),
    )
    if identity.input_quality_policy is not InputQualityPolicy.V1:
        identity_fields = (*identity_fields, identity.input_quality_policy.value)
        contract = (*contract, identity.input_quality_policy.value)
    payload = {
        "identity": identity_fields,
        "as_of": as_of.isoformat(),
        "contract": contract,
    }
    return sha256(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


@timed("verify")
def _dependency_proof(read: ProductReadSet) -> dict[str, str]:
    proof: dict[str, str] = {}
    if read.reference_source_evidence_sha256 is not None:
        proof[f"reference-source|{read.frequency.value}|{read.display_window.since}|{read.display_window.through}"] = read.reference_source_evidence_sha256
    physical_gaps: dict[str, str] = {}
    for frequency in sorted(read.bars_by_frequency, key=str):
        for item in read.bars_by_frequency[frequency]:
            bar = item.bar
            key = "|".join(
                (
                    "bar",
                    frequency.value,
                    bar.physical_contract,
                    bar.segment_id,
                    bar.bar_end.isoformat(),
                )
            )
            # The segment ID already binds the owner start. A physical warm-up
            # bar may also fall inside an earlier owner visible only to a wider
            # section; borrowing that owner's start makes equal bars conflict.
            # Shared owner transitions are compared as boundaries below.
            value = "|".join(
                (
                    bar.trading_day.isoformat(),
                    str(bar.open),
                    str(bar.high),
                    str(bar.low),
                    str(bar.close),
                    str(bar.volume),
                    str(bar.open_interest),
                    bar.source_identity,
                    str(bar.observation_eligible),
                    item.source_bar_sha256 or "",
                )
            )
            proof[key] = sha256(value.encode()).hexdigest()
            if frequency in (ProductFrequency.DAILY, ProductFrequency.WEEKLY):
                day_key = "|".join((
                    "price-state", frequency.value, bar.physical_contract,
                    bar.trading_day.isoformat(),
                ))
                physical_value = "|".join((
                    bar.trading_day.isoformat(), str(bar.open), str(bar.high),
                    str(bar.low), str(bar.close), str(bar.volume),
                    str(bar.open_interest), bar.source_identity,
                    item.source_bar_sha256 or "",
                ))
                proof[day_key] = sha256(
                    f"bar|{physical_value}".encode()
                ).hexdigest()
                if bar.observation_eligible:
                    owner_key = "|".join((
                        "owner-price-state", frequency.value,
                        bar.physical_contract, bar.trading_day.isoformat(),
                    ))
                    proof[owner_key] = sha256(bar.segment_id.encode()).hexdigest()
    for frequency, interruptions in read.data_interruptions_by_frequency.items():
        for gap in interruptions:
            key = "|".join((
                "price-unavailable", frequency.value, gap.physical_contract,
                gap.trading_day.isoformat(),
            ))
            value = "|".join((gap.effective_at.isoformat(), gap.source_identity))
            physical_digest = sha256(value.encode()).hexdigest()
            if key in physical_gaps and physical_gaps[key] != physical_digest:
                raise NewowProductServiceError("NEWOW_DATA_IDENTITY_INVALID")
            physical_gaps[key] = physical_digest
            proof[key] = physical_digest
            segment_key = "|".join((
                "segment-price-unavailable", frequency.value,
                gap.physical_contract, gap.segment_id, gap.trading_day.isoformat(),
            ))
            if segment_key in proof:
                raise NewowProductServiceError("NEWOW_DATA_IDENTITY_INVALID")
            proof[segment_key] = physical_digest
            day_key = "|".join((
                "price-state", frequency.value, gap.physical_contract,
                gap.trading_day.isoformat(),
            ))
            gap_state = sha256(f"gap|{value}".encode()).hexdigest()
            if day_key in proof and proof[day_key] != gap_state:
                raise NewowProductServiceError("NEWOW_DATA_IDENTITY_INVALID")
            proof[day_key] = gap_state
    if read.owners:
        for gap in _owned_display_interruptions(read):
            owner_key = "|".join((
                "owner-price-state", gap.frequency.value,
                gap.physical_contract, gap.trading_day.isoformat(),
            ))
            proof[owner_key] = sha256(gap.segment_id.encode()).hexdigest()
    for boundary in read.boundaries:
        key = "|".join(
            (
                "boundary",
                boundary.effective_at.isoformat(),
                boundary.new_contract,
            )
        )
        value = "|".join(
            (
                boundary.old_contract,
                boundary.old_segment_id,
                boundary.new_segment_id,
                boundary.effective_trading_day.isoformat(),
                boundary.source_identity,
            )
        )
        proof[key] = sha256(value.encode()).hexdigest()
    for frequency, source in read.sources.items():
        proof["|".join(("source-version", frequency.value))] = sha256(
            "|".join((source.source_identity, source.input_policy_version)).encode()
        ).hexdigest()
        if read.reference_source_evidence_sha256 is not None:
            continue
        key = "|".join(
            (
                "source-window",
                frequency.value,
                read.display_window.since.isoformat(),
                read.display_window.through.isoformat(),
                read.as_of.isoformat(),
            )
        )
        value = "|".join(
            (
                "" if source.bar_end is None else source.bar_end.isoformat(),
                str(source.raw_bar_count),
                str(source.effective_bar_count),
                str(source.no_trade_bar_count),
                str(source.price_unavailable_count),
            )
        )
        proof[key] = sha256(value.encode()).hexdigest()
    proof["version|product"] = sha256(
        "|".join(
            (
                SCHEMA_VERSION,
                CAUTION_DISPLAY_VERSION,
                futures_adaptation_version(
                    read.frequency, read.input_quality_policy
                ),
                input_policy_version(
                    read.frequency, read.input_quality_policy
                ),
                REFERENCE_MODEL_VERSION,
                SOURCE_FACT_ADAPTER_VERSION,
                "main_contract_map:rank1:calendar_session_v1",
                "newow_product_dependency_proof_v7",
            )
        ).encode()
    ).hexdigest()
    return proof


class NewowProductService:
    def __init__(
        self,
        reader_factory: ReaderFactory,
        *,
        cache: SnapshotCache | None = None,
        heavy_gate: HeavyResourceGate | None = None,
        persisted_reference_gate: HeavyResourceGate | None = None,
        inflight: InFlightCoordinator | None = None,
        now: Callable[[], datetime] | None = None,
        cancelled: Callable[[], bool] | None = None,
        reuse_read_inputs: bool = False,
        quality_policy: InputQualityPolicy | str = InputQualityPolicy.V1,
        reference_price_policy: str | None = None,
        persisted_reference: Callable | None = None,
    ) -> None:
        self._reader_factory = reader_factory
        self._cache = cache or SnapshotCache()
        self._gate = heavy_gate or HeavyResourceGate()
        self._reference_gate = persisted_reference_gate or self._gate
        self._inflight = inflight or InFlightCoordinator()
        self._now = now or (lambda: datetime.now(UTC))
        self._cancelled = cancelled
        self._reuse_read_inputs = reuse_read_inputs
        self._quality_policy = InputQualityPolicy(quality_policy)
        self._reference_price_policy = reference_price_policy
        self._persisted_reference = persisted_reference
        self._read_input_lock = Lock()
        self._chart_windows: dict[
            tuple[str, ProductFrequency, int, datetime], ProductReadWindow
        ] = {}
        self._performance_windows: dict[
            tuple[str, ProductFrequency, date | None, date | None, datetime],
            ResolvedPerformanceWindow,
        ] = {}
        self._reads: dict[tuple[object, ...], ProductReadSet] = {}
        self._home_inputs: dict[tuple[object, ...], object] = {}
        self._read_input_failures: dict[
            tuple[int, object], tuple[str, str | None, dict[str, object]]
        ] = {}

    def query(self, request: ProductServiceQuery) -> NewowProductResult:
        if not isinstance(request, ProductServiceQuery):
            raise NewowProductServiceError("NEWOW_INVALID_QUERY")
        as_of = utc_timestamp(request.as_of or self._now())
        if as_of > utc_timestamp(self._now()):
            raise NewowProductServiceError("NEWOW_INVALID_AS_OF")
        # Early flights only share one pinned reader lifecycle. Separate HTTP
        # services must each establish their own current authority proof before
        # joining the process-local calculation flight below.
        key = (self, self._quality_policy, request, as_of)
        return self._inflight.execute(
            key,
            lambda shared_cancelled: self._query(request, as_of, shared_cancelled),
            self._cancelled,
        )

    @staticmethod
    def _priority(request: ProductServiceQuery) -> int:
        if any((request.chart_before, request.chart_older_window,
                request.history_before, request.fusion_before)) or request.reference_part is ReferencePart.HISTORY:
            return 3
        if request.section is ProductSection.CHART:
            return 0
        if request.section is ProductSection.AUXILIARY:
            return 1
        return 2

    def _query(
        self,
        request: ProductServiceQuery,
        as_of: datetime,
        cancelled: Callable[[], bool],
    ) -> NewowProductResult:
        self._check_cancelled(cancelled)
        if request.section in {ProductSection.REFERENCE, ProductSection.COMPARATOR}:
            gate = self._reference_gate if (
                request.section is ProductSection.REFERENCE
                and request.frequency in (*INTRADAY_PRODUCT_FREQUENCIES, ProductFrequency.MINUTE)
                and self._persisted_reference is not None
            ) else self._gate
            with gate.acquire(cancelled, priority=self._priority(request)):
                return self._query_admitted(request, as_of, cancelled)
        return self._query_admitted(request, as_of, cancelled)

    def _query_admitted(
        self,
        request: ProductServiceQuery,
        as_of: datetime,
        cancelled: Callable[[], bool],
    ) -> NewowProductResult:
        context = (
            LEGACY_PRODUCT_FREQUENCIES if request.section is ProductSection.EXPLANATION
            else ()
        )
        reader = self._reader_factory(context, cancelled)
        policy = input_quality_policy(request.frequency.value, self._quality_policy)
        identity = build_product_identity(
            request.product,
            request.strategy,
            request.frequency,
            input_quality_policy=policy,
            reference_price_policy=self._reference_price_policy,
        )
        common_key = _snapshot_namespace(identity, as_of)
        if self._reference_price_policy is not None:
            # An unchanged oscillator identity can still select candidate fusion.
            common_key = f"{common_key}:{self._reference_price_policy}"
        prior_navigation: _ChartNavigation | None = None
        anchor_proof: dict[str, str] = {}
        if request.chart_older_window is not None:
            candidate = self._cache.get_by_token(
                request.snapshot_token or "", common_key,
                ("older_window", request.chart_older_window),
                touch=False,
            )
            if not isinstance(candidate, _ChartNavigation) or candidate.limit != request.chart_limit:
                raise NewowProductServiceError("NEWOW_CHART_CURSOR_INVALID")
            prior_navigation = candidate
            # Re-read the preceding accepted bounded window through the same
            # authoritative reader. This bridges disjoint physical-owner inputs;
            # cached proof alone cannot establish that the anchor is still true.
            anchor = reader.load(NewowProductQuery(
                request.product, request.strategy, request.frequency,
                candidate.window.since, candidate.window.through,
                candidate.window.since, candidate.window.through, as_of,
            ), as_of)
            anchor_proof = _dependency_proof(anchor)
            if (_fingerprint(anchor, identity) != candidate.fingerprint
                or not self._cache.token_is_compatible(
                    request.snapshot_token or "", common_key, anchor_proof
                )):
                raise NewowProductServiceError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        resolved: ResolvedPerformanceWindow | None = None
        if prior_navigation is not None:
            older = reader.resolve_older_chart_window(
                request.product, request.frequency, request.chart_limit, as_of,
                prior_navigation.window.since,
            )
            if older is None or older.through >= prior_navigation.window.since:
                raise NewowProductServiceError("NEWOW_CHART_CURSOR_INVALID")
            window = older
            read_as_of = as_of
        elif request.section is ProductSection.REFERENCE:
            performance_key = (
                request.product,
                request.frequency,
                request.performance_since,
                request.performance_through,
                as_of,
            )
            resolved = self._cached_read_input(
                self._performance_windows,
                performance_key,
                lambda: reader.resolve_performance_window(
                    request.product,
                    request.frequency,
                    request.performance_since,
                    request.performance_through,
                    as_of,
                ),
            )
            window = ProductReadWindow(
                resolved.requested_since, resolved.actual_through
            )
            read_as_of = resolved.cutoff
        elif request.since is not None and request.through is not None:
            window = ProductReadWindow(request.since, request.through)
            read_as_of = as_of
        else:
            chart_key = (
                request.product, request.frequency, request.chart_limit, as_of
            )
            window = self._cached_read_input(
                self._chart_windows,
                chart_key,
                lambda: reader.resolve_chart_window(
                    request.product, request.frequency, request.chart_limit, as_of
                ),
            )
            read_as_of = as_of
        low_query = NewowProductQuery(
            request.product,
            request.strategy,
            request.frequency,
            window.since,
            window.through,
            window.since,
            window.through,
            read_as_of,
            history_limit=request.history_limit,
            history_before=request.history_before,
        )
        if (request.section is ProductSection.REFERENCE
                and self._persisted_reference is None
                and callable(getattr(reader, "historical_storage_start", None))):
            # Page exit-window membership needs the source's complete observation
            # history, independently of the selected display/statistics window.
            storage_start = reader.historical_storage_start(request.product)
            low_query = replace(low_query, since=storage_start,
                performance_since=storage_start,
                through=resolved.actual_through,
                performance_through=resolved.actual_through,
                as_of=resolved.cutoff)
            read_as_of = resolved.cutoff
        read = self._cached_read_input(
            self._reads,
            (self._market_read_key(low_query, read_as_of, policy), context),
            lambda: reader.load_reference_scope(low_query, read_as_of)
            if self._persisted_reference is not None and request.section is ProductSection.REFERENCE
            and request.frequency in (*INTRADAY_PRODUCT_FREQUENCIES, ProductFrequency.MINUTE)
            and callable(getattr(reader, "load_reference_scope", None))
            else reader.load(low_query, read_as_of),
        )
        if read.input_quality_policy is not policy:
            raise NewowProductServiceError("NEWOW_DATA_IDENTITY_INVALID")
        self._check_cancelled(cancelled)
        if resolved is not None and request.frequency is ProductFrequency.WEEKLY:
            completed = tuple(
                item.bar
                for item in read.replay_bars
                if item.bar.observation_eligible
                and item.bar.bar_end <= resolved.cutoff
                and item.bar.trading_day <= resolved.requested_through
            )
            if not completed:
                raise NewowProductServiceError("NEWOW_COMPLETE_PERIOD_MISSING")
            last_week = completed[-1]
            weekly_complete = last_week.trading_day == resolved.actual_through
            resolved = replace(
                resolved,
                actual_through=last_week.trading_day,
                cutoff=last_week.bar_end,
                complete=weekly_complete,
                reason_code=(
                    None if weekly_complete else "NEWOW_REFERENCE_WEEKLY_WINDOW_PARTIAL"
                ),
            )
        path_calendar_key = None
        capture_calendar = request.section is ProductSection.CHART and request.as_of is None and request.snapshot_token is None
        calendar_capture = None
        if capture_calendar or (request.section is ProductSection.EXPLANATION and request.decision_v2):
            method = getattr(reader, "path_calendar_context", None)
            calendar_bars = read.replay_bars if request.frequency is ProductFrequency.HOURLY else read.bars_by_frequency.get(ProductFrequency.DAILY, read.replay_bars)
            eligible = [b.bar for b in calendar_bars if b.bar.observation_eligible and b.bar.bar_end <= read.as_of]
            context = method(product=request.product, origin=eligible[-1].trading_day, as_of=read.as_of) if method and eligible else None
            if context and context.get("reason") is None:
                retained_calendar = self._cache.get(common_key, ("path-calendar-capture-v1",))
                captured = request.workstation_calendar_identity or retained_calendar
                if request.as_of is not None and captured != context["identity"]:
                    from .path_calendar import unavailable
                    context = unavailable("HISTORICAL_CALENDAR_PROOF_MISSING")
                elif request.as_of is None:
                    calendar_capture = context["identity"]
            read = replace(read, path_calendar=context)
            path_calendar_key = ("guiyi_futures_historical_path_v1", context["identity"] if context else "unavailable")
        fact_key = _fingerprint(read, identity)
        proof = _dependency_proof(read)
        if path_calendar_key is not None:
            proof["futures-path-calendar-v1"] = path_calendar_key[1]
        if self._persisted_reference is not None and request.frequency in (*INTRADAY_PRODUCT_FREQUENCIES, ProductFrequency.MINUTE) and callable(
            getattr(reader, "historical_source_evidence", None)
        ):
            # Every section shares the same verified Canonical generation at
            # this cutoff, even when reference reads contain no decoded Bars.
            from zoneinfo import ZoneInfo
            evidence = reader.historical_source_evidence(
                product=request.product, frequency=request.frequency.value,
                since=reader.historical_storage_start(request.product),
                through=as_of.astimezone(ZoneInfo("Asia/Shanghai")).date(),
                as_of=as_of,
            )
            proof[f"canonical-source|{request.frequency.value}|{as_of.isoformat()}"] = sha256(
                json.dumps(evidence, sort_keys=True, separators=(",", ":"), default=str).encode()
            ).hexdigest()
        if any(proof[key] != anchor_proof[key] for key in proof.keys() & anchor_proof.keys()):
            raise NewowProductServiceError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        proof.update(anchor_proof)
        page_identity = self._page_identity(request, window, resolved, as_of)
        navigable = request.section is ProductSection.CHART and (
            request.since is None or (
                request.chart_before is not None and request.snapshot_token is not None
                and isinstance(self._cache.get_by_token(
                    request.snapshot_token, common_key, ("chart_window", page_identity),
                    touch=False,
                ), _ChartNavigation)
            )
        )
        section_key = self._section_key(
            request, window, resolved, fact_key, page_identity
        ) + ((path_calendar_key,) if path_calendar_key and request.decision_v2 else ()) + (navigable, _shared_input_proof(read, identity).market_input_sha256)
        if request.snapshot_token is not None:
            if not self._cache.token_is_compatible(
                request.snapshot_token, common_key, proof
            ):
                raise NewowProductServiceError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        # Every consumer has already checked its current inputs above. Only
        # calculation/admission is coalesced, across request-local services.
        # The proof hash prevents a same-day correction sharing an old replay.
        calculation_key = (
            common_key, section_key, request.snapshot_token,
            sha256(repr(sorted(proof.items())).encode()).hexdigest(),
        )
        try:
            result = self._cache.calculations.execute(
                calculation_key,
                lambda shared_cancelled: self._verified_result(
                    request, read, identity, fact_key, page_identity, resolved,
                    shared_cancelled, as_of, reader, common_key, section_key,
                    proof, window, navigable, prior_navigation, calendar_capture,
                ),
                cancelled,
            )
        except NewowComputationCancelled:
            self._check_cancelled(cancelled)
            raise
        self._check_cancelled(cancelled)
        return replace(result, meta=replace(result.meta, read_at=utc_timestamp(self._now())))

    def _verified_result(
        self, request: ProductServiceQuery, read: ProductReadSet,
        identity: ProductIdentity, fact_key: str, page_identity: str,
        resolved: ResolvedPerformanceWindow | None,
        cancelled: Callable[[], bool], as_of: datetime, reader: NewowProductReader,
        common_key: str, section_key: tuple[object, ...], proof: dict[str, str],
        window: ProductReadWindow, navigable: bool,
        prior_navigation: _ChartNavigation | None,
        calendar_capture: str | None = None,
    ) -> NewowProductResult:
        cached = self._cache.get(common_key, section_key)
        if isinstance(cached, NewowProductResult):
            self._check_cancelled(cancelled)
            cached_token = cached.meta.snapshot_token
            if cached_token and (
                request.snapshot_token is None or request.snapshot_token == cached_token
            ):
                validator = getattr(getattr(self._persisted_reference, "__self__", None), "validate_cached_generation", None)
                if request.section is ProductSection.REFERENCE and callable(validator):
                    validator(cached.reference, reader=reader)
                self._check_cancelled(cancelled)
                # Bounded readiness memoizes inputs for its pinned lifecycle;
                # those reads may verify compatibility but cannot renew freshness.
                verified = (
                    self._cache.token_proof_covers(cached_token, common_key, proof)
                    if self._reuse_read_inputs else
                    self._cache.refresh_verified_token(cached_token, common_key, proof)
                )
                if verified:
                    return replace(
                        cached, meta=replace(cached.meta, read_at=utc_timestamp(self._now()))
                    )
            # Fresh authoritative input verification above cannot make a stale
            # cached generation valid. Bound requests fail; unbound requests
            # continue through normal calculation and atomic cache admission.
            if request.snapshot_token is not None:
                raise NewowProductServiceError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        base = None
        if (request.section is ProductSection.REFERENCE
            and request.history_before is not None
            and self._persisted_reference is None):
            first_key = self._section_key(
                replace(request, history_before=None), window, resolved, fact_key, page_identity,
            ) + (navigable, section_key[-1])
            candidate = self._cache.get(common_key, first_key)
            if (isinstance(candidate, NewowProductResult)
                and isinstance(candidate.reference.value, ReferenceSectionValue)
                and candidate.meta.snapshot_token == request.snapshot_token
                and candidate.meta.input_content_sha256 == fact_key):
                self._check_cancelled(cancelled)
                if not self._cache.token_proof_covers(request.snapshot_token or "", common_key, proof):
                    raise NewowProductServiceError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
                page = self._page_reference_value(
                    candidate.reference.value, request, fact_key, page_identity,
                )
                base = replace(candidate, reference=replace(candidate.reference, value=page))
        attach_fusion = getattr(getattr(self._persisted_reference, "__self__", None), "attach_cached_fusion", None)
        if (request.reference_mode is None and request.include_fusion
                and request.frequency in (*INTRADAY_PRODUCT_FREQUENCIES, ProductFrequency.MINUTE)
                and callable(attach_fusion)):
            base_key = self._section_key(replace(request, include_fusion=False, fusion_before=None), window, resolved, fact_key, page_identity) + (navigable, section_key[-1])
            candidate = self._cache.get(common_key, base_key)
            if isinstance(candidate, NewowProductResult) and isinstance(candidate.reference.value, PersistedReferenceSectionValue):
                base = candidate
        if base is not None and request.history_before is not None:
            result = base
        elif base is not None:
            self._check_cancelled(cancelled)
            result = replace(base, reference=attach_fusion(request, base.reference, reader, fact_key, resolved))
        else:
            # Reference/comparator already hold their lease around authority
            # reads. Other sections join the same one-computation budget only
            # after those reads, so price-only API work remains independent.
            lease = (nullcontext() if request.section in {
                ProductSection.REFERENCE, ProductSection.COMPARATOR,
            } else self._gate.acquire(cancelled, priority=self._priority(request)))
            with lease:
                result = self._calculate(
                    request, read, identity, fact_key, page_identity, resolved,
                    cancelled, as_of, reader,
                )
        chart = result.chart.value
        if prior_navigation is not None and isinstance(chart, ChartSectionValue):
            if (chart.bars and prior_navigation.oldest_bar_end is not None
                and chart.bars[-1].bar.bar_end >= prior_navigation.oldest_bar_end):
                raise NewowProductServiceError("NEWOW_CHART_CURSOR_INVALID")
        # Complete every authoritative read before retaining any result. A
        # failed navigation read must not leave a cached truncated success.
        has_older_window = (
            navigable and isinstance(chart, ChartSectionValue)
            and chart.next_before is None and self._cacheable(result)
            and reader.resolve_older_chart_window(
                request.product, request.frequency, request.chart_limit, as_of, window.since
            ) is not None
        )
        self._check_cancelled(cancelled)
        if not self._cacheable(result):
            return result
        related: dict[tuple[object, ...], object] = {}
        complete = result
        if calendar_capture is not None:
            related[("path-calendar-capture-v1",)] = calendar_capture
        if navigable and isinstance(chart, ChartSectionValue):
            navigation = _ChartNavigation(
                window, request.chart_limit, fact_key,
                chart.bars[0].bar.bar_end if chart.bars else None,
            )
            related[("chart_window", page_identity)] = navigation
            if has_older_window:
                cursor = token_urlsafe(24)
                related[("older_window", cursor)] = navigation
                complete = replace(result, chart=replace(
                    result.chart, value=replace(chart, next_older_window=cursor)
                ))

        def bind_snapshot(token: str) -> NewowProductResult:
            return replace(complete, meta=replace(complete.meta, snapshot_token=token))

        # Result, token, proof and navigation are one measured cache candidate.
        # Rejection retains no partial success and leaves the old entry intact.
        token = self._cache.put(
            common_key, section_key, complete, token=request.snapshot_token,
            proof=proof, related_values=related, value_factory=bind_snapshot,
        )
        if token is not None:
            return bind_snapshot(token)
        # Result admission can exceed the cache budget even though the accepted
        # snapshot already holds every fact reverified by this read. Binding that
        # still-valid token does not claim that this result was cached. New proof
        # facts must never be accepted without being retained atomically.
        if request.snapshot_token is not None:
            if self._cache.token_proof_covers(
                request.snapshot_token, common_key, proof
            ):
                return replace(
                    result, meta=replace(result.meta, snapshot_token=request.snapshot_token)
                )
            # The token may expire while this section is being calculated.
            # A caller asking for that generation must receive a conflict,
            # not a ready section without a matching snapshot token.
            if not self._cache.token_is_compatible(
                request.snapshot_token, common_key, proof
            ):
                raise NewowProductServiceError("NEWOW_SNAPSHOT_GENERATION_CONFLICT")
        return result

    def _cached_read_input(
        self,
        cache: dict[_K, _V],
        key: _K,
        load: Callable[[], _V],
    ) -> _V:
        if not self._reuse_read_inputs:
            return load()
        with self._read_input_lock:
            failure_key = (id(cache), key)
            failure = self._read_input_failures.get(failure_key)
            if failure is not None:
                code, reason, context = failure
                raise MarketDataError(code, reason=reason, context=context)
            cached = cache.get(key)
            if cached is not None:
                return cached
            try:
                value = load()
            except MarketDataError as exc:
                # A bounded readiness audit pins its input identity. Rechecking
                # the same missing replay prefix for every strategy/section
                # cannot produce a successful consumer and exhausts its budget.
                # Keep the exact failure, never memoize cancellation, storage
                # errors or other failures that may change between reads.
                if (
                    exc.code == "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE"
                    and exc.reason == "REPLAY_PREFIX_MISSING"
                ):
                    self._read_input_failures[failure_key] = (
                        exc.code, exc.reason, dict(exc.context),
                    )
                raise
            cache[key] = value
            return value

    @staticmethod
    def _market_read_key(
        query: NewowProductQuery,
        read_as_of: datetime,
        quality_policy: InputQualityPolicy = InputQualityPolicy.V1,
    ) -> tuple[object, ...]:
        # Reader output contains market facts and owner evidence only. Strategy
        # identity is applied later by _calculate, so all three strategies may
        # safely share one immutable ProductReadSet for the same bounded input.
        return (
            query.product,
            query.frequency,
            query.since,
            query.through,
            query.performance_since,
            query.performance_through,
            read_as_of,
            query.series_kind,
            query.history_limit,
            query.history_before,
            quality_policy,
        )

    @staticmethod
    def _check_cancelled(cancelled: Callable[[], bool]) -> None:
        if cancelled():
            raise NewowProductReadCancelled("NEWOW_READ_CANCELLED")

    def _section_key(
        self,
        request: ProductServiceQuery,
        window: ProductReadWindow,
        resolved: ResolvedPerformanceWindow | None,
        fact_key: str,
        page_identity: str,
    ) -> tuple[object, ...]:
        return (
            fact_key,
            page_identity,
            request.section.value,
            MACD_CACHE_IDENTITY if request.component is AuxiliaryComponent.MACD else None,
            request.component.value if request.component else None,
            window.since.isoformat(),
            window.through.isoformat(),
            resolved.requested_through.isoformat() if resolved else None,
            request.chart_limit,
            request.chart_before,
            request.chart_older_window,
            request.history_limit,
            request.history_before,
            request.reference_mode.value if request.reference_mode else None,
            request.include_fusion,
            request.fusion_before,
            request.decision_v2, request.path_strategy,
            request.chart_reference_trades, request.chart_study,
            request.workstation_path.cache_key if request.workstation_path else None,
        )

    def _page_identity(
        self,
        request: ProductServiceQuery,
        window: ProductReadWindow,
        resolved: ResolvedPerformanceWindow | None,
        as_of: datetime,
    ) -> str:
        payload: tuple[object, ...] = (
            SCHEMA_VERSION,
            REFERENCE_MODEL_VERSION,
            futures_adaptation_version(request.frequency, self._quality_policy),
            request.product,
            request.strategy.value,
            request.frequency.value,
            request.section.value,
            request.component.value if request.component else None,
            window.since.isoformat(),
            window.through.isoformat(),
            resolved.requested_since.isoformat() if resolved else None,
            resolved.requested_through.isoformat() if resolved else None,
            as_of.isoformat(),
            request.chart_limit,
            request.history_limit,
        )
        if self._quality_policy is not InputQualityPolicy.V1:
            payload = (*payload, self._quality_policy.value)
        return sha256(repr(payload).encode()).hexdigest()

    @staticmethod
    def _cacheable(result: NewowProductResult) -> bool:
        delivery = getattr(result, result.section.value)
        return (
            delivery.delivery == "delivered"
            and delivery.status is not None
            and delivery.value is not None
            and delivery.status.status
            in {FeatureRuntimeStatus.READY, FeatureRuntimeStatus.WARMING}
        )

    @timed("compute")
    def _calculate(
        self,
        request: ProductServiceQuery,
        read: ProductReadSet,
        identity: ProductIdentity,
        fact_key: str,
        page_identity: str,
        resolved: ResolvedPerformanceWindow | None,
        cancelled: Callable[[], bool],
        request_as_of: datetime,
        reader: NewowProductReader,
    ) -> NewowProductResult:
        self._check_cancelled(cancelled)
        deliveries = {section: _not_requested() for section in ProductSection}
        if request.section is ProductSection.CHART:
            deliveries[request.section] = self._chart(
                request, read, identity, fact_key, page_identity, request_as_of, cancelled=cancelled
            )
        elif request.section is ProductSection.AUXILIARY:
            assert request.component is not None
            layer = (
                calculate_macd_display(identity, read, source_revision=fact_key)
                if request.component is AuxiliaryComponent.MACD
                else calculate_auxiliary_component(
                    identity,
                    label_calculation_segments(identity, read.replay_bars, read.data_interruptions),
                    request.component.value,
                    as_of=read.as_of,
                )
            )
            self._check_cancelled(cancelled)
            deliveries[request.section] = SectionDelivery(
                "delivered", layer.availability, layer
            )
        elif request.section is ProductSection.REFERENCE:
            assert resolved is not None
            deliveries[request.section] = (
                self._reference(request, read, identity, fact_key, page_identity, resolved, cancelled=cancelled)
                if self._persisted_reference is None else
                self._persisted_reference(
                    request, read, identity, reader, fact_key, page_identity, resolved,
                )
            )
        elif request.section is ProductSection.EXPLANATION:
            deliveries[request.section] = self._explanation(read, identity, decision_v2=request.decision_v2, path_strategy=request.path_strategy,
                                                               workstation_path=request.workstation_path, cancelled=cancelled)
        else:
            deliveries[request.section] = self._comparator(read, identity)
        self._check_cancelled(cancelled)
        meta = ProductResultMeta(
            SCHEMA_VERSION,
            identity,
            request_as_of,
            utc_timestamp(self._now()),
            fact_key,
            None,
            None,
            reference_model_version=reference_model_version(identity),
            futures_adaptation_version=futures_adaptation_version(
                request.frequency, identity.input_quality_policy
            ),
            shared_input_proof=_shared_input_proof(
                read, identity, request.component,
                layer.formula_version if request.section is ProductSection.AUXILIARY else None,
            ),
        )
        return NewowProductResult(
            meta,
            request.section,
            deliveries[ProductSection.CHART],
            deliveries[ProductSection.AUXILIARY],
            deliveries[ProductSection.REFERENCE],
            deliveries[ProductSection.EXPLANATION],
            deliveries[ProductSection.COMPARATOR],
        )

    @timed("replay")
    def _replay_strategy(
        self, identity: ProductIdentity, bars: Sequence[ProductBar], *,
        lifecycle_evidence: tuple = (), data_interruptions: tuple = (),
        cancelled: Callable[[], bool] | None = None,
    ) -> StrategyReplay:
        # Callers reach this seam only after their current reader's authority
        # proof. Snapshot tokens, cutoffs and window projections remain fresh.
        return verified_replay(
            self._cache, identity, bars, lifecycle_evidence=lifecycle_evidence,
            data_interruptions=data_interruptions, cancelled=cancelled,
        )

    def _chart(
        self,
        request: ProductServiceQuery,
        read: ProductReadSet,
        identity: ProductIdentity,
        fact_key: str,
        page_identity: str,
        request_as_of: datetime,
        *, cancelled: Callable[[], bool] | None = None,
    ) -> SectionDelivery:
        replay = self._replay_strategy(
            identity,
            read.replay_bars,
            lifecycle_evidence=read.lifecycle_evidence,
            data_interruptions=read.data_interruptions, cancelled=cancelled,
        )
        reference_replay = replay
        if identity.strategy is ProductStrategy.OSCILLATION:
            from .oscillation_attack_display import with_attack_hints
            replay = with_attack_hints(replay)
        frames = tuple(
            frame
            for frame in replay.frames
            if frame.bar.bar.observation_eligible
            and read.display_window.since
            <= frame.bar.bar.trading_day
            <= read.display_window.through
        )
        if request.chart_before is not None:
            before = datetime.fromisoformat(
                _decode_cursor(
                    request.chart_before, "chart", fact_key, page_identity
                ).replace("Z", "+00:00")
            )
            frames = tuple(frame for frame in frames if frame.bar.bar.bar_end < before)
        selected = frames[-request.chart_limit :]
        has_more = len(frames) > len(selected)
        next_before = (
            _cursor(
                {
                    "v": 1,
                    "kind": "chart",
                    "fingerprint": fact_key,
                    "page_identity": page_identity,
                    "before": selected[0].bar.bar.bar_end.isoformat(),
                }
            )
            if has_more and selected
            else None
        )
        visible = StrategyReplay(
            identity,
            selected,
            tuple(action for frame in selected for action in frame.actions),
            tuple(hint for frame in selected for hint in frame.hints),
            replay.diagnostics,
        )
        status = (
            selected[-1].availability
            if selected
            else FeatureStatus(
                FeatureRuntimeStatus.WARMING,
                EvidenceStatus.ACTIVE_CODE_VERIFIED,
                "NEWOW_CHART_WARMING",
            )
        )
        if _has_unresolved_tail_gap(read):
            status = FeatureStatus(
                FeatureRuntimeStatus.WARMING,
                EvidenceStatus.ACTIVE_CODE_VERIFIED,
                "NEWOW_SOURCE_PRICE_UNAVAILABLE_REWARMING",
            )
        # Replay labels quality-policy and price-gap calculation segments. The
        # channel prefix and its visible anchors must share those exact labels.
        channel = build_trend_channel_layer(
            tuple(frame.bar for frame in replay.frames), tuple(frame.bar for frame in selected)
        )
        price_reference = project_chart_price_reference(
            channel, selected[-1].bar, as_of=request_as_of,
            input_sha256=lifecycle_input_sha256(read.replay_bars),
        ) if selected else None
        from .home_cards import project_home_inputs, project_home_summary
        anchor = selected[-1] if selected else None
        shared_home = self._cached_read_input(
            self._home_inputs,
            ('newow_home_shared_v1', lifecycle_input_sha256(read.replay_bars),
             identity.input_quality_policy, identity.frequency, anchor.bar.calculation_segment_id,
             anchor.bar.bar.physical_contract, anchor.bar.bar.bar_end),
            lambda: project_home_inputs(replay, anchor),
        ) if anchor is not None else None
        visible_caution_owners = {
            (f.bar.bar.bar_end.isoformat(), f.bar.bar.physical_contract,
             f.bar.bar.segment_id, f.bar.calculation_segment_id)
            for f in selected
        }
        from .display_events import project_display_events
        reduce_ends = {h.bar_end for h in replay.hints if h.kind == "J"} if identity.strategy is ProductStrategy.MAIN_RISE else set()
        display_events = project_display_events(replay, reduce_ends=reduce_ends)
        study = None
        if request.chart_study and selected and status.status is FeatureRuntimeStatus.READY:
            from .chart_study import project_chart_study
            study = project_chart_study(
                reference_replay, request_as_of, selected[-1],
                fusion=request.chart_study == "fusion", reduce_ends=reduce_ends,
            )
        from .breakout_events import project_breakout_events
        breakout_events = project_breakout_events(
            replay, as_of=request_as_of, visible_bars=tuple(f.bar for f in selected)
        ) if identity.strategy is ProductStrategy.OSCILLATION else ()
        closed_trades = ()
        if request.chart_reference_trades:
            visible_exits = {action.signal_id for action in visible.actions if action.kind.value == "CLEAR"}
            if visible_exits:
                projection = ReferenceTradeProjector().project(
                    reference_replay, read.boundaries, request_as_of, data_interruptions=read.data_interruptions,
                )
                closed_trades = tuple(trade for trade in projection.trades
                                      if trade.status.value == "CLOSED" and trade.exit_signal_id in visible_exits)
                if cancelled is not None:
                    self._check_cancelled(cancelled)
        return SectionDelivery(
            "delivered",
            status,
            ChartSectionValue(
                tuple(frame.bar for frame in selected),
                visible,
                next_before,
                replay.diagnostics,
                read.display_window,
                page_identity,
                channel if identity.strategy is ProductStrategy.TREND else None,
                price_reference,
                breakout_events=breakout_events,
                closed_trades=closed_trades, study=study,
                reduce_ends=tuple(f.bar.bar.bar_end for f in selected if f.bar.bar.bar_end in reduce_ends),
                display_events=tuple(e for e in display_events
                    if (e["bar_end"], e["physical_contract"], e["segment_id"], e["calculation_segment_id"]) in visible_caution_owners),
                caution_events=tuple(e for e in project_caution_events(replay)
                    if (e["bar_end"], e["physical_contract"], e["segment_id"], e["calculation_segment_id"]) in visible_caution_owners),
                home_summary=project_home_summary(replay, anchor, status, price_reference, shared_home),
                price_unavailable_days=tuple(
                    (gap.trading_day, gap.physical_contract, gap.segment_id)
                    for gap in _owned_display_interruptions(read)
                    if read.display_window.since <= gap.trading_day <= read.display_window.through
                ),
            ),
        )

    def _reference(
        self,
        request: ProductServiceQuery,
        read: ProductReadSet,
        identity: ProductIdentity,
        fact_key: str,
        page_identity: str,
        resolved: ResolvedPerformanceWindow,
        *, cancelled: Callable[[], bool] | None = None,
    ) -> SectionDelivery:
        selected_mode = request.reference_mode.value if request.reference_mode is not None else None
        local_mode = selected_mode.removeprefix("fusion_") if selected_mode is not None else None
        selected_page = local_mode.removeprefix("page_") if local_mode is not None and local_mode.startswith("page_") else None
        replay = self._replay_strategy(
            identity,
            read.replay_bars,
            lifecycle_evidence=read.lifecycle_evidence,
            data_interruptions=read.data_interruptions, cancelled=cancelled,
        )
        projection = ReferenceTradeProjector().project(
            replay, read.boundaries, resolved.cutoff,
            data_interruptions=read.data_interruptions,
        )
        summary = summarize_reference(
            projection,
            PerformanceWindow(
                resolved.requested_since, resolved.requested_through, resolved.cutoff
            ),
        )
        entry_sequences = {
            action.signal_id: action.sequence for action in replay.actions
        }
        all_items = tuple(
            sorted(
                (
                    *summary.closed_trades,
                    *summary.open_trades,
                    *summary.interrupted_trades,
                    *summary.initial_trades,
                ),
                key=lambda trade: (
                    trade.entry_bar_end,
                    entry_sequences[trade.entry_signal_id],
                    trade.reference_trade_id,
                ),
                reverse=True,
            )
        )
        if request.history_before is not None:
            marker = _decode_cursor(
                request.history_before, "reference", fact_key, page_identity
            )
            positions = tuple(
                index
                for index, item in enumerate(all_items)
                if _reference_cursor_marker(
                    item, entry_sequences[item.entry_signal_id]
                )
                == marker
            )
            if len(positions) != 1:
                raise NewowProductServiceError("NEWOW_CURSOR_GENERATION_CONFLICT")
            all_items = all_items[positions[0] + 1 :]
        items = all_items[: request.history_limit]
        next_before = (
            _cursor(
                {
                    "v": 1,
                    "kind": "reference",
                    "fingerprint": fact_key,
                    "page_identity": page_identity,
                    "before": _reference_cursor_marker(
                        items[-1], entry_sequences[items[-1].entry_signal_id]
                    ),
                }
            )
            if len(all_items) > len(items) and items
            else None
        )
        coverage_intervals = _reference_coverage_intervals(
            read, replay, resolved.requested_since, resolved.actual_through,
        )
        unavailable_days = tuple(sorted({
            gap.trading_day
            for gap in read.data_interruptions
            if any(
                interval.status == "PRICE_UNAVAILABLE"
                and interval.since <= gap.trading_day <= interval.through
                and interval.physical_contract == gap.physical_contract
                for interval in coverage_intervals
            )
        }))
        fusion = None
        if request.include_fusion and (selected_mode is None or selected_mode.startswith("fusion_")):
            from guiyi_quant.newow.fusion_reference import fusion_reference_comparison
            replays = {}
            for strategy in (ProductStrategy.TREND, ProductStrategy.OSCILLATION):
                source_identity = build_product_identity(
                    identity.product, strategy, identity.frequency,
                    input_quality_policy=identity.input_quality_policy,
                    reference_price_policy=self._reference_price_policy,
                )
                replays[strategy] = replay if strategy is identity.strategy else self._replay_strategy(
                    source_identity, read.replay_bars,
                    lifecycle_evidence=read.lifecycle_evidence,
                    data_interruptions=read.data_interruptions, cancelled=cancelled,
                )
            fusion = fusion_reference_comparison(
                replays[ProductStrategy.TREND], replays[ProductStrategy.OSCILLATION],
                read.boundaries, read.data_interruptions,
                PerformanceWindow(resolved.requested_since, resolved.requested_through, resolved.cutoff),
                selected_mode=local_mode,
                record_limit=None if selected_mode is not None else 200,
            )
            fusion["reference_input_sha256"] = fact_key
            if selected_mode is None or selected_page is not None:
                fusion["page_performance"] = project_page_performance(
                    read, replays[ProductStrategy.TREND].identity, resolved, fusion=True, replays=replays,
                    selected_mode=selected_page,
                )
        theoretical = None
        if selected_mode is None or (not selected_mode.startswith("fusion_") and local_mode == "theoretical"):
            from guiyi_quant.newow.theoretical_reference import theoretical_reference
            theoretical = theoretical_reference(summary.closed_trades, tuple(frame.bar for frame in replay.frames))
        holding_curve = None
        if selected_mode is None or (not selected_mode.startswith("fusion_") and local_mode == "holding"):
            from guiyi_quant.newow.holding_reference import holding_reference_curve, reference_trade_rows
            holding_curve = holding_reference_curve(reference_trade_rows(projection.trades),
                tuple(frame.bar for frame in replay.frames), summary.window)
        value = ReferenceSectionValue(
            projection,
            summary,
            items,
            next_before,
            ProductReadWindow(resolved.requested_since, resolved.requested_through),
            resolved.actual_through,
            resolved.cutoff,
            fact_key,
            tuple(sorted(entry_sequences.items())),
            "PARTIAL" if any(
                interval.status != "VALID" for interval in coverage_intervals
            ) else "FULL",
            unavailable_days,
            coverage_intervals,
            fusion,
            theoretical,
            holding_curve,
            (project_page_performance(read, identity, resolved, selected_mode=selected_page)
             if selected_mode is None or (selected_page is not None and not selected_mode.startswith("fusion_")) else None),
        )
        status = (
            _ready()
            if resolved.complete
            else FeatureStatus(
                FeatureRuntimeStatus.WARMING,
                EvidenceStatus.ACTIVE_CODE_VERIFIED,
                resolved.reason_code or "NEWOW_REFERENCE_WINDOW_PARTIAL",
            )
        )
        if _has_unresolved_tail_gap(read) or (
            read.data_interruptions and replay.frames
            and replay.frames[-1].availability.status is not FeatureRuntimeStatus.READY
        ):
            status = FeatureStatus(
                FeatureRuntimeStatus.WARMING,
                EvidenceStatus.ACTIVE_CODE_VERIFIED,
                "NEWOW_SOURCE_PRICE_UNAVAILABLE_REWARMING",
            )
        return SectionDelivery("delivered", status, value)

    @staticmethod
    def _page_reference_value(
        value: ReferenceSectionValue, request: ProductServiceQuery,
        fact_key: str, page_identity: str,
    ) -> ReferenceSectionValue:
        """Page the already verified complete projection without another replay."""
        sequences = dict(value.entry_sequences)
        all_items = tuple(sorted(
            (*value.summary.closed_trades, *value.summary.open_trades,
             *value.summary.interrupted_trades, *value.summary.initial_trades),
            key=lambda trade: (trade.entry_bar_end, sequences[trade.entry_signal_id],
                               trade.reference_trade_id), reverse=True,
        ))
        if request.history_before is not None:
            marker = _decode_cursor(request.history_before, "reference", fact_key, page_identity)
            positions = [index for index, item in enumerate(all_items)
                         if _reference_cursor_marker(item, sequences[item.entry_signal_id]) == marker]
            if len(positions) != 1:
                raise NewowProductServiceError("NEWOW_CURSOR_GENERATION_CONFLICT")
            all_items = all_items[positions[0] + 1:]
        items = all_items[:request.history_limit]
        next_before = (_cursor({
            "v": 1, "kind": "reference", "fingerprint": fact_key,
            "page_identity": page_identity,
            "before": _reference_cursor_marker(items[-1], sequences[items[-1].entry_signal_id]),
        }) if items and len(all_items) > len(items) else None)
        return replace(value, items=items, next_before=next_before)

    def _explanation(
        self, read: ProductReadSet, identity: ProductIdentity, *, decision_v2: bool = False, path_strategy: str | None = None, workstation_path=None,
        cancelled: Callable[[], bool] | None = None,
    ) -> SectionDelivery:
        trend = {
            frequency: self._replay_strategy(
                build_product_identity(
                    identity.product,
                    ProductStrategy.TREND,
                    frequency,
                    reference_price_policy=self._reference_price_policy,
                    input_quality_policy=read.input_quality_policies_by_frequency.get(frequency, (
                        identity.input_quality_policy
                        if frequency is ProductFrequency.WEEKLY
                        else InputQualityPolicy.V1
                    )),
                ),
                bars,
                lifecycle_evidence=read.lifecycle_evidence_by_frequency.get(
                    frequency, ()
                ),
                data_interruptions=read.data_interruptions_by_frequency.get(frequency, ()), cancelled=cancelled,
            )
            for frequency, bars in read.bars_by_frequency.items()
        }
        oscillation = {
            frequency: self._replay_strategy(
                build_product_identity(
                    identity.product,
                    ProductStrategy.OSCILLATION,
                    frequency,
                    input_quality_policy=read.input_quality_policies_by_frequency.get(frequency, (
                        identity.input_quality_policy
                        if frequency is ProductFrequency.WEEKLY
                        else InputQualityPolicy.V1
                    )),
                ),
                bars,
                lifecycle_evidence=read.lifecycle_evidence_by_frequency.get(
                    frequency, ()
                ),
                data_interruptions=read.data_interruptions_by_frequency.get(frequency, ()), cancelled=cancelled,
            )
            for frequency, bars in read.bars_by_frequency.items()
        }
        addon = None
        if decision_v2:
            from .decision_v2 import build_decision_v2
            main_frequency = identity.frequency
            main_bars = read.bars_by_frequency.get(main_frequency, ())
            main = self._replay_strategy(
                build_product_identity(identity.product, ProductStrategy.MAIN_RISE, main_frequency,
                    reference_price_policy=self._reference_price_policy,
                    input_quality_policy=read.input_quality_policies_by_frequency.get(main_frequency, InputQualityPolicy.V1)),
                main_bars, lifecycle_evidence=read.lifecycle_evidence_by_frequency.get(main_frequency, ()),
                data_interruptions=read.data_interruptions_by_frequency.get(main_frequency, ()), cancelled=cancelled,
            ) if main_bars and main_frequency not in INTRADAY_PRODUCT_FREQUENCIES else None
            main_paths = {}
            if path_strategy == 'main_rise':
                for freq in (ProductFrequency.DAILY, ProductFrequency.WEEKLY, ProductFrequency.HOURLY):
                    bars = read.bars_by_frequency.get(freq, ())
                    if bars:
                        main_paths[freq] = self._replay_strategy(build_product_identity(identity.product, ProductStrategy.MAIN_RISE, freq,
                            reference_price_policy=self._reference_price_policy,
                            input_quality_policy=read.input_quality_policies_by_frequency.get(freq, InputQualityPolicy.V1)), bars,
                            lifecycle_evidence=read.lifecycle_evidence_by_frequency.get(freq,()), data_interruptions=read.data_interruptions_by_frequency.get(freq,()), cancelled=cancelled)
            addon = build_decision_v2(trend, oscillation, main, read, identity, path_strategy=path_strategy,
                                      main_paths=main_paths, workstation_path=workstation_path)
            for replays, strategy in ((trend, ProductStrategy.TREND), (oscillation, ProductStrategy.OSCILLATION)):
                for frequency in LEGACY_PRODUCT_FREQUENCIES:
                    if frequency not in replays:
                        replays[frequency] = StrategyReplay(
                            build_product_identity(identity.product, strategy, frequency,
                                reference_price_policy=self._reference_price_policy), (), (), (), (),
                        )
        inputs = build_composite_inputs(trend, oscillation, read.as_of)
        composite = calculate_composite_explanation(inputs.context, inputs.evidence)
        target = calculate_target_absorb(inputs.context, None)
        sources = (
            *inputs.sources,
            *target_absorb_available_sources(inputs.context, identity.frequency),
            *target_absorb_gap_sources(read.as_of),
        )
        if target.status is FeatureRuntimeStatus.EVIDENCE_REQUIRED:
            status = FeatureStatus(
                FeatureRuntimeStatus.EVIDENCE_REQUIRED,
                EvidenceStatus.EVIDENCE_REQUIRED,
                target.reason_code or "NEWOW_EXPLANATION_EVIDENCE_REQUIRED",
            )
        else:
            status = FeatureStatus(
                composite.status, composite.evidence_status, composite.reason_code
            )
        if decision_v2:
            current_missing = f"trend_{'week' if identity.frequency is ProductFrequency.WEEKLY else 'm60' if identity.frequency is ProductFrequency.HOURLY else 'day'}" in addon['cdv2']['missing_roles']
            status = FeatureStatus(FeatureRuntimeStatus.WARMING, EvidenceStatus.RESEARCH_EVIDENCE_ONLY, 'NEWOW_CDV2_CURRENT_CONTEXT_UNAVAILABLE') if current_missing else FeatureStatus(FeatureRuntimeStatus.READY, EvidenceStatus.RESEARCH_EVIDENCE_ONLY)
        return SectionDelivery(
            "delivered",
            status,
            ExplanationSectionValue(inputs.context, composite, target, sources, addon),
        )

    def _comparator(
        self, read: ProductReadSet, identity: ProductIdentity
    ) -> SectionDelivery:
        if identity.strategy is not ProductStrategy.OSCILLATION:
            status = FeatureStatus(
                FeatureRuntimeStatus.NOT_APPLICABLE,
                EvidenceStatus.RESEARCH_EVIDENCE_ONLY,
                "NEWOW_PAGE_COMPARATOR_NOT_APPLICABLE",
            )
            return SectionDelivery("delivered", status, None)
        eligible_bars = tuple(
            item
            for item in read.replay_bars
            if item.bar.observation_eligible and item.bar.bar_end <= read.as_of
        )
        owners = tuple(
            ComparatorOwnerSegment(
                identity.product,
                owner.contract,
                next(
                    bar.bar.segment_id
                    for bar in eligible_bars
                    if bar.bar.physical_contract == owner.contract
                    and owner.start_trading_day
                    <= bar.bar.trading_day
                    <= owner.end_trading_day
                ),
                owner.start_trading_day,
                owner.end_trading_day,
            )
            for owner in read.owners
            if any(
                bar.bar.physical_contract == owner.contract
                and owner.start_trading_day
                <= bar.bar.trading_day
                <= owner.end_trading_day
                for bar in eligible_bars
            )
        )
        # The diagnostic comparator is a frozen HHV10 experiment, never the
        # current product/reference identity. Do not relabel its old evidence.
        from guiyi_quant.newow.oscillation_channel import (
            OSCILLATION_FORMULA_VERSION as frozen_formula,
            CHANNEL_FORMULA_VERSION as frozen_channel,
        )
        frozen_identity = replace(identity, formula_versions=(frozen_formula, frozen_channel), profile_id="")
        result: PageComparatorResult = compare_page_windows(
            frozen_identity,
            eligible_bars,
            VerifiedPageComparatorEvidence(),
            authoritative_segments=owners,
            as_of=read.as_of,
        )
        status = FeatureStatus(
            result.status, result.evidence_status, result.reason_code
        )
        return SectionDelivery("delivered", status, result)
