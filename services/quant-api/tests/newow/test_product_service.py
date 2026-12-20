from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from threading import Event, Thread
from time import sleep
from types import SimpleNamespace

import pytest

from guiyi_quant.newow.product_adapters import build_product_identity, replay_strategy
from guiyi_quant.newow.product_contracts import (
    ActionKind,
    DataInterruption,
    ProductFrequency,
    TradeEligibility,
)
from guiyi_quant.newow.product_identity import InputQualityPolicy, build_segment_id
from app.market_data.domain import BarFrequency
from guiyi_quant.newow.oscillation_channel import CHANNEL_FORMULA_VERSION

from app.market_data.domain import ResolvedContractSegment

from app.market_data.newow.product_query import NewowProductQuery, ProductReadWindow
from app.market_data.newow.product_reader import (
    ProductReadSet,
    ProductReadSource,
    ResolvedPerformanceWindow,
)
from app.market_data.newow.resource_gate import HeavyResourceGate, NewowResourceBusy
from app.market_data.newow.product_service import (
    NewowProductService,
    NewowProductServiceError,
    ProductSection,
    ProductServiceQuery,
    _dependency_proof,
    _reference_coverage_intervals,
)
from guiyi_quant.newow.product_contracts import EvidenceStatus, FeatureRuntimeStatus, FeatureStatus


def test_intraday_reference_coverage_keeps_mixed_warmup_day_warming():
    day = date(2026, 9, 3)
    def frame(status):
        bar = SimpleNamespace(
            trading_day=day, observation_eligible=True,
            physical_contract="RB2605", segment_id="segment-rb",
        )
        return SimpleNamespace(
            bar=SimpleNamespace(bar=bar, calculation_segment_id="calculation-rb"),
            availability=SimpleNamespace(status=status),
        )
    read = SimpleNamespace(
        frequency=ProductFrequency.HOURLY, data_interruptions=(), owners=(),
    )
    replay = SimpleNamespace(frames=(frame(FeatureRuntimeStatus.WARMING), frame(FeatureRuntimeStatus.READY)))
    intervals = _reference_coverage_intervals(read, replay, day, day)
    assert len(intervals) == 1
    assert intervals[0].status == "WARMING"


def test_intraday_reference_coverage_groups_bars_by_trading_day(product_cases):
    reader, query, fake = product_cases.paged_reader(prefix_bars=16, frequency="60m")
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: fake.as_of,
    )
    result = service.query(ProductServiceQuery(
        "rb", "trend", "60m", section="reference",
        performance_since=query.performance_since,
        performance_through=query.performance_through,
        as_of=fake.as_of,
    ))
    intervals = result.reference.value.coverage_intervals
    assert intervals
    assert all(interval.since <= interval.through for interval in intervals)
    assert len({(interval.since, interval.physical_contract) for interval in intervals}) == len(intervals)


class _Reader:
    def resolve_older_chart_window(self, *_args):
        return None

    def __init__(self, bars, boundary_cutoff, extended_cutoff):
        self.bars = bars
        self.boundary_cutoff = boundary_cutoff
        self.extended_cutoff = extended_cutoff
        self.loads = []

    def resolve_chart_window(self, _product, _frequency, _limit, _as_of):
        return ProductReadWindow(
            self.bars[0].bar.trading_day, self.bars[-1].bar.trading_day
        )

    def resolve_performance_window(self, _product, _frequency, since, through, _as_of):
        assert since is not None and through is not None
        cutoff = (
            self.boundary_cutoff
            if through == self.boundary_cutoff.date()
            else self.extended_cutoff
        )
        actual = through
        return ResolvedPerformanceWindow(since, through, actual, cutoff)

    def load(self, query, as_of):
        self.loads.append(query)
        return ProductReadSet(
            query.frequency,
            {query.frequency: tuple(bar for bar in self.bars if bar.bar.bar_end <= as_of)},
            (),
            (),
            ProductReadWindow(query.since, query.through),
            ProductReadWindow(query.performance_since, query.performance_through),
            {},
            as_of,
        )


def _service(product_cases, frequency="1d", strategy="trend"):
    case = product_cases.primitive_input(strategy, frequency)
    if frequency == "1w":
        shift = timedelta(days=364)
        case = replace(
            case,
            bars=tuple(
                replace(
                    product_bar,
                    bar=replace(
                        product_bar.bar,
                        trading_day=product_bar.bar.trading_day - shift,
                        bar_end=product_bar.bar.bar_end - shift,
                    ),
                )
                for product_bar in case.bars
            ),
        )
    replay = replay_strategy(case.identity, case.bars)
    build = next(action for action in replay.actions
                 if action.kind is ActionKind.BUILD and action.trade_eligibility is TradeEligibility.ELIGIBLE)
    clear = next(action for action in replay.actions
                 if action.kind is ActionKind.CLEAR and action.related_build_id == build.signal_id)
    reader = _Reader(case.bars, build.bar_end, clear.bar_end)
    now = clear.bar_end.replace(year=2027)
    service = NewowProductService(lambda _context, _cancelled: reader, now=lambda: now)
    return service, reader, build, clear


@pytest.mark.parametrize("strategy,frequency", [("trend", "1d"), ("trend", "1w")] + [("main_rise", f) for f in ("5m", "15m", "30m", "60m", "1d", "1w")])
def test_split_reference_matches_legacy_complete_values_for_daily_and_weekly(product_cases, strategy, frequency):
    from app.api.market_newow import _product_response

    service, _reader, build, clear = _service(product_cases, frequency, strategy)
    query = ProductServiceQuery(
        "rb", strategy, frequency, section="reference",
        performance_since=build.trading_day, performance_through=clear.trading_day,
        as_of=clear.bar_end,
    )
    legacy = _product_response(service.query(query)).model_dump(mode="json")["reference"]["value"]
    for mode, page_key in (("page_ordinary", "ordinary"), ("page_ideal", "ideal")):
        overview = _product_response(
            service.query(replace(query, reference_part="overview", reference_mode=mode)),
            reference_part="overview", reference_mode=mode,
        ).model_dump(mode="json")["reference"]["value"]
        curve = _product_response(
            service.query(replace(query, reference_part="curve", reference_mode=mode)),
            reference_part="curve", reference_mode=mode,
        ).model_dump(mode="json")["reference"]["value"]
        assert overview["page_summaries"] == {page_key: legacy["page_performance"][page_key]["summary"]}
        assert [point["value"] for point in curve["curve"]["points"]] == legacy["page_performance"][page_key]["equity"]
        assert curve["curve"]["metrics"]["return_percentage_points"] == legacy["page_performance"][page_key]["summary"]["cumReturn"]
        assert overview["result_hash"] == curve["result_hash"]
    for mode in ("closed", "holding", "theoretical"):
        overview = _product_response(
            service.query(replace(query, reference_part="overview", reference_mode=mode)),
            reference_part="overview", reference_mode=mode,
        ).model_dump(mode="json")["reference"]["value"]
        curve = _product_response(
            service.query(replace(query, reference_part="curve", reference_mode=mode)),
            reference_part="curve", reference_mode=mode,
        ).model_dump(mode="json")["reference"]["value"]
        history = _product_response(
            service.query(replace(query, reference_part="history", reference_mode=mode)),
            reference_part="history", reference_mode=mode,
        ).model_dump(mode="json")["reference"]["value"]
        assert overview["summary"] == legacy["summary"]
        assert history["items"] == legacy["items"]
        assert overview["result_hash"] == curve["result_hash"] == history["result_hash"]
        if mode == "closed":
            expected = sum((Decimal(trade["reference_return_pct"])
                            for trade in legacy["curve_trades"]), Decimal(0))
            assert Decimal(curve["curve"]["metrics"]["return_percentage_points"]) == expected
        elif mode == "holding":
            assert [point["value"] for point in curve["curve"]["points"]] == [
                point["marked_return_percentage_points"] for point in legacy["holding_curve"]["points"]]
        else:
            assert curve["curve"]["summary"] == legacy["theoretical"]


def test_readiness_service_reuses_identical_read_inputs_across_sections(product_cases):
    case = product_cases.primitive_input("trend", "1d")
    reader = _Reader(case.bars, case.bars[-2].bar.bar_end, case.bars[-1].bar.bar_end)
    now = case.bars[-1].bar.bar_end
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: now,
        reuse_read_inputs=True,
    )

    for strategy, section, component in (
        ("trend", "chart", None),
        ("trend", "auxiliary", "macd"),
        ("trend", "comparator", None),
        ("oscillation", "chart", None),
    ):
        service.query(ProductServiceQuery(
            "rb", strategy, "1d", section=section, component=component, as_of=now,
        ))

    assert len(reader.loads) == 1


@pytest.mark.parametrize("reuse", [True, False])
def test_readiness_reuses_exact_prefix_failure_without_hiding_sections(product_cases, reuse):
    from app.market_data.market_data_service import MarketDataError

    case = product_cases.primitive_input("trend", "1d")
    reader = _Reader(case.bars, case.bars[-2].bar.bar_end, case.bars[-1].bar.bar_end)
    calls = []
    context = {
        "symbol": "rb", "contract": "RB2612", "frequency": "1d",
        "expected_count": 213, "actual_count": 3, "missing_count": 210,
        "first_missing_day": "2025-11-18",
        "first_missing_at": "2025-11-18T07:00:00+00:00",
    }

    def missing(query, as_of):
        calls.append(query)
        raise MarketDataError(
            "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE", reason="REPLAY_PREFIX_MISSING",
            context=context,
        )

    reader.load = missing
    now = case.bars[-1].bar.bar_end
    service = NewowProductService(
        lambda _context, _cancelled: reader, now=lambda: now, reuse_read_inputs=reuse,
    )
    for strategy, section, component in (
        ("trend", "chart", None),
        ("trend", "auxiliary", "macd"),
        ("oscillation", "chart", None),
    ):
        with pytest.raises(MarketDataError) as failure:
            service.query(ProductServiceQuery(
                "rb", strategy, "1d", section=section, component=component, as_of=now,
            ))
        assert failure.value.code == "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE"
        assert failure.value.reason == "REPLAY_PREFIX_MISSING"
        assert failure.value.context == context
    assert len(calls) == (1 if reuse else 3)
    with pytest.raises(MarketDataError):
        service.query(ProductServiceQuery("rb", "trend", "1d", as_of=now - timedelta(microseconds=1)))
    assert len(calls) == (2 if reuse else 4)


@pytest.mark.parametrize("kind", [
    "cancelled", "unknown", "infrastructure", "other_coverage_failure", "other_code",
])
def test_readiness_does_not_cache_transient_read_errors(kind):
    from app.market_data.market_data_service import MarketDataError
    from app.market_data.newow.product_reader import NewowProductReadCancelled

    service = NewowProductService(lambda *_args: None, reuse_read_inputs=True)
    errors = {
        "cancelled": NewowProductReadCancelled("NEWOW_READ_CANCELLED"),
        "unknown": RuntimeError("unknown"),
        "infrastructure": MarketDataError("CANONICAL_READ_FAILED"),
        "other_coverage_failure": MarketDataError(
            "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE", reason="REPLAY_ENDPOINTS_MISSING",
        ),
        "other_code": MarketDataError("REPLAY_PREFIX_MISSING", reason="REPLAY_PREFIX_MISSING"),
    }
    calls = []

    def fail():
        calls.append(1)
        raise errors[kind]

    cache = {}
    for _ in range(2):
        with pytest.raises(type(errors[kind])):
            service._cached_read_input(cache, ("same-input",), fail)
    assert len(calls) == 2


def test_readiness_prefix_failure_is_local_to_service_and_read_namespace():
    from app.market_data.market_data_service import MarketDataError

    service = NewowProductService(lambda *_args: None, reuse_read_inputs=True)
    calls = []

    def fail():
        calls.append(1)
        raise MarketDataError(
            "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE", reason="REPLAY_PREFIX_MISSING",
            context={"missing_count": 7},
        )

    cache, other_cache = {}, {}
    for selected in (cache, cache, other_cache):
        with pytest.raises(MarketDataError):
            service._cached_read_input(selected, ("same-input",), fail)
    fresh = NewowProductService(lambda *_args: None, reuse_read_inputs=True)
    with pytest.raises(MarketDataError):
        fresh._cached_read_input(cache, ("same-input",), fail)
    assert len(calls) == 3


def test_weekly_warming_auxiliary_keeps_chart_snapshot(product_cases):
    case = product_cases.primitive_input("trend", "1w")
    bars = case.bars[:2]
    now = bars[-1].bar.bar_end
    reader = _Reader(bars, now, now)
    service = NewowProductService(
        lambda _context, _cancelled: reader, now=lambda: now,
    )
    request = ProductServiceQuery("rb", "trend", "1w", as_of=now)
    chart = service.query(request)
    auxiliary = service.query(replace(
        request, section="auxiliary", component="macd",
        snapshot_token=chart.meta.snapshot_token,
    ))
    assert auxiliary.auxiliary.status.status is FeatureRuntimeStatus.WARMING
    assert auxiliary.auxiliary.value is not None
    assert chart.meta.snapshot_token is not None
    assert auxiliary.meta.snapshot_token == chart.meta.snapshot_token
    assert auxiliary.meta.as_of == chart.meta.as_of


