"""Read-only first-fold SuBing tapes and training parameters."""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.actual_dominant_research import ActualDominantResearchSegmentIdentityError, ActualDominantResearchSegmentLoader
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind
from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS, TRADING_SCOPE_VERSION
from scripts.research import subing_phase2_signals as signals
from scripts.research.subing_jm_zero_axis import (MIN_INSIDE_SIDE, MIN_SCALE_SAMPLES, MIN_SIDE_SAMPLES, RANGE_PROFILE,
                                                  code_identity as first_fold_dependencies)
from scripts.research.subing_phase2_coverage import DATA_ERRORS, ROOT, diagnostic, read_range


TRAIN = date(2023, 1, 1), date(2023, 12, 31)
HISTORY = date(2024, 1, 1), date(2024, 3, 31)


@dataclass(frozen=True, slots=True)
class Tape:
    product: str
    window: tuple[date, date]
    frames: tuple[signals.FactorFrame, ...]
    evidence: tuple[dict, ...]


def _assert_partition_boundary(market, *, product, contract, frequency, calendar_through, cutoff):
    # The MDS can decode a complete registered monthly file. Guard its physical
    # envelope before either fingerprinting bytes or querying that partition.
    key = DatasetKey(DatasetKind.CONTRACT, product, contract, frequency)
    parts = market.catalog.partitions_before(key, cutoff+timedelta(microseconds=1))
    last_month = calendar_through.year, calendar_through.month
    if any((part.year, part.month) > last_month or not (part.source_coverage_end or part.coverage_end)
           or (part.coverage_end is not None and part.coverage_end > cutoff)
           or (part.source_coverage_end is not None and part.source_coverage_end > cutoff) for part in parts):
        raise ResearchInputError('SIGNAL_PARTITION_TOUCHES_LATER_WINDOW', diagnostic={'contract': contract})


def _read_block(market, *, product, owner, days, frequency, window_cutoff, window_through):
    contract, start, end = owner.contract, days[0], days[-1]
    cutoff = max(w.end for w in market.session_windows(symbol=product, trading_day=end))
    _assert_partition_boundary(market, product=product, contract=contract, frequency=frequency,
                               calendar_through=window_through, cutoff=window_cutoff)
    proof = market.contract_source_evidence(symbol=product, contract=contract, frequency=frequency, before=cutoff)
    expected = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=frequency,
                                                         trading_day=end, cutoff=cutoff)
    if not expected or tuple(dict.fromkeys(day for _, day in expected if day >= start)) != days:
        raise ResearchInputError('SIGNAL_ENDPOINTS_UNPROVEN')
    bars, quality = read_range(market, product, contract, frequency, expected[0][1], end, cutoff, expected)
    invalid_prices = tuple(bar for bar in bars if bar.low <= 0 or bar.open <= 0)
    breaks = tuple(sorted((*((item.bar_end, item.trading_day) for item in quality),
                           *((bar.bar_end, bar.trading_day) for bar in invalid_prices))))
    if any(day >= start for _, day in breaks):
        raise ResearchInputError('OWNED_SIGNAL_PRICE_QUALITY_BREAK')
    valid_bars = tuple(bar for bar in bars if bar.low > 0 and bar.open > 0)
    if tuple(dict.fromkeys(bar.trading_day for bar in valid_bars if bar.trading_day >= start)) != days:
        raise ResearchInputError('SIGNAL_RANK1_COVERAGE_CONFLICT')
    segment_id = f'{product}:{contract}:{owner.start_trading_day}'
    source = signals.SourceBlock(product, contract, frequency.value, segment_id, start, end,
                                 valid_bars, tuple(at for at, _ in breaks))
    frames = signals.observe_segment(source)
    warmup = [frame for frame in frames if not frame.owned]
    owned = [frame for frame in frames if frame.owned]
    evidence = dict(segment_id=segment_id, contract=contract, frequency=frequency.value, since=start, through=end,
                    status='VERIFIED', cutoff=cutoff, partition_hash=payload_hash(proof),
                    full_bar_hash=payload_hash([bar.as_record() for bar in bars]), breaks=breaks,
                    warmup_bars=len(warmup), warmup_first=warmup[0].bar_end if warmup else None,
                    warmup_last=warmup[-1].bar_end if warmup else None, owned_bars=len(owned),
                    owned_first=owned[0].bar_end, owned_last=owned[-1].bar_end)
    return frames, evidence


