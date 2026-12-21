"""Read-only SuBing phase-two qualification without signals, labels or returns."""

import argparse
from collections import Counter
import csv
from dataclasses import asdict
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from pathlib import Path
from subprocess import check_output

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.actual_dominant_research import (
    ActualDominantResearchSegmentIdentityError,
    ActualDominantResearchSegmentLoader,
)
from app.market_data.catalog import CatalogError, MarketCatalog
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.errors import InfrastructureError
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash, validate_series
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant.trading_universe import TRADING_PRODUCTS, TRADING_SCOPE_VERSION


ROOT = Path(__file__).resolve().parents[2]
FREQUENCIES = (BarFrequency.M30, BarFrequency.H1, BarFrequency.D1)
# Counts needed before the first owned observation: EMA21 plus four later EMA
# values for the OLS window, and MACD12/26/9 plus the preceding cross point.
# The candidate's state-dependent structure still needs its own assessment.
MINIMUM_PREFIX = {BarFrequency.M30: 34, BarFrequency.H1: 24, BarFrequency.D1: 25}
DATA_ERRORS = (CatalogError, InfrastructureError, MarketDataError, ResearchInputError)


def diagnostic(exc):
    details = {'code': exc.code, 'reason': getattr(exc, 'reason', None)}
    context = getattr(exc, 'context', None) or getattr(exc, 'diagnostic', None) or {}
    for field in ('expected_count', 'actual_count', 'missing_count', 'first_missing_at',
                  'first_missing_day', 'first_missing_endpoint'):
        if field in context:
            details[field] = context[field]
    return details


def read_range(market, product, contract, frequency, first, last, cutoff, expected):
    if frequency is BarFrequency.D1:
        bars, breaks = market.query_contract_replay_quality_union(
            symbol=product, contract=contract, through=last, cutoff=cutoff, since=first,
        )
        return bars, breaks
    result = market.query_contract_trading_days(
        ContractTradingDayQuery(product, contract, frequency, first, last),
    )
    validate_series(result, product=product, contract=contract, frequency=frequency, expected=expected)
    return result.bars, ()