@pytest.mark.parametrize("component", (
    "main_force_control", "up_down_energy", "trend_reversal", "zhaoyao_mirror", "cup_handle",
))
def test_auxiliary_uses_owned_calculation_without_changing_values(monkeypatch, product_cases, component):
    from app.market_data.newow import auxiliary_dispatch
    from guiyi_quant.newow.product_adapters import label_calculation_segments
    from guiyi_quant.newow.product_auxiliary import calculate_auxiliary_component

    service, reader, _, clear = _service(product_cases)
    resolve = auxiliary_dispatch.owned_indicator
    lookups = []

    def record(feature_id, *, frequency, use):
        lookups.append((feature_id, frequency, use))
        return resolve(feature_id, frequency=frequency, use=use)

    monkeypatch.setattr(auxiliary_dispatch, "owned_indicator", record)
    result = service.query(ProductServiceQuery(
        "rb", "trend", "1d", section="auxiliary", component=component, as_of=clear.bar_end,
    ))
    read = reader.load(reader.loads[-1], clear.bar_end)
    identity = result.meta.identity
    expected = calculate_auxiliary_component(
        identity, label_calculation_segments(identity, read.replay_bars, read.data_interruptions),
        component, as_of=read.as_of,
    )
    assert result.auxiliary.value == expected
    assert lookups == [(f"newow.{component}", "1d", "web")]


@pytest.mark.parametrize("component", ("zhaoyao_mirror", "cup_handle"))
def test_auxiliary_rejects_mismatched_registered_formula(monkeypatch, product_cases, component):
    from app.market_data.newow import auxiliary_dispatch

    service, _, _, clear = _service(product_cases)
    definition = auxiliary_dispatch.owned_indicator(f"newow.{component}", frequency="1d", use="web")
    monkeypatch.setattr(
        auxiliary_dispatch, "owned_indicator",
        lambda *_args, **_kwargs: replace(definition, formula_version="wrong-version"),
    )
    with pytest.raises(ValueError, match="NEWOW_AUXILIARY_REGISTRY_MISMATCH"):
        service.query(ProductServiceQuery(
            "rb", "trend", "1d", section="auxiliary", component=component, as_of=clear.bar_end,
        ))


def test_weekly_v1_v2_services_do_not_share_cache_token_or_inflight_identity(
    product_cases,
):
    from app.market_data.newow.inflight import InFlightCoordinator
    from app.market_data.newow.snapshot_cache import SnapshotCache

    case = product_cases.primitive_input("trend", "1w")
    now = case.bars[-1].bar.bar_end
    shared_cache = SnapshotCache()
    shared_inflight = InFlightCoordinator()

    def reader_for(policy):
        reader = _Reader(case.bars, now, now)
        original_load = reader.load

        def load(query, as_of):
            return replace(
                original_load(query, as_of),
                input_quality_policy=policy,
            )

        reader.load = load
        return reader

    legacy = NewowProductService(
        lambda _context, _cancelled: reader_for(InputQualityPolicy.V1),
        quality_policy=InputQualityPolicy.V1,
        cache=shared_cache,
        inflight=shared_inflight,
        now=lambda: now,
    )
    candidate = NewowProductService(
        lambda _context, _cancelled: reader_for(InputQualityPolicy.WEEKLY_V2),
        quality_policy=InputQualityPolicy.WEEKLY_V2,
        cache=shared_cache,
        inflight=shared_inflight,
        now=lambda: now,
    )
    request = ProductServiceQuery("rb", "trend", "1w", as_of=now)

    legacy_result = legacy.query(request)
    candidate_result = candidate.query(request)

    assert legacy_result.meta.snapshot_token
    assert candidate_result.meta.snapshot_token
    assert legacy_result.meta.snapshot_token != candidate_result.meta.snapshot_token
    assert legacy_result.meta.input_content_sha256 != candidate_result.meta.input_content_sha256
    assert legacy_result.meta.identity.input_quality_policy is InputQualityPolicy.V1
    assert candidate_result.meta.identity.input_quality_policy is InputQualityPolicy.WEEKLY_V2
    with pytest.raises(NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"):
        candidate.query(replace(request, snapshot_token=legacy_result.meta.snapshot_token))
    with pytest.raises(NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"):
        legacy.query(replace(request, snapshot_token=candidate_result.meta.snapshot_token))


def test_snapshot_proof_warmup_bar_does_not_borrow_another_owner(product_cases):
    _service_instance, reader, _build, clear = _service(product_cases)
    since = reader.bars[0].bar.trading_day
    through = reader.bars[-1].bar.trading_day
    read = reader.load(
        NewowProductQuery(
            "rb", "trend", "1d", since=since, through=through,
            performance_since=since, performance_through=through,
            as_of=clear.bar_end,
        ),
        clear.bar_end,
    )
    first = read.replay_bars[0]
    warmup = replace(
        first,
        bar=replace(
            first.bar,
            segment_id=build_segment_id(
                "rb", first.bar.physical_contract, first.bar.bar_end + timedelta(days=1)
            ),
            observation_eligible=False,
        ),
    )
    base = replace(read, bars_by_frequency={read.frequency: (warmup,)}, owners=())
    earlier_owner = ResolvedContractSegment(
        first.bar.physical_contract,
        first.bar.trading_day,
        first.bar.trading_day,
    )
    extended = replace(base, owners=(earlier_owner,))

    assert _dependency_proof(base) == _dependency_proof(extended)


def test_reference_cutoff_keeps_later_clear_open_until_user_extends_window(
    product_cases,
):
    service, _reader, build, clear = _service(product_cases)
    first = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="reference",
            performance_since=build.trading_day,
            performance_through=build.trading_day,
            as_of=clear.bar_end,
        )
    )
    extended = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="reference",
            performance_since=build.trading_day,
            performance_through=clear.trading_day,
            as_of=clear.bar_end,
        )
    )

    assert first.reference.value.summary.open_count == 1
    assert first.reference.value.summary.closed_count == 0
    assert first.reference.value.reference_cutoff == build.bar_end
    assert first.meta.as_of == clear.bar_end
    assert extended.reference.value.summary.open_count == 0
    assert extended.reference.value.summary.closed_count == 1
    assert extended.reference.value.theoretical is not None
    assert len(extended.reference.value.theoretical["returns"]) == 1
    assert extended.reference.value.reference_cutoff == clear.bar_end


def test_reference_service_propagates_price_gap_as_data_interruption(product_cases):
    case = product_cases.primitive_input("trend", "1d")
    replay = replay_strategy(case.identity, case.bars)
    entry = next(action for action in replay.actions if action.kind is ActionKind.BUILD)
    bars = tuple(bar for bar in case.bars if bar.bar.bar_end <= entry.bar_end)
    gap_at = entry.bar_end + timedelta(days=1)
    gap = DataInterruption(
        product="rb", frequency=ProductFrequency.DAILY,
        physical_contract=entry.physical_contract, segment_id=entry.segment_id,
        trading_day=gap_at.date(), effective_at=gap_at,
        source_identity="market_data_service:price_unavailable:v1",
    )
    reader = _Reader(bars, gap_at, gap_at)
    original_load = reader.load

    def load(query, as_of):
        return replace(original_load(query, as_of),
                       data_interruptions_by_frequency={query.frequency: (gap,)})

    reader.load = load
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: gap_at + timedelta(days=1),
    )
    result = service.query(ProductServiceQuery(
        "rb", "trend", "1d", section="reference",
        performance_since=entry.trading_day,
        performance_through=gap_at.date(), as_of=gap_at,
    ))
    assert result.reference.value.summary.interrupted_count == 1
    assert result.reference.value.summary.data_interrupted_count == 1
    assert result.reference.value.summary.rollover_interrupted_count == 0
    assert result.reference.value.summary.closed_count == 0
    assert result.reference.value.summary.interrupted_trades[0].status == "DATA_INTERRUPTED"
    assert result.reference.value.history_coverage == "PARTIAL"
    assert result.reference.value.unavailable_days == (gap_at.date(),)
    assert result.reference.value.coverage_intervals[-1].status == "PRICE_UNAVAILABLE"
    assert result.reference.status.status == "warming"
    chart = service.query(ProductServiceQuery(
        "rb", "trend", "1d", section="chart", as_of=gap_at,
    ))
    assert chart.chart.status.status == "warming"
    reader.load = original_load
    clean = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: gap_at + timedelta(days=1),
    ).query(ProductServiceQuery(
        "rb", "trend", "1d", section="chart", as_of=gap_at,
    ))
    assert chart.meta.input_content_sha256 != clean.meta.input_content_sha256


def test_snapshot_fingerprint_binds_source_bar_digest(product_cases):
    from app.market_data.newow.product_service import _fingerprint

    _service_instance, reader, _build, clear = _service(product_cases)
    read = reader.load(
        NewowProductQuery("rb", "trend", "1d", clear.trading_day, clear.trading_day,
                          clear.trading_day, clear.trading_day, clear.bar_end),
        clear.bar_end,
    )
    identity = build_product_identity("rb", "trend", "1d")
    original = _fingerprint(read, identity)
    changed_bars = tuple(
        replace(bar, source_bar_sha256="a" * 64) if index == 0 else bar
        for index, bar in enumerate(read.replay_bars)
    )
    changed = replace(read, bars_by_frequency={ProductFrequency.DAILY: changed_bars})
    assert original != _fingerprint(changed, identity)


def test_chart_does_not_call_reference_or_auxiliary(monkeypatch, product_cases):
    service, reader, _build, clear = _service(product_cases)
    from app.market_data.newow import product_service as module

    monkeypatch.setattr(
        module,
        "ReferenceTradeProjector",
        lambda: (_ for _ in ()).throw(AssertionError("reference requested implicitly")),
    )
    monkeypatch.setattr(
        module,
        "calculate_auxiliary_component",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("auxiliary requested implicitly")
        ),
    )

    result = service.query(
        ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end, chart_limit=10)
    )

    assert result.section is ProductSection.CHART
    assert result.chart.delivery == "delivered"
    assert result.reference.delivery == "not_requested"
    assert reader.loads[-1].performance_since == reader.loads[-1].since


@pytest.mark.parametrize("strategy", ["trend", "oscillation", "main_rise"])
def test_chart_reference_returns_match_the_strategy_records_even_when_build_is_outside_view(product_cases, strategy):
    service, _reader, build, clear = _service(product_cases, strategy=strategy)
    request = ProductServiceQuery("rb", strategy, "1d", as_of=clear.bar_end, chart_limit=1)
    assert service.query(request).chart.value.closed_trades == ()
    chart = service.query(replace(request, chart_reference_trades=True)).chart.value
    assert chart.bars[-1].bar.bar_end == clear.bar_end
    ref = service.query(ProductServiceQuery(
        "rb", strategy, "1d", as_of=clear.bar_end, section=ProductSection.REFERENCE,
        performance_since=build.trading_day, performance_through=clear.trading_day,
    )).reference.value
    expected = next(trade for trade in ref.items if trade.exit_signal_id == clear.signal_id)
    assert chart.closed_trades == (replace(expected, statistics_membership=None),)


def test_chart_authenticates_full_lifecycle_before_applying_small_limit(product_cases):
    reader, _query, fake = product_cases.paged_reader(
        prefix_bars=36, page_size=20, frequency="1d"
    )
    values = (*(["100"] * 35), "90")
    physical = tuple(
        replace(
            bar,
            open=value,
            high=value,
            low=value,
            close=value,
        )
        for bar, value in zip(
            fake.physical[("RB2605", BarFrequency.D1)], values, strict=True
        )
    )
    fake.physical[("RB2605", BarFrequency.D1)] = physical
    fake.expected_physical[("RB2605", BarFrequency.D1)] = physical
    fake.actual[BarFrequency.D1] = tuple(
        bar for bar in physical if bar.trading_day >= fake.segments[0].start_trading_day
    )
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: fake.as_of,
    )

    result = service.query(
        ProductServiceQuery("rb", "main_rise", "1d", as_of=fake.as_of, chart_limit=2)
    )

    assert result.chart.value is not None
    assert len(result.chart.value.bars) == 2
    assert len(result.chart.value.replay.actions) == 1
    clear = result.chart.value.replay.actions[0]
    assert clear.kind is ActionKind.CLEAR
    assert clear.trade_eligibility is TradeEligibility.INITIAL_CLEAR_NO_ENTRY
    assert clear.related_build_id is None


def test_trend_chart_delivers_independent_channel_without_changing_strategy_identity(
    product_cases,
):
    service, _reader, _build, clear = _service(product_cases)

    result = service.query(
        ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end, chart_limit=10)
    )

    chart = result.chart.value
    assert chart is not None
    assert chart.trend_channel is not None
    assert chart.trend_channel.formula_version == CHANNEL_FORMULA_VERSION
    assert len(chart.trend_channel.points) == len(chart.bars)
    assert [point.bar_end for point in chart.trend_channel.points] == [
        item.bar.bar_end for item in chart.bars
    ]
    assert CHANNEL_FORMULA_VERSION not in result.meta.identity.formula_versions
    assert result.meta.identity.formula_versions == (
        "newow_escape_d123_page_v2",
        "newow_trend_band_page_v3",
        "newow_trend_marker_initial_clear_v2",
    )


