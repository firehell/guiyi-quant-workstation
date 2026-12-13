"""Read-only compatibility inventory for the existing 15-product development inputs."""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS, TRADING_SCOPE_VERSION
from scripts.research import subing_phase2_coverage as phase2

ROOT = phase2.ROOT
PLAN = '2f93be8f979d55fc655adfefbfb33ccd9534690eed24b71f6492f3e9d22b3969'
FREEZE = 'b422839df07e1deed1a10ccabd917fa1011431135bff353da93a997375a0d8fc'
FREQUENCIES = ('15m', '30m', '60m', '1d')
WINDOWS = {'2023': ('2023-01-01', '2023-12-31'), '2024q1': ('2024-01-01', '2024-03-31')}
# File digests from the completed second-stage qualification and the read-only receipt inventory.
ARCHIVES = {
    '2023': ('8c078d991ad6d17280b92ac001aafef9543f5235b8e6aae6f160c18a0061dc33',
             '16990bc13e36297fab7e2d1a74c9177119b8e696e6bccb7805a9c6590f057ca0',
             '3432df0a83690dc86f10c1c05f974d653f0b00b00393e36cb4bac0fad906b136',
             'b01a069dd2bab08237648c2688842881387170bf2a601a71258477c3388b99b2'),
    '2024q1': ('4473af1c23a02e70480365d1f03080395050e88d5dac321c55110bd4e1dfcda0',
               'd2a64bd76ec02502d4c3f6d7ab8aa208086e05ffe581042a5b4f0597e44c774d',
               '7e412174fbaadd8ff7117f2babdfd6bfd6d615c5f9df468d05832796ba10c245',
               '9e094536718ef71d1d9fe5939f19ad99bb42345e2ce230c0e9639d63f04e9ed5'),
}
EXECUTION = '56c793f2038dd5468ad8894ab16dac4c1147126e012875c699b6c3cb95c84cde'


