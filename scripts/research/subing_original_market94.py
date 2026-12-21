"""Read completed JM physical market inputs for the clocked Original route."""

from datetime import UTC, date, datetime
from itertools import pairwise
from json import loads
from zoneinfo import ZoneInfo

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry28 import _CONTRACTS
from scripts.research import subing_adaptive_tapes50 as archives
from scripts.research import subing_adaptive_universe47 as universe
from scripts.research.subing_adaptive_management47 import PhysicalEvidence


PRODUCT = 'jm'
FREQUENCIES = universe.FREQUENCIES
HISTORICAL = date(2026, 3, 16), date(2026, 3, 31)
FORWARD = date(2026, 12, 15), date(2026, 12, 31)
FOLD = 9
FOLD_PIN = '691d95763455376454702c58b96516365ca7d34825dbff805d9b670aefbd1547'
POLICY = 'subing_original94_canonical_physical_v1'
CHINA = ZoneInfo('Asia/Shanghai')


class MissingMarketEvidence(ValueError):
    """The declared physical market interval cannot be built."""


def _check(condition, reason, contract=None, frequency=None):
    if not condition:
        details = ' '.join(str(value) for value in (reason, contract, frequency) if value is not None)
        raise MissingMarketEvidence(f'MARKET94_{details}')


def _ownership(rank1_by_day, allowed):
    days = tuple(rank1_by_day)
    _check(days and all(type(day) is date for day in days) and days == tuple(sorted(set(days))), 'DAY_ORDER')
    _check(any(first <= days[0] <= days[-1] <= last for first, last in allowed), 'WINDOW')
    entries = tuple((day, rank1_by_day[day]) for day in days)
    _check(all(isinstance(contract, str) and _CONTRACTS[PRODUCT].fullmatch(contract)
               for _, contract in entries), 'REAL_CONTRACT')
    contracts = {}
    for day, contract in entries:
        contracts.setdefault(contract, []).append(day)
    return days, {contract: tuple(owned) for contract, owned in contracts.items()}


def _crossings(rows, contract, frequency):
    result = []
    for previous, current in pairwise(rows):
        if current['phase'] != 'OWNED':
            continue
        _check(previous['epoch'] == current['epoch'] and
               datetime.fromisoformat(previous['confirmed_at']) < datetime.fromisoformat(current['bar_end'])
               and all(row['completed'] and row['quality'] == 'VERIFIED' and row['source']
                       and row['factor_ready'] for row in (previous, current)),
               'CROSS_PREFIX', contract, frequency)
        point = cross_point((float(previous['dif']), float(previous['dea'])),
                            float(current['dif']), float(current['dea']))
        if point.cross in ('GOLDEN', 'DEATH'):
            result.append(dict(
                product=PRODUCT, physical_contract=contract, frequency=frequency,
                direction='LONG' if point.cross == 'GOLDEN' else 'SHORT', height=str(point.height),
                **{key: current[key] for key in (
                    'trading_day', 'bar_end', 'confirmed_at', 'source', 'close', 'volume', 'ema', 'ema_slope')},
            ))
    return result


def _physical(contract, days, listed, four, source):
    cover = {}
    for frequency, stream in four.items():
        bars = stream['bars']
        owned = [row for row in bars if row['phase'] == 'OWNED']
        _check(owned and tuple(dict.fromkeys(row['trading_day'] for row in owned)) == tuple(map(str, days))
               and bars[0]['phase'] == 'LISTING_PREFIX', 'OWNED_OR_LISTING_PREFIX', contract, frequency)
        _check(all(row['completed'] is True and row['quality'] == 'VERIFIED' and row['source']
                   and datetime.fromisoformat(row['confirmed_at']) ==
                   datetime.fromisoformat(row['bar_end']) + universe.CLOCK for row in bars),
               'INCOMPLETE_BAR', contract, frequency)
        _check(all(row['factor_ready'] for row in owned),
               'INDICATOR_WARMUP', contract, frequency)
        cover[frequency] = dict(owned_status='VERIFIED')
    item = dict(schema=POLICY, product=PRODUCT, physical_contract=contract, listed_date=str(listed),
                owned_since=str(days[0]), owned_through=str(days[-1]),
                rank1_trading_days_sha256=payload_hash(days), market_source=source,
                confirmed_clock='OFFLINE_BAR_END_PLUS_1US', frequencies=four,
                crossings={frequency: _crossings(stream['bars'], contract, frequency)
                           for frequency, stream in four.items()})
    part = PhysicalEvidence.__new__(PhysicalEvidence)
    part._index(item, payload_hash(item), cover)
    return part


