"""Reconcile payoff distributions across the frozen 51 and short54 account matrices."""
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
from statistics import median

from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_short54 as short
from scripts.research import subing_adaptive_walk51 as walk

ROOT = walk.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-56/payoff'
PLAN = '68b3270df99772889ab5b156a0be771d98ca1a3fb490afc87fc3041a713b546b'
MATRIX = '11275662cb9a6a1dd10b2f0ce4b3b67e0be8b71554aa85613b0ff3de3f7f144a'
BASE = holding.INDEX
ZERO = D(0)
MISSING = 'EVIDENCE_REQUIRED'
COSTS = tuple(walk.f.PROFILES)


def require(ok, reason):
    if not ok:
        raise ValueError('PAYOFF56_' + reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-adaptive-payoff56.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PLAN')
    walk.protocol()
    short.protocol()


def bounds(duration):
    return next((label for ceiling, label in ((5, '1–5'), (30, '6–30'), (120, '31–120'), (345, '121–345'))
                 if duration <= ceiling), '346+')


def distribution(values):
    values = sorted(values)
    n = len(values)
    winners = [v for v in values if v > 0]
    losses = [-v for v in reversed(values) if v < 0]
    profit, loss = sum(winners, ZERO), sum(losses, ZERO)
    total = profit-loss
    if not n:
        return dict(n=0, net=ZERO, expectancy=None, median=None, quartiles=None)
    return dict(n=n, net=total, expectancy=total/n, median=median(values),
                quartiles=[values[(k*n+3)//4-1] for k in (1, 2, 3)],
                low=values[0], high=values[-1], wins=len(winners), losses=len(losses),
                win_rate=D(len(winners))/n, gain=profit, loss=loss, profit_factor=profit/loss if loss else None,
                winner_top1=winners[-1]/profit if profit else None,
                winner_top3=sum(winners[-3:])/profit if profit else None,
                loser_top1=losses[-1]/loss if loss else None, loser_top3=sum(losses[-3:])/loss if loss else None,
                after_top_win_net=total-winners[-1] if winners else None,
                after_top_loss_net=total+losses[-1] if losses else None,
                after_top_win_mean=(total-winners[-1])/(n-1) if winners and n > 1 else None,
                after_top_loss_mean=(total+losses[-1])/(n-1) if losses and n > 1 else None)


class Market:
    def __init__(self, execution):
        clocks = defaultdict(list)
        latest = {}
        for minute in execution.minutes:
            b = minute.execution.bar
            clocks[b.physical_contract].append(b.bar_end)
            if minute.active_rank1:
                latest[b.physical_contract] = minute
        self.clocks = dict(clocks)
        self.last = next(x for x in reversed(execution.minutes) if x.active_rank1)
        self.settlements = execution.physical_settlement
        self.latest = latest

    def minutes(self, contract, enter, exit_):
        clocks = self.clocks[contract]
        first = bisect_right(clocks, enter)
        last = bisect_right(clocks, exit_)
        require(first > 0 and last > 0 and clocks[first-1] == enter and clocks[last-1] == exit_
                and last >= first, 'DURATION')
        return last-first


def round_receipts(run, market):
    ledger = holding.Ledger(run)
    positions = {x['position_id']: x for x in run['positions']}
    p9 = {entry['obligation']['intent_id']: entry['obligation']
          for entry in run['projections']['management_closes'] if entry['obligation'] is not None}
    result = []
    for path in ledger.rounds.values():
        legs = path.opening, *path.exits
        gross = sum((D(leg['gross']) for leg in legs), ZERO)
        fees = sum((D(leg['fee']) for leg in legs), ZERO)
        ordinary = path.closed is not None
        floating, floating_close = ZERO, ZERO
        reasons, order_at = (), None
        end_frequency = MISSING
        if ordinary:
            last = path.exits[-1]
            exit_at = walk.f.clock(last['fill_at'])
            command = ledger.exits.get(last['decision_id']) or p9.get(last['decision_id'])
            accepted, = [e for e in ledger.orders[last['decision_id']] if e['status']=='PENDING']
            order_at = walk.f.clock(accepted['at'])
            end_frequency = ledger.period(path, order_at).active_frequency
            if command is not None:
                require(command['confirmed_at'] == accepted['at'] and command['position_id'] == path.position,
                        'EXIT_REASON_BINDING')
                reasons = tuple(command['reasons'])
            elif accepted['reason'] != 'EXIT_OBLIGATION_RETAINED':
                reasons = (accepted['reason'],)
            reasons = reasons or (MISSING,)
        else:
            minute = market.latest[path.contract]
            position = positions[path.position]
            bar, terms = minute.execution.bar, minute.execution.facts
            exit_at = bar.bar_end
            require(exit_at == market.last.execution.bar.bar_end
                    and bar.physical_contract == position['contract'] and path.side == position['side'], 'MARK')
            sign = 1 if path.side == 'LONG' else -1
            day_settlement = market.settlements[path.contract, bar.trading_day]
            def mark(price):
                return sum((sign*(price-D(lot['price']))*lot['quantity']*terms.multiplier
                            for lot in position['lots']), ZERO)
            floating, floating_close = mark(day_settlement), mark(bar.close)
            end_frequency = ledger.period(path, exit_at+walk.base.p9.TICK).active_frequency
        duration = market.minutes(path.contract, path.entered, exit_at)
        realized = gross-fees
        require((ordinary and duration > 0 and realized == D(path.closed['net']))
                or (not ordinary and path.quantity(exit_at) > 0), 'ROUND')
        result.append(dict(signal=(run['fold'], path.contract, path.side, path.signal_at),
                           arm=run['arm'], cost=run['costs'], position=path.position, side=path.side,
                           closed=ordinary, begin=path.entered, end=exit_at, terminal_order_at=order_at,
                           terminal_reasons=reasons, manager=end_frequency, minutes=duration,
                           duration_group=bounds(duration) if ordinary else 'RIGHT_CENSORED',
                           gross=gross, fees=fees, realized=realized, floating=floating, floating_close=floating_close,
                           settled=realized+floating, close=realized+floating_close))
    daily = run['daily'][-1]
    require(sum(r['realized'] for r in result) == D(daily['cash'])-1_000_000
            and sum(r['settled'] for r in result) == D(run['settled_net'])
            and sum(r['close'] for r in result) == D(daily['close_equity'])-1_000_000
            and sum(r['fees'] for r in result) == D(run['fees']), 'ACCOUNT_CASH')
    opportunities = {(run['fold'], row['contract'], row['side'], row['at'])
                     for row in run['signal_decisions'] if row['action'].startswith('OPEN_')}
    require(len(opportunities) == len(run['attempts']) and all(r['signal'] in opportunities for r in result),
            'OPPORTUNITIES')
    return result, opportunities


def overview(rows, opportunities, arms=walk.ARMS):
    by_signal = defaultdict(list)
    closed_signals = defaultdict(list)
    for row in rows:
        by_signal[row['signal']].append(row)
        if row['closed']:
            closed_signals[row['signal']].append(row['realized'])
    eligible = {signal for signal, _ in opportunities}
    require(by_signal.keys() <= eligible and all(arm in arms for _, arm in opportunities)
            and len({(r['signal'], r['arm']) for r in rows}) == len(rows), 'SIGNAL_DEDUP')
    closed = [row for row in rows if row['closed']]
    pending = [row for row in rows if not row['closed']]
    settled = sum((r['settled'] for r in rows), ZERO)
    close = sum((r['close'] for r in rows), ZERO)
    matched = [sum((r['settled'] for r in by_signal.get(signal, ())), ZERO)/len(arms) for signal in eligible]
    dedup_closed = {signal: sum(v)/len(v) for signal, v in closed_signals.items()}
    sorted_closed = sorted(dedup_closed.items(), key=lambda pair: (pair[1], pair[0]))
    return dict(occurrences=len(rows), distinct_filled_signals=len(by_signal), closed=len(closed),
                closed_signals=len(closed_signals), open_rounds=len(pending), eligible_occurrences=len(opportunities),
                eligible_signals=len(eligible), no_fill_signals=len(eligible)-len(by_signal),
                net_realized=sum((r['realized'] for r in rows), ZERO), gross=sum((r['gross'] for r in rows), ZERO),
                fees=sum((r['fees'] for r in rows), ZERO), settled=settled, close=close,
                open_realized=sum((r['realized'] for r in pending), ZERO),
                open_settled=sum((r['settled'] for r in pending), ZERO),
                open_close=sum((r['close'] for r in pending), ZERO),
                marked_per_eligible=settled/len(opportunities) if opportunities else None,
                closed_distribution=distribution(r['realized'] for r in closed),
                dedup_closed_distribution=distribution(dedup_closed.values()),
                low_signals=[(key, value) for key, value in sorted_closed[:3] if value < 0],
                high_signals=[(key, value) for key, value in reversed(sorted_closed[-3:]) if value > 0],
                dedup_marked_distribution=distribution(matched))


def strata(rows, field):
    groups = defaultdict(list)
    for row in rows:
        value = row[field]
        label = (' / '.join(value) or 'RIGHT_CENSORED') if isinstance(value, tuple) else value
        groups[label].append(row)
    result = {}
    for key, values in sorted(groups.items()):
        selector = defaultdict(list)
        for row in values:
            if row['closed']:
                selector[row['signal']].append(row['realized'])
        result[key] = dict(occurrences=len(values), signals=len({r['signal'] for r in values}),
                           gross=sum(r['gross'] for r in values), fees=sum(r['fees'] for r in values),
                           realized=sum(r['realized'] for r in values), marked=sum(r['settled'] for r in values),
                           open_rounds=sum(not r['closed'] for r in values),
                           closed=distribution(r['realized'] for r in values if r['closed']),
                           dedup_closed=distribution(sum(v)/len(v) for v in selector.values()))
    return result


def paired(original, candidate, *, across_arms=False):
    data = defaultdict(list)
    lookup = []
    for rows in (original, candidate):
        index = {(None if across_arms else r['arm'], r['signal']): r for r in rows}
        require(len(index) == len(rows), 'PAIR_KEYS')
        lookup.append(index)
    base, new = lookup
    for key in base.keys() | new.keys():
        b, s = base.get(key), new.get(key)
        cohort = 'COMMON' if b and s else 'BASE_ONLY' if b else 'CANDIDATE_ONLY'
        data[cohort].append((key, b, s))
    result = {}
    for name, rows in sorted(data.items()):
        differences = defaultdict(list)
        for (_, signal), b, s in rows:
            differences[signal].append((s['settled'] if s else ZERO)-(b['settled'] if b else ZERO))
        result[name] = dict(occurrences=len(rows), signals=len(differences),
                            base_settled=sum(b['settled'] for _, b, _ in rows if b),
                            candidate_settled=sum(s['settled'] for _, _, s in rows if s),
                            delta=sum(sum(v) for v in differences.values()),
                            open_base=sum(not b['closed'] for _, b, _ in rows if b),
                            open_candidate=sum(not s['closed'] for _, _, s in rows if s),
                            dedup_signal_delta=distribution(sum(v)/len(v) for v in differences.values()))
    return result


def study():
    check_plan()
    matrix = holding.read(short.OUTPUT, MATRIX)
    parent = holding.read(walk.OUTPUT, BASE)
    require(matrix['protocol'] == short.PLAN and matrix['original_index'] == BASE
            and parent['protocol'] == walk.PLAN, 'SOURCE')
    accounts, views, opportunities, details = set(), defaultdict(list), defaultdict(set), []
    groups = {(r['fold'], r['arm'], r['cost']): r for r in matrix['groups']}
    require(len(matrix['groups']) == len(groups) == 48, 'DESIGN')
    for fold in walk.FOLDS:
        market = Market(walk.execution.read_fold(walk.TERMS[fold]))
        for arm in walk.ARMS:
            for cost in COSTS:
                group = groups[fold, arm, cost]
                require(group['original'] == parent['results'][str(fold)]['groups'][arm][cost]['account'], 'BASE_JOIN')
                anchor = None
                for policy, directory, identity in (('base', walk.OUTPUT, group['original']),
                                                    ('short54', short.OUTPUT, group['candidate'])):
                    run = holding.read(directory/'accounts', identity)
                    require(identity not in accounts and
                            (run['fold'], run['arm'], run['costs'], run['terms'], run['fold_sha']) ==
                            (fold, arm, cost, walk.TERMS[fold], walk.FOLDS[fold])
                            and run['protocol'] == (walk.PLAN if policy == 'base' else short.PLAN), 'RECEIPT')
                    accounts.add(identity)
                    rows, offered = round_receipts(run, market)
                    if anchor is None:
                        anchor = offered
                    require(anchor == offered, 'PAIR_OPPORTUNITIES')
                    views[policy, cost].extend(rows)
                    opportunities[policy, cost].update((signal, arm) for signal in offered)
                    details.append(dict(fold=fold, arm=arm, cost=cost, policy=policy, account=identity,
                                        opportunities=sorted(offered), rounds=rows))
    require(len(accounts) == 96, 'ACCOUNT_MATRIX')
    summaries = {}
    for (policy, cost), rows in sorted(views.items()):
        universe = opportunities[policy, cost]
        summaries[f'{policy}:{cost}'] = dict(overall=overview(rows, universe),
            by_side={side: overview([r for r in rows if r['side'] == side],
                                    {(k, a) for k, a in universe if k[2] == side}) for side in ('LONG', 'SHORT')},
            by_arm={a: overview([r for r in rows if r['arm'] == a],
                                {(k, owner) for k, owner in universe if owner == a}, (a,)) for a in walk.ARMS},
            facets={side: {field: strata([r for r in rows if r['side'] == side], field)
                                    for field in ('terminal_reasons', 'manager', 'duration_group')}
                    for side in ('LONG', 'SHORT')})
    pairs = {cost: paired(views['base', cost], views['short54', cost]) for cost in COSTS}
    geometry = {f'{policy}:{cost}': paired([r for r in rows if r['arm']=='ref'],
                                         [r for r in rows if r['arm']=='A'], across_arms=True)
                for (policy, cost), rows in sorted(views.items())}
    return dict(protocol=PLAN, base=BASE, candidate=MATRIX, accounts=len(accounts), summaries=summaries,
                settlement_pairs=pairs, geometry_pairs=geometry, receipts=details)


if __name__ == '__main__':
    print(walk.base.entry.store(OUTPUT, study()))