def _tape(market, product, window) -> Tape:
    since, through = window
    if product not in TRADING_PRODUCTS or window not in (TRAIN, HISTORY):
        raise ResearchInputError('SIGNAL_STUDY_SCOPE_UNREGISTERED')
    coverage = market.replay_coverage or DatabaseCoverageSource(market.catalog.session,
                                                               ROOT/'data/universe/product_window_starts.csv')
    listed = coverage.exchange_listing_start(product) or coverage.provider_start(product)
    start = max(since, listed)
    loader = ActualDominantResearchSegmentLoader(market)
    owners = loader.owner_segments(symbol=product, since=start, through=through)
    trading_days = tuple(day for day, is_open in market.catalog.calendar_days(product, start, through) if is_open)
    if not trading_days:
        raise ResearchInputError('SIGNAL_TRADING_DAYS_UNAVAILABLE')
    window_cutoff = max(w.end for w in market.session_windows(symbol=product, trading_day=trading_days[-1]))
    if window_cutoff >= datetime.now(UTC):
        raise ResearchInputError('SIGNAL_TRAINING_WINDOW_UNCOMPLETED')
    all_frames, provenance = [], []
    for owner in owners:
        days = tuple(day for day in trading_days if owner.start_trading_day <= day <= owner.end_trading_day)
        if not days:
            raise ResearchInputError('SIGNAL_RANK1_WINDOW_EMPTY')
        for frequency in map(BarFrequency, signals.FREQUENCIES):
            try:
                frames, evidence = _read_block(market, product=product, owner=owner, days=days,
                                                frequency=frequency, window_cutoff=window_cutoff, window_through=through)
                all_frames.extend(frames)
            except DATA_ERRORS as exc:
                evidence = dict(segment_id=f'{product}:{owner.contract}:{owner.start_trading_day}',
                                contract=owner.contract, frequency=frequency.value, since=days[0], through=days[-1],
                                status='DATA_INSUFFICIENT', diagnostic=diagnostic(exc))
            provenance.append(evidence)
    for item in provenance:
        if item['status'] == 'VERIFIED':
            current = market.contract_source_evidence(symbol=product, contract=item['contract'],
                                                       frequency=BarFrequency(item['frequency']), before=item['cutoff'])
            if payload_hash(current) != item['partition_hash']:
                raise ResearchInputError('SIGNAL_TRAINING_SOURCE_CHANGED')
    if owners != loader.owner_segments(symbol=product, since=start, through=through):
        raise ResearchInputError('SIGNAL_TRAINING_MAPPING_CHANGED')
    return Tape(product, window, tuple(all_frames), tuple(provenance))


def load_tape(market, product: str, *, history_freeze: Mapping | None = None) -> Tape:
    """Load training by default; historical signals require the pre-result freeze."""
    if history_freeze is None:
        return _tape(market, product, TRAIN)
    verify_history_freeze(history_freeze)
    return _tape(market, product, HISTORY)


def fit_tape(tape: Tape) -> dict[tuple[str, str], dict]:
    if tape.window != TRAIN:
        raise ValueError('FIT_ON_NONTRAINING_TAPE')
    return {
        (tape.product, frequency): signals.fit_thresholds(frames)
        for frequency in signals.FREQUENCIES
        if (frames := tuple(frame for frame in tape.frames if frame.frequency == frequency))
        and all(entry['status'] == 'VERIFIED' for entry in tape.evidence if entry['frequency'] == frequency)
    }


def candidate_identity() -> dict[str, str]:
    paths = [Path(__file__).resolve(), Path(signals.__file__).resolve(),
             ROOT/'scripts/research/subing_phase2_coverage.py',
             ROOT/'packages/quant-core/guiyi_quant/trading_universe.py']
    return {**first_fold_dependencies(), **{
        str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in paths
    }}


def threshold_cells(training: Mapping) -> dict[tuple[str, str], dict]:
    return {(item['product'], item['frequency']): item['thresholds'] for item in training['cells']}


