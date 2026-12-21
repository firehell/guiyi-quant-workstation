"""Fixed pre-order diagnostic on four sealed JM accounts."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_original_concentration94 as money
from scripts.research import subing_original_fence100 as fence

PLAN = '0b055fc1319f0dd1adef5f6ec05a8e6964c49156e6170f3aad652340541a9b63'
VERSION = 'subing_original101_frozen_pretrade_diagnostic_v1'
REVIEW = '9e9fe011ffe9228be7350d41de30bfcabda89e102603c99b5db6c4cd900e2530'
LOAD = {'rank59': fence.ref, 'fence': fence}
GROUPS = {'distance': ('RANK59_NEAR', 'FENCE_ONLY_NEAR'), 'risk': ('AT_OR_BELOW_REFERENCE', 'ABOVE_REFERENCE')}
TICK = timedelta(microseconds=1)
AT = datetime.fromisoformat


def check(ok, reason):
    if not ok:
        raise ValueError('PRETRADE101_' + reason)


def quarter(day):
    trade = date.fromisoformat(day)
    return f'{trade.year}Q{(trade.month - 1) // 3 + 1}'


def market_inputs():
    raw = (fence.chain.ROOT / 'docs/research/subing-original-pretrade101.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest() == PLAN, 'PROTOCOL')
    review = fence.ref.read(fence.OUTPUT, REVIEW)
    check((review['protocol'], review['signals'], review['market']) == (fence.PLAN, fence.SIGNALS, fence.MARKET)
          and review['accounts'] == {name: {str(t): p for t, p in mod.PINS.items()} for name, mod in LOAD.items()},
          'FROZEN_ACCOUNTS')
    old = fence.vote.load_market(fence.history.MARKET98)
    new = fence.ref.read(fence.OUTPUT/'market', fence.MARKET)
    check(new['protocol'] == fence.PLAN and new['control'] == fence.history.MARKET98
          and len(old) == len(new['rows']) == 1379, 'MARKET')
    cutoffs = {}
    for (stamp, a), b in zip(old.items(), new['rows'], strict=True):
        known = a['confirmed_at']
        check((AT(b['at']), AT(b['known_at']), b['target_source'], b['rank59'], D(b['height'])) ==
              (stamp, known, a['source'], a['votes']['rank59'], D(a['height']))
              and a['previous_source'] == b['previous_source'] and known == stamp + TICK
              and money.FIRST <= a['day'] <= money.LAST, 'CROSS_IDENTITY')
        if b['verdict'] != 'UNPROVEN':
            check(b['last_reference'] and AT(b['last_reference']) < stamp, 'STRICT_MARKET_PREFIX')
        a['verdict'] = b['verdict']
        cutoffs.setdefault(quarter(a['day']), known)
    check(len(cutoffs) == 13 and list(cutoffs.values()) == sorted(cutoffs.values()), 'QUARTERS')
    return old, cutoffs


def planned_risk(attempt):
    raw = tuple(attempt.get(k) for k in ('planned', 'cost_per_lot', 'budget'))
    if None in raw:
        return None, None
    number, per_lot, budget = raw
    cost, limit = D(per_lot), D(budget)
    check(type(number) is int and number > 0 and cost.is_finite() and cost > 0
          and limit.is_finite() and limit > 0, 'PREORDER_RISK')
    risk = number * cost
    return ('AT_OR_BELOW_REFERENCE' if risk <= limit else 'ABOVE_REFERENCE'), risk


@dataclass(frozen=True)
class Case:
    contract: str
    side: str
    trading_day: str
    known: datetime
    distance: str
    risk: str | None
    estimated_total: D | None
    planned_budget: str | None
    attempt_status: str
    unfilled_receipt: str | None
    outcome: str
    settled_at: datetime | None
    gross: D | None
    fees: D | None
    floating: D | None

    @property
    def net(self):
        return self.gross - self.fees if self.gross is not None else None

    @property
    def quarter(self):
        return quarter(self.trading_day)


def classify(book, rows, reviewed):
    """Link the pre-order facts and the independent native-round reconciliation."""
    ledger = money.Ledger(book)
    paths = ledger.rounds
    amounts = {r.anchor: r for r in reviewed}
    check(len(paths) == len(amounts) == len(reviewed), 'ROUND_COUNT')
    requests = {}
    for item in book['ledger_commands']:
        command = item['command']
        if command['kind'] != 'SubmitOpenings':
            continue
        value = command['value']
        request, = value['requests']
        check(request['decision_id'] not in requests and value['confirmed_at'] == request['confirmed_at'],
              'ORDER_IDENTITY')
        requests[request['decision_id']] = request

    result = []
    for a in book['attempts']:
        stamp, known = AT(a['at']), AT(a['known_at'])
        event = rows[stamp]
        check((a['contract'], a['side'], known) == (event['contract'], event['side'], event['confirmed_at'])
              and event['gap'] == 'D3' and known == stamp + TICK, 'ATTEMPT_SIGNAL')
        distance = 'RANK59_NEAR' if event['votes']['rank59'] == 'NEAR' else 'FENCE_ONLY_NEAR'
        check(distance == 'RANK59_NEAR' or event['verdict'] == 'NEAR', 'FENCE_ONLY')
        risk, planned = planned_risk(a)
        order_id = a.get('request_id')
        path = paths.get(order_id)
        if a['status'] == 'QUEUED':
            request = requests.pop(order_id)
            check((request['contract'], request['side'], request['confirmed_at'], request['quantity'],
                   D(request['risk_stop'])) == (a['contract'], a['side'], a['known_at'], a['planned'], D(a['stop']))
                  and risk is not None, 'ORDER_PLAN_BINDING')
        unfilled_receipt = None
        if path is None:
            outcome, settled, gross, fee, floating = 'NO_FILL', None, None, None, None
            if order_id:
                final = ledger.orders[order_id][-1]
                check(final['status'] in ('REJECTED', 'CANCELLED', 'EXPIRED')
                      and AT(final['at']) > known, 'UNFILLED_TERMINAL_RECEIPT')
                unfilled_receipt = final['status'] + ':' + final['reason']
        else:
            check(a['status'] == 'QUEUED' and path.signal_at == a['at'] and path.entered > known, 'ENTRY_RECEIPT')
            value = amounts.pop((a['contract'], a['side'], a['at']))
            outcome = 'CLOSED' if path.closed else 'OPEN_AT_END'
            settled = AT(path.closed['exit']) + TICK if path.closed else None
            check((settled is None) == bool(value.remainder), 'CLOSURE')
            gross, fee, floating = value.realized_gross, value.fees, value.floating
        result.append(Case(a['contract'], a['side'], event['day'], known, distance, risk, planned,
                           a.get('budget'), a['status'], unfilled_receipt, outcome, settled, gross, fee, floating))
    check(not requests and not amounts and len({(r.known, r.contract) for r in result}) == len(result), 'FULL_ROUNDS')
    return result


def aggregate(rows):
    closed = [r for r in rows if r.outcome == 'CLOSED']
    opened = [r for r in rows if r.outcome == 'OPEN_AT_END']
    realized = sum((r.net for r in closed), D(0))
    return dict(requests=len(rows), filled=len(closed)+len(opened), closed=len(closed),
                unfilled=dict(Counter(r.unfilled_receipt or r.attempt_status for r in rows if r.outcome == 'NO_FILL')),
                wins=sum(r.net > 0 for r in closed), losses=sum(r.net < 0 for r in closed),
                flat=sum(r.net == 0 for r in closed), closed_net=realized,
                mean_net=realized/len(closed) if closed else None,
                closed_fees=sum((r.fees for r in closed), D(0)),
                open=len(opened), open_realized=sum((r.net for r in opened), D(0)),
                open_floating=sum((r.floating for r in opened), D(0)),
                open_fees=sum((r.fees for r in opened), D(0)))


def split(rows, feature, scope=None):
    groups = defaultdict(list)
    for r in rows:
        groups[getattr(r, scope) if scope else 'all'].append(r)
    return {group: {label or 'UNPROVEN': aggregate([r for r in selection if getattr(r, feature) == label])
                    for label in (*GROUPS[feature], None)}
            for group, selection in sorted(groups.items())}


def repeat(table, feature):
    first, second = GROUPS[feature]
    paired = [(p[first]['mean_net'], p[second]['mean_net']) for p in table.values()
              if p[first]['closed'] and p[second]['closed']]
    return dict(total=len(table), paired=len(paired), first_better=sum(a > b for a, b in paired),
                second_better=sum(a < b for a, b in paired), equal=sum(a == b for a, b in paired))


def _prob(rows):
    return D(1 + sum(r.net > 0 for r in rows)) / (len(rows) + 2)


def forward(rows, cutoffs, feature, *, exclude_contract):
    """Only exited previous-quarter rounds can determine a current-quarter prediction."""
    closed = [r for r in rows if r.outcome == 'CLOSED']
    proofs = []
    for target in closed:
        cap = cutoffs[target.quarter]
        check(cap <= target.known, 'FORWARD_CUTOFF')
        donors = [r for r in closed if r.quarter < target.quarter and r.settled_at < cap
                  and (not exclude_contract or r.contract != target.contract)]
        label = getattr(target, feature)
        equal = [r for r in donors if getattr(r, feature) == label] if label is not None else []
        p = _prob(equal) if equal else None
        ref = _prob(donors) if equal else None
        proofs.append(dict(known=target.known, contract=target.contract, quarter=target.quarter, cap=cap,
                           last_training_exit=max((r.settled_at for r in donors), default=None),
                           training=len(donors), training_same=len(equal), group=label, prediction=p,
                           baseline=ref, win=int(target.net > 0)))
    scored = [r for r in proofs if r['prediction'] is not None]
    summary = {}
    for name, selection in [('all', scored), *((q, [r for r in scored if r['quarter'] == q]) for q in cutoffs)]:
        n = len(selection)
        summary[name] = dict(n=n, **{k: sum((r[k] - r['win']) ** 2 for r in selection) / n if n else None
                                     for k in ('prediction', 'baseline')})
    return dict(total_closed=len(proofs), with_prediction=len(scored),
                missing=len(proofs)-len(scored), brier=summary, rows=proofs)


def study():
    market, cutoffs = market_inputs()
    books = {(name, t): fence.ref.read(mod.OUTPUT/'accounts', mod.PINS[t])
             for name, mod in LOAD.items() for t in (1, 2)}
    terms = money._market(books.values())
    result = {}
    for (name, t), book in books.items():
        fence.prior.check_inputs(book, market, name, books['rank59', t], t, version=fence.VERSION)
        reviewed, costs = money._account(book, terms)
        rows = classify(book, market, reviewed)
        all_rows = aggregate(rows)
        check(all_rows['closed_net'] + all_rows['open_realized'] + all_rows['open_floating'] == D(book['settled_net'])
              and len(rows) == {'rank59': 341, 'fence': 507}[name], 'NUMERICAL_RECONCILIATION')
        features = {}
        for feature in GROUPS:
            entire = split(rows, feature)['all']
            contracts, quarters = (split(rows, feature, scope) for scope in ('contract', 'quarter'))
            features[feature] = dict(all=entire, contracts=contracts, quarters=quarters,
                                     repeats=dict(contracts=repeat(contracts, feature), quarters=repeat(quarters, feature)),
                                     forward=forward(rows, cutoffs, feature, exclude_contract=False),
                                     forward_other_contract=forward(rows, cutoffs, feature, exclude_contract=True))
        result[f'{name}/{t}'] = dict(account=LOAD[name].PINS[t], totals=all_rows, costs=costs,
                                    features=features, cases=rows)
    return dict(protocol=PLAN, policy=VERSION, market=fence.MARKET, review=REVIEW, cutoff=cutoffs, accounts=result)


def _json_default(value):
    if isinstance(value, Case):
        return vars(value) | {'net': value.net}
    return str(value)


def report_hash(report):
    raw = json.dumps(report, default=_json_default, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':')).encode()
    return sha256(raw).hexdigest()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--details', action='store_true')
    options = parser.parse_args()
    report = study()
    report['report_sha256'] = report_hash(report)
    if not options.details:
        for account in report['accounts'].values():
            del account['cases']
            for row in account['features'].values():
                for key in ('contracts', 'quarters'):
                    del row[key]
                for key in ('forward', 'forward_other_contract'):
                    del row[key]['rows']
    print(json.dumps(report, default=_json_default, ensure_ascii=False, indent=2))
