"""Bind exact Canonical 1m and archived execution terms for SuBing S05."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.research_inputs import ResearchInputError, payload_hash, validate_series
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionFacts, StrategyBar
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research.subing_phase2_coverage import DATA_ERRORS, ROOT, diagnostic
from scripts.research.subing_phase2_execution_inventory import document, known_constraints
from scripts.research.subing_phase2_replay import Minute, Terms
from scripts.research.subing_phase2_signal_study import HISTORY, TRAIN, _assert_partition_boundary

D = Decimal
SH_REVIEWED_BOUNDS = {
    'SH2405': 'e77993de5f93a501456bb5ddb7a2b8995a5b94b62e50333c291190432b74a783',
    'SH2409': 'fe74a3897acf21c8638729d388da23bda20845661055ee5a28d2737bfd98793a',
}


@dataclass(frozen=True, slots=True)
class Archive:
    terms: dict[tuple[str, date], Terms]
    owners: dict[tuple[str, date], str]
    source_hashes: dict[str, str]
    window: tuple[date, date]


@dataclass(frozen=True, slots=True)
class PreparedProduct:
    product: str
    rank1: tuple[Minute, ...]
    outgoing: tuple[Minute, ...]
    status: str
    evidence: tuple[dict, ...]
    owner_days: dict[date, str]
    schedule: dict[str, dict]


def _reviewed_sh_bounds(manifest, since, through):
    bounds = {}
    for contract, pinned in SH_REVIEWED_BOUNDS.items():
        stem = f'czce-{contract.lower()}-listing-through-20261202.json'
        path = ROOT / 'services/quant-api/app/backtest_center/inputs' / stem
        body = document(path, manifest)
        market_order = body['evidence']['czce_market_order_quantity']
        if manifest[stem] != pinned or market_order['order_type'] != 'MarketOrder' or market_order['contracts'] != [contract]:
            raise ResearchInputError('REVIEWED_ORDER_BOUNDS_CHANGED')
        lower, upper = int(market_order['minimum_per_order']), int(market_order['maximum_per_order'])
        effective, expiration = (date.fromisoformat(market_order[k])
                                 for k in ('effective_trading_date', 'valid_through_sample_trading_date'))
        for row in body['rows']:
            day = date.fromisoformat(row['trading_date'])
            if since <= day <= through and effective <= day <= expiration:
                if row['contract'] != contract or str(lower) != row['exchange_market_order_min_quantity'] or str(upper) != row['exchange_market_order_max_quantity']:
                    raise ResearchInputError('REVIEWED_ORDER_BOUNDS_CONFLICT')
                bounds[contract, day] = (lower, upper, pinned)
    return bounds


def load_archive(path: Path, products, since: date, through: date) -> Archive:
    if (since, through) not in (TRAIN, HISTORY) or not products or not set(products) <= set(TRADING_PRODUCTS):
        raise ResearchInputError('EXECUTION_STUDY_SCOPE_UNREGISTERED')
    manifest = {}
    scope = document(path / 'scope.json', manifest, digest_key=True)
    specs = document(path / 'rqdata-contract-specs.json', manifest, digest_key=True)['contracts']
    owners = {(p, day): contract for p, token, contract in scope['rank1']
              if p in products and since <= (day := date.fromisoformat(token)) <= through}
    physical = {c for c, value in scope['contracts'].items() if value['product'] in products}
    daily = {}
    for c, token, low, high, settlement, previous, close in document(path / 'native-daily-limits-settlement.json.gz', manifest):
        day = date.fromisoformat(str(token))
        if c in physical and since <= day <= through:
            if (c, day) in daily:
                raise ResearchInputError('EXECUTION_ARCHIVE_DUPLICATE_DAILY')
            daily[c, day] = tuple(D(str(n)) for n in (low, high, settlement, previous, close))
    bounds = _reviewed_sh_bounds(manifest, since, through) if 'sh' in products else {}
    terms = {}
    parts = document(path / 'trading-parameter-sources.json', manifest)
    if parts['failed_requests']:
        raise ResearchInputError('EXECUTION_ARCHIVE_PARTIAL')
    for part in parts['sources']:
        name = part['file']
        if Path(name).name != name:
            raise ResearchInputError('EXECUTION_ARCHIVE_INVALID_PATH')
        if name.split('-')[0] not in products:
            continue
        body = document(path / 'rqdata-trading-parameters' / name, manifest, digest_key=True)
        if part['compressed_sha256'] != manifest[name] or part['sha256'] != body['sha256'] or part['rows'] != len(body['rows']):
            raise ResearchInputError('EXECUTION_ARCHIVE_PARAMETER_INDEX_MISMATCH')
        for row in body['rows']:
            day, contract = date.fromisoformat(row['trading_day']), row['contract']
            key = contract, day
            if key not in daily or not known_constraints(row):
                continue
            if key in terms:
                raise ResearchInputError('EXECUTION_ARCHIVE_PARAMETER_DUPLICATE')
            low, high, settlement, previous, close = daily[key]
            if not low <= settlement <= high or not low <= close <= high or not low < previous < high:
                continue
            spec = specs.get(contract, {})
            if (not spec.get('catalog_identity_match') or spec.get('product') != name.split('-')[0]
                    or not spec['listed'] <= str(day) < spec['expired']):
                continue
            source_id = payload_hash((manifest[name], manifest['native-daily-limits-settlement.json.gz'], contract, day))
            money = row['commission_type'] == 'by_money'
            fees = [D(row[field]) for field in ('open_commission', 'close_commission', 'close_commission_today')]
            rate_fee_pairs = tuple(value for fee in fees for value in ((fee, D(0)) if money else (D(0), fee)))
            try:
                facts = ExecutionFacts(contract, day, D(spec['tick_size']), D(spec['multiplier']), previous,
                    D(row['long_margin_ratio']), D(row['short_margin_ratio']), high, low,
                    FeeSchedule(*rate_fee_pairs, source_id=source_id), source_id)
            except ValueError:
                continue
            lower = int(D(row['min_order_quantity']))
            upper = int(D(row['max_order_quantity'])) if row['max_order_quantity'] is not None else None
            order_source = source_id
            if key in bounds:
                extra_min, extra_max, proof = bounds[key]
                lower = max(lower, extra_min)
                upper = min(extra_max, upper) if upper is not None else extra_max
                order_source = payload_hash((source_id, proof))
            terms[key] = Terms(facts, settlement, lower, upper, order_source)
    return Archive(terms, owners, manifest, (since, through))


def _schedule(market, product, days):
    neighbors = [day for day, opened in market.catalog.calendar_days(
        product, days[0] - timedelta(days=14), days[-1] + timedelta(days=14),
    ) if opened]
    index = {day: i for i, day in enumerate(neighbors)}
    sessions = {day: market.session_windows(symbol=product, trading_day=day) for day in days}
    schedule = {}
    for day in days:
        pos = index[day]
        if not 0 < pos < len(neighbors) - 1:
            raise ResearchInputError('EXECUTION_CALENDAR_NEIGHBORS_MISSING')
        nxt = neighbors[pos + 1]
        nxt_windows = sessions.get(nxt) or market.session_windows(symbol=product, trading_day=nxt)
        schedule[str(day)] = dict(previous=str(neighbors[pos - 1]), first_open=sessions[day][0].start.isoformat(),
                                  day_end=sessions[day][-1].end.isoformat(), next_open=nxt_windows[0].start.isoformat())
    return sessions, schedule


def _minutes(market, archive, product, contract, days, sessions, fold_cutoff, through, *, rank1):
    frequency = BarFrequency.M1
    cutoff = sessions[days[-1]][-1].end
    _assert_partition_boundary(market, product=product, contract=contract, frequency=frequency,
                               calendar_through=through, cutoff=fold_cutoff)
    source = market.contract_source_evidence(symbol=product, contract=contract, frequency=frequency, before=cutoff)
    expected = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=frequency,
        trading_day=days[-1], cutoff=cutoff, since=days[0])
    if tuple(dict.fromkeys(day for _, day in expected)) != days:
        raise ResearchInputError('EXECUTION_TRADING_DAYS_CONFLICT')
    actual = market.query_contract_trading_days(ContractTradingDayQuery(product, contract, frequency, days[0], days[-1]))
    validate_series(actual, product=product, contract=contract, frequency=frequency, expected=expected)
    proof = payload_hash(source)
    rows = []
    conflicted = []
    for candle in actual.bars:
        day = candle.trading_day
        opening = next(window.start for window in sessions[day] if window.start < candle.bar_end <= window.end)
        bar = StrategyBar(product=product, physical_contract=contract, frequency='1m', bar_end=candle.bar_end,
                          trading_day=day, open=candle.open, high=candle.high, low=candle.low, close=candle.close,
                          volume=candle.volume, open_interest=candle.open_interest,
                          source_identity=f'{proof}:{candle.bar_end.isoformat()}', confirmed_at=candle.bar_end,
                          session_open_at=opening, session_close_at=sessions[day][-1].end)
        terms = archive.terms.get((contract, day))
        if terms is not None:
            f = terms.facts
            if (candle.low < f.limit_down or candle.high > f.limit_up or
                    any(p % f.tick_size for p in (candle.open, candle.high, candle.low, candle.close, terms.settlement))):
                conflicted.append(candle.bar_end)
                terms = None
        rows.append(Minute(bar, terms, rank1=rank1))
    evidence = dict(contract=contract, since=days[0], through=days[-1], rank1=rank1,
                    status='VERIFIED', source_sha256=proof, endpoint_count=len(rows),
                    bar_sha256=payload_hash([candle.as_record() for candle in actual.bars]),
                    price_fact_conflict_endpoints=conflicted,
                    execution_days_missing=[day for day in days if (contract, day) not in archive.terms],
                    order_upper_days_unproven=[day for day in days if (contract, day) in archive.terms
                        and archive.terms[contract, day].maximum_qty is None])
    return rows, evidence


def load_product_minutes(market, archive, product, since, through, *, include_outgoing=False):
    if (since, through) != archive.window:
        raise ResearchInputError('EXECUTION_WINDOW_MISMATCH')
    coverage = market.replay_coverage or DatabaseCoverageSource(market.catalog.session, ROOT/'data/universe/product_window_starts.csv')
    listed = coverage.exchange_listing_start(product) or coverage.provider_start(product)
    selected = max(since, listed)
    owners = ActualDominantResearchSegmentLoader(market).owner_segments(symbol=product, since=selected, through=through)
    days = tuple(day for day, opened in market.catalog.calendar_days(product, selected, through) if opened)
    sessions, schedule = _schedule(market, product, days)
    fold_cutoff = sessions[days[-1]][-1].end
    if fold_cutoff >= datetime.now(UTC):
        raise ResearchInputError('EXECUTION_WINDOW_NOT_COMPLETED')
    outgoing_specs = []
    days_by_owner = defaultdict(list)
    owner_days = {}
    for owner in owners:
        owned = tuple(day for day in days if owner.start_trading_day <= day <= owner.end_trading_day)
        if not owned or any(archive.owners.get((product, day)) != owner.contract for day in owned):
            raise ResearchInputError('EXECUTION_ARCHIVE_RANK1_MISMATCH')
        if days_by_owner:
            outgoing_specs.append((list(days_by_owner)[-1], (owned[0],)))
        if owner.contract in days_by_owner:
            raise ResearchInputError('EXECUTION_REPEATED_OWNER_UNSUPPORTED')
        days_by_owner[owner.contract] = owned
        owner_days.update((day, owner.contract) for day in owned)
    required = [(True, list(days_by_owner.items()))]
    if include_outgoing:
        required.append((False, outgoing_specs))
    provenance, rank1_rows, outgoing_rows = [], [], []
    for rank1, segments in required:
        for contract, trade_days in segments:
            try:
                minutes, evidence = _minutes(market, archive, product, contract, trade_days, sessions,
                                             fold_cutoff, through, rank1=rank1)
            except DATA_ERRORS as exc:
                evidence = dict(contract=contract, since=trade_days[0], through=trade_days[-1], rank1=rank1,
                                status='DATA_INSUFFICIENT', diagnostic=diagnostic(exc))
            else:
                (rank1_rows if rank1 else outgoing_rows).extend(minutes)
            provenance.append(evidence)
    status = ('VERIFIED' if all(p['status'] == 'VERIFIED' for p in provenance if p['rank1'])
              else 'RANK1_1M_DATA_INSUFFICIENT')
    return PreparedProduct(product, tuple(rank1_rows), tuple(outgoing_rows), status, tuple(provenance), owner_days, schedule)