def _canonical_frequency(market, contract, owned, covered, listed, cutoff, frequency):
    kind = BarFrequency(frequency)
    try:
        expected = market.expected_contract_replay_endpoints(
            symbol=PRODUCT, contract=contract, frequency=kind, trading_day=owned[-1], cutoff=cutoff,
            since=listed,
        )
    except universe.phase2.DATA_ERRORS as error:
        raise MissingMarketEvidence(f'MARKET94_ENDPOINT_AUTHORITY {contract} {frequency} {error.code}') from None
    _check(expected and expected == tuple(sorted(set(expected)))
           and all(listed <= day <= owned[-1] and at <= cutoff for at, day in expected)
           and tuple(dict.fromkeys(day for _, day in expected if day >= owned[0])) == covered,
           'ENDPOINT_OWNERSHIP', contract, frequency)
    prices, quality, failure = universe._read_part(market, PRODUCT, contract, kind, expected, cutoff)
    _check(not failure, f'CANONICAL_READ {failure["code"]}' if failure else 'CANONICAL_READ', contract, frequency)
    _check(not quality and len(prices) == len(expected), 'SOURCE_QUALITY_OR_MISSING_BAR', contract, frequency)
    rows = list(universe.factor_rows(frequency, expected, prices, quality, first=owned[0]))
    owned_set = set(owned)
    for row in rows:
        if row['phase'] == 'OWNED' and row['trading_day'] not in owned_set:
            row['phase'] = 'RANK1_OTHER'
    return _wire(dict(status='VERIFIED', owned_status='VERIFIED', bars=rows,
                      raw_sha256=payload_hash([prices[key].as_record() for key in expected])))


def build(market, rank1_by_day) -> dict[str, PhysicalEvidence]:
    """Read Canonical physical bars and verify exact rank1 ownership intervals."""
    days, segments = _ownership(rank1_by_day, (HISTORICAL, FORWARD))
    now = datetime.now(UTC)
    _check(days[-1] <= now.astimezone(CHINA).date(), 'UNFINISHED_TRADING_DAY')
    try:
        calendar = market.calendar_day_facts(symbol=PRODUCT, since=days[0], through=days[-1])
    except universe.phase2.DATA_ERRORS as error:
        raise MissingMarketEvidence(f'MARKET94_CALENDAR {error.code}') from None
    _check(tuple(day for day, opened in calendar if opened) == days, 'CALENDAR_OWNERSHIP')
    result = {}
    for contract, owned in segments.items():
        try:
            fact = market.catalog.contract_fact(PRODUCT, contract)
            sessions = market.session_windows(symbol=PRODUCT, trading_day=owned[-1])
        except universe.phase2.DATA_ERRORS as error:
            raise MissingMarketEvidence(f'MARKET94_LIFECYCLE_OR_SESSION {contract} {error.code}') from None
        _check(fact.listed_date <= owned[0] <= owned[-1] < fact.expired_date and sessions,
               'LIFECYCLE_OR_SESSION', contract)
        # A listing prefix must never open the April blind window as a side effect.
        _check(owned[-1] < date(2026, 4, 1) or fact.listed_date > date(2026, 4, 30),
               'PROTECTED_APRIL_PREFIX', contract)
        cutoff = max(session.end for session in sessions)
        _check(cutoff + universe.CLOCK <= now, 'UNFINISHED_SESSION', contract)
        covered = tuple(day for day in days if owned[0] <= day <= owned[-1])
        four = {f: _canonical_frequency(market, contract, owned, covered, fact.listed_date, cutoff, f)
                for f in FREQUENCIES}
        result[contract] = _physical(contract, owned, fact.listed_date, four, 'CANONICAL_MDS')
    return result


def archived(rank1_by_day) -> dict[str, PhysicalEvidence]:
    """Read the pinned, already-opened batch 50 markets for the March rehearsal."""
    days, segments = _ownership(rank1_by_day, (HISTORICAL,))
    fold_folder = archives.OUTPUT / 'folds' / str(FOLD)
    receipt = loads((fold_folder / 'receipt.json').read_bytes())
    _check((receipt['fold'], receipt['sha256'], receipt['protocol']) == (FOLD, FOLD_PIN, archives.PLAN), 'ARCHIVE_PIN')
    fold = archives._read(fold_folder / f'{FOLD_PIN}.json', FOLD_PIN)
    _check(tuple(day for day in fold['test_days'] if str(days[0]) <= day <= str(days[-1])) == tuple(map(str, days)),
           'ARCHIVE_CALENDAR')
    result = {}
    for contract, owned in segments.items():
        members = [member for member in fold['members'] if member['physical_contract'] == contract
                   and member['first_owned'] <= str(owned[0]) <= str(owned[-1]) <= member['last_owned']]
        _check(len(members) == 1, 'ARCHIVE_OWNERSHIP', contract)
        member = members[0]
        folder = (archives.OUTPUT / member['receipt']).parent
        pin = member['sha256']
        original = archives._read(folder / f'{pin}.json', pin)
        _check((original['physical_contract'], original['product'], original['schema'], original['protocol'],
                original['source_walk46']) == (contract, PRODUCT, archives.SCHEMA, archives.PLAN, archives.walk.TAPE),
               'ARCHIVE_IDENTITY', contract)
        four = {}
        for f in FREQUENCIES:
            stream = original['frequencies'][f]
            _check(stream['status'] == 'VERIFIED', 'ARCHIVE_QUALITY', contract, f)
            bars = [dict(row, phase='LISTING_PREFIX' if row['trading_day'] < str(owned[0]) else 'OWNED')
                    for row in stream['bars'] if row['trading_day'] <= str(owned[-1])]
            four[f] = dict(status='VERIFIED', owned_status='VERIFIED', bars=bars)
        result[contract] = _physical(contract, owned, original['listed_date'], four,
                                     dict(mode='OFFLINE_ARCHIVE50', fold=FOLD_PIN, physical=pin))
    return result