def verify_history_freeze(freeze: Mapping) -> None:
    body = {key: value for key, value in freeze.items() if key != 'freeze_hash'}
    training = freeze.get('training', {})
    training_body = {key: value for key, value in training.items() if key != 'training_hash'}
    if (freeze.get('freeze_hash') != payload_hash(body)
            or training.get('training_hash') != payload_hash(training_body)
            or training.get('study_version') != signals.VERSION
            or training.get('candidate_code') != candidate_identity()
            or tuple(map(str, training.get('window', ()))) != tuple(map(str, TRAIN))
            or tuple(map(str, freeze.get('historical_window', ()))) != tuple(map(str, HISTORY))
            or set(threshold_cells(training)) != {(product, freq) for product in TRADING_PRODUCTS for freq in signals.FREQUENCIES}
            or not all(freeze.get(key) for key in ('comparison_policy', 'execution_code', 'evaluation_code'))):
        raise ResearchInputError('HISTORICAL_SIGNAL_FREEZE_INVALID')


def summarize_events(tape, events, thresholds):
    for frequency in signals.FREQUENCIES:
        frames = [frame for frame in tape.frames if frame.owned and frame.frequency == frequency]
        selected = [event for event in events if event.frequency == frequency]
        availability = {side: {variant: dict(sorted(Counter(
            event.decisions[variant].status for event in selected if event.side == side
        ).items())) for variant in signals.VARIANTS} for side in ('LONG', 'SHORT')}
        yield dict(product=tape.product, frequency=frequency, owned_bars=len(frames),
                   macd_bars=dict(sorted(Counter(frame.cross for frame in frames).items())),
                   data_status='VERIFIED' if (tape.product, frequency) in thresholds else 'DATA_INSUFFICIENT',
                   thresholds=thresholds.get((tape.product, frequency), {}), event_availability=availability)


def run_training(output: Path) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    inputs = candidate_identity()
    settings, _ = load_private_readonly_settings(Path.home()/'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    output.mkdir(parents=True, exist_ok=False)
    cells, evidence, event_hashes = [], {}, {}
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=900):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT/'data/universe/product_window_starts.csv',
                                                          reuse_session_windows=True)
            for product in TRADING_PRODUCTS:
                try:
                    tape = load_tape(market, product)
                except (*DATA_ERRORS, ActualDominantResearchSegmentIdentityError) as exc:
                    cells.extend(dict(product=product, frequency=frequency, data_status='DATA_INSUFFICIENT', thresholds={})
                                 for frequency in signals.FREQUENCIES)
                    evidence[product] = {'diagnostic': getattr(exc, 'code', 'RANK1_IDENTITY_INVALID')}
                    continue
                thresholds = fit_tape(tape)
                events = signals.classify_events(tape.frames, thresholds)
                cells.extend(summarize_events(tape, events, thresholds))
                evidence[product] = tape.evidence
                rows = [asdict(event) for event in events]
                event_hashes[product] = payload_hash(rows)
                with gzip.open(output/f'{product}-training-events.jsonl.gz', 'xt', encoding='utf-8') as stream:
                    for row in rows:
                        stream.write(json.dumps(_wire(row), ensure_ascii=False, allow_nan=False)+'\n')
                print(product, len(events), flush=True)
                market.release_decoded_read_caches()
    finally:
        engine.dispose()
    if inputs != candidate_identity():
        raise ResearchInputError('SIGNAL_TRAINING_CODE_CHANGED')
    result = dict(study_version=signals.VERSION, window=TRAIN, scope=TRADING_SCOPE_VERSION, candidate_code=inputs,
                  training_source=evidence, event_hashes=event_hashes, cells=cells,
                  fit_rule=dict(q25='nearest_rank', min_scale=MIN_SCALE_SAMPLES, min_side=MIN_SIDE_SAMPLES,
                                min_inside_side=MIN_INSIDE_SIDE, range_profile=RANGE_PROFILE))
    result['training_hash'] = payload_hash(result)
    with (output/'training.json').open('x', encoding='utf-8') as stream:
        json.dump(_wire(result), stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write('\n')
    print('TRAINING_COMPLETE', result['training_hash'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        run_training(args.output)
    except Exception as exc:
        print('SIGNAL_TRAINING_FAILED', type(exc).__name__, getattr(exc, 'code', ''), flush=True)
        raise SystemExit(2) from None
