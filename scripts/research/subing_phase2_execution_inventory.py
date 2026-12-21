"""Match existing execution archives to SuBing's independently checked physical days."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.market_data.research_inputs import payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS


def document(path, manifest, *, digest_key=False):
    raw = path.read_bytes()
    manifest[path.name] = sha256(raw).hexdigest()
    value = json.loads(gzip.decompress(raw) if path.suffix == '.gz' else raw)
    if digest_key:
        claimed = value.pop('sha256')
        if digest(value) != claimed:
            raise ValueError('ARCHIVE_CONTENT_HASH_MISMATCH')
        value['sha256'] = claimed
    return value


def usable_number(raw, *, above_zero=False):
    try:
        value = Decimal(str(raw))
        return value.is_finite() and (value > 0 if above_zero else value >= 0)
    except InvalidOperation:
        return False


def known_constraints(row):
    if row is None or row.get('commission_type') not in {'by_money', 'by_volume'}:
        return False
    if not all(usable_number(row.get(key)) for key in ('open_commission', 'close_commission', 'close_commission_today')):
        return False
    ratios = (row.get('long_margin_ratio'), row.get('short_margin_ratio'))
    if not all(usable_number(value, above_zero=True) and Decimal(value) <= 1 for value in ratios):
        return False
    lower = row.get('min_order_quantity')
    upper = row.get('max_order_quantity')
    if not usable_number(lower, above_zero=True):
        return False
    minimum = Decimal(lower)
    if minimum != int(minimum):
        return False
    if upper is None:
        return True
    if not usable_number(upper, above_zero=True):
        return False
    maximum = Decimal(upper)
    return minimum <= maximum and maximum == int(maximum)


def audit(coverage, archive, manifest):
    scope = document(archive / 'scope.json', manifest, digest_key=True)
    specs = document(archive / 'rqdata-contract-specs.json', manifest, digest_key=True)['contracts']
    daily_source = document(archive / 'native-daily-limits-settlement.json.gz', manifest)
    daily_keys = {(contract, str(date.fromisoformat(str(day)))) for contract, day, *_ in daily_source}
    if len(daily_keys) != len(daily_source):
        raise ValueError('ARCHIVE_DAILY_DUPLICATE')
    daily = {
        (contract, str(date.fromisoformat(str(day))))
        for contract, day, low, high, settlement, previous, close in daily_source
        if all(usable_number(n, above_zero=True) for n in (low, high, settlement, previous, close))
        and low < high and low <= settlement <= high and low <= close <= high
    }
    archive_owners = defaultdict(list)
    for product, day, contract in scope['rank1']:
        if product in TRADING_PRODUCTS:
            archive_owners[product, contract].append(day)

    source_index = document(archive / 'trading-parameter-sources.json', manifest)
    if source_index['failed_requests']:
        raise ValueError('ARCHIVE_TRADING_PARAMETER_REQUEST_INCOMPLETE')
    parameters = {}
    for entry in source_index['sources']:
        filename = entry['file']
        if filename.split('-')[0] not in TRADING_PRODUCTS:
            continue
        if Path(filename).name != filename:
            raise ValueError('ARCHIVE_INVALID_PARAMETER_PATH')
        raw = document(archive / 'rqdata-trading-parameters' / filename, manifest, digest_key=True)
        if raw['sha256'] != entry['sha256'] or manifest[filename] != entry['compressed_sha256'] or len(raw['rows']) != entry['rows']:
            raise ValueError('ARCHIVE_PARAMETER_INDEX_MISMATCH')
        for row in raw['rows']:
            key = row['contract'], row['trading_day']
            if key in parameters:
                raise ValueError('ARCHIVE_PARAMETER_DUPLICATE')
            parameters[key] = row

    for report in coverage['products']:
        product = report['product']
        counts = Counter()
        upper_quantity_unreported = Counter()
        findings = []
        for leg, segments in (
            ('rank1', report.get('frequencies', {}).get('1m', [])),
            ('outgoing', report.get('outgoing_leg_minutes', [])),
        ):
            for segment in segments:
                contract = segment['contract']
                since, through = segment['selected_since'], segment['selected_through']
                days = (since,) if leg == 'outgoing' else tuple(
                    day for day in archive_owners[product, contract] if since <= day <= through
                )
                if len(days) != segment['trading_day_count'] or payload_hash(days) != segment['trading_days_sha256']:
                    raise ValueError(f'ARCHIVE_RANK1_DAY_MISMATCH {product} {contract} {since} {through}')
                counts[leg] += len(days)
                spec = specs.get(contract, {})
                static_ready = (spec.get('catalog_identity_match') is True and spec.get('product') == product
                                and usable_number(spec.get('tick_size'), above_zero=True)
                                and usable_number(spec.get('multiplier'), above_zero=True))
                for day in days:
                    key = contract, day
                    row = parameters.get(key)
                    issues = []
                    if not static_ready or not spec['listed'] <= day < spec['expired']:
                        issues.append('CONTRACT_SPEC_OR_LIFECYCLE_UNVERIFIED')
                    if not known_constraints(row):
                        issues.append('DATED_FEE_MARGIN_OR_ORDER_LIMIT_MISSING')
                    else:
                        if row['max_order_quantity'] is None:
                            upper_quantity_unreported[leg] += 1
                        if Decimal(row['min_order_quantity']) > 1:
                            issues.append('ONE_LOT_BELOW_ARCHIVED_MINIMUM')
                    if key not in daily:
                        issues.append('PLUS_DAILY_SETTLEMENT_OR_LIMIT_UNVERIFIED')
                    if leg == 'outgoing' and segment['market_status'] != 'VERIFIED':
                        issues.append('OUTGOING_CANONICAL_1M_UNVERIFIED')
                    if issues:
                        findings.append(dict(leg=leg, contract=contract, day=day, issues=issues))
        yield dict(product=product, contract_days=dict(counts),
                   maximum_order_quantity_unreported=dict(upper_quantity_unreported), findings=findings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market-report', type=Path, required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest = {}
    coverage = document(args.market_report, manifest)
    report = dict(
        semantics='retrospective_execution_input_inventory',
        source_hashes=manifest, products=list(audit(coverage, args.archive, manifest)),
        temporal_effective_knowledge='NOT_VERIFIED',
        execution_and_cost_replay='NOT_RUN',
    )
    with args.output.open('x') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