@pytest.mark.parametrize("strategy", ["trend", "oscillation", "main_rise"])
@pytest.mark.parametrize("frequency,policy", [("1d", InputQualityPolicy.DAILY_V2), ("1w", InputQualityPolicy.WEEKLY_V2)])
def test_chart_prices_use_replay_calculation_identity(product_cases, strategy, frequency, policy):
    case = product_cases.primitive_input(strategy, frequency)
    now = case.bars[-1].bar.bar_end
    reader = _Reader(case.bars, now, now)
    original_load = reader.load
    reader.load = lambda query, as_of: replace(original_load(query, as_of), input_quality_policy=policy)
    service = NewowProductService(lambda _context, _cancelled: reader, quality_policy=policy, now=lambda: now)
    full = service.query(ProductServiceQuery("rb", strategy, frequency, as_of=now))
    page = service.query(ProductServiceQuery("rb", strategy, frequency, as_of=now, chart_limit=2))
    price = page.chart.value.price_reference
    assert price == full.chart.value.price_reference
    assert price.target.status.status is FeatureRuntimeStatus.READY
    assert price.absorb.status.status is FeatureRuntimeStatus.READY
    assert price.calculation_segment_id == page.chart.value.bars[-1].calculation_segment_id
    assert price.target.raw == max(item.bar.high for item in case.bars[-10:])
    assert price.absorb.raw == min(item.bar.low for item in case.bars[-10:])


def test_non_trend_chart_has_no_trend_channel_layer(product_cases):
    case = product_cases.primitive_input("oscillation", "1d")
    reader = _Reader(case.bars, case.bars[0].bar.bar_end, case.bars[-1].bar.bar_end)
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: case.bars[-1].bar.bar_end,
    )

    result = service.query(
        ProductServiceQuery("rb", "oscillation", "1d", as_of=case.bars[-1].bar.bar_end)
    )

    assert result.chart.value is not None
    assert result.chart.value.trend_channel is None


def test_trend_channel_page_uses_full_lifecycle_prefix(product_cases):
    service, _reader, _build, clear = _service(product_cases)

    full = service.query(
        ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end, chart_limit=500)
    )
    page = service.query(
        ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end, chart_limit=10)
    )

    assert full.chart.value is not None and page.chart.value is not None
    assert full.chart.value.trend_channel is not None
    assert page.chart.value.trend_channel is not None
    assert (
        page.chart.value.trend_channel.points
        == full.chart.value.trend_channel.points[-10:]
    )


def test_chart_projection_does_not_mix_same_timestamp_events_across_physical_segments(
    product_cases,
):
    case = product_cases.primitive_input("trend", "1d")
    second = tuple(
        replace(
            item,
            bar=replace(
                item.bar,
                physical_contract="RB2705",
                segment_id="rb:RB2705:segment-2",
                source_identity=f"segment-2:{item.bar.source_identity}",
            ),
        )
        for item in case.bars
    )
    bars = (*case.bars, *second)
    reader = _Reader(bars, bars[-1].bar.bar_end, bars[-1].bar.bar_end)
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: bars[-1].bar.bar_end,
    )

    result = service.query(
        ProductServiceQuery(
            "rb", "trend", "1d", as_of=bars[-1].bar.bar_end, chart_limit=10
        )
    )

    assert result.chart.value is not None
    assert {frame.bar.bar.segment_id for frame in result.chart.value.replay.frames} == {
        "rb:RB2705:segment-2"
    }
    assert {action.segment_id for action in result.chart.value.replay.actions} <= {
        "rb:RB2705:segment-2"
    }
    assert {hint.segment_id for hint in result.chart.value.replay.hints} <= {
        "rb:RB2705:segment-2"
    }


def test_identical_service_misses_share_reader_and_calculation(product_cases):
    service, reader, _build, clear = _service(product_cases)
    original = reader.load
    entered = Event()
    release = Event()
    calls = []
    results = []

    def slow_load(query, as_of):
        calls.append(query)
        entered.set()
        release.wait(1)
        return original(query, as_of)

    reader.load = slow_load
    request = ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)
    first = Thread(target=lambda: results.append(service.query(request)))
    second = Thread(target=lambda: results.append(service.query(request)))
    first.start()
    assert entered.wait(1)
    second.start()
    sleep(0.02)
    release.set()
    first.join(1)
    second.join(1)

    assert len(calls) == 1
    assert len(results) == 2
    assert results[0].meta.input_content_sha256 == results[1].meta.input_content_sha256


def test_heavy_admission_happens_before_reader_resolution_or_load(product_cases):
    _service_instance, reader, build, clear = _service(product_cases)
    gate = HeavyResourceGate(max_running=1, max_waiting=0, wait_timeout=0.01)
    lease = gate.acquire()
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        heavy_gate=gate,
        now=lambda: clear.bar_end,
    )

    with pytest.raises(NewowResourceBusy, match="NEWOW_RESOURCE_BUSY"):
        service.query(
            ProductServiceQuery(
                "rb",
                "trend",
                "1d",
                section="reference",
                performance_since=build.trading_day,
                performance_through=clear.trading_day,
                as_of=clear.bar_end,
            )
        )
    lease.release()

    assert reader.loads == []


def test_different_heavy_queries_share_the_same_single_reader_admission(product_cases):
    _service_instance, reader, build, clear = _service(product_cases)
    original = reader.load
    first_entered = Event()
    release_first = Event()
    active = 0
    maximum_active = 0
    calls = 0

    def slow_load(query, as_of):
        nonlocal active, maximum_active, calls
        calls += 1
        active += 1
        maximum_active = max(maximum_active, active)
        try:
            if calls == 1:
                first_entered.set()
                release_first.wait(1)
            return original(query, as_of)
        finally:
            active -= 1

    reader.load = slow_load
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        heavy_gate=HeavyResourceGate(max_running=1, max_waiting=2),
        now=lambda: clear.bar_end,
    )
    common = dict(
        product="rb",
        strategy="trend",
        frequency="1d",
        section="reference",
        performance_since=build.trading_day,
        performance_through=clear.trading_day,
        as_of=clear.bar_end,
    )
    results = []
    first = Thread(
        target=lambda: results.append(
            service.query(ProductServiceQuery(**common, history_limit=1))
        )
    )
    second = Thread(
        target=lambda: results.append(
            service.query(ProductServiceQuery(**common, history_limit=2))
        )
    )
    first.start()
    assert first_entered.wait(1)
    second.start()
    sleep(0.02)
    assert calls == 1
    release_first.set()
    first.join(1)
    second.join(1)

    assert len(results) == 2
    assert calls == 2
    assert maximum_active == 1


def test_history_limit_and_viewport_do_not_change_reference_summary_or_identity(
    product_cases,
):
    service, _reader, build, clear = _service(product_cases)
    common = dict(
        product="rb",
        strategy="trend",
        frequency="1d",
        section="reference",
        performance_since=build.trading_day,
        performance_through=clear.trading_day,
        as_of=clear.bar_end,
    )
    first = service.query(ProductServiceQuery(**common, history_limit=1))
    second = service.query(ProductServiceQuery(**common, history_limit=200))

    assert first.reference.value.summary == second.reference.value.summary
    assert (
        first.reference.value.reference_input_sha256
        == second.reference.value.reference_input_sha256
    )
    assert first.meta.input_content_sha256 == second.meta.input_content_sha256


def test_reference_cursor_moves_strictly_left_without_repeating_trade(product_cases):
    case = product_cases.primitive_input("trend", "1d")
    replay = replay_strategy(case.identity, case.bars)
    reader = _Reader(case.bars, replay.actions[0].bar_end, case.bars[-1].bar.bar_end)
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: case.bars[-1].bar.bar_end,
    )
    request = ProductServiceQuery(
        "rb",
        "trend",
        "1d",
        section="reference",
        performance_since=replay.actions[0].trading_day,
        performance_through=case.bars[-1].bar.trading_day,
        as_of=case.bars[-1].bar.bar_end,
        history_limit=1,
    )
    first = service.query(request)
    cursor = first.reference.value.next_before
    assert cursor is not None

    second = service.query(replace(request, history_before=cursor))

    assert (
        first.reference.value.items[0].reference_trade_id
        != second.reference.value.items[0].reference_trade_id
    )
    third = service.query(
        replace(request, history_before=second.reference.value.next_before)
    )
    assert (
        len(
            {
                first.reference.value.items[0].reference_trade_id,
                second.reference.value.items[0].reference_trade_id,
                third.reference.value.items[0].reference_trade_id,
            }
        )
        == 3
    )

    with pytest.raises(
        NewowProductServiceError, match="NEWOW_CURSOR_GENERATION_CONFLICT"
    ):
        service.query(replace(request, history_before=cursor, history_limit=2))


def test_reference_cursor_from_v1_contract_is_rejected_after_v2_upgrade(
    product_cases, monkeypatch
):
    import app.market_data.newow.product_service as product_service_module

    case = product_cases.primitive_input("trend", "1d")
    replay = replay_strategy(case.identity, case.bars)
    reader = _Reader(case.bars, replay.actions[0].bar_end, case.bars[-1].bar.bar_end)
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: case.bars[-1].bar.bar_end,
    )
    request = ProductServiceQuery(
        "rb",
        "trend",
        "1d",
        section="reference",
        performance_since=replay.actions[0].trading_day,
        performance_through=case.bars[-1].bar.trading_day,
        as_of=case.bars[-1].bar.bar_end,
        history_limit=1,
    )
    monkeypatch.setattr(
        product_service_module,
        "REFERENCE_MODEL_VERSION",
        "newow_marker_reference_zero_cost_v1",
    )
    v1_cursor = service.query(request).reference.value.next_before
    assert v1_cursor is not None

    monkeypatch.setattr(
        product_service_module,
        "REFERENCE_MODEL_VERSION",
        "newow_marker_reference_zero_cost_v3",
    )
    with pytest.raises(
        NewowProductServiceError, match="NEWOW_CURSOR_GENERATION_CONFLICT"
    ):
        service.query(replace(request, history_before=v1_cursor))


def test_incomplete_requested_reference_window_keeps_warming_with_snapshot(
    product_cases,
):
    service, reader, build, clear = _service(product_cases)
    reader.resolve_performance_window = lambda *_args: ResolvedPerformanceWindow(
        build.trading_day,
        clear.trading_day,
        build.trading_day,
        build.bar_end,
        False,
        "NEWOW_REFERENCE_WINDOW_PARTIAL",
    )

    result = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="reference",
            performance_since=build.trading_day,
            performance_through=clear.trading_day,
            as_of=clear.bar_end,
        )
    )

    assert result.reference.status.status == "warming"
    assert result.reference.status.reason_code == "NEWOW_REFERENCE_WINDOW_PARTIAL"
    assert result.reference.value is not None
    assert result.meta.snapshot_token is not None


def test_weekly_reference_uses_last_completed_w1_bar_not_midweek_session(
    product_cases,
):
    case = product_cases.primitive_input("trend", "1w")
    last = case.bars[-1].bar
    midweek_day = last.trading_day + timedelta(days=2)
    midweek_as_of = last.bar_end + timedelta(days=2)
    reader = _Reader(case.bars, last.bar_end, midweek_as_of)
    reader.resolve_performance_window = lambda *_args: ResolvedPerformanceWindow(
        case.bars[0].bar.trading_day,
        midweek_day,
        midweek_day,
        midweek_as_of,
        False,
        "NEWOW_REFERENCE_WEEKLY_COMPLETION_PENDING",
    )
    service = NewowProductService(
        lambda _context, _cancelled: reader, now=lambda: midweek_as_of
    )

    result = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1w",
            section="reference",
            performance_since=case.bars[0].bar.trading_day,
            performance_through=midweek_day,
            as_of=midweek_as_of,
        )
    )

    assert result.reference.value.actual_available_through == last.trading_day
    assert result.reference.value.reference_cutoff == last.bar_end
    assert result.reference.status.status == "warming"
    assert (
        result.reference.status.reason_code == "NEWOW_REFERENCE_WEEKLY_WINDOW_PARTIAL"
    )


def test_query_rejects_section_specific_parameter_leakage():
    try:
        ProductServiceQuery(
            "rb", "trend", "1d", section="chart", history_before="opaque"
        )
    except ValueError as error:
        assert str(error) == "NEWOW_SECTION_PARAMETER_INVALID"
    else:
        raise AssertionError("invalid cross-section parameter accepted")


def test_snapshot_token_rejects_a_revised_common_bar(product_cases):
    service, reader, _build, clear = _service(product_cases)
    request = ProductServiceQuery(
        "rb", "trend", "1d", as_of=clear.bar_end, chart_limit=10
    )
    first = service.query(request)
    assert first.meta.snapshot_token is not None
    changed = list(reader.bars)
    anchor_index = max(
        index for index, item in enumerate(changed) if item.bar.bar_end <= clear.bar_end
    )
    anchor = changed[anchor_index]
    changed[anchor_index] = replace(
        anchor, bar=replace(anchor.bar, close=anchor.bar.close + 1)
    )
    reader.bars = tuple(changed)

    with pytest.raises(
        NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"
    ):
        service.query(replace(request, snapshot_token=first.meta.snapshot_token))


def test_dependency_proof_shared_bar_ignores_clipped_owner_start(product_cases):
    service, reader, _build, clear = _service(product_cases)
    query = NewowProductQuery(
        "rb", "trend", ProductFrequency.DAILY,
        reader.bars[0].bar.trading_day, clear.trading_day,
        reader.bars[0].bar.trading_day, clear.trading_day, clear.bar_end,
    )
    read = reader.load(query, clear.bar_end)
    bar = read.bars_by_frequency[ProductFrequency.DAILY][0].bar
    owner_a = ResolvedContractSegment(
        bar.physical_contract, bar.trading_day, clear.trading_day,
    )
    owner_b = replace(owner_a, start_trading_day=bar.trading_day + timedelta(days=1))
    shared_key = "|".join((
        "bar", "1d", bar.physical_contract, bar.segment_id, bar.bar_end.isoformat(),
    ))
    assert _dependency_proof(replace(read, owners=(owner_a,)))[shared_key] == (
        _dependency_proof(replace(read, owners=(owner_b,)))[shared_key]
    )


