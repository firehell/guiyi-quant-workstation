"""Explain the continuous account cost gap from verified physical legs and orders."""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_cost52 as bridge
from scripts.research import subing_adaptive_holding53 as holding

ROOT = continuous.w.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-57/drag'
SOURCE = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
PLAN = '50bc7af9f45e84b183b32fc52ba041daa4e8f80b19805cd41c683abc55f8af25'
COSTS = tuple(bridge.PROFILES)
ZERO = D(0)
CLOCK = continuous.AT


def require(ok, reason):
    if not ok:
        raise ValueError('DRAG57_' + reason)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-drag57.md').read_bytes()
    stable, tag, _ = raw.partition('\n## 结果\n'.encode())
    require(tag and sha256(stable).hexdigest() == PLAN, 'PLAN')


def price_cash_effect(side, opening, size, multiplier, actual, normalized):
    signed_quantity = size if (side == 'LONG') == opening else -size
    return -signed_quantity*multiplier*(actual-normalized)


def price_legs(report, minutes):
    ledger = holding.Ledger(report)
    result = {}
    factor, ticks = bridge.PROFILES[report['costs']]
    for path in ledger.rounds.values():
        key = path.contract, path.side, CLOCK(path.signal_at)
        require(key not in result, 'ROUND_KEY')
        priced = []
        for leg in (path.opening, *path.exits):
            clock = CLOCK(leg['fill_at'])
            m = minutes[path.contract, clock]
            bar, terms = m.execution.bar, m.execution.facts
            opening = leg['action']=='OPEN'
            actual = D(leg['price'])
            one_tick = bridge.signed_quote(m, path.side, opening, 1)
            size = leg['quantity']
            before = terms.fees.amount(leg['fee_kind'], actual, terms.multiplier)*size
            normal = terms.fees.amount(leg['fee_kind'], one_tick, terms.multiplier)*size
            fee = D(leg['fee'])
            require(actual == bridge.signed_quote(m, path.side, opening, ticks)
                    and fee == before*factor, 'LEG_COST')
            priced.append(dict(fill_id=leg['fill_id'], decision_id=leg['decision_id'], at=clock,
                               action=leg['action'], quantity=size, market_close=bar.close, price=actual,
                               one_tick=one_tick, gross=D(leg['gross']), fee=fee, fee_kind=leg['fee_kind'],
                               rate_effect=before-fee, quote_cash_effect=price_cash_effect(
                                   path.side, opening, size, terms.multiplier, actual, one_tick),
                               fee_notional_effect=normal-before, physical_source=bar.source_identity))
        result[key] = priced
    return result


def enrich(row, actual_base, actual_pressure):
    key = tuple(row['anchor'])
    b, s = actual_base.get(key, ()), actual_pressure.get(key, ())
    require(sum((x['rate_effect'] for x in s), ZERO) == row['rate']
            and sum((x['quote_cash_effect']+x['fee_notional_effect'] for x in s), ZERO) ==
            row['slippage_realized']+row['slippage_open_basis'], 'LEG_BRIDGE')
    witness = row['outside_opening_quote']
    if b and s:
        group = 'SAME_LEGS' if row['cause']=='SAME_PATH' else 'CHANGED_COMMON_LEGS'
        mechanism = group
    elif b:
        group = 'BASE_ONLY'
        mechanism = row['cause'].split(':', 1)[-1]
        if witness is not None and not witness['same_minute_as_base']:
            mechanism = 'OUTSIDE_BAR_DIFFERENT_MINUTE'
    else:
        group = 'PRESSURE_ONLY'
        mechanism = row['cause'].split(':', 1)[-1]
    row.update(group=group, mechanism=mechanism, base_legs=b, stress_legs=s,
               base_marked=sum((x['gross']-x['fee'] for x in b), ZERO)+row['base_floating'],
               stress_marked=sum((x['gross']-x['fee'] for x in s), ZERO)+row['stress_floating'])
    require(row['stress_marked']-row['base_marked'] == row['net'], 'ROUND_NET')
    return row


def summarized(rows):
    direction = defaultdict(lambda: dict(rounds=0, delta=ZERO, gains=ZERO, losses=ZERO))
    mechanisms = defaultdict(lambda: dict(rounds=0, delta=ZERO, marked_base=ZERO, marked_pressure=ZERO))
    groups = defaultdict(lambda: dict(rounds=0, delta=ZERO))
    for r in rows:
        side = direction[r['anchor'][1]]
        side['rounds'] += 1
        side['delta'] += r['net']
        side['gains'] += max(r['net'], ZERO)
        side['losses'] += min(r['net'], ZERO)
        grouping = groups[r['group']]
        grouping['rounds'] += 1
        grouping['delta'] += r['net']
        subgroup = mechanisms[r['group'],r['mechanism']]
        subgroup['rounds'] += 1
        subgroup['delta'] += r['net']
        subgroup['marked_base'] += r['base_marked']
        subgroup['marked_pressure'] += r['stress_marked']
    return dict(groups=dict(groups), by_direction=dict(direction),
                mechanisms=[dict(group=g, reason=why, **result)
                            for (g,why),result in sorted(mechanisms.items())])


