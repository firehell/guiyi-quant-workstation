"""Read-only training of SuBing JM's 30m zero-axis range for the first fold."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from typing import Sequence

from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.domain import (
    BarFrequency, CanonicalBar, ContractTradingDayQuery, DatasetKey, DatasetKind,
)
from app.market_data.research_inputs import ResearchInputError, payload_hash, safe_diagnostic, validate_series
from guiyi_quant.indicators import atr, ema, macd, subing_macd, subing_price, subing_range, subing_trend, subing_volume


ROOT = Path(__file__).resolve().parents[2]
VERSION = 'subing_jm_30m_zero_axis_training_v1'
SYMBOL = 'jm'
FREQUENCY = BarFrequency.M30
TRAIN_FROM, TRAIN_THROUGH = date(2023, 1, 1), date(2023, 12, 31)
PERCENTILES = (10, 25, 50, 75, 90)
SIDES = ('GOLDEN', 'DEATH')
HORIZONS = (3, 5, 8)
MIN_SCALE_SAMPLES, MIN_SIDE_SAMPLES, MIN_INSIDE_SIDE, MIN_LABELS = 100, 25, 15, 30
RANGE_PROFILE = 'bounded_confirmed'


@dataclass(frozen=True)
class Segment:
    contract: str
    since: date
    through: date
    bars: tuple[CanonicalBar, ...]
    source: dict

    @property
    def identity(self) -> str:
        return f'{self.contract}:{self.since}:{self.through}'


def assert_partitions_stop_before_holdout(market, contract, cutoff):
    # MDS decodes a whole monthly Parquet before it clips the query. Check the
    # registered month and coverage without reading bytes or selecting files.
    key = DatasetKey(DatasetKind.CONTRACT, SYMBOL, contract, FREQUENCY)
    partitions = market.catalog.partitions_before(key, cutoff + timedelta(microseconds=1))
    if any((part.year, part.month) > (TRAIN_THROUGH.year, TRAIN_THROUGH.month)
           or part.coverage_end is None or part.coverage_end > cutoff
           or (part.source_coverage_end is not None and part.source_coverage_end > cutoff)
           for part in partitions):
        raise ResearchInputError('TRAINING_PARTITION_TOUCHES_HOLDOUT', diagnostic={'contract': contract})


def load_segments(market) -> tuple[tuple[Segment, ...], tuple[date, ...], datetime]:
    loader = ActualDominantResearchSegmentLoader(market)
    owners = loader.owner_segments(symbol=SYMBOL, since=TRAIN_FROM, through=TRAIN_THROUGH)
    days = market.catalog.trading_days(SYMBOL, TRAIN_FROM, TRAIN_THROUGH)
    if not days:
        raise ResearchInputError('TRAINING_WINDOW_EMPTY')
    cutoff = max(w.end for w in market.session_windows(symbol=SYMBOL, trading_day=days[-1]))
    if cutoff > datetime.now(UTC):
        raise ResearchInputError('TRAINING_WINDOW_NOT_COMPLETED')
    segments = []
    for owner in owners:
        start = max(days[0], owner.start_trading_day)
        end = min(days[-1], owner.end_trading_day)
        contract = owner.contract
        segment_cutoff = max(w.end for w in market.session_windows(symbol=SYMBOL, trading_day=end))
        assert_partitions_stop_before_holdout(market, contract, cutoff)
        proof = market.contract_source_evidence(
            symbol=SYMBOL, contract=contract, frequency=FREQUENCY, before=segment_cutoff,
        )
        expected = market.expected_contract_replay_endpoints(
            symbol=SYMBOL, contract=contract, frequency=FREQUENCY, trading_day=end, cutoff=segment_cutoff,
        )
        if not expected or expected[-1] != (segment_cutoff, end):
            raise ResearchInputError('TRAINING_ENDPOINTS_UNPROVEN', diagnostic={'contract': contract})
        result = market.query_contract_trading_days(
            ContractTradingDayQuery(SYMBOL, contract, FREQUENCY, expected[0][1], end),
        )
        validate_series(result, product=SYMBOL, contract=contract, frequency=FREQUENCY, expected=expected)
        segment_days = tuple(dict.fromkeys(bar.trading_day for bar in result.bars if bar.trading_day >= start))
        if segment_days != tuple(day for day in days if start <= day <= end):
            raise ResearchInputError('TRAINING_OWNER_COVERAGE_CONFLICT', diagnostic={'contract': contract})
        segments.append(Segment(contract, start, end, result.bars, dict(
            cutoff=segment_cutoff, partition_evidence=proof, bars_hash=payload_hash([asdict(b) for b in result.bars]),
        )))
    for segment in segments:
        current = market.contract_source_evidence(
            symbol=SYMBOL, contract=segment.contract, frequency=FREQUENCY, before=segment.source['cutoff'],
        )
        if current != segment.source['partition_evidence']:
            raise ResearchInputError('TRAINING_SOURCE_CHANGED', diagnostic={'contract': segment.contract})
    if owners != loader.owner_segments(symbol=SYMBOL, since=TRAIN_FROM, through=TRAIN_THROUGH):
        raise ResearchInputError('TRAINING_MAPPING_CHANGED')
    return tuple(segments), days, cutoff


def bar_span(bars: Sequence[CanonicalBar]) -> dict:
    return dict(count=len(bars), first_end=bars[0].bar_end if bars else None,
                last_end=bars[-1].bar_end if bars else None)


def observe(segment: Segment) -> tuple[list[dict], tuple[CanonicalBar, ...], dict]:
    """Only past and present bars reach the reusable factor kernels."""
    contract, frequency = segment.contract, FREQUENCY.value
    cross_state = subing_macd.initial_state(contract, frequency)
    trend_state = subing_trend.initial_state(contract, frequency)
    volume_state = subing_volume.initial_state(contract, frequency)
    range_state = subing_range.initial_state(contract, frequency, profile=RANGE_PROFILE)
    events, owned, warmup = [], [], []
    counts: Counter = Counter()
    for bar in segment.bars:
        if bar.trading_day > segment.through:
            raise ResearchInputError('TRAINING_BAR_OUTSIDE_SEGMENT', diagnostic={'contract': contract})
        identity = dict(contract=contract, frequency=frequency, bar_end=bar.bar_end)
        trend_state, trend = subing_trend.step(
            trend_state, **identity, high=float(bar.high), low=float(bar.low), close=float(bar.close),
        )
        cross_state, cross = subing_macd.step(cross_state, **identity, close=float(bar.close))
        volume_state, volume = subing_volume.observe(volume_state, **identity, volume=bar.volume)
        atr14 = Decimal(str(trend.atr14)) if trend.atr14 is not None and trend.atr14 > 0 else None
        range_state, regime = subing_range.step(
            range_state, **identity, high=bar.high, low=bar.low, close=bar.close, atr=atr14,
            trend_direction=trend.direction,
        )
        if bar.trading_day < segment.since:
            warmup.append(bar)
            continue
        owned.append(bar)
        counts[cross.cross] += 1
        if cross.cross not in SIDES:
            continue
        price = subing_price.price_point(bar.close, Decimal(str(trend.ema21)) if trend.ema21 is not None else None)
        h = Decimal(str(cross.height))
        events.append(dict(
            event_id=f'{segment.identity}:{bar.bar_end.isoformat()}', segment=segment.identity,
            contract=contract, bar_end=bar.bar_end, trading_day=bar.trading_day, bar_index=len(owned)-1,
            side=cross.cross, close=bar.close, dif=cross.dif, dea=cross.dea, histogram=cross.histogram,
            crossing_fraction=cross.fraction, height=h, height_atr=h/atr14 if atr14 is not None else None,
            legacy_inside=bool(cross.near_zero_golden or cross.near_zero_death),
            atr14=atr14, ema21=price.ema21, price_ema21_relation=price.relation,
            trend_angle=trend.angle, trend_direction=trend.direction, range_regime=regime.regime,
            volume=volume.current, previous_volume=volume.previous, previous_volume_end=volume.previous_end,
            volume_ratio=volume.ratio, volume_effective=volume.effective, volume_tier=volume.tier,
            volume_reason=volume.reason,
        ))
    evidence = dict(segment=segment.identity, contract=contract, owned_since=segment.since, owned_through=segment.through,
                    warmup=bar_span(warmup), owned=bar_span(owned), macd_bar_counts=dict(sorted(counts.items())),
                    **segment.source)
    return events, tuple(owned), evidence


def quantiles(samples: Sequence[Decimal], percentiles=PERCENTILES) -> dict:
    ranked = sorted(samples)
    return {f'p{p}': ranked[(p*len(ranked)+99)//100-1] if ranked else None for p in percentiles}


def fit_threshold(events: Sequence[dict], scale: str) -> dict:
    """Select a width from distances only, before computing any labels."""
    eligible = [event for event in events if event[scale] is not None]
    width = quantiles([abs(event[scale]) for event in eligible], (25,))['p25']
    inside = [event for event in eligible if abs(event[scale]) <= width] if width is not None else []
    side_counts = {side: sum(event['side'] == side for event in eligible) for side in SIDES}
    inside_counts = {side: sum(event['side'] == side for event in inside) for side in SIDES}
    ready = (width is not None and width > 0 and len(eligible) >= MIN_SCALE_SAMPLES
             and min(side_counts.values()) >= MIN_SIDE_SAMPLES and min(inside_counts.values()) >= MIN_INSIDE_SIDE)
    return dict(status='TRAINING_CANDIDATE' if ready else 'INSUFFICIENT_DISTRIBUTION', plotted_q25=width,
                interval=[-width, width] if ready else None, eligible=len(eligible), eligible_by_side=side_counts,
                inside_at_q25=len(inside), inside_at_q25_by_side=inside_counts, missing=len(events)-len(eligible))


def labels(event: dict, owned: Sequence[CanonicalBar], *, is_final_segment: bool) -> dict:
    sign = 1 if event['side'] == 'GOLDEN' else -1
    index, close, atr14 = event['bar_index'], event['close'], event['atr14']
    result = {}
    for horizon in HORIZONS:
        path = owned[index+1:index+horizon+1]
        if len(path) != horizon:
            result[str(horizon)] = dict(status='PURGED_FOLD_END' if is_final_segment else 'PURGED_RANK1_SWITCH',
                                        available_bars=len(path))
            continue
        end = path[-1]
        move = sign*(end.close-close)
        highest, lowest = max(bar.high for bar in path), min(bar.low for bar in path)
        mfe, mae = (highest-close, close-lowest) if sign > 0 else (close-lowest, highest-close)
        mfe, mae = max(mfe, Decimal(0)), max(mae, Decimal(0))
        result[str(horizon)] = dict(
            status='LABELED', end=end.bar_end, end_trading_day=end.trading_day, end_close=end.close,
            path_high=highest, path_low=lowest, direction='WIN' if move > 0 else 'FLAT' if move == 0 else 'LOSS',
            move_points=move, move_bps=move*10_000/close, move_atr=move/atr14 if atr14 is not None else None,
            mfe_points=mfe, mae_points=mae, mfe_atr=mfe/atr14 if atr14 is not None else None,
            mae_atr=mae/atr14 if atr14 is not None else None,
        )
    return result


def group_outcomes(events: Sequence[dict]) -> dict:
    results = {}
    measure_names = ('move_points', 'move_bps', 'move_atr', 'mfe_points', 'mae_points', 'mfe_atr', 'mae_atr')
    for horizon in map(str, HORIZONS):
        window = [event['labels'][horizon] for event in events]
        statuses = Counter(row['status'] for row in window)
        available = [row for row in window if row['status'] == 'LABELED']
        directions = Counter(row['direction'] for row in available)
        measures = {}
        for name in measure_names:
            values = [row[name] for row in available if row[name] is not None]
            measures[name] = dict(n=len(values), mean=sum(values)/len(values) if values else None,
                                  **quantiles(values, (10, 50, 90)))
        results[horizon] = dict(n_events=len(events), n_labeled=len(available),
                                n_purged_fold_end=statuses['PURGED_FOLD_END'],
                                n_purged_rank1_switch=statuses['PURGED_RANK1_SWITCH'],
                                sample_status='DESCRIPTIVE_ONLY_LOW_COUNT' if len(available) < MIN_LABELS else 'TRAINING_DESCRIPTION',
                                win=directions['WIN'], flat=directions['FLAT'], loss=directions['LOSS'],
                                win_rate=Decimal(directions['WIN'])/len(available) if available else None,
                                **measures)
    return results


def code_identity() -> dict[str, str]:
    modules = (atr, ema, macd, subing_macd, subing_price, subing_range, subing_trend, subing_volume)
    files = [Path(__file__).resolve(), *(Path(module.__file__).resolve() for module in modules)]
    market_data = ROOT/'services/quant-api/app/market_data'
    files.extend(market_data/name for name in ('actual_dominant_research.py', 'market_data_service.py',
                                               'aggregation.py', 'catalog.py', 'coverage_source.py', 'domain.py',
                                               'research_inputs.py', 'session_clock.py', 'storage.py'))
    files.append(ROOT/'data/universe/product_window_starts.csv')
    return {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in files}


def study(segments: Sequence[Segment], days: Sequence[date], cutoff: datetime) -> tuple[dict, list[dict]]:
    observed = [observe(segment) for segment in segments]
    events = [event for rows, _, _ in observed for event in rows]
    candidates = {scale: fit_threshold(events, scale) for scale in ('height', 'height_atr')}
    distributions, cohorts = {}, {}
    for i, (rows, owned, _) in enumerate(observed):
        for event in rows:
            event['learned_inside'] = {
                scale: (abs(event[scale]) <= candidate['interval'][1]
                        if event[scale] is not None and candidate['interval'] is not None else None)
                for scale, candidate in candidates.items()
            }
            event['labels'] = labels(event, owned, is_final_segment=i == len(observed)-1)
    for side in SIDES:
        side_events = [event for event in events if event['side'] == side]
        distributions[side] = {}
        for scale in candidates:
            values = [event[scale] for event in side_events if event[scale] is not None]
            distributions[side][scale] = dict(n=len(values), n_missing=len(side_events)-len(values),
                                              signed=quantiles(values), absolute=quantiles([abs(v) for v in values]))
        groups = dict(all_crosses=side_events,
                      legacy_inside=[e for e in side_events if e['legacy_inside']],
                      legacy_outside=[e for e in side_events if not e['legacy_inside']])
        for scale, candidate in candidates.items():
            if candidate['interval'] is not None:
                for flag, name in ((True, 'inside'), (False, 'outside'), (None, 'unavailable')):
                    groups[f'{scale}_{name}'] = [e for e in side_events if e['learned_inside'][scale] is flag]
        cohorts[side] = {key: dict(outcomes=group_outcomes(group), context={
            factor: dict(sorted(Counter(event[factor] if event[factor] is not None else 'UNKNOWN' for event in group).items()))
            for factor in ('volume_tier', 'price_ema21_relation', 'trend_direction', 'range_regime')
        }) for key, group in groups.items()}
    evidence = [details for _, _, details in observed]
    result = dict(
        study_version=VERSION, symbol=SYMBOL, frequency=FREQUENCY.value, train_from=TRAIN_FROM,
        train_through=TRAIN_THROUGH, trading_days=days, cutoff=cutoff, events_count=len(events), horizons=HORIZONS,
        candidate_rule=dict(fraction='0.25', quantile_method='nearest_rank', inclusive=True,
                            min_eligible=MIN_SCALE_SAMPLES, min_side=MIN_SIDE_SAMPLES, min_inside_side=MIN_INSIDE_SIDE,
                            min_for_group_description=MIN_LABELS, labels_used=False),
        factor_versions=dict(macd=subing_macd.VERSION, trend_atr14=subing_trend.VERSION, volume=subing_volume.VERSION,
                             price=subing_price.VERSION, range=subing_range.VERSION, range_profile=RANGE_PROFILE),
        segments=evidence, input_hash=payload_hash(evidence), events_hash=payload_hash(events),
        candidates=candidates, distributions=distributions, cohorts=cohorts,
    )
    return result, events


def encode(value, *, indent=None):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent,
                      default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else str(v))


def main():
    from sqlalchemy import create_engine
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ResearchInputError('TRAINING_OUTPUT_ALREADY_EXISTS')
        code_hashes = code_identity()
        settings, _ = load_private_readonly_settings(Path.home()/'Library/Application Support/GuiyiQuant/project.env')
        engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
        try:
            with Session(engine, autoflush=False) as session, readonly_transaction(session, timeout_seconds=900):
                root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
                segments, days, cutoff = load_segments(MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root)))
        finally:
            engine.dispose()
        result, events = study(segments, days, cutoff)
        if code_hashes != code_identity():
            raise ResearchInputError('TRAINING_CODE_CHANGED')
        result['code_hashes'] = code_hashes
        args.output.mkdir(parents=True, exist_ok=False)
        with (args.output/'events.jsonl').open('x') as stream:
            for event in events:
                stream.write(encode(event)+'\n')
        (args.output/'summary.json').write_text(encode(result, indent=2)+'\n')
        print(encode(dict(status='TRAINING_COMPLETE', n_events=len(events), candidates=result['candidates'],
                          input_hash=result['input_hash'], events_hash=result['events_hash'])))
    except Exception as exc:
        diagnostic = safe_diagnostic(exc, product=SYMBOL, stage='zero_axis_training')
        if isinstance(exc, SQLAlchemyError):
            diagnostic['code'] = 'LOCAL_DATABASE_UNAVAILABLE'
        print(encode(dict(status='TRAINING_FAILED', **diagnostic)))
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()