def test_dependency_proof_shared_physical_bar_ignores_owner_segment(product_cases):
    _service_instance, reader, _build, clear = _service(product_cases)
    query = NewowProductQuery(
        "rb", "trend", ProductFrequency.DAILY,
        reader.bars[0].bar.trading_day, clear.trading_day,
        reader.bars[0].bar.trading_day, clear.trading_day, clear.bar_end,
    )
    read = reader.load(query, clear.bar_end)
    item = read.bars_by_frequency[ProductFrequency.DAILY][0]
    early = replace(read, bars_by_frequency={ProductFrequency.DAILY: (item,)})
    later_item = replace(item, bar=replace(
        item.bar, segment_id="later-owner", observation_eligible=False,
    ))
    later = replace(read, bars_by_frequency={ProductFrequency.DAILY: (later_item,)})
    key = "|".join((
        "price-state", "1d", item.bar.physical_contract,
        item.bar.trading_day.isoformat(),
    ))
    assert _dependency_proof(early)[key] == _dependency_proof(later)[key]
    owner_key = key.replace("price-state", "owner-price-state", 1)
    assert owner_key in _dependency_proof(early)
    assert owner_key not in _dependency_proof(later)
    conflicting_owner = replace(later_item, bar=replace(
        later_item.bar, observation_eligible=True,
    ))
    conflicting = replace(read, bars_by_frequency={
        ProductFrequency.DAILY: (conflicting_owner,)
    })
    assert _dependency_proof(early)[owner_key] != (
        _dependency_proof(conflicting)[owner_key]
    )


def test_dependency_proof_binds_price_interruption_identity(product_cases):
    _service_instance, reader, _build, clear = _service(product_cases)
    query = NewowProductQuery(
        "rb", "trend", ProductFrequency.DAILY,
        reader.bars[0].bar.trading_day, clear.trading_day,
        reader.bars[0].bar.trading_day, clear.trading_day, clear.bar_end,
    )
    read = reader.load(query, clear.bar_end)
    bar = read.bars_by_frequency[ProductFrequency.DAILY][0].bar
    gap = DataInterruption(
        "rb", ProductFrequency.DAILY, bar.physical_contract,
        bar.segment_id, bar.trading_day, bar.bar_end, "source-a",
    )
    without_bar = replace(
        read,
        bars_by_frequency={ProductFrequency.DAILY:
                           tuple(item for item in read.bars_by_frequency[ProductFrequency.DAILY]
                                 if item.bar.bar_end != gap.effective_at)},
    )
    first = replace(without_bar, data_interruptions_by_frequency={ProductFrequency.DAILY: (gap,)})
    second = replace(without_bar, data_interruptions_by_frequency={
        ProductFrequency.DAILY: (replace(gap, source_identity="source-b"),)
    })
    assert _dependency_proof(first) != _dependency_proof(second)


def test_dependency_proof_allows_same_physical_gap_in_reentered_owners(product_cases):
    _service_instance, reader, _build, clear = _service(product_cases)
    query = NewowProductQuery(
        "rb", "trend", ProductFrequency.DAILY,
        reader.bars[0].bar.trading_day, clear.trading_day,
        reader.bars[0].bar.trading_day, clear.trading_day, clear.bar_end,
    )
    read = reader.load(query, clear.bar_end)
    bar = read.bars_by_frequency[ProductFrequency.DAILY][0].bar
    gap = DataInterruption(
        "rb", ProductFrequency.DAILY, bar.physical_contract,
        bar.segment_id, bar.trading_day, bar.bar_end, "source-a",
    )
    without_bar = replace(read, bars_by_frequency={ProductFrequency.DAILY: tuple(
        item for item in read.bars_by_frequency[ProductFrequency.DAILY]
        if item.bar.bar_end != gap.effective_at
    )})
    reentered = replace(gap, segment_id="later-owner")
    single = replace(without_bar, data_interruptions_by_frequency={
        ProductFrequency.DAILY: (gap,)
    })
    repeated = replace(without_bar, data_interruptions_by_frequency={
        ProductFrequency.DAILY: (gap, reentered)
    })
    key = "|".join((
        "price-state", "1d", gap.physical_contract, gap.trading_day.isoformat(),
    ))
    assert _dependency_proof(single)[key] == _dependency_proof(repeated)[key]
    assert _dependency_proof(single) != _dependency_proof(repeated)
    conflicting = replace(without_bar, data_interruptions_by_frequency={
        ProductFrequency.DAILY: (gap, replace(reentered, source_identity="source-b"))
    })
    with pytest.raises(NewowProductServiceError, match="NEWOW_DATA_IDENTITY_INVALID"):
        _dependency_proof(conflicting)


def test_dependency_proof_shared_day_bar_to_gap_conflicts(product_cases):
    _service_instance, reader, _build, clear = _service(product_cases)
    query = NewowProductQuery(
        "rb", "trend", ProductFrequency.DAILY,
        reader.bars[0].bar.trading_day, clear.trading_day,
        reader.bars[0].bar.trading_day, clear.trading_day, clear.bar_end,
    )
    read = reader.load(query, clear.bar_end)
    bars = read.bars_by_frequency[ProductFrequency.DAILY]
    changed = bars[1]
    gap = DataInterruption(
        "rb", ProductFrequency.DAILY, changed.bar.physical_contract,
        changed.bar.segment_id, changed.bar.trading_day,
        changed.bar.bar_end, "source-gap",
    )
    gap_read = replace(
        read,
        bars_by_frequency={ProductFrequency.DAILY: (bars[0], *bars[2:])},
        data_interruptions_by_frequency={ProductFrequency.DAILY: (gap,)},
    )
    key = "|".join((
        "price-state", "1d", changed.bar.physical_contract,
        changed.bar.trading_day.isoformat(),
    ))
    assert _dependency_proof(read)[key] != _dependency_proof(gap_read)[key]


def test_snapshot_token_allows_reference_with_compatible_common_facts(product_cases):
    service, reader, build, clear = _service(product_cases)
    original_load = reader.load

    def load_with_smaller_chart(query, as_of):
        loaded = original_load(query, as_of)
        if len(reader.loads) == 1:
            selected = tuple(
                item for item in loaded.replay_bars if item.bar.bar_end <= as_of
            )[-10:]
            return replace(
                loaded,
                bars_by_frequency={loaded.frequency: selected},
            )
        return loaded

    reader.load = load_with_smaller_chart
    chart = service.query(ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end))

    reference = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="reference",
            performance_since=build.trading_day,
            performance_through=clear.trading_day,
            as_of=clear.bar_end,
            snapshot_token=chart.meta.snapshot_token,
        )
    )

    assert reference.meta.snapshot_token == chart.meta.snapshot_token
    assert reference.meta.input_content_sha256 != chart.meta.input_content_sha256


def test_snapshot_token_allows_different_source_window_counts_with_shared_bars(product_cases):
    service, reader, build, clear = _service(product_cases)
    original_load = reader.load

    def load_with_source_counts(query, as_of):
        loaded = original_load(query, as_of)
        bars = tuple(item for item in loaded.replay_bars if item.bar.bar_end <= as_of)
        if len(reader.loads) == 1:
            bars = bars[-10:]
        source = ProductReadSource(
            loaded.frequency,
            "same-canonical-source",
            bars[-1].bar.bar_end,
            as_of,
            "futures-input-policy-v1",
            len(bars),
            len(bars),
            0,
        )
        return replace(
            loaded,
            bars_by_frequency={loaded.frequency: bars},
            sources={loaded.frequency: source},
        )

    reader.load = load_with_source_counts
    chart = service.query(ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end))
    reference = service.query(ProductServiceQuery(
        "rb", "trend", "1d", section="reference",
        performance_since=build.trading_day,
        performance_through=clear.trading_day,
        as_of=clear.bar_end,
        snapshot_token=chart.meta.snapshot_token,
    ))

    assert reference.meta.snapshot_token == chart.meta.snapshot_token
    assert reference.reference.value is not None


def test_snapshot_token_allows_raw_only_extension_before_shared_bars(product_cases):
    service, reader, build, clear = _service(product_cases)
    original_load = reader.load

    def load_with_raw_only_extension(query, as_of):
        loaded = original_load(query, as_of)
        bars = tuple(item for item in loaded.replay_bars if item.bar.bar_end <= as_of)
        source = ProductReadSource(
            loaded.frequency,
            "same-canonical-source",
            bars[-1].bar.bar_end,
            as_of,
            "futures-input-policy-v1",
            len(bars) + (0 if len(reader.loads) == 1 else 1),
            len(bars),
            0 if len(reader.loads) == 1 else 1,
        )
        return replace(loaded, bars_by_frequency={loaded.frequency: bars},
                       sources={loaded.frequency: source})

    reader.load = load_with_raw_only_extension
    chart = service.query(ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end))
    reference = service.query(ProductServiceQuery(
        "rb", "trend", "1d", section="reference",
        performance_since=build.trading_day,
        performance_through=clear.trading_day,
        as_of=clear.bar_end,
        snapshot_token=chart.meta.snapshot_token,
    ))

    assert reference.meta.snapshot_token == chart.meta.snapshot_token


@pytest.mark.parametrize("changed_field", ["source_identity", "input_policy_version"])
def test_snapshot_token_rejects_cross_window_source_version_change(
    product_cases, changed_field
):
    service, reader, build, clear = _service(product_cases)
    original_load = reader.load

    def load_with_revised_source(query, as_of):
        loaded = original_load(query, as_of)
        bars = tuple(item for item in loaded.replay_bars if item.bar.bar_end <= as_of)
        if len(reader.loads) == 1:
            bars = bars[-10:]
        source = ProductReadSource(
            loaded.frequency,
            "canonical-source",
            bars[-1].bar.bar_end,
            as_of,
            "futures-input-policy-v1",
            len(bars),
            len(bars),
            0,
        )
        if len(reader.loads) > 1:
            source = replace(source, **{changed_field: "revised-version"})
        return replace(loaded, bars_by_frequency={loaded.frequency: bars},
                       sources={loaded.frequency: source})

    reader.load = load_with_revised_source
    chart = service.query(ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end))

    with pytest.raises(
        NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"
    ):
        service.query(ProductServiceQuery(
            "rb", "trend", "1d", section="reference",
            performance_since=build.trading_day,
            performance_through=clear.trading_day,
            as_of=clear.bar_end,
            snapshot_token=chart.meta.snapshot_token,
        ))


def test_snapshot_token_rejects_changed_source_counts_for_same_window(product_cases):
    service, reader, _build, clear = _service(product_cases)
    original_load = reader.load

    def load_with_revised_source(query, as_of):
        loaded = original_load(query, as_of)
        bars = tuple(item for item in loaded.replay_bars if item.bar.bar_end <= as_of)
        source = ProductReadSource(
            loaded.frequency,
            "same-canonical-source",
            bars[-1].bar.bar_end,
            as_of,
            "futures-input-policy-v1",
            len(bars) + (len(reader.loads) - 1),
            len(bars),
            0,
        )
        return replace(loaded, sources={loaded.frequency: source})

    reader.load = load_with_revised_source
    request = ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)
    chart = service.query(request)

    with pytest.raises(
        NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"
    ):
        service.query(replace(request, snapshot_token=chart.meta.snapshot_token))


@pytest.mark.parametrize("shorter_reference", [False, True])
@pytest.mark.parametrize("changed_boundary", ["source", "predecessor"])
def test_snapshot_reference_extends_boundary_context_without_conflicting_bars(
    product_cases, shorter_reference, changed_boundary
):
    from guiyi_quant.newow.product_contracts import OwnerBoundary

    service, reader, build, clear = _service(product_cases)
    original_load = reader.load
    first = reader.bars[0].bar
    boundary = OwnerBoundary(
        "rb",
        "RB2509",
        first.physical_contract,
        "older-segment",
        first.segment_id,
        first.trading_day,
        first.bar_end - timedelta(hours=1),
        "rank1-boundary",
    )

    def bounded_load(query, as_of):
        read = original_load(query, as_of)
        bars = tuple(item for item in read.replay_bars if item.bar.bar_end <= as_of)
        return replace(
            read,
            bars_by_frequency={read.frequency: bars},
            owners=(
                ResolvedContractSegment(
                    first.physical_contract, first.trading_day, bars[-1].bar.trading_day
                ),
            ),
            boundaries=() if len(reader.loads) == 1 else (boundary,),
        )

    reader.load = bounded_load
    cutoff = clear.bar_end + timedelta(microseconds=1)
    chart = service.query(ProductServiceQuery("rb", "trend", "1d", as_of=cutoff))
    reference = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="reference",
            as_of=cutoff,
            performance_since=build.trading_day,
            performance_through=build.trading_day
            if shorter_reference
            else clear.trading_day,
            snapshot_token=chart.meta.snapshot_token,
        )
    )

    assert reference.meta.snapshot_token == chart.meta.snapshot_token
    assert reference.reference.value.reference_cutoff <= cutoff
    # A real change to an already shared boundary must still invalidate the token.
    changed = (
        replace(boundary, source_identity="changed-rank1-boundary")
        if changed_boundary == "source"
        else replace(
            boundary, old_contract="RB2701", old_segment_id="changed-older-segment"
        )
    )
    reader.load = lambda query, as_of: replace(
        bounded_load(query, as_of), boundaries=(changed,)
    )
    with pytest.raises(
        NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"
    ):
        service.query(
            ProductServiceQuery(
                "rb",
                "trend",
                "1d",
                as_of=cutoff,
                snapshot_token=reference.meta.snapshot_token,
            )
        )


