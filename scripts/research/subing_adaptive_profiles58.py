"""Build reviewable Q75 profiles from the two fixed 47A universe snapshots."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_quartile56 as q75
from scripts.research import subing_adaptive_universe47 as universe

PLAN = '4f6784b2a91d0a8b07dca236109fc6c36e19ad78a69ad7256a1acd0944ece833'
POLICY = 'subing_adaptive58_q75_universe_profiles_v1'
OUTPUT = universe.OUTPUT.parent.parent / 'subing-adaptive-58/profiles'
SOURCE = 'b9734a23084a30a6f119a33586d77524fe82c1912e52eed8821f3366f1c47126'
WINDOWS = universe.coverage.WINDOWS
PRODUCTS = universe.coverage.TRADING_PRODUCTS
FREQUENCIES = universe.FREQUENCIES
LABELS = ('NEAR', 'FAR', 'UNPROVEN')
EVENTS = ('last_cross', 'last_valid', 'last_determined')
COVERAGE = ('owned_expected', 'owned_complete', 'prefix_expected', 'prefix_complete',
            'owned_warming', 'prefix_warming', 'first_owned_warming', 'blocked_segments', 'prefix_checks')


def _require(condition, key):
    if not condition:
        raise ValueError('PROFILES58_' + key)


def _digest(digest):
    _require(isinstance(digest, str) and len(digest) == 64 and set(digest) <= set('0123456789abcdef'), 'DIGEST')
    return digest


def _read(path, digest):
    raw = path.read_bytes()
    _require(sha256(raw).hexdigest() == _digest(digest), 'CONTENT_DIGEST')
    return json.loads(raw)


def _store(folder, value):
    raw = universe._bytes(value)
    digest = sha256(raw).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (digest + '.json')
    if not path.exists():
        universe._atomic(path, raw)
    _require(path.read_bytes() == raw, 'CONTENT_DRIFT')
    return digest


def _protocol():
    doc = (universe.ROOT / 'docs/research/subing-adaptive-profiles58.md').read_bytes()
    _require(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    index = _read(universe.OUTPUT / 'index.json', SOURCE)
    _require((index['schema'], index['protocol']) == (universe.SCHEMA, universe.PLAN) and
             set(index['windows']) == set(WINDOWS) and len(PRODUCTS) == 15, 'UNIVERSE')
    return index


def _local_segment(window, link):
    rel = Path(link['receipt'])
    _require(not rel.is_absolute() and len(rel.parts) == 4 and rel.parts[0] == window and
             rel.parts[1] in PRODUCTS and rel.name == 'receipt.json', 'PATH_SCOPE')
    path = universe.OUTPUT / rel
    _require(path.resolve().relative_to(universe.OUTPUT.resolve()) == rel, 'PATH_IDENTITY')
    receipt, raw = universe._read_segment(path)
    _require(receipt['sha256'] == link['sha256'], 'SOURCE_MEMBER')
    value = json.loads(raw)
    contract, first, last = (value[k] for k in ('physical_contract', 'owned_since', 'owned_through'))
    _require((value['schema'], value['protocol'], value['window'], value['product']) ==
             (universe.SCHEMA, universe.PLAN, window, rel.parts[1]) and
             rel.parent.name == f'{contract}-{first}-{last}' and WINDOWS[window][0] <= first <= last <= WINDOWS[window][1]
             and value['listed_date'] <= first and value['confirmed_clock'] == 'OFFLINE_BAR_END_PLUS_1US' and
             set(value['frequencies']) == set(value['crossings']) == set(FREQUENCIES) and
             receipt['coverage'] == universe._describe(value), 'PHYSICAL_SCOPE')
    return value


def _endpoint_metrics(segment, stream):
    rows = stream['bars']
    listed, first, last = (segment[k] for k in ('listed_date', 'owned_since', 'owned_through'))
    dates, epochs = [], []
    for row in rows:
        day = row['trading_day']
        clock = datetime.fromisoformat(row['bar_end'])
        _require(clock.utcoffset() is not None and listed <= day <= last and
                 row['phase'] == ('OWNED' if first <= day else 'LISTING_PREFIX') and
                 datetime.fromisoformat(row['confirmed_at']) == clock + universe.CLOCK and
                 (not dates or dates[-1] < clock) and (not epochs or epochs[-1] <= row['epoch']), 'BAR_PREFIX')
        dates.append(clock)
        epochs.append(row['epoch'])
    owned = [row for row in rows if row['phase'] == 'OWNED']
    prefix = [row for row in rows if row['phase'] == 'LISTING_PREFIX']
    prefix_complete = sum(row['completed'] and row['quality'] == 'VERIFIED' for row in prefix)
    owned_complete = sum(row['completed'] and row['quality'] == 'VERIFIED' for row in owned)
    if stream.get('owned_expected') is not None:
        _require(len(owned) == stream['owned_expected'] and len(prefix) == stream['prefix_expected'] and
                 owned_complete == stream['owned_complete'] and prefix_complete == stream['prefix_complete'], 'BAR_COUNTS')
    if owned:
        _require((owned[0]['trading_day'], owned[-1]['trading_day']) ==
                 (segment['owned_since'], segment['owned_through']), 'OWNERSHIP_ENDPOINTS')
    return dates, dict(owned_expected=len(owned), owned_complete=owned_complete, prefix_expected=len(prefix),
                       prefix_complete=prefix_complete, owned_warming=sum(not row['factor_ready'] for row in owned
                                                                        if row['quality'] == 'VERIFIED'),
                       prefix_warming=sum(not row['factor_ready'] for row in prefix if row['quality'] == 'VERIFIED'),
                       first_owned_warming=int(bool(owned and not owned[0]['factor_ready'])),
                       blocked_segments=int(not rows), quality_gaps=dict(Counter(row['quality'] for row in rows
                                                                                if row['quality'] != 'VERIFIED')),
                       last_bar=dates[-1] if dates else None, source_status=stream['status'],
                       owned_status=stream.get('owned_status'), epochs=len(set(epochs)))


def _endpoints(rows):
    valid = [row for row in rows if row['scale'] is not None and Decimal(row['scale']) > 0]
    decided = [row for row in rows if row['verdict'] != 'UNPROVEN']
    return dict(last_cross=rows[-1] if rows else None, last_valid=valid[-1] if valid else None,
                last_determined=decided[-1] if decided else None)


def _frequencies(segment, frequency):
    stream = segment['frequencies'][frequency]
    bars, crosses = stream['bars'], segment['crossings'][frequency]
    dates, metrics = _endpoint_metrics(segment, stream)
    contract = segment['physical_contract']
    model = q75.CrossTape(bars, contract=contract, frequency=frequency)
    rows, results = [], []
    for cross in crosses:
        result = model.evaluate(cross)
        at = result['bar_end']
        index = bisect_left(dates, at)
        _require(index < len(bars) and dates[index] == at and index >= 1, 'CROSS_ENDPOINT')
        row, predecessor = bars[index], bars[index - 1]
        _require((row['phase'], row['quality'], row['completed'], row['source'], predecessor['source']) ==
                 ('OWNED', 'VERIFIED', True, result['target_source'], result['previous_source']) and
                 (cross['product'], cross['trading_day'], cross['confirmed_at']) ==
                 (segment['product'], row['trading_day'], row['confirmed_at']) and
                 (not rows or rows[-1]['bar_end'] < at), 'CROSS_SOURCE')
        refs = result['references']
        _require((not refs or refs[-1]['known_at'] == result['last_reference']) and
                 all(ref['known_at'] < at for ref in refs) and
                 all(bars[bisect_left(dates, ref['at'])]['epoch'] == row['epoch'] for ref in refs), 'REFERENCE_CLOCK')
        half = cross['half_median']
        _require(half['verdict'] in LABELS and (not half.get('last_reference') or
                 datetime.fromisoformat(half['last_reference']) < at), 'HALF_REFERENCE_CLOCK')
        rows.append(dict(contract=contract, trading_day=cross['trading_day'], bar_end=at,
                         known_at=result['known_at'], direction=result['direction'], target_source=result['target_source'],
                         source=result['source'], height=result['height'], verdict=result['verdict'], reason=result['reason'],
                         scale=result['scale'], ratio=result['ratio'], references_count=result['count'],
                         last_reference=result['last_reference'], references_sha256=payload_hash(refs),
                         reference_first_at=refs[0]['at'] if refs else None, half=half))
        results.append((index, result))
    samples = {0, len(crosses) // 2, len(crosses) - 1} if crosses else set()
    first_ready = next((i for i, row in enumerate(rows) if row['scale'] is not None and Decimal(row['scale']) > 0), None)
    if first_ready is not None:
        samples.add(first_ready)
    for n in sorted(samples):
        index, expected = results[n]
        trial = q75.CrossTape(bars[:index+1], contract=contract, frequency=frequency).evaluate(crosses[n])
        _require(trial == expected, 'CROPPED_PREFIX')
    metrics.update(prefix_checks=len(samples))
    counts = Counter(row['verdict'] for row in rows)
    half = Counter(row['half']['verdict'] for row in rows)
    return dict(coverage=metrics, crosses=len(rows), counts={k: counts[k] for k in LABELS},
                half_counts={k: half[k] for k in LABELS},
                unproven_reasons=dict(Counter(row['reason'] for row in rows if row['verdict'] == 'UNPROVEN')),
                half_unproven_reasons=dict(Counter(row['half']['reason'] for row in rows if row['half']['verdict'] == 'UNPROVEN')),
                verdict_pairs=dict(Counter(row['half']['verdict'] + '→' + row['verdict'] for row in rows)),
                **_endpoints(rows), evidence=rows)


def _summary(items):
    total = dict(crosses=sum(item['crosses'] for item in items), segments=len(items))
    for field in ('counts', 'half_counts', 'unproven_reasons', 'half_unproven_reasons', 'verdict_pairs'):
        counts = Counter(dict.fromkeys(LABELS, 0)) if field in ('counts', 'half_counts') else Counter()
        for item in items:
            counts.update(item[field])
        total[field] = dict(counts)
    total['coverage'] = {field: sum(item['coverage'][field] for item in items) for field in COVERAGE}
    qualities, statuses = Counter(), Counter()
    for item in items:
        qualities.update(item['coverage']['quality_gaps'])
        statuses[item['coverage']['source_status']] += 1
    total['coverage'].update(quality_gaps=dict(qualities), source_status=dict(statuses))
    for field in EVENTS:
        total[field] = max((item[field] for item in items if item[field] is not None),
                           key=lambda e: e['bar_end'], default=None)
    return total


def _stability(entries):
    contracts = defaultdict(list)
    for segment, item in entries:
        contracts[segment['contract']].append(item)
    months = []
    for contract, tracks in sorted(contracts.items()):
        metric = _summary(tracks)
        acted = metric['counts']['NEAR'] + metric['counts']['FAR']
        months.append(dict(contract=contract, segments=len(tracks), crosses=metric['crosses'],
                           counts=metric['counts'], half_counts=metric['half_counts'],
                           last_valid=metric['last_valid'], last_determined=metric['last_determined'],
                           near_share_determined=str(Fraction(metric['counts']['NEAR'], acted)) if acted else None))
    scaled = [Decimal(month['last_valid']['scale']) for month in months if month['last_valid']]
    shares = [Fraction(month['near_share_determined']) for month in months if month['near_share_determined'] is not None]
    return dict(contracts=len(months), contracts_with_scale=len(scaled), contracts_with_determined=len(shares),
                min_q75=min(scaled) if len(scaled) >= 2 else None, max_q75=max(scaled) if len(scaled) >= 2 else None,
                max_min_q75=str(Fraction(max(scaled)) / Fraction(min(scaled))) if len(scaled) >= 2 else None,
                min_near_share_determined=str(min(shares)) if len(shares) >= 2 else None,
                max_near_share_determined=str(max(shares)) if len(shares) >= 2 else None, months=months)


def build(output=OUTPUT):
    frozen = _protocol()
    members, pairs, proofs, earlier = [], defaultdict(list), set(), {}
    total_periods = {}
    for window in WINDOWS:
        info = frozen['windows'][window]
        _require(not info['missing'] and info['segments'] == len(info['receipts']), 'MISSING_MEMBER')
        prefix_checks, per_window = 0, defaultdict(list)
        for link in info['receipts']:
            data = _local_segment(window, link)
            product, contract, first, last = (data[k] for k in ('product', 'physical_contract', 'owned_since', 'owned_through'))
            identity = dict(window=window, product=product, contract=contract, first=first, last=last,
                            listed=data['listed_date'], receipt=link['receipt'], source_47=link['sha256'])
            periods = {}
            for freq in FREQUENCIES:
                rows = data['frequencies'][freq]['bars']
                scope = product, contract, freq
                if rows:
                    if scope in earlier:
                        old_end, old_digest = earlier[scope]
                        _require(rows[-1]['bar_end'] >= old_end and
                                 universe._bar_prefix([row for row in rows if row['bar_end'] <= old_end]) == old_digest,
                                 'CROSS_WINDOW_PREFIX')
                        prefix_checks += 1
                    earlier[scope] = rows[-1]['bar_end'], universe._bar_prefix(rows)
                receipt = _frequencies(data, freq)
                targets = {(*scope, row['bar_end']) for row in receipt['evidence']}
                _require(len(targets) == receipt['crosses'] and proofs.isdisjoint(targets), 'DUPLICATE_CROSS')
                proofs.update(targets)
                periods[freq] = receipt
                reduced = {k: v for k, v in receipt.items() if k != 'evidence'}
                pairs[product, freq].append((identity, reduced))
                per_window[freq].append(reduced)
            digest = _store(output / 'segments', dict(protocol=PLAN, policy=POLICY, model=q75.POLICY,
                                                      identity=identity, frequencies=periods))
            members.append(dict(identity, sha256=digest))
        _require(prefix_checks == info['cross_window_prefix_checks'], 'CROSS_WINDOW_COUNT')
        total_periods[window] = {}
        for freq in FREQUENCIES:
            total, truth = _summary(per_window[freq]), info['totals'][freq]
            _require(total['crosses'] == truth['crosses'] and total['coverage']['owned_complete'] == truth['verified_owned_bars']
                     and total['coverage']['prefix_complete'] == truth['verified_prefix_bars'] and
                     all(total['half_counts'][k] == truth.get('half_median_' + k, 0) for k in LABELS), '47_TOTALS')
            total_periods[window][freq] = total
    _require(len(proofs) == frozen['unique_crosses'] and len(members) == 82 and
             len({m['receipt'] for m in members}) == len(members), 'UNIVERSE_TOTALS')
    cells = []
    for product in PRODUCTS:
        for freq in FREQUENCIES:
            group = pairs[product, freq]
            cells.append(dict(product=product, frequency=freq, total=_summary([item for _, item in group]),
                              windows={w: _summary([item for meta, item in group if meta['window'] == w]) for w in WINDOWS},
                              stability=_stability(group)))
    summary = dict(protocol=PLAN, policy=POLICY, model=q75.POLICY, source_47=SOURCE,
                   windows=WINDOWS, products=PRODUCTS, frequencies=FREQUENCIES, crosses=len(proofs),
                   segments=members, cells=cells, by_window_frequency=total_periods)
    digest = _store(output, summary)
    universe._atomic(output / 'index.json', universe._bytes(dict(sha256=digest, protocol=PLAN, source_47=SOURCE)))
    return digest


def read_index(output=OUTPUT):
    """Verify the index and return the current fixed-summary object for dashboards."""
    receipt = json.loads((output / 'index.json').read_bytes())
    _require((receipt['protocol'], receipt['source_47']) == (PLAN, SOURCE), 'INDEX_IDENTITY')
    report = _read(output / (_digest(receipt['sha256']) + '.json'), receipt['sha256'])
    _require((report['protocol'], report['policy'], report['source_47']) == (PLAN, POLICY, SOURCE) and
             len(report['cells']) == 60 and len(report['segments']) == 82, 'INDEX_CONTENT')
    return report


def read_segment(digest, output=OUTPUT):
    """Read one content-verified per-segment decision tape from a digest in the index."""
    report = _read(output / 'segments' / (_digest(digest) + '.json'), digest)
    _require((report['protocol'], report['policy'], report['model']) == (PLAN, POLICY, q75.POLICY), 'SEGMENT_CONTENT')
    return report


if __name__ == '__main__':
    print(build())
