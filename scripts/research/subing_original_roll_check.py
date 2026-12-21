"""Read-only recheck of the 2023 SuBing Original shared-account rollover inputs."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from pathlib import Path
from subprocess import check_output

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.actual_dominant_research import (
    ActualDominantResearchSegmentIdentityError,
    ActualDominantResearchSegmentLoader,
)
from app.market_data.catalog import MarketCatalog
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.market_data_service import MarketDataService
from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash, validate_series
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research.subing_original_account_witness import archive_days
from scripts.research.subing_phase2_coverage import DATA_ERRORS, ROOT, diagnostic


YEAR = (date(2023, 1, 1), date(2023, 12, 31))
OUT = ROOT / 'output'
ARCHIVE = OUT / 'newow-full-execution-inputs-20261202'
COVERAGE = OUT / 'subing-phase2-first-batch/coverage-2023-final.json'
INVENTORY = OUT / 'subing-phase2-first-batch/execution-inventory-2023-final.json'
WITNESS = OUT / 'subing-original-account/version3/witness.json'
RECONCILIATION = OUT / 'subing-phase2-s05-shared-2023/reconciliation-check.json'
PINNED = {
    COVERAGE: '8c078d991ad6d17280b92ac001aafef9543f5235b8e6aae6f160c18a0061dc33',
    INVENTORY: '56c793f2038dd5468ad8894ab16dac4c1147126e012875c699b6c3cb95c84cde',
    WITNESS: '0fbaecc4dc0b848fcd773498094f99410d3e7cecff6064e2d8e9e0d21dd53afa',
    RECONCILIATION: 'b01a069dd2bab08237648c2688842881387170bf2a601a71258477c3388b99b2',
}


@dataclass(frozen=True)
class Roll:
    product: str
    day: date
    previous_day: date
    old: str
    new: str
    archived_old_status: str
    archived_old_diagnostic: dict | None
    archived_new_bar_sha256: str
    archived_first_minute: datetime


def checked_json(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'ROLL_ARCHIVE_HASH_MISMATCH {path.name}')
    return json.loads(raw)


def roll_scope(coverage):
    rolls = []
    if tuple(row['product'] for row in coverage['products']) != tuple(TRADING_PRODUCTS):
        raise ValueError('ROLL_PRODUCT_SCOPE')
    for row in coverage['products']:
        if (row['since'], row['through']) != tuple(map(str, YEAR)) or row['mapping_status'] != 'VERIFIED':
            raise ValueError('ROLL_WINDOW_SCOPE')
        segments = row['frequencies']['1m']
        for prior, new, old in zip(segments[:-1], segments[1:], row['outgoing_leg_minutes'], strict=True):
            switch = new['selected_since']
            if (
                old['contract'] != prior['contract'] or old['selected_since'] != switch
                or old['selected_through'] != switch or old['trading_day_count'] != 1
                or prior['selected_through'] >= switch or new['market_status'] != 'VERIFIED'
            ):
                raise ValueError('ROLL_ARCHIVE_OWNER_MISMATCH')
            rolls.append(Roll(
                row['product'], date.fromisoformat(switch), date.fromisoformat(prior['selected_through']),
                old['contract'], new['contract'], old['market_status'], old.get('market_diagnostic'),
                new['price_bars_sha256'], datetime.fromisoformat(new['first_expected']),
            ))
    if len(rolls) != 46 or sum(r.archived_old_status == 'VERIFIED' for r in rolls) != 6:
        raise ValueError('ROLL_ARCHIVE_ROW_COUNT')
    return sorted(rolls, key=lambda r: (r.day, r.product))


def assess_minutes(market, product, contract, day, cutoff):
    detail = {}
    try:
        expected = market.expected_contract_replay_endpoints(
            symbol=product, contract=contract, frequency=BarFrequency.M1, trading_day=day, cutoff=cutoff, since=day,
        )
        if not expected or {trading_day for _, trading_day in expected} != {day}:
            raise ResearchInputError('ROLL_SESSION_ENDPOINT_AUTHORITY_UNPROVEN')
        detail.update(expected_count=len(expected), first=expected[0][0], last=expected[-1][0],
                      expected_endpoints_sha256=payload_hash(expected))
        result = market.query_contract_trading_days(ContractTradingDayQuery(product, contract, BarFrequency.M1, day, day))
        if result.requested_trading_day_window != (day, day):
            raise ResearchInputError('ROLL_PHYSICAL_WINDOW_MISMATCH')
        validate_series(result, product=product, contract=contract, frequency=BarFrequency.M1, expected=expected)
    except DATA_ERRORS as exc:
        return dict(detail, status='DATA_INSUFFICIENT', diagnostic=diagnostic(exc))
    return dict(
        detail, status='VERIFIED', actual_count=len(result.bars),
        zero_volume_bars=sum(bar.volume == 0 for bar in result.bars),
        source_sha256=payload_hash((result.request_identity, tuple(b.as_record() for b in result.bars))),
    )


def current_market(market, rolls, eligible):
    owners = {}
    loader = ActualDominantResearchSegmentLoader(market)
    for product in sorted({r.product for r in rolls}):
        try:
            segments = loader.owner_segments(symbol=product, since=eligible[product], through=YEAR[1])
            owners[product] = segments, None
        except ActualDominantResearchSegmentIdentityError:
            owners[product] = (), {'code': 'RANK1_IDENTITY_INVALID'}
        except DATA_ERRORS as exc:
            owners[product] = (), diagnostic(exc)

    for roll in rolls:
        segments, mapping_error = owners[roll.product]
        previous = next((s for s in segments if s.start_trading_day <= roll.previous_day <= s.end_trading_day), None)
        current = next((s for s in segments if s.start_trading_day <= roll.day <= s.end_trading_day), None)
        if previous and current and (
            previous.contract, previous.end_trading_day, current.contract, current.start_trading_day
        ) == (roll.old, roll.previous_day, roll.new, roll.day):
            mapping = {'status': 'VERIFIED', 'previous_rank1': asdict(previous), 'current_rank1': asdict(current)}
        else:
            mapping = {
                'status': 'DATA_INSUFFICIENT' if mapping_error else 'ARCHIVE_CURRENT_RANK1_MISMATCH',
                'diagnostic': mapping_error, 'previous_rank1': asdict(previous) if previous else None,
                'current_rank1': asdict(current) if current else None,
            }
        try:
            windows = market.session_windows(symbol=roll.product, trading_day=roll.day)
            if not windows:
                raise ResearchInputError('ROLL_SESSION_WINDOWS_UNPROVEN')
        except DATA_ERRORS as exc:
            sessions = {'status': 'DATA_INSUFFICIENT', 'diagnostic': diagnostic(exc)}
            old = new = {'status': 'NOT_CHECKED', 'reason': 'SESSION_AUTHORITY_UNVERIFIED'}
        else:
            endpoints = tuple((w.start, w.end) for w in windows)
            sessions = {'status': 'VERIFIED', 'windows': endpoints, 'sha256': payload_hash(endpoints)}
            cutoff = max(end for _, end in endpoints)
            old = assess_minutes(market, roll.product, roll.old, roll.day, cutoff)
            new = assess_minutes(market, roll.product, roll.new, roll.day, cutoff)
        yield (roll.product, roll.day), {
            'rank1_mapping': mapping, 'sessions': sessions, 'old_1m': old, 'new_1m': new,
        }
        market.release_decoded_read_caches()


def read_current(rolls, eligible):
    try:
        settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
        root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
        url = normalize_database_url(settings['DATABASE_URL'])
    except (OSError, KeyError, ValueError):
        return {}, {'status': 'UNVERIFIED', 'reason': 'CATALOG_READONLY_SETTINGS_UNAVAILABLE'}
    engine = create_engine(url, connect_args={'connect_timeout': 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=120):
            schema = db.scalar(text('SELECT version_num FROM alembic_version'))
            coverage = DatabaseCoverageSource(db, ROOT / 'data/universe/product_window_starts.csv', reuse_session_windows=True)
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = coverage
            return dict(current_market(market, rolls, eligible)), dict(status='READ', schema=schema)
    except OperationalError as exc:
        underlying = str(exc.orig).lower()
        reason = 'CATALOG_CONNECTION_NOT_PERMITTED' if 'operation not permitted' in underlying else 'CATALOG_READ_UNAVAILABLE'
        return {}, {'status': 'UNVERIFIED', 'reason': reason}
    finally:
        engine.dispose()


def holding_before(fills, cutoff):
    """Read quantities strictly before the first minute of the incoming trading day."""
    positions = {}
    for fill in fills:
        at = datetime.fromisoformat(fill['fill_at'])
        if at >= cutoff:
            break
        key = fill['product'], fill['contract'], fill['position_id']
        action, quantity = fill['action'], fill['quantity']
        if type(quantity) is not int or quantity < 1:
            raise ValueError('ROLL_FILL_QUANTITY')
        if action == 'OPEN' and key not in positions:
            positions[key] = (quantity, fill['id'])
        elif action in ('REDUCE', 'CLEAR') and key in positions and quantity <= positions[key][0]:
            prior, opening_fill = positions[key]
            if quantity == prior:
                del positions[key]
            else:
                positions[key] = (prior - quantity, opening_fill)
        else:
            raise ValueError('ROLL_FILL_CHAIN_INVALID')
    return positions


def shared_impacts(rolls, manifest):
    impacts = {
        (r.product, r.day): {
            'cutoff_exclusive': r.archived_first_minute,
            'reached': 0, 'not_reached': 0, 'old_position_witnesses': [], 'stopped_on_old_leg': [],
        }
        for r in rolls
    }
    if len(manifest['runs_verified']) != manifest['runs'] or manifest['runs'] != 95:
        raise ValueError('ROLL_SHARED_HISTORY_SCOPE')
    for name, proof in sorted(manifest['runs_verified'].items()):
        if Path(name).name != name:
            raise ValueError('ROLL_SHARED_HISTORY_PATH')
        run = checked_json(RECONCILIATION.parent / name, proof['sha256'])
        fills = run['fills']
        times = [datetime.fromisoformat(fill['fill_at']) for fill in fills]
        if any(at.utcoffset() is None for at in times) or times != sorted(times):
            raise ValueError('ROLL_SHARED_FILL_TIME_ORDER')
        last = datetime.fromisoformat(run['last_seen_at']) if run['last_seen_at'] else None
        interruption = run['interruption']
        for roll in rolls:
            item = impacts[roll.product, roll.day]
            at = roll.archived_first_minute
            if last is None or last < at:
                item['not_reached'] += 1
                continue
            item['reached'] += 1
            for (product, contract, position), (qty, fill_id) in holding_before(fills, at).items():
                if (product, contract) != (roll.product, roll.old):
                    continue
                item['old_position_witnesses'].append(
                    {'run': name, 'position': position, 'quantity': qty, 'opening_fill_id': fill_id},
                )
            if interruption and (
                interruption['reason'], interruption['product'], datetime.fromisoformat(interruption['at'])
            ) == ('OUTGOING_PHYSICAL_1M_UNAVAILABLE', roll.product, at):
                if not any(witness['run'] == name for witness in item['old_position_witnesses']):
                    raise ValueError('ROLL_SHARED_STOP_WITHOUT_POSITION')
                pending = [order['id'] for order in run['pending'] if order['contract'] == roll.old]
                item['stopped_on_old_leg'].append({'run': name, 'pending_exit_ids': pending})
    return impacts


def execution_view(terms, key, issues):
    known = terms.get(key)
    if known is None:
        return {'status': 'UNVERIFIED', 'inventory_issues': issues, 'known_before_historical_decision': 'UNVERIFIED'}
    facts, minimum, maximum = known
    return {
        'status': 'ARCHIVED_DATED_TERMS' if maximum is not None else 'ARCHIVED_MAX_ORDER_UNKNOWN',
        'facts': asdict(facts), 'minimum_quantity': minimum, 'maximum_quantity': maximum,
        'inventory_issues': issues, 'known_before_historical_decision': 'UNVERIFIED',
    }


def report(*, offline=False):
    sources = {path: checked_json(path, digest) for path, digest in PINNED.items()}
    coverage, inventory = sources[COVERAGE], sources[INVENTORY]
    rolls = roll_scope(coverage)
    notices = {
        (f['contract'], f['day'], f['leg']): f['issues'] for row in inventory['products'] for f in row['findings']
    }
    eligible = {r['product']: date.fromisoformat(r['eligible_since']) for r in coverage['products']}
    wanted = {(r.old, r.day) for r in rolls}
    owners, terms, archive_hashes = archive_days(ARCHIVE, TRADING_PRODUCTS, {r.day for r in rolls}, outgoing=wanted)
    if any(inventory['source_hashes'].get(name) != digest for name, digest in archive_hashes.items()):
        raise ValueError('ROLL_EXECUTION_ARCHIVE_DRIFT')
    impacts = shared_impacts(rolls, sources[RECONCILIATION])
    witnessed = {}
    original = next(r for r in sources[WITNESS]['rollover'] if r['days'] == ['2023-04-13', '2023-04-14'])
    for run in original['runs']:
        old_fills = [f for f in run['fills'] if f['contract'] == 'JM2305']
        witnessed.setdefault(('jm', date(2023, 4, 14)), []).append({
            'run': run['run_id'], 'old_fills': old_fills, 'pending_exits': run['pending_exits'],
            'scope': 'ORIGINAL_SIMULATED_ACCOUNT_EXPLICIT_REQUEST',
        })
    current, catalog = ({}, {'status': 'UNVERIFIED', 'reason': 'OFFLINE_REQUESTED'}) if offline else read_current(rolls, eligible)
    unverified = {
        field: {'status': 'UNVERIFIED', 'reason': catalog.get('reason')}
        for field in ('rank1_mapping', 'sessions', 'old_1m', 'new_1m')
    }
    rows = []
    for roll in rolls:
        product, day = roll.product, roll.day
        if owners.get((product, day)) != roll.new:
            raise ValueError('ROLL_EXECUTION_ARCHIVE_RANK1_DRIFT')
        observed = current[product, day] if catalog['status'] == 'READ' else unverified
        current_first = observed['new_1m'].get('first')
        rows.append({
            **asdict(roll), **observed,
            'archive_current_first_minute_match': (
                current_first == roll.archived_first_minute if current_first is not None else None
            ),
            'old_execution': execution_view(terms, (roll.old, day), notices.get((roll.old, str(day), 'outgoing'), [])),
            'new_execution': execution_view(terms, (roll.new, day), notices.get((roll.new, str(day), 'rank1'), [])),
            's05_simulation': impacts[product, day], 'original_account_witness': witnessed.get((product, day), []),
            'autonomous_original_position': 'UNKNOWN_NO_AUTONOMOUS_2023_LEDGER',
            'broker_position': 'UNKNOWN_NO_BROKER_LEDGER_EVIDENCE',
        })
    historic_gaps = [row for row in rows if row['archived_old_status'] != 'VERIFIED']
    return {
        'mode': 'ORIGINAL_2023_ROLL_READ_ONLY', 'window': YEAR,
        'products': TRADING_PRODUCTS, 'catalog': catalog,
        'sources': {str(path.relative_to(ROOT)): digest for path, digest in PINNED.items()},
        'execution_source_hashes': archive_hashes,
        'summary': {
            'roll_days': len(rows),
            'historic_old_1m_gaps': len(historic_gaps),
            'historic_gaps_current_status': Counter(row['old_1m']['status'] for row in historic_gaps),
            'old_1m_marked_missing': sum(
                row['old_1m'].get('diagnostic', {}).get('code') == 'DATASET_OR_PARTITION_MISSING' for row in rows
            ),
            'old_1m': Counter(row['old_1m']['status'] for row in rows),
            'new_1m': Counter(row['new_1m']['status'] for row in rows),
            'rank1_mapping': Counter(row['rank1_mapping']['status'] for row in rows),
            'sessions': Counter(row['sessions']['status'] for row in rows),
            'old_unknown_maximum': sum(row['old_execution'].get('maximum_quantity') is None for row in rows),
            'new_unknown_maximum': sum(row['new_execution'].get('maximum_quantity') is None for row in rows),
            'roll_days_with_s05_held_old': sum(bool(row['s05_simulation']['old_position_witnesses']) for row in rows),
            'roll_days_with_s05_stop': sum(bool(row['s05_simulation']['stopped_on_old_leg']) for row in rows),
            's05_stopped_paths': sum(len(row['s05_simulation']['stopped_on_old_leg']) for row in rows),
        },
        'rows': rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Provide a new output file')
    result = report(offline=args.offline)
    result.update(
        checked_at=datetime.now(UTC), audit_script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        source_commit=check_output(('git', '-c', 'core.fsmonitor=false', 'rev-parse', 'HEAD'), cwd=ROOT, text=True).strip(),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(_wire(result), stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps(_wire({'catalog': result['catalog'], 'summary': result['summary']}), ensure_ascii=False))


if __name__ == '__main__':
    main()