@pytest.mark.parametrize("strategy", ["trend", "oscillation", "main_rise"])
@pytest.mark.parametrize("frequency", ["1w", "1d", "60m"])
def test_chart_supports_all_nine_product_combinations(
    product_cases, strategy, frequency
):
    case = product_cases.primitive_input(strategy, frequency)
    reader = _Reader(case.bars, case.bars[0].bar.bar_end, case.bars[-1].bar.bar_end)
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: case.bars[-1].bar.bar_end,
    )
    result = service.query(
        ProductServiceQuery(
            "rb",
            strategy,
            frequency,
            since=case.bars[0].bar.trading_day,
            through=case.bars[-1].bar.trading_day,
            as_of=case.bars[-1].bar.bar_end,
        )
    )
    assert result.chart.delivery == "delivered"
    assert result.meta.identity.strategy == strategy
    assert result.meta.identity.frequency == frequency


def test_chart_4001_prefix_pages_strictly_left_without_changing_fingerprint(
    product_cases,
):
    reader, low_query, fake = product_cases.paged_reader(
        prefix_bars=4001, frequency="60m"
    )
    service = NewowProductService(
        lambda _context, _cancelled: reader,
        now=lambda: fake.as_of,
    )
    request = ProductServiceQuery(
        "rb",
        "trend",
        "60m",
        since=low_query.since,
        through=low_query.through,
        as_of=fake.as_of,
        chart_limit=2000,
    )
    first = service.query(request)
    assert len(first.chart.value.bars) == 2000
    assert first.chart.value.next_before is not None
    second = service.query(replace(request, chart_before=first.chart.value.next_before))

    assert first.meta.input_content_sha256 == second.meta.input_content_sha256
    assert set(bar.bar.bar_end for bar in first.chart.value.bars).isdisjoint(
        bar.bar.bar_end for bar in second.chart.value.bars
    )
    assert max(bar.bar.bar_end for bar in second.chart.value.bars) < min(
        bar.bar.bar_end for bar in first.chart.value.bars
    )


class _MultiReader:
    def resolve_older_chart_window(self, *_args):
        return None

    def __init__(self, bars_by_frequency):
        self.bars_by_frequency = bars_by_frequency
        self.loads = []

    def resolve_chart_window(self, _product, frequency, _limit, _as_of):
        bars = self.bars_by_frequency[frequency]
        return ProductReadWindow(bars[0].bar.trading_day, bars[-1].bar.trading_day)

    def load(self, query, as_of):
        self.loads.append((query, as_of))
        bars = self.bars_by_frequency[query.frequency]
        first = bars[0].bar
        last = bars[-1].bar
        return ProductReadSet(
            query.frequency,
            self.bars_by_frequency,
            (
                ResolvedContractSegment(
                    first.physical_contract, first.trading_day, last.trading_day
                ),
            ),
            (),
            ProductReadWindow(query.since, query.through),
            ProductReadWindow(query.performance_since, query.performance_through),
            {},
            as_of,
        )


def test_explanation_builds_six_owned_sources_and_keeps_target_gap(product_cases):
    bars = {
        frequency: product_cases.primitive_input("trend", frequency).bars
        for frequency in ProductFrequency
    }
    reader = _MultiReader(bars)
    as_of = min(items[-1].bar.bar_end for items in bars.values())
    service = NewowProductService(
        lambda _context, _cancelled: reader, now=lambda: as_of
    )

    result = service.query(
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="explanation",
            as_of=as_of,
        )
    )

    value = result.explanation.value
    assert value.composite.value is not None
    assert value.target_absorb.status == "evidence_required"
    assert {source.role for source in value.sources} >= {
        "trend_weekly",
        "oscillation_hourly",
        "volatility_daily_prefix",
        "previous_close",
    }
    assert result.explanation.status.status == "evidence_required"
    assert result.meta.snapshot_token is None


def test_comparator_is_explicit_and_never_becomes_reference_trade(product_cases):
    case = product_cases.primitive_input("oscillation", "1d")
    reader = _MultiReader({ProductFrequency.DAILY: case.bars})
    as_of = case.bars[-1].bar.bar_end
    service = NewowProductService(
        lambda _context, _cancelled: reader, now=lambda: as_of
    )

    result = service.query(
        ProductServiceQuery(
            "rb",
            "oscillation",
            "1d",
            section="comparator",
            as_of=as_of,
        )
    )

    assert result.comparator.delivery == "delivered"
    assert result.comparator.value.value is not None
    assert result.reference.delivery == "not_requested"
    assert len(reader.loads) == 1
    query, loaded_as_of = reader.loads[0]
    assert loaded_as_of == as_of
    assert query.frequency is ProductFrequency.DAILY
    assert query.since == case.bars[0].bar.trading_day
    assert query.through == case.bars[-1].bar.trading_day


def test_fusion_reference_is_opt_in_and_independent(product_cases):
    service, reader, build, clear = _service(product_cases)
    query = ProductServiceQuery(
        'rb', 'trend', '1d', section='reference',
        performance_since=build.trading_day, performance_through=clear.trading_day,
        as_of=clear.bar_end,
    )
    normal = service.query(query)
    fused = service.query(replace(query, include_fusion=True))
    assert normal.reference.value.fusion_comparison is None
    from app.api.market_newow import _product_response
    wire = _product_response(fused).model_dump(mode='json')
    assert wire['reference']['value']['fusion_comparison']['executable'] is False
    assert wire['reference']['value']['holding_curve']['model_version'] == 'newow_reference_marked_curve_v1'
    assert wire['reference']['value']['fusion_comparison']['holding_curve']['executable'] is False
    assert wire['reference']['value']['fusion_comparison']['theoretical']['model_version'] == 'newow_dual_fusion_hindsight_peak_high_v1'
    value = fused.reference.value.fusion_comparison
    assert [g['model'] for g in value['groups']] == ['trend', 'oscillation', 'fusion']
    assert value['groups'][0]['closed_count'] == normal.reference.value.summary.closed_count
    assert value['executable'] is False
    assert all(r['reference_model_version'] == value['reference_model_version'] for r in value['items'])
    assert len({r['reference_trade_id'] for r in value['items']}) == len(value['items'])
    paged = service.query(replace(query, include_fusion=True, history_limit=1))
    assert paged.reference.value.fusion_comparison == value


@pytest.mark.parametrize('section,strategy', [('chart', 'trend'), ('reference', 'mainrise')])
def test_fusion_rejects_invalid_sections(section, strategy):
    with pytest.raises(ValueError, match='NEWOW_SECTION_PARAMETER_INVALID'):
        ProductServiceQuery('rb', strategy, '1d', section=section, include_fusion=True)


def test_cdv2_explanation_uses_only_available_context_and_no_hidden_trade_gate(product_cases):
    service, reader, build, clear = _service(product_cases)
    before=service.query(ProductServiceQuery('rb','trend','1d',section='reference',performance_since=build.trading_day,performance_through=clear.trading_day,as_of=clear.bar_end))
    result=service.query(ProductServiceQuery('rb','trend','1d',section='explanation',decision_v2=True,as_of=clear.bar_end))
    from app.api.market_newow import _product_response
    wire=_product_response(result).model_dump(mode='json')['explanation']['value']['decision_v2']
    assert wire['cdv2']['executable'] is False
    assert wire['cdv2']['presentation']['version'] == 'guiyi_cdv2_daily_weekly_hourly_presentation_v1'
    assert wire['cdv2']['presentation']['scope'] == 'daily_weekly_hourly'
    assert wire['cdv2']['presentation']['first_action']['rule_token']
    assert wire['cdv2']['trend_state']['m60']=='unknown'
    assert 'trend_m60' in wire['cdv2']['missing_roles']
    assert wire['prices']['source_family']=='canonical_channel'
    assert wire['prices']['monthly_target_available'] is False
    after=service.query(ProductServiceQuery('rb','trend','1d',section='reference',performance_since=build.trading_day,performance_through=clear.trading_day,as_of=clear.bar_end))
    assert before.reference.value==after.reference.value


def test_cdv2_signal_prices_bind_last_action_without_mutating_chart_or_reference(product_cases):
    service, reader, build, clear = _service(product_cases)
    chart_query = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    before = service.query(chart_query)
    result = service.query(ProductServiceQuery('rb', 'trend', '1d', section='explanation', decision_v2=True, as_of=clear.bar_end))
    facts = result.explanation.value.decision_v2['cdv2']['facts']
    daily = next(f for f in facts if f['role'] == 'trend_day')
    assert daily['last_signal'] == {
        'action_id': clear.signal_id, 'kind': 'CLEAR', 'bar_end': clear.bar_end.isoformat(),
        'price': format(clear.reference_price, 'f'), 'calculation_segment_id': clear.calculation_segment_id,
    }
    assert daily['calculation_segment_id'] == clear.calculation_segment_id
    assert all(f['last_signal'] is None for f in facts if f['status'] != 'ready')
    after = service.query(chart_query)
    assert before.chart.value == after.chart.value
    assert before.meta.identity == after.meta.identity


@pytest.mark.parametrize('frequency', ['1d', '1w'])
def test_cdv2_tail_interruption_does_not_present_old_state_as_current(product_cases, frequency):
    from app.market_data.newow.decision_v2 import build_decision_v2
    case = product_cases.primitive_input('trend', frequency)
    replay = replay_strategy(case.identity, case.bars)
    last = case.bars[-1].bar
    cutoff = last.bar_end + timedelta(days=1)
    gap = DataInterruption('rb', ProductFrequency(frequency), last.physical_contract,
                           last.segment_id, cutoff.date(), cutoff, 'proven-tail-gap')
    read = SimpleNamespace(as_of=cutoff, boundaries=(),
        data_interruptions_by_frequency={ProductFrequency(frequency): (gap,)})
    result = build_decision_v2({ProductFrequency(frequency): replay}, {}, None, read, case.identity)
    assert result['prices'] is None
    assert all(f['status'] == 'unavailable' for f in result['cdv2']['facts'])
    assert result['cdv2']['trend_state']['week' if frequency == '1w' else 'day'] == 'unknown'
    assert result['cdv2']['presentation']['first_action']['level'] == 'unknown'


@pytest.mark.parametrize('frequency', ['1d', '1w'])
def test_cdv2_tail_rollover_does_not_reuse_old_contract(product_cases, frequency):
    from app.market_data.newow.decision_v2 import build_decision_v2
    case = product_cases.primitive_input('trend', frequency)
    replay = replay_strategy(case.identity, case.bars)
    last = case.bars[-1].bar
    cutoff = last.bar_end + timedelta(days=1)
    boundary = SimpleNamespace(old_contract=last.physical_contract, old_segment_id=last.segment_id, effective_at=cutoff)
    read = SimpleNamespace(as_of=cutoff, boundaries=(boundary,), data_interruptions_by_frequency={})
    result = build_decision_v2({ProductFrequency(frequency): replay}, {}, None, read, case.identity)
    assert result['prices'] is None
    assert len(result['cdv2']['missing_roles']) == 6


def test_cdv2_excludes_foreign_owner_warmup_from_volatility_and_price_prefix(product_cases):
    from app.market_data.newow.decision_v2 import build_decision_v2
    case = product_cases.primitive_input('trend', '1d')
    replay = replay_strategy(case.identity, case.bars)
    last = replay.frames[-1]
    read = SimpleNamespace(as_of=last.bar.bar.bar_end, boundaries=(), data_interruptions_by_frequency={})
    baseline = build_decision_v2({ProductFrequency.DAILY: replay}, {}, None, read, case.identity)
    first = replay.frames[0]
    foreign = replace(first, bar=replace(first.bar,
        calculation_segment_id=last.bar.calculation_segment_id,
        bar=replace(first.bar.bar, segment_id='foreign-owner-warmup')))
    mixed = replace(replay, frames=(foreign, *replay.frames))
    actual = build_decision_v2({ProductFrequency.DAILY: mixed}, {}, None, read, case.identity)
    assert actual == baseline


def test_cdv2_channel_preserves_same_owner_physical_warmup(product_cases):
    from app.market_data.newow.decision_v2 import build_decision_v2
    from guiyi_quant.newow.trend_channel_display import build_trend_channel_layer
    case = product_cases.primitive_input('trend', '1d')
    replay = replay_strategy(case.identity, case.bars)
    frames = tuple(replace(f, actions=(), hints=(), bar=replace(f.bar, bar=replace(f.bar.bar,
        observation_eligible=i >= len(replay.frames)-2))) for i, f in enumerate(replay.frames))
    replay = replace(replay, frames=frames, actions=(), hints=())
    last = frames[-1]
    read = SimpleNamespace(as_of=last.bar.bar.bar_end, boundaries=(), data_interruptions_by_frequency={})
    result = build_decision_v2({ProductFrequency.DAILY: replay}, {}, None, read, case.identity)
    layer = build_trend_channel_layer(tuple(f.bar for f in frames), (last.bar,))
    assert result['prices']['shared']['target']['raw'] == format(layer.points[-1].upper, 'f')
    assert result['prices']['shared']['absorb']['raw'] == format(layer.points[-1].lower, 'f')