def check_plan(root=ROOT):
    protocol, separator, _ = (root / 'docs/research/subing-adaptive-coverage44.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    if not separator or sha256(protocol).hexdigest() != PLAN:
        raise ValueError('COVERAGE44_PROTOCOL')


def _checked(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('COVERAGE44_ARCHIVE_DRIFT ' + path.name)
    return json.loads(raw)


def _source(root, window):
    c, i, s, a = ARCHIVES[window]
    base = root / 'output/subing-phase2-first-batch'
    directory = root / 'output' / ('subing-phase2-s05-shared-' + window)
    coverage = _checked(base / ('coverage-' + window + '-final.json'), c)
    shared = _checked(directory / 'inputs.json', i)
    summary = _checked(directory / 'summary.json', s)
    audit = _checked(directory / 'reconciliation-check.json', a)
    if (coverage['scope'] != TRADING_SCOPE_VERSION or tuple(shared['window']) != WINDOWS[window]
            or tuple(shared['products']) != TRADING_PRODUCTS or tuple(shared['policy']['frequencies']) != FREQUENCIES[1:]
            or tuple(row['product'] for row in coverage['products']) != TRADING_PRODUCTS
            or shared['failures'] or shared['freeze'] != FREEZE or summary['freeze'] != FREEZE
            or summary['inputs_sha256'] != payload_hash(shared)):
        raise ValueError('COVERAGE44_ARCHIVE_SCOPE')
    return coverage, shared, summary, audit


def shared_receipts(root, window, shared, audit):
    """Check the actual historical runs are still present at their independent receipt hashes."""
    directory = root / 'output' / ('subing-phase2-s05-shared-' + window)
    for name, receipt in audit['runs_verified'].items():
        if Path(name).name != name or sha256((directory / name).read_bytes()).hexdigest() != receipt['sha256']:
            raise ValueError('COVERAGE44_SHARED_ACCOUNT_DRIFT ' + name)
    changed = [name for name, digest in shared['replay_code'].items()
               if sha256((root / name).read_bytes()).hexdigest() != digest]
    return dict(result_artifacts=len(audit['runs_verified']), changed_execution_files=changed)


def _segment_key(row, keys):
    return tuple(row[key] for key in ('contract', *keys))


def _frequency(proofs):
    return dict(status=('VERIFIED' if proofs and all(p['market_status'] == 'VERIFIED' for p in proofs)
                        else 'NOT_CERTIFIED' if not proofs else 'DATA_INSUFFICIENT'),
                segments=len(proofs), price_bars=sum(p.get('price_bars', 0) for p in proofs) if proofs else None,
                warmup=dict(Counter(p.get('warmup_status', 'UNPROVEN') for p in proofs)),
                reasons=[dict(contract=p['contract'], market=p.get('market_diagnostic'),
                              warmup=p.get('warmup_diagnostic')) for p in proofs
                         if 'market_diagnostic' in p or 'warmup_diagnostic' in p])


def _product(row, minutes, m15=()):
    product, frequencies = row['product'], row['frequencies']
    rank1, outgoing = ([m for m in minutes if m['rank1'] is flag] for flag in (True, False))
    identity = [_segment_key(seg, ('selected_since', 'selected_through')) for seg in frequencies['30m']]
    price_groups = (frequencies['60m'], frequencies['1d'], m15) if m15 else (frequencies['60m'], frequencies['1d'])
    if ([_segment_key(seg, ('since', 'through')) for seg in rank1] != identity
            or any([_segment_key(seg, ('selected_since', 'selected_through')) for seg in group] != identity
                   for group in price_groups)):
        raise ValueError('COVERAGE44_PRODUCT_SEGMENTS ' + product)
    if row['mapping_status'] != 'VERIFIED' or not identity:
        raise ValueError('COVERAGE44_PRODUCT_RANK1 ' + product)
    return dict(product=product, eligible_since=row['eligible_since'], rank1_segments=len(identity),
                rank1_days=sum(seg['trading_day_count'] for seg in frequencies['30m']),
                physical_minutes=sum(m.get('endpoint_count', 0) for m in rank1),
                pricing={f: _frequency(m15 if f == '15m' else frequencies[f]) for f in FREQUENCIES},
                execution_days_missing=sum(len(m.get('execution_days_missing', ())) for m in rank1),
                order_upper_days_unproven=sum(len(m.get('order_upper_days_unproven', ())) for m in rank1),
                observed_price_fact_conflicts=sum(len(m.get('price_fact_conflict_endpoints', ())) for m in rank1),
                rank1_execution_status=dict(Counter(m['status'] for m in rank1)),
                outgoing_verified=sum(m['status'] == 'VERIFIED' for m in outgoing),
                outgoing_switches=len(outgoing),
                outgoing_gaps=[dict(contract=m['contract'], day=m['since'], status=m['status'])
                               for m in outgoing if m['status'] != 'VERIFIED'])


def _account_coverage(summary, audit):
    counts = {f: Counter() for f in FREQUENCIES}
    receipts = {f: Counter() for f in FREQUENCIES}
    for row in summary['runs']:
        counts[row['frequency']][row['status']] += 1
    for name, item in audit['runs_verified'].items():
        outcome = 'interrupted' if item['verification']['interrupted'] else 'complete'
        receipts[name.split('-', 1)[0]][outcome] += 1
    if sum(sum(group.values()) for group in receipts.values()) != audit['runs']:
        raise ValueError('COVERAGE44_RECEIPT_COUNT')
    for freq, group in receipts.items():
        if (group['complete'] != counts[freq]['COMPLETE'] or
                group['interrupted'] != counts[freq]['VALUATION_OR_EXIT_UNVERIFIED']):
            raise ValueError('COVERAGE44_RECEIPT_OUTCOME ' + freq)
    return {f: dict(statuses=dict(counts[f]), audited=dict(receipts[f])) for f in FREQUENCIES}


def collect(root=ROOT, m15=None):
    check_plan(root)
    result = dict(protocol=PLAN, freeze=FREEZE, scope=TRADING_SCOPE_VERSION, windows={})
    source_inventory = _checked(root / 'output/subing-phase2-first-batch/execution-inventory-2023-final.json', EXECUTION)
    if source_inventory['source_hashes']['coverage-2023-final.json'] != ARCHIVES['2023'][0]:
        raise ValueError('COVERAGE44_EXECUTION_INVENTORY')
    for window, span in WINDOWS.items():
        coverage, shared, summary, audit = _source(root, window)
        price15 = {} if m15 is None else m15[window]
        if m15 is not None and (set(price15) != set(TRADING_PRODUCTS) or any(not rows for rows in price15.values())):
            raise ValueError('COVERAGE44_15M_PRODUCT_SET')
        products = [_product(row, shared['minute_evidence'][row['product']], price15.get(row['product'], ()))
                    for row in coverage['products']]
        result['windows'][window] = dict(span=span, products=products, sources=ARCHIVES[window],
                                         legacy_shared=_account_coverage(summary, audit),
                                         shared_receipts=shared_receipts(root, window, shared, audit),
                                         adaptive_shared='NO_FROZEN_MULTIPRODUCT_ACCOUNT')
    return result


def _m15_segment(market, product, row):
    freq = phase2.BarFrequency.M15
    since, through = map(date.fromisoformat, (row['selected_since'], row['selected_through']))
    contract = row['contract']
    result = {key: row[key] for key in ('contract', 'selected_since', 'selected_through')}
    try:
        session = market.session_windows(symbol=product, trading_day=through)
        expected = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=freq,
                                                             trading_day=through, cutoff=session[-1].end, since=since)
        days = tuple(dict.fromkeys(day for _, day in expected))
        if payload_hash(days) != row['trading_days_sha256']:
            raise phase2.ResearchInputError('COVERAGE44_15M_TRADING_DAY_DRIFT')
        bars, _ = phase2.read_range(market, product, contract, freq, since, through, session[-1].end, expected)
        evidence = market.contract_source_evidence(symbol=product, contract=contract, frequency=freq, before=session[-1].end)
        result.update(market_status='VERIFIED' if all(b.low > 0 and b.open > 0 for b in bars) else 'OWNED_QUALITY_BREAK',
                      price_bars=len(bars), trading_days_sha256=payload_hash(days), source_sha256=payload_hash(evidence),
                      bar_sha256=payload_hash([bar.as_record() for bar in bars]))
    except phase2.DATA_ERRORS as error:
        result.update(market_status='DATA_INSUFFICIENT', market_diagnostic=phase2.diagnostic(error))
    try:
        opening = market.session_windows(symbol=product, trading_day=since)[0].start
        expected = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=freq,
                                                             trading_day=since, cutoff=opening)
        if expected:
            first, last = expected[0][1], expected[-1][1]
            cutoff = market.session_windows(symbol=product, trading_day=last)[-1].end
            prefix, _ = phase2.read_range(market, product, contract, freq, first, last, cutoff, expected)
        else:
            prefix = ()
        if any(b.bar_end > opening or b.low <= 0 or b.open <= 0 for b in prefix):
            raise phase2.ResearchInputError('COVERAGE44_15M_PREFIX_QUALITY')
        result.update(clean_prefix_bars=len(prefix), prefix_sha256=payload_hash([bar.as_record() for bar in prefix]),
                      warmup_status='MECHANICAL_MINIMUM_MET' if len(prefix) >= 34 else 'WARMING')
    except phase2.DATA_ERRORS as error:
        result.update(warmup_status='PREFIX_DATA_INSUFFICIENT', warmup_diagnostic=phase2.diagnostic(error))
    return result