def run_pair(base, pressure, traces, priced, minutes):
    ticks = bridge.PROFILES[pressure['costs']][1]
    raw = bridge.compare(traces['base'], traces[pressure['costs']], minutes, ticks)
    rows = [enrich(row, priced['base'], priced[pressure['costs']]) for row in raw['rounds']]
    b, s = D(base['settled_net']), D(pressure['settled_net'])
    b_close, s_close = (D(r['daily'][-1]['close_equity'])-1_000_000 for r in (base, pressure))
    b_cash, s_cash = (D(r['daily'][-1]['cash'])-1_000_000 for r in (base, pressure))
    effects = raw['totals']
    direct = sum(effects[k] for k in ('rate','slippage_realized','slippage_open_basis'))
    require(effects['net'] == s-b and raw['close_net'] == s_close-b_close and
            sum(r['net'] for r in rows) == s-b, 'PAIR_TOTAL')
    adverse = sorted((r for r in rows if r['net'] < 0),key=lambda r:(r['net'], r['anchor']))
    strongest = adverse[0] if adverse else None
    return dict(base_net=b, stress_net=s, base_realized=b_cash, stressed_realized=s_cash,
                base_close=b_close, stressed_close=s_close, base_lots=base['ending_lots'],
                stress_lots=pressure['ending_lots'], exact=effects, direct=direct,
                base_net_plus_direct_on_stress_legs=b+direct, close_delta=raw['close_net'], **summarized(rows),
                stress_without_worst_difference=s-strongest['net'] if strongest else s,
                worst=strongest['anchor'] if strongest else None,
                outside_exit_quote_rounds=sum(bool(r['outside_exit_quotes']) for r in rows if r['group']=='CHANGED_COMMON_LEGS'),
                rounds=rows)


def study():
    protocol()
    matrix = holding.read(continuous.OUTPUT, SOURCE)
    require((matrix['protocol'], matrix['version'], tuple(matrix['terms']), tuple(matrix['folds'])) ==
            (continuous.PLAN, continuous.VERSION, tuple(continuous.w.TERMS.values()), tuple(continuous.w.FOLDS.values())),
            'SOURCE')
    source_map = {(r['arm'],r['mode'],r['cost']):r['account'] for r in matrix['groups']}
    require(set(source_map)==set(continuous.scope()) and len(source_map)==len(set(source_map.values()))==19, 'MATRIX')
    ex = continuous.merge_execution([continuous.w.execution.read_fold(continuous.w.TERMS[n])
                                     for n in continuous.FOLDS])
    minute = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    settlement = ex.settlement[end.execution.bar.trading_day]
    result = {}
    for arm in continuous.ARMS:
        for mode in ('control','short'):
            accounts = {cost:holding.read(continuous.OUTPUT/'accounts',source_map[arm,mode,cost]) for cost in COSTS}
            require(all((r['arm'],r['mode'],r['costs'],r['protocol'],r['terms'],r['minute_count']) ==
                        (arm,mode,cost,continuous.PLAN,ex.sources['snapshot'],len(minute))
                        and r['signal_decisions']==accounts['base']['signal_decisions']
                        and r['factors']==accounts['base']['factors'] and r['scale']==accounts['base']['scale']
                        and [d['day'] for d in r['daily']]==list(map(str,sorted(ex.settlement)))
                        for cost,r in accounts.items()), 'ACCOUNT')
            traces = {cost:bridge.trace(r,minute,end,settlement) for cost,r in accounts.items()}
            priced = {cost:price_legs(r,minute) for cost,r in accounts.items()}
            for cost in ('medium','high'):
                result[f'{arm}:{mode}:{cost}'] = dict(original=source_map[arm,mode,'base'],
                    pressure=source_map[arm,mode,cost], **run_pair(accounts['base'], accounts[cost], traces, priced, minute))
    singleton, = [r for r in matrix['groups'] if (r['arm'],r['mode'],r['cost'])==('ref','long','base')]
    return dict(protocol=PLAN, source=SOURCE, available_comparisons=len(result), comparisons=result,
                unpaired=dict(account=singleton['account'], arm=singleton['arm'], mode=singleton['mode'],
                              cost=singleton['cost'], net=singleton['net'], lots=singleton['lots']))


if __name__ == '__main__':
    print(continuous.base.entry.store(OUTPUT,study()))