def test_compact_reference_does_not_claim_decoded_bar_counts(product_cases):
    from dataclasses import replace
    from app.market_data.newow.product_service import _dependency_proof
    from app.market_data.newow.snapshot_cache import SnapshotCache
    reader, query, fake = product_cases.paged_reader(prefix_bars=16, frequency='60m')
    read = reader.load(query, fake.as_of)
    compact = replace(read, bars_by_frequency={read.frequency: ()},
                      reference_source_evidence_sha256='a' * 64,
                      sources={frequency: replace(source, raw_bar_count=0, effective_bar_count=0,
                                                  no_trade_bar_count=0)
                               for frequency, source in read.sources.items()})
    decoded_proof = {**_dependency_proof(read), 'canonical-source|60m|cutoff': 'b' * 64}
    compact_proof = {**_dependency_proof(compact), 'canonical-source|60m|cutoff': 'b' * 64}
    assert SnapshotCache._proofs_compatible(decoded_proof, compact_proof)


def test_saved_minute_reference_admission_does_not_starve_current_calculation(monkeypatch):
    from datetime import UTC, datetime
    from app.market_data.newow.product_service import ProductServiceQuery
    now = datetime(2026, 9, 24, 7, tzinfo=UTC)
    calculation = HeavyResourceGate(max_running=1, max_waiting=0)
    reference = HeavyResourceGate(max_running=1, max_waiting=0)
    service = NewowProductService(lambda *_: None, heavy_gate=calculation,
        persisted_reference_gate=reference, persisted_reference=lambda *_: None, now=lambda:now)
    accepted = object()
    monkeypatch.setattr(service, '_query_admitted', lambda *_: accepted)
    with calculation.acquire():
        assert service._query(ProductServiceQuery('rb','trend','1m',section='reference',as_of=now),now,lambda:False) is accepted
        with pytest.raises(NewowResourceBusy):
            service._query(ProductServiceQuery('rb','trend','1m',section='comparator',as_of=now),now,lambda:False)
    with reference.acquire():
        with pytest.raises(NewowResourceBusy):
            service._query(ProductServiceQuery('rb','trend','1m',section='reference',as_of=now),now,lambda:False)
        assert service._query(ProductServiceQuery('rb','trend','1m',section='comparator',as_of=now),now,lambda:False) is accepted
    assert reference.running == calculation.running == 0


def test_saved_fusion_split_uses_selected_persisted_path_without_legacy_attach(product_cases, monkeypatch):
    from app.market_data.newow.product_service import SectionDelivery, PersistedReferenceSectionValue

    reader, source_query, fake = product_cases.paged_reader(prefix_bars=80, frequency="60m")
    # This fixture has no persisted Canonical source API. Keep this test focused
    # on the selected-mode service branch; source proof is exercised separately.
    monkeypatch.setattr(reader, "load_reference_scope", lambda query, cutoff: reader.load(query, cutoff))
    monkeypatch.setattr(reader, "historical_source_evidence", lambda **_kwargs: {
        "schema": "selected-fusion-service-branch-fixture",
        "generation": "fixed",
    })
    calls = []

    class Persisted:
        def section(self, request, *_args):
            calls.append(request.reference_mode.value)
            return SectionDelivery("delivered", FeatureStatus(
                FeatureRuntimeStatus.READY, EvidenceStatus.ACTIVE_CODE_VERIFIED),
                PersistedReferenceSectionValue({"reference_input_sha256": "a" * 64}))

        def attach_cached_fusion(self, *_args):
            pytest.fail("legacy fusion attachment must not run for a selected split mode")

        def validate_cached_generation(self, *_args, **_kwargs):
            pass

    persisted = Persisted()
    service = NewowProductService(lambda *_args: reader,
        persisted_reference=persisted.section, now=lambda: fake.as_of)
    request = ProductServiceQuery("rb", "trend", "60m", section="reference",
        performance_since=source_query.performance_since,
        performance_through=source_query.performance_through,
        as_of=fake.as_of, include_fusion=True,
        reference_part="overview", reference_mode="fusion_page_ordinary")
    result = service.query(request)
    assert result.reference.delivery == "delivered"
    assert calls == ["fusion_page_ordinary"]


def test_daily_fusion_split_uses_saved_generation_instead_of_pure_replay(product_cases):
    from app.market_data.newow.product_service import SectionDelivery, PersistedReferenceSectionValue

    reader, source_query, fake = product_cases.paged_reader(prefix_bars=80, frequency="1d")
    calls = []
    validations = []

    class Persisted:
        def section(self, request, *_args):
            calls.append(request.reference_mode.value)
            return SectionDelivery("delivered", FeatureStatus(
                FeatureRuntimeStatus.READY, EvidenceStatus.ACTIVE_CODE_VERIFIED),
                PersistedReferenceSectionValue({"reference_input_sha256": "a" * 64}))

        def validate_cached_generation(self, *_args, **_kwargs):
            validations.append(True)

    service = NewowProductService(lambda *_args: reader,
        persisted_reference=Persisted().section, now=lambda: fake.as_of)
    request = ProductServiceQuery("rb", "trend", "1d", section="reference",
        performance_since=source_query.performance_since,
        performance_through=source_query.performance_through,
        as_of=fake.as_of, include_fusion=True,
        reference_part="overview", reference_mode="fusion_page_ordinary")
    result = service.query(request)
    assert result.reference.delivery == "delivered"
    assert calls == ["fusion_page_ordinary"]
    assert service.query(request).reference.delivery == "delivered"
    assert validations


def test_rejected_result_keeps_token_only_when_entire_read_proof_is_saved(product_cases, monkeypatch):
    from app.market_data.newow.snapshot_cache import SnapshotCache

    class RejectResultCache(SnapshotCache):
        reject = False

        def put(self, *args, **kwargs):
            if self.reject:
                return None
            return super().put(*args, **kwargs)

    service, reader, build, clear = _service(product_cases)
    cache = RejectResultCache()
    service._cache = cache
    request = ProductServiceQuery("rb", "trend", "1d", section="reference",
        performance_since=build.trading_day, performance_through=clear.trading_day,
        as_of=clear.bar_end, history_limit=1)
    seed = service.query(request)
    assert seed.meta.snapshot_token
    cache.reject = True
    before = (cache._bytes, [(key, entry.expires_at, dict(entry.proof), dict(entry.values))
        for key, entry in cache._entries.items()])
    page = service.query(replace(request, history_limit=2, snapshot_token=seed.meta.snapshot_token))
    assert page.meta.snapshot_token == seed.meta.snapshot_token
    assert (cache._bytes, [(key, entry.expires_at, dict(entry.proof), dict(entry.values))
        for key, entry in cache._entries.items()]) == before
    assert service.query(replace(request, history_limit=3)).meta.snapshot_token is None

    import app.market_data.newow.product_service as product_module
    original_proof = product_module._dependency_proof
    monkeypatch.setattr(product_module, "_dependency_proof", lambda read: {
        **original_proof(read), "reference-source|new-window": "new-source"})
    unretained = service.query(replace(request, history_limit=4,
        snapshot_token=seed.meta.snapshot_token))
    assert unretained.meta.snapshot_token is None
    assert (cache._bytes, [(key, entry.expires_at, dict(entry.proof), dict(entry.values))
        for key, entry in cache._entries.items()]) == before


def test_token_expiring_during_reference_calculation_returns_conflict(product_cases, monkeypatch):
    from app.market_data.newow.snapshot_cache import SnapshotCache

    service, _reader, build, clear = _service(product_cases)
    clock = [0.0]
    service._cache = SnapshotCache(now=lambda: clock[0], ttl_seconds=5)
    chart = service.query(ProductServiceQuery(
        "rb", "trend", "1d", as_of=clear.bar_end,
    ))
    assert chart.meta.snapshot_token

    calculate = service._calculate

    def cross_expiry(*args, **kwargs):
        result = calculate(*args, **kwargs)
        clock[0] = 5.1
        return result

    monkeypatch.setattr(service, "_calculate", cross_expiry)
    clock[0] = 4.9
    with pytest.raises(
        NewowProductServiceError, match="NEWOW_SNAPSHOT_GENERATION_CONFLICT"
    ):
        service.query(ProductServiceQuery(
            "rb", "trend", "1d", section="reference",
            performance_since=build.trading_day,
            performance_through=clear.trading_day,
            as_of=clear.bar_end,
            snapshot_token=chart.meta.snapshot_token,
        ))


def test_fresh_cached_read_renews_existing_token_after_actual_authoritative_load(product_cases):
    from app.market_data.newow.snapshot_cache import SnapshotCache
    service, reader, _build, clear = _service(product_cases)
    clock = [0.0]
    service._cache = SnapshotCache(now=lambda: clock[0], ttl_seconds=300)
    request = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    first = service.query(request)
    clock[0] = 299
    current = service.query(replace(request, snapshot_token=first.meta.snapshot_token))
    assert len(reader.loads) == 2
    assert current.meta.snapshot_token == first.meta.snapshot_token
    assert replace(current, meta=first.meta) == first
    assert service._cache._entries[service._cache.fact_key_for_token(first.meta.snapshot_token)].expires_at == 599


@pytest.mark.parametrize('bound', [True, False])
def test_cache_refresh_race_never_returns_stale_token(product_cases, monkeypatch, bound):
    from app.market_data.newow.snapshot_cache import SnapshotCache
    service, reader, _build, clear = _service(product_cases)
    clock = [0.0]
    cache = SnapshotCache(now=lambda: clock[0], ttl_seconds=300)
    service._cache = cache
    request = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    first = service.query(request)
    calls = []
    calculate = service._calculate
    def counting(*args, **kwargs):
        calls.append(True)
        return calculate(*args, **kwargs)
    monkeypatch.setattr(service, '_calculate', counting)
    def expire(*_args):
        clock[0] = 300
        cache._expire()
        return False
    monkeypatch.setattr(cache, 'refresh_verified_token', expire, raising=False)
    clock[0] = 299
    if bound:
        with pytest.raises(NewowProductServiceError, match='NEWOW_SNAPSHOT_GENERATION_CONFLICT'):
            service.query(replace(request, snapshot_token=first.meta.snapshot_token))
        assert not calls
    else:
        result = service.query(request)
        assert calls == [True] and result.meta.snapshot_token != first.meta.snapshot_token
    assert len(reader.loads) == 2


def test_cached_metadata_token_mismatch_fails_before_refresh(product_cases, monkeypatch):
    service, _reader, _build, clear = _service(product_cases)
    request = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    first = service.query(request)
    get = service._cache.get
    def raced(*args, **kwargs):
        value = get(*args, **kwargs)
        return replace(value, meta=replace(value.meta, snapshot_token='different-token')) if hasattr(value, 'meta') else value
    monkeypatch.setattr(service._cache, 'get', raced)
    monkeypatch.setattr(service._cache, 'refresh_verified_token', lambda *_: pytest.fail('mismatch refreshed'), raising=False)
    with pytest.raises(NewowProductServiceError, match='NEWOW_SNAPSHOT_GENERATION_CONFLICT'):
        service.query(replace(request, snapshot_token=first.meta.snapshot_token))


def test_cancel_after_fresh_cache_lookup_cannot_renew_token(product_cases, monkeypatch):
    from app.market_data.newow.product_reader import NewowProductReadCancelled
    service, _reader, _build, clear = _service(product_cases)
    request = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    first = service.query(request)
    cancelled = [False]
    service._cancelled = lambda: cancelled[0]
    get = service._cache.get
    def cancel_on_get(*args, **kwargs):
        value = get(*args, **kwargs)
        cancelled[0] = True
        return value
    monkeypatch.setattr(service._cache, 'get', cancel_on_get)
    monkeypatch.setattr(service._cache, 'refresh_verified_token', lambda *_: pytest.fail('cancel renewed'), raising=False)
    with pytest.raises(NewowProductReadCancelled):
        service._query_admitted(replace(request, snapshot_token=first.meta.snapshot_token), clear.bar_end, lambda: cancelled[0])


def test_memoized_read_cache_hit_keeps_original_expiry_and_single_read(product_cases, monkeypatch):
    from app.market_data.newow.snapshot_cache import SnapshotCache
    service, reader, _build, clear = _service(product_cases)
    service._reuse_read_inputs = True
    clock = [0.0]
    service._cache = SnapshotCache(now=lambda: clock[0], ttl_seconds=300)
    request = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    first = service.query(request)
    monkeypatch.setattr(service._cache, 'refresh_verified_token', lambda *_: pytest.fail('memoized input renewed'))
    clock[0] = 299
    current = service.query(replace(request, snapshot_token=first.meta.snapshot_token))
    assert len(reader.loads) == 1
    assert current.meta.snapshot_token == first.meta.snapshot_token
    assert next(iter(service._cache._entries.values())).expires_at == 300


@pytest.mark.parametrize('race', ['expired', 'replaced_metadata'])
def test_memoized_cache_hit_cannot_return_expired_or_different_bound_token(product_cases, monkeypatch, race):
    from app.market_data.newow.snapshot_cache import SnapshotCache
    service, reader, _build, clear = _service(product_cases)
    service._reuse_read_inputs = True
    clock = [0.0]
    service._cache = SnapshotCache(now=lambda: clock[0], ttl_seconds=300)
    request = ProductServiceQuery('rb', 'trend', '1d', as_of=clear.bar_end)
    first = service.query(request)
    get = service._cache.get
    def raced_get(*args, **kwargs):
        cached = get(*args, **kwargs)
        if race == 'expired':
            clock[0] = 300
        elif hasattr(cached, 'meta'):
            cached = replace(cached, meta=replace(cached.meta, snapshot_token='new-generation'))
        return cached
    monkeypatch.setattr(service._cache, 'get', raced_get)
    monkeypatch.setattr(service._cache, 'refresh_verified_token', lambda *_: pytest.fail('memoized input renewed'))
    clock[0] = 299
    with pytest.raises(NewowProductServiceError, match='NEWOW_SNAPSHOT_GENERATION_CONFLICT'):
        service.query(replace(request, snapshot_token=first.meta.snapshot_token))
    assert len(reader.loads) == 1


