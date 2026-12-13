"""Audit whole-round concentration in four frozen development candidates."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal as D
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.paper import FeeSchedule
from scripts.research import subing_adaptive_account47 as opened
from scripts.research import subing_adaptive_walk51 as walk
from scripts.research import subing_original_replay89 as old
from scripts.research import subing_original_replay92 as new
from scripts.research.subing_adaptive_holding53 import Ledger, read


INITIAL = D(1_000_000)
FIRST, LAST = '2023-01-03', '2026-03-31'
COUNTS = (1, 3, 5)
FILL_KEYS = ('contract', 'trading_day', 'fill_at')


def check(condition, reason):
    if not condition:
        raise ValueError(f'CONCENTRATION94_{reason}')


@dataclass(frozen=True)
class Round:
    anchor: tuple[str, str, str]
    realized_gross: D
    fees: D
    floating: D = D(0)
    remainder: int = 0

    @property
    def net(self):
        return self.realized_gross - self.fees + self.floating


def _market(books):
    wanted = defaultdict(set)
    for book in books:
        for fill in book['fills']:
            contract, day, stamp = (fill[key] for key in FILL_KEYS)
            wanted[contract, day].add(stamp)
        for position in book['positions']:
            wanted[position['contract'], LAST].add(book['daily'][-1]['at'])
    terms_pins = list(walk.TERMS.values())
    identity = payload_hash([opened.YEAR, opened.TERMS, payload_hash(terms_pins)])
    check(all(book['terms'] == identity for book in books), 'EXECUTION_SNAPSHOT')
    folders = [(opened.inputs.OUTPUT / 'jm', pin) for pin in (opened.YEAR, opened.TERMS)]
    folders.extend((walk.execution.OUTPUT, pin) for pin in terms_pins)
    prices, terms = {}, {}
    for folder, pin in folders:
        snapshot = read(folder, pin)
        for proof in snapshot['days']:
            key = proof.get('contract', snapshot.get('contract')), proof['day']
            if key not in wanted:
                continue
            fact = proof['terms']['facts']
            check(key not in terms and (fact['physical_contract'], fact['trading_day']) == key
                  and FIRST <= key[1] <= LAST, 'DATED_TERMS')
            fees = fact['fees']
            schedule = FeeSchedule(**{k: D(v) for k, v in fees.items() if k != 'source_id'},
                                   source_id=fees['source_id'])
            terms[key] = (fact['source_id'], schedule, D(fact['multiplier']), D(fact['tick_size']),
                          D(proof['terms']['settlement']))
            for bar in proof['bars']:
                if bar['bar_end'] in wanted[key]:
                    price_key = (*key, bar['bar_end'])
                    check(price_key not in prices and bar['trading_day'] == key[1], 'MINUTE_IDENTITY')
                    prices[price_key] = D(bar['close'])
    check(terms.keys() == wanted.keys() and prices.keys() == {(*key, at) for key, stamps in wanted.items()
                                                              for at in stamps}, 'EXECUTION_COVERAGE')
    return prices, terms


def _account(book, market):
    prices, terms = market
    terminal = book['daily'][-1]
    check(len(book['daily']) == 783 and book['daily'][0]['day'] == FIRST and terminal['day'] == LAST
          and book['minute_count'] == 270720 and len(book['switches']) == 9 and not book['withheld'], 'WINDOW')
    positions = {p['position_id']: p for p in book['positions']}
    check(len(positions) == len(book['positions']) <= 1, 'TERMINAL_POSITION')
    fee_kinds = defaultdict(D)
    slippage = D(0)
    rounds = []
    for path in Ledger(book).rounds.values():
        opening = path.opening
        sign = 1 if path.side == 'LONG' else -1
        price, open_day = D(opening['price']), opening['trading_day']
        gross = fees = D(0)
        for leg in (opening, *path.exits):
            key = leg['contract'], leg['trading_day']
            source, fee, multiplier, tick, _ = terms[key]
            opened_leg = leg is opening
            expected_kind = 'open' if opened_leg else ('close_today' if open_day == key[1] else 'close')
            impact = tick * book['slippage_ticks']
            fill, quantity = D(leg['price']), leg['quantity']
            minute_close = prices[(*key, leg['fill_at'])]
            expected_fee = fee.amount(expected_kind, fill, multiplier) * D(book['fee_factor']) * quantity
            expected_gross = D(0) if opened_leg else sign * (fill - price) * multiplier * quantity
            check((leg['execution_source'], leg['fee_source'], leg['fee_kind'], D(leg['fee']), D(leg['gross'])) ==
                  (source, fee.source_id, expected_kind, expected_fee, expected_gross)
                  and fill == minute_close + sign * impact * (1 if opened_leg else -1), 'FILL_MONEY_OR_CLOCK')
            gross += expected_gross
            fees += expected_fee
            fee_kinds[expected_kind] += expected_fee
            slippage += impact * multiplier * quantity
        balance = path.quantity(old.at(terminal['at']))
        floating = D(0)
        if balance:
            position = positions.pop(path.position)
            _, _, multiplier, _, settlement = terms[path.contract, LAST]
            lots = position['lots']
            check(position['contract'] == path.contract and position['side'] == path.side
                  and sum(lot['quantity'] for lot in lots) == balance == terminal['open_quantity']
                  and all((D(lot['price']), lot['trading_day']) == (price, open_day) for lot in lots)
                  and settlement == D(terminal['settlement']), 'TERMINAL_MARK')
            floating = sign * (settlement - price) * multiplier * balance
            closing = sign * (prices[path.contract, LAST, terminal['at']] - price) * multiplier * balance
            check(D(terminal['close_equity']) - D(terminal['cash']) == closing, 'TERMINAL_CLOSE_MARK')
        rounds.append(Round((path.contract, path.side, path.signal_at), gross, fees, floating, balance))
    net = sum(r.net for r in rounds)
    gross = sum(r.realized_gross for r in rounds)
    cost = sum(r.fees for r in rounds)
    check(not positions and gross == D(book['gross']) and cost == D(book['fees'])
          and net == D(book['settled_net']) == D(terminal['equity']) - INITIAL
          and gross - cost == D(terminal['cash']) - INITIAL
          and sum(row.remainder for row in rounds) == book['ending_lots'], 'RECONCILIATION')
    return rounds, dict(fees=cost, fees_by_kind=dict(fee_kinds), realized_gross=gross,
                        traded_slippage=slippage, drawdown=D(book['minute_drawdown']),
                        fill_count=len(book['fills']), marked_rounds=[asdict(r) for r in rounds if r.remainder])


def concentration(rounds):
    check(len({r.anchor for r in rounds}) == len(rounds), 'DUPLICATE_ROUND')
    net = sum((r.net for r in rounds), D(0))
    winners = sorted((r for r in rounds if r.net > 0), key=lambda r: (-r.net, r.anchor))
    losers = sorted((r for r in rounds if r.net < 0), key=lambda r: (r.net, r.anchor))
    gain = sum((r.net for r in winners), D(0))
    loss = -sum((r.net for r in losers), D(0))

    def stress(tail, pool, count):
        removed = sum((r.net for r in tail[:count]), D(0))
        return dict(count=len(tail[:count]), removed=removed, remaining=net-removed,
                    share=abs(removed)/pool if pool else None)

    return dict(net=net, rounds=len(rounds), winning=len(winners), losing=len(losers),
                positive_net_pool=gain, negative_net_pool=loss,
                top={n: stress(winners, gain, n) for n in COUNTS},
                bottom={n: stress(losers, loss, n) for n in COUNTS},
                winners=[dict(anchor=r.anchor, net=r.net) for r in winners[:5]],
                losers=[dict(anchor=r.anchor, net=r.net) for r in losers[:5]])


def bridge(left, right):
    a = {r.anchor: r.net for r in left}
    b = {r.anchor: r.net for r in right}
    groups = dict(common=(len(a.keys() & b.keys()), sum(b[k]-a[k] for k in a.keys() & b.keys())),
                  left_only=(len(a.keys() - b.keys()), -sum(a[k] for k in a.keys() - b.keys())),
                  right_only=(len(b.keys() - a.keys()), sum(b[k] for k in b.keys() - a.keys())))
    check(sum(g[1] for g in groups.values()) == sum(b.values()) - sum(a.values()), 'COMMON_ROUND_BRIDGE')
    return groups


def study():
    books = {}
    for name, version in (('89', old), ('92', new)):
        for ticks, pin in version.PINS.items():
            book = read(version.OUTPUT/'accounts', pin)
            check(book['mode'] == version.VERSION and book['protocol'] == version.PLAN
                  and book['slippage_ticks'] == ticks and D(book['fee_factor']) == 1, 'ACCOUNT_IDENTITY')
            books[name, ticks] = book
    facts = _market(books.values())
    rounds, stats, comparisons = {}, {}, {}
    for (name, ticks), book in books.items():
        rows, detail = _account(book, facts)
        rounds[name, ticks] = rows
        stats[f'{name}/{ticks}'] = dict(concentration(rows), **detail,
                                      account=(old if name == '89' else new).PINS[ticks])
    for name in ('89', '92'):
        check(books[name, 1]['signal_decisions'] == books[name, 2]['signal_decisions'], 'COST_SIGNAL_PAIR')
        comparisons[name] = bridge(rounds[name, 1], rounds[name, 2])
    return dict(accounts=stats, tick_change=comparisons)


if __name__ == '__main__':
    print(json.dumps(_wire(study()), ensure_ascii=False, sort_keys=True, indent=2))