def coverage_for_owner(market, product, frequency, owner, days, cutoff):
    first, last = days[0], days[-1]
    contract = owner.contract
    result = dict(contract=contract, owner_since=owner.start_trading_day,
                  owner_through=owner.end_trading_day, selected_since=first,
                  selected_through=last, trading_day_count=len(days),
                  trading_days_sha256=payload_hash(days),
                  minimum_mechanical_prefix=MINIMUM_PREFIX.get(frequency))
    try:
        source = market.contract_source_evidence(
            symbol=product, contract=contract, frequency=frequency, before=cutoff,
        )
        result.update(source_sha256=payload_hash(source), source=source)
        expected = market.expected_contract_replay_endpoints(
            symbol=product, contract=contract, frequency=frequency,
            trading_day=last, cutoff=cutoff, since=first,
        )
        if not expected or set(days) != {day for _, day in expected}:
            raise ResearchInputError('OWNED_ENDPOINT_AUTHORITY_MISMATCH')
        result.update(expected=len(expected), first_expected=expected[0][0], last_expected=expected[-1][0])
        bars, breaks = read_range(market, product, contract, frequency, first, last, cutoff, expected)
        owned_prices = tuple(bar for bar in bars if bar.low > 0 and bar.open > 0)
        abnormal = tuple(bar.bar_end for bar in bars if bar.low <= 0 or bar.open <= 0)
        result.update(
            market_status='OWNED_QUALITY_BREAK' if breaks or abnormal else 'VERIFIED',
            price_bars=len(owned_prices), zero_volume_bars=sum(bar.volume == 0 for bar in owned_prices),
            price_bars_sha256=payload_hash([bar.as_record() for bar in owned_prices]),
            quality_breaks=[dict(record_type=type(item).__name__, bar_end=item.bar_end,
                                 trading_day=item.trading_day) for item in breaks],
            nonpositive_price_endpoints=abnormal,
        )
    except DATA_ERRORS as exc:
        result.update(market_status='DATA_INSUFFICIENT', market_diagnostic=diagnostic(exc))

    if frequency is BarFrequency.M1:
        return result
    try:
        opening = min(window.start for window in market.session_windows(symbol=product, trading_day=first))
        expected_prefix = market.expected_contract_replay_endpoints(
            symbol=product, contract=contract, frequency=frequency, trading_day=first, cutoff=opening,
        )
        result['expected_prefix_bars'] = len(expected_prefix)
        if not expected_prefix:
            result.update(warmup_status='WARMING', clean_prefix_bars=0)
            return result
        prefix_first, prefix_last = expected_prefix[0][1], expected_prefix[-1][1]
        prefix_cutoff = max(window.end for window in market.session_windows(symbol=product, trading_day=prefix_last))
        bars, breaks = read_range(market, product, contract, frequency, prefix_first, prefix_last,
                                  prefix_cutoff, expected_prefix)
        interruptions = sorted([item.bar_end for item in breaks] + [bar.bar_end for bar in bars if bar.low <= 0 or bar.open <= 0])
        clean = tuple(bar for bar in bars if not interruptions or bar.bar_end > interruptions[-1])
        result.update(
            warmup_status='WARMING' if len(clean) < MINIMUM_PREFIX[frequency] else (
                'MECHANICAL_MINIMUM_AFTER_QUALITY_BREAK' if interruptions else 'MECHANICAL_MINIMUM_MET'
            ),
            clean_prefix_bars=len(clean), prefix_first=prefix_first, prefix_last=prefix_last,
            clean_prefix_first=clean[0].bar_end if clean else None,
            clean_prefix_last=clean[-1].bar_end if clean else None,
            prefix_bars_sha256=payload_hash([bar.as_record() for bar in clean]),
            prefix_quality_breaks=interruptions,
        )
    except DATA_ERRORS as exc:
        result.update(warmup_status='PREFIX_DATA_INSUFFICIENT', warmup_diagnostic=diagnostic(exc))
    return result


def qualify_product(market, coverage, product, since, through, *, execution_minutes):
    listing = coverage.exchange_listing_start(product) or coverage.provider_start(product)
    result = dict(product=product, since=since, through=through, listing=listing)
    selected_since = max(since, listing)
    try:
        loader = ActualDominantResearchSegmentLoader(market)
        owners = loader.owner_segments(symbol=product, since=selected_since, through=through)
        calendar = market.catalog.calendar_days(product, selected_since, through)
    except DATA_ERRORS as exc:
        return dict(result, mapping_status='DATA_INSUFFICIENT', mapping_diagnostic=diagnostic(exc))
    except ActualDominantResearchSegmentIdentityError:
        return dict(result, mapping_status='DATA_INSUFFICIENT', mapping_diagnostic={'code': 'RANK1_IDENTITY_INVALID'})
    result.update(mapping_status='VERIFIED', eligible_since=selected_since,
                  owner_mapping_sha256=payload_hash([asdict(owner) for owner in owners]))
    frequencies = (*FREQUENCIES, BarFrequency.M1) if execution_minutes else FREQUENCIES
    result['frequencies'] = {frequency.value: [] for frequency in frequencies}
    for owner in owners:
        days = tuple(day for day, is_open in calendar if is_open and owner.start_trading_day <= day <= owner.end_trading_day)
        if not days:
            raise ValueError('RANK1_OWNER_HAS_NO_SELECTED_TRADING_DAY')
        try:
            cutoff = max(window.end for window in market.session_windows(symbol=product, trading_day=days[-1]))
        except DATA_ERRORS as exc:
            for frequency in frequencies:
                result['frequencies'][frequency.value].append(dict(
                    contract=owner.contract, selected_since=days[0], selected_through=days[-1],
                    trading_day_count=len(days), market_status='DATA_INSUFFICIENT', market_diagnostic=diagnostic(exc),
                ))
            continue
        if cutoff > datetime.now(UTC):
            raise ValueError('INCOMPLETE_OR_FUTURE_SESSION')
        for frequency in frequencies:
            result['frequencies'][frequency.value].append(coverage_for_owner(market, product, frequency, owner, days, cutoff))
    if execution_minutes:
        result['outgoing_leg_minutes'] = []
        for previous, next_owner in zip(owners, owners[1:]):
            switch_day = next_owner.start_trading_day
            cutoff = max(window.end for window in market.session_windows(symbol=product, trading_day=switch_day))
            result['outgoing_leg_minutes'].append(coverage_for_owner(
                market, product, BarFrequency.M1, previous, (switch_day,), cutoff,
            ))
    return result