def test_hourly_decision_never_replays_main_rise_and_uses_hourly_readiness(product_cases, monkeypatch):
    reader, query, fake = product_cases.paged_reader(prefix_bars=120, frequency="60m")
    from app.market_data.newow import replay_cache as module
    original = module.replay_strategy
    seen = []
    def replay(identity, *args, **kwargs):
        seen.append((identity.strategy.value, identity.frequency.value))
        assert not (identity.strategy.value == "main_rise" and identity.frequency.value == "60m")
        return original(identity, *args, **kwargs)
    monkeypatch.setattr(module, "replay_strategy", replay)
    contexts = []
    def factory(context, cancelled):
        contexts.append(context)
        return reader
    service = NewowProductService(factory, now=lambda: fake.as_of)
    result = service.query(ProductServiceQuery("rb", "trend", "60m", section="explanation",
        decision_v2=True, as_of=fake.as_of))
    cd = result.explanation.value.decision_v2["cdv2"]
    assert contexts == [(ProductFrequency.WEEKLY, ProductFrequency.DAILY, ProductFrequency.HOURLY)]
    assert cd["extra_sources"]["j_reduce"] == "unavailable"
    assert any(f["role"] == "trend_m60" and f["status"] == "ready" for f in cd["facts"])
    assert result.explanation.status.status is FeatureRuntimeStatus.READY
    path = result.explanation.value.decision_v2["daily_weekly_path"]
    assert path["version"] == "guiyi_daily_weekly_path_v3"
    assert [row["frequency"] for row in path["periods"]] == ["1w", "1d", "60m"]
    hour = path["periods"][2]
    assert hour["state"] == next(f["state"] for f in cd["facts"] if f["role"] == "trend_m60")
    assert hour["stop"] is None and hour["stop_reason"] == "EVIDENCE_REQUIRED"
    assert hour["current"]["frequency"] == "60m"
    assert hour["target"]["frequency"] == "60m"
    assert hour["target"]["source_category"] == "canonical_channel"
    assert hour["target"]["physical_contract"] == hour["current"]["physical_contract"]
    assert hour["target"]["segment_id"] == hour["current"]["segment_id"]
    assert hour["target"]["calculation_segment_id"] == hour["current"]["calculation_segment_id"]


def test_daily_decision_path_reads_hourly_context_from_same_product_reader(product_cases):
    contexts = (ProductFrequency.WEEKLY, ProductFrequency.DAILY, ProductFrequency.HOURLY)
    reader, _query, fake = product_cases.paged_reader(prefix_bars=120, frequency="1d", context_frequencies=contexts)
    seen = []
    def factory(context, cancelled):
        seen.append(context)
        return reader
    service = NewowProductService(factory, now=lambda: fake.as_of)
    result = service.query(ProductServiceQuery("rb", "trend", "1d", section="explanation", decision_v2=True, as_of=fake.as_of))
    assert seen == [contexts]
    path = result.explanation.value.decision_v2["daily_weekly_path"]
    hour = path["periods"][2]
    assert hour["frequency"] == "60m"
    assert hour["target"] is not None
    assert hour["target"]["frequency"] == "60m"
    assert hour["current"]["frequency"] == "1d"
    assert hour["current"] == path["periods"][1]["current"]
    assert hour["target"]["physical_contract"] == hour["current"]["physical_contract"]
    assert hour["target"]["segment_id"] == hour["current"]["segment_id"]


def test_cdv2_weekly_status_card_retains_shared_target_and_direct_channel_absorb(product_cases):
    from app.market_data.newow.decision_v2 import build_decision_v2
    from guiyi_quant.newow.trend_channel_display import build_trend_channel_layer

    case = product_cases.primitive_input('trend', '1w')
    replay = replay_strategy(case.identity, case.bars)
    last = replay.frames[-1]
    read = SimpleNamespace(as_of=last.bar.bar.bar_end, boundaries=(), data_interruptions_by_frequency={})
    result = build_decision_v2({ProductFrequency.WEEKLY: replay}, {}, None, read, case.identity)
    prices = result['prices']
    assert prices['formula_version'] == 'newow_target_absorb_selection_v3_3_81_v1'
    assert prices['status_card']['target'] == prices['shared']['target']
    layer = build_trend_channel_layer(tuple(f.bar for f in replay.frames), (last.bar,))
    assert prices['status_card']['absorb']['raw'] == format(layer.points[-1].lower, 'f')
    assert prices['status_card']['absorb']['branch'] == 'status_card_weekly_llv10_override'
    assert prices['status_card']['absorb']['support_cap_applied'] is False


def test_separate_services_coalesce_only_after_independent_proof(monkeypatch, product_cases):
    from concurrent.futures import ThreadPoolExecutor
    from app.market_data.newow.snapshot_cache import SnapshotCache
    cache = SnapshotCache()
    first, reader_a, _, clear = _service(product_cases)
    second, reader_b, _, _ = _service(product_cases)
    first._cache = second._cache = cache
    # Production supplies a shared early coordinator, which must not skip
    # either HTTP lifecycle's checked load.
    second._inflight = first._inflight
    request = ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)
    entered, release, checked = Event(), Event(), Event()
    calls = []
    original = NewowProductService._calculate
    def calculate(self, *args):
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return original(self, *args)
    load = reader_b.load
    def verify(*args):
        result = load(*args)
        checked.set()
        return result
    monkeypatch.setattr(NewowProductService, "_calculate", calculate)
    monkeypatch.setattr(reader_b, "load", verify)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(first.query, request)
        assert entered.wait(5)
        b = pool.submit(second.query, request)
        assert checked.wait(5)
        release.set()
        one, two = a.result(), b.result()
    assert len(reader_a.loads) == len(reader_b.loads) == 1
    assert len(calls) == 1
    assert one.meta.snapshot_token == two.meta.snapshot_token
    assert one.chart.value.home_summary == two.chart.value.home_summary
    assert not cache.calculations._calls


def test_concurrent_same_day_correction_does_not_join_old_proof(monkeypatch, product_cases):
    from concurrent.futures import ThreadPoolExecutor
    from app.market_data.newow.snapshot_cache import SnapshotCache
    cache = SnapshotCache()
    first, _, _, clear = _service(product_cases)
    second, reader, _, _ = _service(product_cases)
    first._cache = second._cache = cache
    second._inflight = first._inflight
    request = ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)
    changed = reader.bars[0]
    reader.bars = (replace(changed, bar=replace(changed.bar, volume=changed.bar.volume + 1)),) + reader.bars[1:]
    entered, both, release = Event(), Event(), Event()
    calls = []
    calculate = NewowProductService._calculate
    def blocked(self, *args):
        calls.append(True)
        entered.set()
        if len(calls) == 2:
            both.set()
        assert release.wait(5)
        return calculate(self, *args)
    monkeypatch.setattr(NewowProductService, "_calculate", blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(first.query, request)
        assert entered.wait(5)
        b = pool.submit(second.query, request)
        try:
            assert both.wait(5), "different current inputs must calculate independently"
        finally:
            release.set()
        one, two = a.result(), b.result()
    assert len(calls) == 2
    assert one.meta.input_content_sha256 != two.meta.input_content_sha256
    assert one.meta.snapshot_token != two.meta.snapshot_token


def test_fresh_cutoff_reuses_only_kernel_after_new_authority_read(product_cases):
    from unittest.mock import patch
    from app.market_data.newow import replay_cache
    service, reader, _build, clear = _service(product_cases)
    request = ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)
    with patch.object(replay_cache, "replay_strategy", wraps=replay_cache.replay_strategy) as kernel:
        first = service.query(request)
        second = service.query(replace(request, as_of=clear.bar_end + timedelta(minutes=1)))
    assert len(reader.loads) == 2
    assert kernel.call_count == 1
    assert first.meta.snapshot_token != second.meta.snapshot_token
    assert first.meta.as_of != second.meta.as_of
    assert first.chart.value.replay == second.chart.value.replay


def test_uncached_chart_joins_single_heavy_calculation_budget(product_cases):
    service, _reader, _build, clear = _service(product_cases)
    service._gate = HeavyResourceGate(max_waiting=0)
    with service._gate.acquire():
        with pytest.raises(NewowResourceBusy):
            service.query(ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end))
    assert service.query(ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)).chart.value


def test_cancelled_kernel_leader_does_not_cancel_active_outer_follower(product_cases, monkeypatch):
    from time import monotonic
    from app.market_data.newow import replay_cache
    from app.market_data.newow.inflight import NewowComputationCancelled
    first, reader, _build, clear = _service(product_cases)
    departed = Event()
    first._cancelled = departed.is_set
    second = NewowProductService(lambda *_: reader, cache=first._cache, now=first._now)
    entered, release = Event(), Event()
    original = replay_cache.replay_strategy
    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return original(*args, **kwargs)
    monkeypatch.setattr(replay_cache, "replay_strategy", slow)
    request = ProductServiceQuery("rb", "trend", "1d", as_of=clear.bar_end)
    results = {}
    def run(name, service):
        try:
            results[name] = service.query(request)
        except BaseException as error:
            results[name] = error
    leader = Thread(target=run, args=("leader", first))
    follower = Thread(target=run, args=("follower", second))
    leader.start()
    assert entered.wait(2)
    follower.start()
    deadline = monotonic() + 2
    joined = False
    while monotonic() < deadline:
        with first._cache.calculations._lock:
            joined = any(len(call.consumers) == 2 for call in first._cache.calculations._calls.values())
        if joined:
            break
        sleep(0.005)
    departed.set()
    release.set()
    leader.join(3)
    follower.join(3)
    assert joined
    assert isinstance(results["leader"], (NewowComputationCancelled, NewowProductServiceError))
    assert not isinstance(results["follower"], BaseException)
    assert results["follower"].chart.value is not None


@pytest.mark.parametrize('path_strategy',['trend','oscillation','main_rise','fusion','osc-test','osc-test2','osc-test3','osc-test4','osc-test5'])
def test_path_strategy_is_explicit_and_does_not_change_composite_kernel(product_cases,path_strategy):
    service, reader, _, clear = _service(product_cases)
    base = service.query(ProductServiceQuery('rb','trend','1d',section='explanation',decision_v2=True,as_of=clear.bar_end))
    selected = service.query(ProductServiceQuery('rb','trend','1d',section='explanation',decision_v2=True,path_strategy=path_strategy,as_of=clear.bar_end))
    a = base.explanation.value.decision_v2
    b = selected.explanation.value.decision_v2
    assert a['cdv2']==b['cdv2']
    history=b['daily_weekly_path']['history']
    if history.get('source'):
        assert history['source']['strategy']==path_strategy
    assert not history['executable']


def test_chart_caution_selection_binds_complete_owner_not_just_time(product_cases, monkeypatch):
    from app.market_data.newow import product_service as module
    service,reader,build,clear=_service(product_cases,'1d')
    def events(replay):
        f=next(f for f in replay.frames if f.bar.bar.bar_end==build.bar_end)
        b=f.bar.bar
        good=dict(bar_end=b.bar_end.isoformat(),physical_contract=b.physical_contract,segment_id=b.segment_id,calculation_segment_id=f.bar.calculation_segment_id,tentative=True)
        return (good,{**good,'physical_contract':'FOREIGN'},{**good,'segment_id':'foreign'},{**good,'calculation_segment_id':'foreign'})
    monkeypatch.setattr(module,'project_caution_events',events)
    result=service.query(ProductServiceQuery('rb','trend','1d',section='chart',since=build.trading_day,through=clear.trading_day,as_of=clear.bar_end+timedelta(microseconds=1)))
    assert len(result.chart.value.caution_events)==1
    assert result.chart.value.caution_events[0]['physical_contract']!='FOREIGN'


@pytest.mark.parametrize('frequency', ['5m', '15m', '30m'])
@pytest.mark.parametrize('strategy', ['trend', 'oscillation', 'main_rise'])
def test_short_minute_decision_path_keeps_existing_explanation_boundary(frequency, strategy):
    with pytest.raises(ValueError, match='NEWOW_SECTION_PARAMETER_INVALID'):
        ProductServiceQuery('rb', strategy, frequency, section='explanation', decision_v2=True, path_strategy=strategy)


def test_path_calendar_capture_is_atomic_and_calendar_correction_invalidates_snapshot(product_cases):
    service, reader, _build, _clear = _service(product_cases)
    value = ["a" * 64]
    reader.path_calendar_context = lambda **_: dict(identity=value[0], reason=None, rows={}, sessions=lambda _: ())
    initial = service.query(ProductServiceQuery('rb','trend','1d',section='chart'))
    assert initial.meta.snapshot_token
    entry = next(e for e in service._cache._entries.values() if e.token == initial.meta.snapshot_token)
    assert entry.values[("path-calendar-capture-v1",)] == "a" * 64
    pinned=ProductServiceQuery('rb','trend','1d',section='explanation',decision_v2=True,as_of=initial.meta.as_of,snapshot_token=initial.meta.snapshot_token)
    service.query(pinned)
    value[0] = "b" * 64
    with pytest.raises(NewowProductServiceError,match='NEWOW_SNAPSHOT_GENERATION_CONFLICT'):
        service.query(pinned)