def check_existing_m15(root=ROOT):
    """Run fixed-scope read-only Canonical queries for only the registered, already seen windows."""
    check_plan(root)
    settings, _ = phase2.load_private_readonly_settings(Path.home() /
                                                       'Library/Application Support/GuiyiQuant/project.env')
    data_root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = phase2.create_engine(phase2.normalize_database_url(settings['DATABASE_URL']),
                                  connect_args={'connect_timeout': 5})
    try:
        with phase2.Session(engine, autoflush=False) as db, phase2.readonly_transaction(db, timeout_seconds=300):
            market = phase2.MarketDataService(phase2.MarketCatalog(db, data_root), phase2.CanonicalMonthlyStore(data_root))
            market.replay_coverage = phase2.DatabaseCoverageSource(db, root / 'data/universe/product_window_starts.csv',
                                                                  reuse_session_windows=True)
            result = {}
            for window in WINDOWS:
                coverage, _, _, _ = _source(root, window)
                result[window] = {}
                for row in coverage['products']:
                    product = row['product']
                    result[window][product] = [_m15_segment(market, product, seg) for seg in row['frequencies']['30m']]
                    market.release_decoded_read_caches()
            return result
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-existing-15m', action='store_true')
    args = parser.parse_args()
    m15 = check_existing_m15() if args.check_existing_15m else None
    print(json.dumps(_wire(dict(inventory=collect(m15=m15), coverage_15m=m15)),
                     ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