def cells(products):
    for product_result in products:
        for frequency in FREQUENCIES:
            segments = product_result.get('frequencies', {}).get(frequency.value, [])
            market = Counter(segment['market_status'] for segment in segments)
            warmup = Counter(segment.get('warmup_status', 'UNVERIFIED') for segment in segments)
            executions = product_result.get('frequencies', {}).get('1m', [])
            yield dict(
                product=product_result['product'], frequency=frequency.value, since=product_result['since'],
                through=product_result['through'], eligible_since=product_result.get('eligible_since'),
                mapping_status=product_result['mapping_status'],
                market_status='VERIFIED' if segments and market == {'VERIFIED': len(segments)} else 'DATA_INSUFFICIENT',
                physical_segments=len(segments),
                expected_price_endpoints=sum(segment['expected'] for segment in segments) if segments and all('expected' in segment for segment in segments) else None,
                verified_price_bars=sum(segment.get('price_bars', 0) for segment in segments) if segments else None,
                quality_breaks=sum(len(segment.get('quality_breaks', ())) for segment in segments) if segments else None,
                known_zero_volume=sum(segment.get('zero_volume_bars', 0) for segment in segments) if segments else None,
                first_expected=min((segment.get('first_expected') for segment in segments if 'first_expected' in segment), default=None),
                last_expected=max((segment.get('last_expected') for segment in segments if 'last_expected' in segment), default=None),
                warmup=';'.join(f'{key}={value}' for key, value in sorted(warmup.items())),
                minute_status=('VERIFIED' if all(segment['market_status'] == 'VERIFIED' for segment in executions)
                               else 'DATA_INSUFFICIENT') if executions else 'NOT_CHECKED',
                source_sha256=payload_hash([segment.get('source_sha256') for segment in segments]) if segments else None,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--since', type=date.fromisoformat, required=True)
    parser.add_argument('--through', type=date.fromisoformat, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--execution-minutes', action='store_true')
    args = parser.parse_args()
    if args.since > args.through or args.through >= date.today() or args.output.exists() or args.output.with_suffix('.csv').exists():
        parser.error('Provide an elapsed exact window and new JSON/CSV paths')
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    revision = check_output(('git', 'rev-parse', 'HEAD'), cwd=ROOT, text=True).strip()
    report = dict(scope=TRADING_SCOPE_VERSION, source_commit=revision,
                  audit_script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                  created_at=datetime.now(UTC), products=[])
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=900):
            report['catalog_schema'] = db.scalar(text('SELECT version_num FROM alembic_version'))
            coverage = DatabaseCoverageSource(db, ROOT / 'data/universe/product_window_starts.csv', reuse_session_windows=True)
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = coverage
            for product in TRADING_PRODUCTS:
                report['products'].append(qualify_product(market, coverage, product, args.since, args.through,
                                                          execution_minutes=args.execution_minutes))
                market.release_decoded_read_caches()
                print(product, 'checked', flush=True)
    finally:
        engine.dispose()
    summaries = list(cells(report['products']))
    with args.output.open('x') as stream:
        json.dump(_wire(report), stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    with args.output.with_suffix('.csv').open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=summaries[0].keys())
        writer.writeheader()
        writer.writerows(_wire(summaries))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'QUALIFICATION_FAILED {type(exc).__name__} {getattr(exc, "code", "")}', flush=True)
        raise SystemExit(2) from None