def test_indicator_window_keeps_legacy_auxiliary_proof_without_strategy_replay(product_cases, monkeypatch):
    from types import SimpleNamespace

    from guiyi_quant.newow.product_contracts import ProductFrequency
    from app.market_data.newow import workstation_history as history

    service, reader, _build, clear = _service(product_cases)
    cutoff = clear.bar_end
    reader.historical_snapshot_candidates = lambda *args, **kwargs: [(cutoff.date(), cutoff)]
    original = service.query(ProductServiceQuery("rb", "trend", "1d", section="auxiliary",
                                                 component="main_force_control", as_of=cutoff))
    initial_reads = len(reader.loads)
    monkeypatch.setattr(history, "_composition", lambda *args, **kwargs: SimpleNamespace(
        reader=lambda **_: reader, quality_policy=service._quality_policy,
        reference_price_policy=service._reference_price_policy,
    ))
    monkeypatch.setattr(NewowProductService, "_replay_strategy",
                        lambda *args, **kwargs: pytest.fail("Strategy replay reached the indicator window"))

    result = history.indicator_window(None, "rb", ProductFrequency.DAILY, cutoff.date(),
                                      now=cutoff, cancelled=lambda: False)
    assert len(reader.loads) == initial_reads + 1
    assert result["revision"] == original.meta.shared_input_proof.market_input_sha256
    assert set(result["pane_data"]) == {
        "zhaoyao_mirror", "main_force_control", "up_down_energy", "trend_reversal",
    }
    assert result["bars"][-1]["trading_day"] == cutoff.date().isoformat()
    assert {"frames", "closed_trades", "strategy"}.isdisjoint(result)


@pytest.mark.parametrize("strategy", ["trend", "oscillation", "main_rise", "dual_fusion"])
@pytest.mark.parametrize("frequency", ["1d", "1w", "60m", "30m", "15m", "5m"])
def test_chart_study_uses_exact_reference_and_page_prices(product_cases, strategy, frequency):
    from app.market_data.newow.product_release import WORKSTATION_REFERENCE_PRICE_POLICY
    from guiyi_quant.newow.reference_pricing import GAP_FILL_PRICE_POLICY

    fusion = strategy == "dual_fusion"
    source = "trend" if fusion else strategy
    _, reader, build, clear = _service(product_cases, frequency, source)
    assert WORKSTATION_REFERENCE_PRICE_POLICY == GAP_FILL_PRICE_POLICY
    from app.reference_trading.historical_refresh import canonical_newow_history_identity
    archived = canonical_newow_history_identity("rb", strategy, frequency)
    assert GAP_FILL_PRICE_POLICY not in archived.formula_versions
    service = NewowProductService(lambda *_: reader, now=lambda: clear.bar_end + timedelta(days=1),
                                  reference_price_policy=WORKSTATION_REFERENCE_PRICE_POLICY)
    for action in (build, clear):
        query = ProductServiceQuery("rb", source, frequency, as_of=action.bar_end,
                                    chart_study="fusion" if fusion else "single")
        result = service.query(query)
        chart = result.chart.value
        study = chart.study
        assert study["strategy"] == strategy and study["executable"] is False
        assert study["bar_end"] == action.bar_end.isoformat()
        assert ("gap_fill" in study["reference_model_version"]) == (source != "oscillation")
        expected = service.query(ProductServiceQuery(
            "rb", source, frequency, as_of=action.bar_end, section="reference",
            performance_since=reader.bars[0].bar.trading_day, performance_through=action.trading_day,
            include_fusion=fusion,
        )).reference.value
        page = expected.fusion_comparison["page_performance"] if fusion else expected.page_performance
        assert study["page_version"] == page["version"]
        assert study["ordinary"] == (page["ordinary"]["summary"] if page["ordinary"] else None)
        if fusion:
            open_items = [r for r in expected.fusion_comparison["items"] if r["status"] == "OPEN"]
            assert (study["entry"] or {}).get("entry_signal_id") == (open_items[0]["entry_signal_id"] if open_items else None)
        elif action == build:
            assert study["entry"]["entry_signal_id"] == chart.replay.actions[-1].signal_id
            assert Decimal(study["entry"]["entry_reference_price"]) == chart.replay.actions[-1].reference_price
        else:
            assert study["entry"] is None
            row = study["closed"][0]
            assert Decimal(row["exit_reference_price"]) == chart.replay.actions[-1].reference_price
            assert row["physical_contract"] == action.physical_contract
            assert row["calculation_segment_id"] == action.calculation_segment_id
        assert service.query(replace(query, chart_study=None)).chart.value.study is None


@pytest.mark.parametrize("strategy", ["trend", "main_rise", "oscillation"])
@pytest.mark.parametrize("frequency", ["1w", "1d", "60m"])
def test_status_snapshot_action_matches_own_chart(product_cases, strategy, frequency):
    from app.market_data.newow.product_release import WORKSTATION_REFERENCE_PRICE_POLICY
    from app.api.newow_presentation import _product_response

    _, reader, build, clear = _service(product_cases, frequency, strategy)
    service = NewowProductService(lambda *_: reader, now=lambda: clear.bar_end + timedelta(days=1),
                                  reference_price_policy=WORKSTATION_REFERENCE_PRICE_POLICY)
    for action in (build, clear):
        query = ProductServiceQuery("rb", strategy, frequency, as_of=action.bar_end, chart_study="single")
        chart = service.query(query)
        explanation = service.query(replace(query, chart_study=None, section="explanation",
                                            decision_v2=True, path_strategy=strategy,
                                            snapshot_token=chart.meta.snapshot_token))
        value = _product_response(explanation).model_dump(mode="json")["explanation"]["value"]["decision_v2"]
        facts = value["main_rise_facts"] if strategy == "main_rise" else value["cdv2"]["facts"]
        assert len(value["cdv2"]["facts"]) == 6
        fact, = (f for f in facts if f["frequency"] == frequency and f["role"].startswith(strategy + "_"))
        last = chart.chart.value.replay.actions[-1]
        assert fact["status"] == "ready" and fact["last_signal_trading_day"] == last.trading_day.isoformat()
        assert fact["last_signal"]["action_id"] == last.signal_id
        assert fact["last_signal"]["price"] == format(last.reference_price, "f")
        assert fact["last_signal"]["kind"] == last.kind.value
        assert fact["calculation_segment_id"] == last.calculation_segment_id


@pytest.mark.parametrize("section,strategy", [
    ("status", "trend"), ("status", "main_rise"), ("status", "oscillation"),
    ("fusion_status", "trend"), ("comparison", "trend"), ("chart", "trend"),
])
def test_workstation_active_readonly_chart_sections(product_cases, monkeypatch, section, strategy):
    from contextlib import nullcontext
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import market_newow
    from app.db import readonly
    from app.market_data.newow.product_release import WORKSTATION_REFERENCE_PRICE_POLICY
    from app.services import newow_historical_chart as endpoint
    from .test_ai_analysis import bars

    _, reader, _, clear = _service(product_cases, "1d", strategy)
    # Move the complete fixture inside all three public comparison windows.
    shift = timedelta(days=180)
    reader.bars = tuple(replace(item, bar=replace(item.bar, trading_day=item.bar.trading_day + shift,
                        bar_end=item.bar.bar_end + shift)) for item in reader.bars)
    clear = replace(clear, trading_day=clear.trading_day + shift, bar_end=clear.bar_end + shift)
    service = NewowProductService(lambda *_: reader, now=lambda: clear.bar_end + timedelta(days=1),
                                 reference_price_policy=WORKSTATION_REFERENCE_PRICE_POLICY)
    chart = service.query(ProductServiceQuery("rb", strategy, "1d", as_of=clear.bar_end))
    calls = []
    class AnalysisReader:
        def resolve_performance_window(self, product, period, since, through, as_of):
            assert product == "rb" and as_of == clear.bar_end
            calls.append(period)
            return SimpleNamespace(actual_through=clear.trading_day)

        def load(self, query, as_of):
            batch = tuple(replace(row, bar=replace(row.bar, product="rb", physical_contract="RB2610"))
                          for row in bars(query.frequency))
            return SimpleNamespace(replay_bars=batch, input_quality_policy=InputQualityPolicy.V1)

    composition = SimpleNamespace(reader=lambda **_: AnalysisReader(), service=lambda **_: service)
    monkeypatch.setattr(endpoint, "_composition", lambda *_: composition)
    monkeypatch.setattr(endpoint, "selected_close", lambda *_: (clear.trading_day, clear.bar_end))
    monkeypatch.setattr(readonly, "readonly_transaction", lambda *args, **kwargs: nullcontext())
    monkeypatch.delenv("GUIYI_NEWOW_REFERENCE_MODE", raising=False)
    app = FastAPI()
    app.state.develop_canonical_chart_readonly = True
    app.include_router(market_newow.indicator_router)
    app.dependency_overrides[market_newow.get_db] = lambda: object()
    client = TestClient(app)
    url = "/api/v1/market/newow/historical-chart"
    params = dict(product="rb", strategy=strategy, frequency="1d", section=section)
    if section == "comparison":
        assert client.get(url, params=params).status_code == 422
    response = client.get(url, params={**params, "trading_day": clear.trading_day.isoformat()})
    assert response.status_code == 200, response.text[:200]
    data = response.json()
    assert data["revision"] == chart.meta.shared_input_proof.market_input_sha256
    if section == "chart":
        aux = data["auxiliary_reference"]
        assert aux["version"] == "newow_aux_3544_v1" and aux["executable"] is False
        assert aux["physical_contract"] == chart.chart.value.bars[-1].bar.physical_contract
        assert aux["bar_end"] == clear.bar_end.isoformat()
    elif section == "comparison":
        assert set(calls) == {ProductFrequency.WEEKLY, ProductFrequency.DAILY, ProductFrequency.HOURLY}
        assert data["comparison"]["schema_version"] == "newow_ai_analysis_v5"
        assert len(data["comparison"]["combos"]) == 6
        assert data["comparison"]["four_step"]["model_version"] == "newow_dual_four_step_gap_fill_page_v1"
    else:
        assert data["study"]["strategy"] == ("dual_fusion" if section == "fusion_status" else strategy)
        assert data["study"]["guard_version"] == "newow_signal_guard_v3532_v1"
        assert data["explanation"]["explanation"]["value"]["decision_v2"]["cdv2"]["explanation_only"] is True


def test_risk_prefix_is_owner_scoped_and_excludes_warmup_events(product_cases):
    from app.market_data.newow.chart_study import _risk_hits
    rows = product_cases.primitive_input("trend", "1d").bars[:23]
    frames = []
    for index, item in enumerate(rows):
        raw = replace(item.bar, open=Decimal(100), low=Decimal(70), high=Decimal(120),
                      close=Decimal(110 if index == 19 else 100), observation_eligible=True)
        frames.append(SimpleNamespace(bar=replace(item, bar=raw, calculation_segment_id="same")))
    reduce = {frames[20].bar.bar.bar_end}
    hits = _risk_hits(frames, reduce)
    assert {(h["label"], h["ago"]) for h in hits} == {("小心", 3), ("J减仓", 2)}
    frames[19].bar = replace(frames[19].bar, calculation_segment_id="old")
    assert [h["label"] for h in _risk_hits(frames, reduce)] == ["J减仓"]
    frames[20].bar = replace(frames[20].bar, bar=replace(frames[20].bar.bar, observation_eligible=False))
    assert not _risk_hits(frames, reduce)


@pytest.mark.parametrize("latest,changed", [(True, False), (True, True), (False, False)])
def test_workstation_calendar_is_captured_only_for_matching_latest_read(product_cases, monkeypatch, latest, changed):
    from guiyi_quant.newow.product_contracts import ProductStrategy
    from app.services import newow_historical_chart as endpoint
    from app.market_data.newow.product_release import WORKSTATION_REFERENCE_PRICE_POLICY

    _, reader, _, clear = _service(product_cases, "1d", "trend")
    now = clear.bar_end
    calls = []

    def calendar(**kwargs):
        assert kwargs["as_of"] == now
        calls.append(kwargs["origin"])
        return dict(identity=("b" if changed and len(calls) > 1 else "a") * 64,
                    origin=kwargs["origin"], reason=None, rows={}, sessions=lambda _: ())

    reader.path_calendar_context = calendar
    service = NewowProductService(lambda *_: reader, now=lambda: now,
                                 reference_price_policy=WORKSTATION_REFERENCE_PRICE_POLICY)
    monkeypatch.setattr(endpoint, "_composition", lambda *_: SimpleNamespace(
        reader=lambda **_: reader, service=lambda **_: service))
    monkeypatch.setattr(endpoint, "selected_close", lambda *_: (clear.trading_day, now))
    output = endpoint.historical_chart(None, "rb", ProductStrategy.TREND, ProductFrequency.DAILY,
                                       None if latest else clear.trading_day, now=now,
                                       cancelled=lambda: False, status_only=True)
    result = output["explanation"]["explanation"]["value"]["decision_v2"]
    source = result["daily_weekly_path"]["history"]["source"]
    assert calls == [clear.trading_day] * (2 if latest else 1)
    assert (source["calendar_identity"] == "a" * 64) is (latest and not changed)
    assert source["destinations"]["target"]["frequency"] == "1d"
    assert source["destinations"]["cost"]["source_category"] == "canonical_channel"
