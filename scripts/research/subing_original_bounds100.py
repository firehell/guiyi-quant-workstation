"""Audit order-size evidence against the fixed shared-account execution gaps."""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
import json

from app.backtest_center import ec_reviewed, ec_transition, plus_costs
from scripts.research import subing_adaptive_portfolio44 as portfolio
from scripts.research import subing_original_shared99 as shared

BASE = '846999d396ea3e5b7fb7b9f6417125923e06d86efe105f78637ead4a16d101b1'
VERSION = 'subing_original100_dated_order_bounds_audit_v1'
MARKET = 'MarketOrder'
MISSING = 'ORDER_BOUNDS_UNPROVEN'
OLD_LEG = 'OLD_LEG_MINUTES_UNPROVEN'
LC, EC = 'LC2401', 'EC2404'


@dataclass(frozen=True)
class MarketBounds:
    contract: str
    trading_day: date
    minimum_open_lots: int
    maximum_per_market_order: int
    gross_daily_open_cap: int | None
    source: str
    policy: str
    order_type: str = MARKET


def market_bounds():
    """Supply only the independently reviewed LC2401 rank1 trading-day keys."""
    return _lc_bounds(portfolio.lc_market_order_evidence())


def _lc_bounds(proof):
    if proof['contract'] != LC or proof['market_only'] is not True:
        raise ValueError('BOUNDS100_LC_POLICY')
    return {
        (LC, date.fromisoformat(day), MARKET): MarketBounds(
            LC, date.fromisoformat(day), row['minimum_open'], row['maximum_per_market_order'],
            row['daily_opening_cap'], proof['source'], proof['version'],
        )
        for day, row in proof['rows'].items()
    }


def resolve(contract: str, trading_day: date, order_type: str, bounds):
    """The key uses a trading date assigned by the exchange session schedule."""
    if type(trading_day) is not date or order_type != MARKET:
        return None
    return bounds.get((contract, trading_day, order_type))


def _check_base(report):
    if (report['protocol'] != shared.PLAN or report['version'] != shared.VERSION or report['account'] is not None
            or tuple(report['products']) != shared.PRODUCTS or report['clock'] != shared.clock.RESULT
            or report['origin'] != shared.ORIGIN or set(report['windows']) != shared.PINS.keys()):
        raise ValueError('BOUNDS100_BASE')
    for name, data in report['windows'].items():
        lo, hi = map(date.fromisoformat, shared.WINDOWS[name])
        keys = [(r['product'], r['contract'], r['day'], r['role'], r['reason']) for r in data['gaps']]
        if (data['input'] != shared.PINS[name] or len(set(keys)) != len(keys)
                or Counter(f'{role}_{reason}' for _, _, _, role, reason in keys) != data['gate']
                or any(p not in shared.PRODUCTS or role not in ('rank1', 'outgoing')
                       or not lo <= date.fromisoformat(day) <= hi for p, _, day, role, _ in keys)):
            raise ValueError('BOUNDS100_WINDOW')


def _ec_daily(days):
    """Preserve the EC cumulative cap without giving its limit order market eligibility."""
    limit_days = ec_transition.LAUNCH_ORDER_DAYS | ec_transition.LAUNCH_EXTENSION_DAYS
    if not days <= limit_days:
        raise ValueError('BOUNDS100_EC_SCOPE')
    _, source, _, notices, terms = ec_reviewed.read(EC, sorted(days))
    for row in terms.values():
        if type(row['opening_cap']) is not int or row['opening_cap'] <= 0 or not notices.get(row['cap_notice']):
            raise ValueError('BOUNDS100_EC_DAILY_CAP')
    return source, terms


def report():
    frozen = shared.clock.chain.read(shared.OUTPUT, BASE)
    _check_base(frozen)
    lc = portfolio.lc_market_order_evidence()
    missing_lc = {day for day, row in lc['rows'].items() if row['original_generic'] is None}
    actual_lc = {r['day'] for r in frozen['windows']['2023']['gaps']
                 if (r['product'], r['contract'], r['role'], r['reason']) == ('lc', LC, 'rank1', MISSING)}
    if actual_lc != missing_lc or len(actual_lc) != lc['supplemented_days']:
        raise ValueError('BOUNDS100_LC_SHARED_INTERSECTION')
    bounds = _lc_bounds(lc)

    missing_ec = {date.fromisoformat(r['day']) for r in frozen['windows']['2023']['gaps']
                  if (r['product'], r['contract'], r['role'], r['reason']) == ('ec', EC, 'rank1', MISSING)}
    ec_source, ec = _ec_daily(missing_ec)
    contracts = {r['contract'] for data in frozen['windows'].values() for r in data['gaps'] if r['reason'] == MISSING}
    registry = {c for c in contracts if plus_costs._reviewed_terms(c, True) or c in ec_reviewed.FILES}
    if registry != {LC, EC}:
        raise ValueError('BOUNDS100_REVIEWED_SCOPE')

    windows = {}
    for name, data in frozen['windows'].items():
        reviewed, remaining = [], []
        for row in sorted(data['gaps'], key=lambda r: (r['day'], r['product'], r['contract'], r['role'], r['reason'])):
            if row['reason'] != MISSING:
                continue
            day = date.fromisoformat(row['day'])
            key = (row['product'], row['contract'], row['role'])
            sized = resolve(LC, day, MARKET, bounds) if key == ('lc', LC, 'rank1') and name == '2023' else None
            if sized is not None:
                reviewed.append(row | dict(status='MARKET_ONLY_PROVEN', market=asdict(sized)))
                continue
            limit_only = key == ('ec', EC, 'rank1') and name == '2023' and day in ec
            remaining.append(row | (dict(status='LIMIT_ONLY_REVIEWED', gross_daily_open_cap=ec[day]['opening_cap'],
                                         notice=ec[day]['cap_notice'], source=ec_source,
                                         policy=ec_reviewed.POLICY) if limit_only else
                                    dict(status='MARKET_ORDER_BOUNDS_UNPROVEN')))
        non_quantity = Counter(row['reason'] for row in data['gaps'] if row['reason'] != MISSING)
        summary = {
            'original_generic_gaps': len(reviewed) + len(remaining),
            'market_only_proven': len(reviewed),
            'market_not_executable_or_unproven': len(remaining),
            'market_bounds_unproven': sum(r['status'] == 'MARKET_ORDER_BOUNDS_UNPROVEN' for r in remaining),
            'limit_only_reviewed': sum(r['status'] == 'LIMIT_ONLY_REVIEWED' for r in remaining),
            'remaining_rank1_by_product': dict(sorted(Counter(
                r['product'] for r in remaining if r['role'] == 'rank1').items())),
            'remaining_outgoing_bounds': sum(r['role'] == 'outgoing' for r in remaining),
            'other_gaps': dict(non_quantity),
        }
        windows[name] = dict(summary=summary, market_only=reviewed, remaining=remaining)
    totals = Counter()
    for window in windows.values():
        totals.update({key: value for key, value in window['summary'].items() if type(value) is int})
    return dict(source=BASE, policy=VERSION, exact_reviewed_contracts=sorted(registry),
                windows=windows, totals=dict(totals), account=None)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--details', action='store_true')
    args = parser.parse_args()
    result = report()
    digest = shared.clock.chain.digest(result)
    if not args.details:
        result['windows'] = {name: data['summary'] for name, data in result['windows'].items()}
    print(json.dumps(result | dict(report_sha256=digest), default=str, ensure_ascii=False, sort_keys=True, indent=2))
