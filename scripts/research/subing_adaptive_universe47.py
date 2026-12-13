"""Build a local, restartable physical-contract causal tape for the batch 44 windows."""
from argparse import ArgumentParser
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.market_data.domain import BarFrequency, canonical_bar_source_sha256
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_ths import SubingThs15mKernel
from scripts.research import subing_adaptive_coverage44 as coverage
from scripts.research import subing_adaptive_learning41 as learning


ROOT = coverage.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-47/universe'
PLAN = '0035209f593d910813079ae7d375c65cd0d636b5289af4f5c43e4351d9a9bd6e'
SCHEMA = 'subing_adaptive_universe47_v1'
CLOCK = timedelta(microseconds=1)
FREQUENCIES = coverage.FREQUENCIES
UPPER = {'15m': '30m', '30m': '60m', '60m': '1d'}
PHASE = 'LISTING_PREFIX', 'OWNED'
D = Decimal
phase2 = coverage.phase2


def _require(condition, tag):
    if not condition:
        raise ValueError(f'UNIVERSE47_{tag}')


def check_plan(root=ROOT):
    raw = (root / 'docs/research/subing-adaptive-universe47.md').read_bytes()
    protocol, marker, _ = raw.partition('\n## 结果\n'.encode())
    _require(marker and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


def _date(value):
    return date.fromisoformat(value)


@contextmanager
def local_market():
    settings, _ = phase2.load_private_readonly_settings(Path.home() /
                                                       'Library/Application Support/GuiyiQuant/project.env')
    url = make_url(phase2.normalize_database_url(settings['DATABASE_URL']))
    _require(url.host in (None, 'localhost', '127.0.0.1', '::1') and
             'hostaddr' not in url.query and all(key != 'host' or str(value).startswith('/') for key, value in
                                                url.query.items()), 'LOCAL_CATALOG_REQUIRED')
    engine = phase2.create_engine(url, connect_args={'connect_timeout': 5})
    try:
        with phase2.Session(engine, autoflush=False) as db, phase2.readonly_transaction(db, timeout_seconds=300):
            market = phase2.MarketDataService(
                phase2.MarketCatalog(db, Path(settings['GUIYI_CANONICAL_DATA_ROOT'])),
                phase2.CanonicalMonthlyStore(Path(settings['GUIYI_CANONICAL_DATA_ROOT'])),
            )
            market.replay_coverage = phase2.DatabaseCoverageSource(
                db, ROOT / 'data/universe/product_window_starts.csv', reuse_session_windows=True,
            )
            yield market
    finally:
        engine.dispose()


def _read_part(market, product, contract, frequency, expected, cutoff):
    if not expected:
        return {}, {}, None
    dates = expected[0][1], expected[-1][1]
    try:
        bars, breaks = phase2.read_range(market, product, contract, frequency, *dates, cutoff, expected)
    except phase2.DATA_ERRORS as error:
        return {}, {}, phase2.diagnostic(error)
    available = {(bar.bar_end, bar.trading_day): bar for bar in bars}
    quality = {(item.bar_end, item.trading_day): type(item).__name__ for item in breaks}
    _require(len(available) == len(bars) and len(quality) == len(breaks) and
             (set(available) | set(quality)) <= set(expected), 'CANONICAL_ENDPOINT_IDENTITY')
    return available, quality, None


def factor_rows(frequency, expected, prices, quality, *, first):
    """Keep every expected endpoint, including interruptions that reset the indicator state."""
    kernel = SubingThs15mKernel(frequency=frequency)
    state = kernel.initial_state()
    epoch = 0
    previous = None
    for at, day in expected:
        bar = prices.get((at, day))
        row = dict(bar_end=at, confirmed_at=at+CLOCK, trading_day=day,
                   phase=PHASE[int(day >= first)], epoch=epoch, source=None, completed=bar is not None,
                   factor_ready=False, open=None, high=None, low=None, close=None, volume=None,
                   ema=None, dif=None, dea=None, macd=None, ema_slope=None, volume_ratio=None)
        problem = quality.get((at, day)) or ('MISSING_CANONICAL_ENDPOINT' if bar is None else
                                            'NONPOSITIVE_PRICE' if bar.low <= 0 or bar.open <= 0 else None)
        if bar is not None:
            _require((bar.bar_end, bar.trading_day) == (at, day), 'CANDLE_IDENTITY')
            row.update(**{k: getattr(bar, k) for k in ('open', 'high', 'low', 'close', 'volume')},
                       source=canonical_bar_source_sha256(bar))
        if problem is not None:
            state, previous = kernel.initial_state(), None
            row['quality'] = problem
            epoch += 1
        else:
            state, point = kernel.step(state, float(bar.close), bar_end=at.isoformat())
            _require(point.valid, 'FACTOR_INPUT')
            ema = D(str(point.ema21)) if point.ema21 is not None else None
            row.update(factor_ready=point.ready, quality='VERIFIED', ema=ema, dif=point.dif,
                       dea=point.dea, macd=point.macd, formula=point.formula_version)
            if previous:
                if previous['volume'] > 0:
                    row['volume_ratio'] = str(Fraction(bar.volume)/Fraction(previous['volume']))
                if ema is not None and previous['ema'] is not None:
                    row['ema_slope'] = ema-previous['ema']
            previous = row
        yield row


def _frequency(market, product, contract, frequency, listed, first, last, day_hash, archived):
    kind = BarFrequency(frequency)
    try:
        sessions = market.session_windows(symbol=product, trading_day=last)
        cutoff = max(window.end for window in sessions)
        expected = market.expected_contract_replay_endpoints(
            symbol=product, contract=contract, frequency=kind, trading_day=last, cutoff=cutoff, since=listed,
        )
    except phase2.DATA_ERRORS as error:
        return dict(status='BLOCKED_ENDPOINT_AUTHORITY', error=phase2.diagnostic(error), bars=[])
    prefix = tuple((at, day) for at, day in expected if day < first)
    owned = tuple((at, day) for at, day in expected if day >= first)
    _require(bool(owned) and payload_hash(tuple(dict.fromkeys(day for _, day in owned))) == day_hash,
             'RANK1_DAY_IDENTITY')
    _require(tuple(sorted(set(expected))) == expected and owned[-1][1] == last and owned[0][1] == first,
             'ENDPOINT_CLOCK')
    if prefix:
        prefix_cut = prefix[-1][0]
        prices, quality, prefix_failure = _read_part(market, product, contract, kind, prefix, prefix_cut)
    else:
        prices, quality, prefix_failure = {}, {}, None
    owned_prices, owned_quality, owned_failure = _read_part(market, product, contract, kind, owned, cutoff)
    prices.update(owned_prices)
    quality.update(owned_quality)
    bars = list(factor_rows(frequency, expected, prices, quality, first=first))
    owned_clean = sum(row['phase'] == 'OWNED' and row['quality'] == 'VERIFIED' for row in bars)
    prefix_clean = sum(row['phase'] == 'LISTING_PREFIX' and row['quality'] == 'VERIFIED' for row in bars)
    if archived is not None and archived['market_status'] == 'VERIFIED' and not owned_failure:
        actual = payload_hash([bar.as_record() for bar in owned_prices.values() if bar.low > 0 and bar.open > 0])
        _require(owned_clean == archived['price_bars'] and actual == archived['price_bars_sha256'],
                 'ARCHIVED_CANONICAL_DRIFT')
    return dict(status='VERIFIED' if owned_clean == len(owned) and prefix_clean == len(prefix) else 'SOURCE_GAPS',
                owned_status='VERIFIED' if owned_clean == len(owned) else 'SOURCE_GAPS',
                prefix_expected=len(prefix), prefix_complete=prefix_clean, prefix_failure=prefix_failure,
                owned_expected=len(owned), owned_complete=owned_clean, owned_failure=owned_failure,
                raw_sha256=payload_hash([bar.as_record() for bar in prices.values()]),
                quality_counts=dict(Counter(row['quality'] for row in bars if row['quality'] != 'VERIFIED')),
                archive_bar_sha256=archived['price_bars_sha256'] if archived and 'price_bars_sha256' in archived else None,
                bars=bars)


def _upper(target, rows, endpoints):
    index = bisect_left(endpoints, target['at'])
    if index < 2:
        return dict(status='STRICT_PRIOR_PAIR_MISSING')
    predecessor, recent = rows[index-2:index]
    if recent['confirmed_at'] >= target['at']:
        return dict(status='STRICT_PRIOR_CONFIRMATION_PENDING')
    _require(predecessor['confirmed_at'] < recent['bar_end'] <= recent['confirmed_at'], 'UPPER_CLOCK')
    if (predecessor['epoch'] != recent['epoch'] or predecessor['quality'] != 'VERIFIED' or
            recent['quality'] != 'VERIFIED' or recent['ema'] is None or predecessor['ema'] is None):
        return dict(status='UPPER_GAP_OR_WARMING', bar_end=recent['bar_end'], confirmed_at=recent['confirmed_at'])
    slope = recent['ema']-predecessor['ema']
    return dict(status='VERIFIED', bar_end=recent['bar_end'], confirmed_at=recent['confirmed_at'],
                previous_end=predecessor['bar_end'], previous_confirmed_at=predecessor['confirmed_at'],
                source=recent['source'], previous_source=predecessor['source'], close=recent['close'],
                ema=recent['ema'], close_minus_ema=recent['close']-recent['ema'], ema_slope=slope,
                direction='UP' if slope > 0 else 'DOWN' if slope < 0 else 'FLAT',
                current_close_minus_ema=target['close']-recent['ema'])


def _geometry(target, history, signed):
    half = dict(verdict='UNPROVEN', reason='INSUFFICIENT_CROSSES', count=len(history), ratio=None)
    known = history[-1]['known_at'] if history else None
    if known:
        _require(known < target['at'], 'MEDIAN_LOOKAHEAD')
        half.update(last_reference=known, references_sha256=payload_hash([item['source'] for item in history]))
    if target['height'] == 0:
        half['reason'] = 'BACKGROUND_SCOPE_OR_COMPLETION_UNPROVEN'
    elif len(history) == 20:
        typical = median(row['values']['price'] for row in history)
        if typical > 0:
            ratio = target['values']['price']/typical
            near, far = ratio <= Fraction(1, 2), ratio >= 2
            half.update(verdict='NEAR' if near else 'FAR' if far else 'UNPROVEN', ratio=str(ratio),
                        reason='AT_MOST_HALF' if near else 'AT_LEAST_TWICE' if far else 'INSIDE_MEDIAN_BAND',
                        median=str(typical))
        else:
            half['reason'] = 'ZERO_REFERENCE_MEDIAN'
    windows = {}
    for n in (20, 60):
        refs = list(signed)[-n:]
        if refs:
            _require(refs[-1]['known_at'] < target['at'], 'RELATIVE_LOOKAHEAD')
        windows[str(n)] = dict(
            last_reference=refs[-1]['known_at'] if refs else None,
            references_sha256=payload_hash([item['source'] for item in refs]),
            scales={scale: learning._classify(target, refs, scale, n) for scale in ('price', 'atr20')},
        )
    votes = {item['verdict'] for horizon in windows.values() for item in horizon['scales'].values()}
    geometry = next(iter(votes)) if votes in ({'NEAR'}, {'FAR'}) and target['height'] else 'UNPROVEN'
    return half, dict(verdict=geometry, evidence=windows)


def _crosses(product, contract, frequency, frequencies):
    cells = frequencies[frequency]['bars']
    ends = {period: [row['bar_end'] for row in item['bars']] for period, item in frequencies.items()}
    output = []
    clean = defaultdict(list)
    for row in cells:
        if row['quality'] == 'VERIFIED':
            clean[row['epoch']].append(row)
    for rows in clean.values():
        historical = deque(maxlen=20)
        grouped = defaultdict(lambda: deque(maxlen=60))
        by_at = {row['bar_end']: row for row in rows}
        for target in learning.market_crosses(rows, contract=contract, frequency=frequency,
                                              source=f'canonical:{product}:{contract}:{frequency}'):
            at = target['at']
            row = by_at[at]
            target['source'] = row['source']
            sign = (target['height'] > 0) - (target['height'] < 0)
            group = grouped[target['side'], sign]
            if row['phase'] == 'OWNED':
                half, relative = _geometry(target, historical, group)
                periods = {name: _upper(target, frequencies[name]['bars'], ends[name])
                           for name in set(('30m', '60m', UPPER.get(frequency))) - {None}}
                adjacent = UPPER.get(frequency)
                output.append(dict(
                    product=product, physical_contract=contract, frequency=frequency, trading_day=row['trading_day'],
                    bar_end=at, confirmed_at=row['confirmed_at'], source=row['source'], direction=target['side'],
                    height=target['height'], close=row['close'], ema=row['ema'], ema_slope=row['ema_slope'],
                    volume=row['volume'], volume_ratio=row['volume_ratio'], atr20=target['atr20'],
                    distances={key: str(target['values'][key]) if target['values'][key] is not None else None
                               for key in ('price', 'atr20')}, half_median=half, relative04=relative,
                    adjacent_frequency=adjacent, adjacent=periods[adjacent] if adjacent else
                    dict(status='DAILY_UPPER_NOT_REGISTERED'), upper_30m=periods['30m'], upper_60m=periods['60m'],
                ))
            historical.append(target)
            group.append(target)
    return output


def _segment(market, window, product, owner, frozen):
    contract = owner['contract']
    first, last = _date(owner['selected_since']), _date(owner['selected_through'])
    fact = market.catalog.contract_fact(product, contract)
    _require(fact.listed_date <= first <= last < fact.expired_date, 'CONTRACT_LIFECYCLE')
    archived = {name: next((row for row in rows if row['contract'] == contract and
                            row['selected_since'] == str(first) and row['selected_through'] == str(last)), None)
                for name, rows in frozen['frequencies'].items()}
    _require(all(archived[name] is not None for name in ('30m', '60m', '1d')), 'FROZEN_FREQUENCY_SEGMENT')
    frequencies = {}
    for name in FREQUENCIES:
        try:
            frequencies[name] = _frequency(market, product, contract, name, fact.listed_date, first, last,
                                            owner['trading_days_sha256'], archived.get(name))
        except ValueError as error:
            if str(error) not in {'UNIVERSE47_ARCHIVED_CANONICAL_DRIFT', 'UNIVERSE47_RANK1_DAY_IDENTITY',
                                  'UNIVERSE47_ENDPOINT_CLOCK'}:
                raise
            frequencies[name] = dict(status='BLOCKED_ARCHIVE_MISMATCH', error=str(error), bars=[])
    crossings = {frequency: _crosses(product, contract, frequency, frequencies) for frequency in FREQUENCIES}
    return dict(schema=SCHEMA, protocol=PLAN, source_44=coverage.ARCHIVES[window][0], window=window,
                product=product, physical_contract=contract, listed_date=fact.listed_date,
                owned_since=first, owned_through=last, rank1_sha256=frozen['owner_mapping_sha256'],
                rank1_trading_days_sha256=owner['trading_days_sha256'], confirmed_clock='OFFLINE_BAR_END_PLUS_1US',
                frequencies=frequencies, crossings=crossings)


def _bytes(value):
    return json.dumps(_wire(value), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def _receipt_path(root, window, product, owner):
    return root / window / product / (owner['contract'] + '-' + owner['selected_since'] + '-' +
                                      owner['selected_through']) / 'receipt.json'


def _atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _describe(segment):
    return {frequency: dict(status=values['status'], owned_status=values.get('owned_status'),
                            bars=len(values['bars']), owned_complete=values.get('owned_complete', 0),
                            prefix_complete=values.get('prefix_complete', 0), gaps=values.get('quality_counts', {}),
                            crosses=len(segment['crossings'][frequency]))
            for frequency, values in segment['frequencies'].items()}


def _store(path, segment):
    raw = _bytes(segment)
    digest = sha256(raw).hexdigest()
    file = path.parent / f'{digest}.json'
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists():
        _atomic(file, raw)
    _require(file.read_bytes() == raw, 'WRITE_DIGEST')
    record = dict(schema=SCHEMA, protocol=PLAN, sha256=digest, coverage=_describe(segment))
    _atomic(path, _bytes(record))
    return record


def _read_segment(receipt_path):
    path = Path(receipt_path)
    receipt = json.loads(path.read_bytes())
    digest = receipt['sha256']
    _require(receipt['schema'] == SCHEMA and receipt['protocol'] == PLAN and len(digest) == 64 and
             set(digest) <= set('0123456789abcdef'), 'RECEIPT_IDENTITY')
    raw = (path.parent / f'{digest}.json').read_bytes()
    _require(sha256(raw).hexdigest() == digest, 'SEGMENT_DIGEST')
    return receipt, raw


def load_segment(receipt_path):
    """Return the SHA-verified completed-line and crossover evidence for one owned segment."""
    _, raw = _read_segment(receipt_path)
    segment = json.loads(raw)
    _require(segment['schema'] == SCHEMA and segment['protocol'] == PLAN, 'SEGMENT_IDENTITY')
    return segment


def iter_segments(root=OUTPUT, *, window=None, product=None):
    """Yield validated materialized research segments. Missing receipts simply have no materialized segment."""
    for receipt in sorted(Path(root).glob(f'{window or "*"}/{product or "*"}/*/receipt.json')):
        yield load_segment(receipt)


def _check_rank1(market, item, through):
    owners = phase2.ActualDominantResearchSegmentLoader(market).owner_segments(
        symbol=item['product'], since=_date(item['eligible_since']), through=_date(through),
    )
    return payload_hash([asdict(owner) for owner in owners]) == item['owner_mapping_sha256']


def build(market, *, windows, products, output=OUTPUT, refresh_blocked=False):
    for window in windows:
        frozen, _, _, _ = coverage._source(ROOT, window)
        for item in frozen['products']:
            product = item['product']
            if product not in products:
                continue
            owners = item['frequencies']['30m']
            _require(item['mapping_status'] == 'VERIFIED' and bool(owners), 'FROZEN_RANK1_SCOPE')
            try:
                valid = _check_rank1(market, item, coverage.WINDOWS[window][1])
                problem = 'RANK1_MAPPING_DRIFT'
            except phase2.DATA_ERRORS as error:
                valid, problem = False, phase2.diagnostic(error)
            for owner in owners:
                path = _receipt_path(output, window, product, owner)
                if path.exists():
                    saved, _ = _read_segment(path)
                    if not refresh_blocked or all(row['status'] == 'VERIFIED' for row in saved['coverage'].values()):
                        yield window, product, owner['contract'], saved
                        continue
                if valid:
                    try:
                        segment = _segment(market, window, product, owner, item)
                    except phase2.DATA_ERRORS as error:
                        segment = None
                        problem = phase2.diagnostic(error)
                else:
                    segment = None
                if segment is None:
                    segment = dict(schema=SCHEMA, protocol=PLAN, source_44=coverage.ARCHIVES[window][0], window=window,
                                   product=product, physical_contract=owner['contract'], listed_date=None,
                                   owned_since=owner['selected_since'], owned_through=owner['selected_through'],
                                   rank1_sha256=item['owner_mapping_sha256'], error=problem,
                                   frequencies={f: dict(status='BLOCKED_RANK1_OR_CONTRACT', bars=[]) for f in FREQUENCIES},
                                   crossings={f: [] for f in FREQUENCIES})
                yield window, product, owner['contract'], _store(path, segment)
                market.release_decoded_read_caches()


def _bar_prefix(rows):
    fields = ('bar_end', 'confirmed_at', 'source', 'quality', 'epoch', 'ema', 'dif', 'dea', 'macd', 'factor_ready')
    return payload_hash([tuple(row[k] for k in fields) for row in rows])


def readback(root=OUTPUT):
    """Audit saved identities, owned scopes, and clocks without connecting to the Catalog."""
    summary = {}
    prefixes = defaultdict(list)
    global_crosses = set()
    for window in coverage.WINDOWS:
        frozen, _, _, _ = coverage._source(ROOT, window)
        tables = {f: Counter() for f in FREQUENCIES}
        receipts, missing, gaps = [], [], []
        parity = 0
        for item in frozen['products']:
            for owner in item['frequencies']['30m']:
                path = _receipt_path(root, window, item['product'], owner)
                if not path.exists():
                    missing.append(str(path.relative_to(root)))
                    continue
                receipt, raw = _read_segment(path)
                segment = json.loads(raw)
                _require(segment['window'] == window and segment['product'] == item['product'] and
                         (segment['physical_contract'], segment['owned_since'], segment['owned_through']) ==
                         (owner['contract'], owner['selected_since'], owner['selected_through']) and
                         receipt['coverage'] == _describe(segment), 'READBACK_SCOPE')
                receipts.append(dict(receipt=str(path.relative_to(root)), sha256=receipt['sha256']))
                for freq, component in segment['frequencies'].items():
                    rows, metrics = component['bars'], tables[freq]
                    metrics['verified_owned_segments'] += component.get('owned_status') == 'VERIFIED'
                    metrics['verified_owned_bars'] += component.get('owned_complete', 0)
                    metrics['verified_prefix_bars'] += component.get('prefix_complete', 0)
                    if component['status'] != 'VERIFIED':
                        gaps.append(dict(product=segment['product'], contract=segment['physical_contract'],
                                         frequency=freq, status=component['status'],
                                         quality_counts=component.get('quality_counts', {})))
                    fact = {row['bar_end']: row for row in rows if row['phase'] == 'OWNED'}
                    if fact:
                        first_at = min(fact)
                        metrics['first_owned_warming'] += not fact[first_at]['factor_ready']
                    _require(all(datetime.fromisoformat(row['confirmed_at']) ==
                                 datetime.fromisoformat(row['bar_end'])+CLOCK for row in rows), 'READBACK_BAR_CLOCK')
                    scope = segment['product'], segment['physical_contract'], freq
                    for old_at, old_hash in prefixes[scope]:
                        if rows and rows[-1]['bar_end'] >= old_at:
                            current = _bar_prefix([row for row in rows if row['bar_end'] <= old_at])
                            _require(current == old_hash, 'CROSS_WINDOW_PREFIX_PARITY')
                            parity += 1
                    if rows:
                        prefixes[scope].append((rows[-1]['bar_end'], _bar_prefix(rows)))
                    for cross in segment['crossings'][freq]:
                        at = cross['bar_end']
                        own = fact[at]
                        _require((*scope, at) not in global_crosses and own['quality'] == 'VERIFIED' and
                                 own['source'] == cross['source'] and own['confirmed_at'] == cross['confirmed_at'],
                                 'READBACK_CROSS_IDENTITY')
                        global_crosses.add((*scope, at))
                        metrics['crosses'] += 1
                        for model in ('half_median', 'relative04'):
                            metrics[model + '_' + cross[model]['verdict']] += 1
                        for key in ('adjacent', 'upper_30m', 'upper_60m'):
                            pair = cross[key]
                            if pair['status'] == 'VERIFIED':
                                _require(pair['previous_confirmed_at'] < pair['bar_end'] <= pair['confirmed_at'] < at,
                                         'READBACK_UPPER_CLOCK')
                        if freq == '1d':
                            _require(cross['adjacent']['status'] == 'DAILY_UPPER_NOT_REGISTERED', 'READBACK_DAILY_UPPER')
                        metrics['verified_adjacent'] += cross['adjacent']['status'] == 'VERIFIED'
        summary[window] = dict(segments=len(receipts), missing=missing, gaps=gaps, totals=tables,
                               cross_window_prefix_checks=parity, receipts=receipts)
    return dict(schema=SCHEMA, protocol=PLAN, windows=summary, unique_crosses=len(global_crosses))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--window', action='append', choices=tuple(coverage.WINDOWS))
    parser.add_argument('--product', action='append', choices=coverage.TRADING_PRODUCTS)
    parser.add_argument('--refresh-blocked', action='store_true')
    parser.add_argument('--readback', action='store_true')
    args = parser.parse_args()
    check_plan()
    coverage.check_plan()
    if args.readback:
        _require(not args.window and not args.product and not args.refresh_blocked, 'READBACK_SCOPE_ARGUMENTS')
        result = readback()
        path = OUTPUT / 'index.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic(path, _bytes(result))
        print(path, payload_hash(result), result['unique_crosses'], flush=True)
        return
    try:
        with local_market() as market:
            for window, product, contract, result in build(market, windows=args.window or coverage.WINDOWS,
                                                           products=set(args.product or coverage.TRADING_PRODUCTS),
                                                           refresh_blocked=args.refresh_blocked):
                print(window, product, contract, result['sha256'], {k: (v['status'], v['crosses'])
                                                                   for k, v in result['coverage'].items()}, flush=True)
    except OperationalError:
        raise SystemExit('UNIVERSE47_LOCAL_CATALOG_READ_UNAVAILABLE') from None


if __name__ == '__main__':
    main()
