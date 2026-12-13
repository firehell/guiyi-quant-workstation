"""Read-only Original decisions on the physical two-day shared account market."""
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from types import SimpleNamespace

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.indicators.subing_ths import SubingThs15mKernel
from guiyi_quant.subing_original.account import ResearchPolicy
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_original_basis25 as basis25
from scripts.research import subing_original_clock_check as clock
from scripts.research.subing_original_discipline80 import strict_opening
from scripts.research import subing_original_portfolio25 as previous
from scripts.research import subing_original_shared_replay as shared


D = Decimal
AT = datetime.fromisoformat
TICK = timedelta(microseconds=1)
RUN = 'subing-original-portfolio84-strict'
POLICY = ResearchPolicy(TRADING_PRODUCTS)
OUTPUT = shared.OUTPUT.parents[1] / 'subing-original-84' / 'portfolio'
OPEN = {'OPEN_LONG', 'OPEN_SHORT', 'OPEN'}


def require(condition, reason):
    if not condition:
        raise ValueError('PORTFOLIO84_' + reason)


def independent_crosses(market, *, until=None):
    """Rebuild the market-only cross inventory through the requested cutoff."""
    crosses = {}
    for product, periods in sorted(market['rows'].items()):
        require(set(periods) == set(clock.FREQUENCIES), 'PERIOD_COVERAGE')
        for frequency, rows in periods.items():
            kernel = SubingThs15mKernel(frequency=frequency)
            state, prior, previous_source = kernel.initial_state(), None, '0' * 64
            for row in rows:
                at = AT(row['bar_end'])
                if until is not None and at > until:
                    break
                raw = clock._raw(row)
                state, value = kernel.step(state, float(raw['close']), bar_end=raw['bar_end'])
                source = clock.DIGEST((previous_source, raw))
                if row['trading_day'] in shared.DAYS and prior is not None and value.ready:
                    dif, dea = D(str(value.dif)), D(str(value.dea))
                    point = cross_point((prior['dif'], prior['dea']), dif, dea)
                    if point.cross in ('GOLDEN', 'DEATH'):
                        side = 'LONG' if point.cross == 'GOLDEN' else 'SHORT'
                        key = product, row['contract'], frequency, at
                        require(key not in crosses, 'DUPLICATE_MARKET_CROSS')
                        ema = D(str(value.ema21))
                        crosses[key] = dict(day=row['trading_day'], side=side, close=D(raw['close']), ema=ema,
                                            source=source, previous_at=prior['at'], dif=dif, dea=dea,
                                            slope=ema-prior['ema'], height=D(str(point.height)),
                                            volume=D(raw['volume']), previous_volume=prior['volume'])
                prior = (dict(at=at, dif=D(str(value.dif)), dea=D(str(value.dea)), ema=D(str(value.ema21)),
                              volume=D(raw['volume'])) if value.ready else None)
                previous_source = source
    return crosses


def bind_signals(rows, crosses):
    """Fail when an autonomous decision omits, duplicates or changes a market crossing."""
    groups, keys, ids = defaultdict(list), set(), set()
    for row in rows:
        at, known = AT(row['bar_end']), AT(row['confirmed_at'])
        key = row['product'], row['contract'], row['frequency'], at
        fact = crosses.get(key)
        require(at.utcoffset() is not None and known == at + TICK and fact is not None and key not in keys
                and row['event_id'] not in ids,
                'SIGNAL_CLOCK_OR_IDENTITY')
        stamp = f'{key[0]}:{key[1]}:{key[2]}:'
        prior_at = fact['previous_at']
        require(row['event_id'] == row['source'] == stamp + at.isoformat()
                and row['previous_source'] == stamp + prior_at.isoformat()
                and AT(row['previous_at']) == prior_at and AT(row['previous_confirmed_at']) == prior_at + TICK < at
                and row['indicator_prefix_source'] == fact['source'], 'INDICATOR_PREFIX_SOURCE')
        require((row['trading_day'], row['side'], D(row['close']), D(row['ema']))
                == (fact['day'], fact['side'], fact['close'], fact['ema'])
                and all(D(row[r]) == fact[c] for r, c in (('dif', 'dif'), ('dea', 'dea'), ('height', 'height'),
                         ('local_slope', 'slope'), ('actual_volume', 'volume'),
                         ('previous_volume', 'previous_volume'))), 'SIGNAL_VALUES')
        require(row['reason'] and row['action'] and not row.get('intent'), 'SIGNAL_VERDICT_OR_PREEXISTING_INTENT')
        keys.add(key)
        ids.add(row['event_id'])
        groups[at].append((row, fact))
    require(keys == crosses.keys(), 'OMITTED_CROSS')
    return dict(groups)


def bind_ranges(market, calendar, rows):
    """Replay P17 from the sealed 15m/canonical session prefix independently of entry decisions."""
    windows = {(item.contract, str(item.sessions[0].trading_day)): item.sessions for item in calendar}
    fifteen = defaultdict(list)
    for product, periods in market['rows'].items():
        for bar in periods['15m']:
            if bar['trading_day'] in shared.DAYS:
                at = AT(bar['bar_end'])
                contract = bar['contract']
                fifteen[contract, bar['trading_day']].append(dict(
                    bar, confirmed_at=(at+TICK).isoformat(), quality='VERIFIED', completed=True,
                    source=f'{product}:{contract}:15m:{at.isoformat()}'))
    for row in rows:
        product, contract, day = row['product'], row['contract'], row['trading_day']
        session = windows[contract, day]
        tape = SimpleNamespace(product=product, contract=contract, days={day: fifteen[contract, day]})
        finding = strict_opening(tape, dict(row, physical_contract=contract, direction=row['side']), session)
        known = [bar for bar in fifteen[contract, day] if AT(bar['confirmed_at']) <= AT(row['confirmed_at'])]
        require((row['range_reason'], row['range_exit'], row['opening_count'], row['opening_anchor'],
                 row['session_source']) == (finding.reason, _wire(finding.first_exit_at), len(known),
                                            known[0]['source'] if known else None, session[0].source_identity),
                'P17_REPLAY')


def open_gate(book, row, fact):
    """Report each failed condition. Stop if a genuinely ready opening lacks an execution route."""
    product, contract, at = row['product'], row['contract'], AT(row['bar_end'])
    if row['action'] not in OPEN:
        return dict(result='NO_ORIGINAL_ENTRY', detail=row['reason'])
    require(row['action'] in ('OPEN', 'OPEN_' + row['side']), 'ENTRY_SIDE')
    if row['range_reason'] != 'P17_RANGE_EXIT_CONFIRMED':
        return dict(result='P17_NOT_PROVEN', detail=row['range_reason'])
    occupied = any(book.marks[c].execution.bar.product == product
                   for collection in (book.positions, book.pending_opens, book.pending_exits) for c in collection)
    if occupied:
        return dict(result='SAME_PRODUCT_POSITION_OR_PENDING_ORDER')
    if reason := book._gate(product):
        return dict(result=reason)
    basis = previous.ledger.account.Basis(contract, row['side'], row['frequency'], at, fact['ema'], fact['source'])
    plan = book.estimate(basis)
    if plan.status != 'P6_RISK_ESTIMATED':
        return dict(result=plan.status, p6=asdict(plan))
    raise ValueError('PORTFOLIO84_QUALIFIED_ENTRY_REQUIRES_VALIDATED_HOLDING_AND_ORDER_ROUTE:' + row['event_id'])


def day_end(book, final_marks):
    """Independently reconcile the flat book and the completed physical close marks."""
    require(book.last_at == max(final_marks.values()) and not any((book.pending_opens, book.pending_exits,
            book.positions, book.fills, book.order_events, book.risk.halted_products,
            book.reviews, book.day_loss_triggers, book.closed_rounds)), 'NOT_FLAT_DAY_END')
    marks = {}
    for contract, end in final_marks.items():
        mark = book.marks[contract].execution.bar
        require(mark.bar_end == end and mark.trading_day == book.day and book.rank1[mark.product] == contract,
                'INCOMPLETE_FINAL_MARK')
        marks[contract] = dict(at=end, source=mark.source_identity)
    require(book.cash == POLICY.initial_cash == book.equity() == book.day_start and book.margin() == 0
            and book.daily[book.day] == dict(at=book.last_at, **book.valuation())
            and book.daily_floating_losses[book.day] == 0, 'FLAT_DAILY_RECONCILIATION')
    return dict(at=book.last_at, cash=book.cash, close_equity=book.equity(), settlement_equity=book.cash,
                settlement_method='FLAT_NO_MARK_REQUIRED', positions=0, fills=0, fees=D(0), margin=D(0),
                day_start=book.day_start, day_start_known_at=book.day_start_known_at,
                final_marks=marks, p7_counters=book.risk.counters)


def replay(market, decisions):
    """Drive the same sealed 15-product clock with independently bound strict decisions."""
    require(payload_hash(market) == shared.SEALED_MARKET, 'MARKET_IDENTITY')
    calendar = previous._calendar(market)
    clocks = shared._calendar(market['days'])
    require(tuple(AT(v) if isinstance(v, str) else v for v in decisions['timeline'])
            == tuple(at for at, _ in clocks), 'SIGNAL_FULL_TIMELINE')
    crosses = independent_crosses(market)
    groups = bind_signals(decisions['rows'], crosses)
    bind_ranges(market, calendar, decisions['rows'])
    require(Counter(f for _, _, f, _ in crosses) == {'15m': 30, '30m': 28, '60m': 23, '1d': 2}
            and Counter(f['side'] for f in crosses.values()) == {'LONG': 38, 'SHORT': 45}, 'FULL_CROSS_COVERAGE')
    final = defaultdict(dict)
    for item in calendar:
        session = item.sessions[-1]
        final[session.trading_day][item.contract] = session.end
    day_closes = {max(marks.values()): marks for marks in final.values()}
    book = basis25.Account(RUN, POLICY, calendar=calendar, market=market)
    restored = None
    prefix = None
    rows, days, commands = [], {}, []
    coverage = defaultdict(Counter)
    for (at, expected), record in zip(clocks, market['minutes'], strict=True):
        batch = shared._market(record, at, expected)
        require(at not in groups or all(expected[r['product']] == (r['trading_day'], r['contract'])
                                        for r, _ in groups[at]), 'SIGNAL_MARKET_OWNER')
        book.apply(batch)
        if restored is not None:
            restored.apply(previous.ledger._command(record))
        commands.append(previous.ledger.record(batch))
        coverage[str(book.day)].update(expected.keys())
        for row, fact in groups.get(at, ()):
            rows.append(dict(row, account=open_gate(book, row, fact)))
        if at not in day_closes:
            continue
        days[str(book.day)] = day_end(book, day_closes[at])
        if prefix is None:
            restored = basis25.restore(RUN, POLICY, commands, calendar=calendar, market=market)
            projection = previous.ledger.projection(book)
            require(previous.ledger.projection(restored) == projection and restored.minute_count == book.minute_count,
                    'PREFIX_RESTORE')
            prefix = dict(at=at, clocks=book.minute_count, projection=payload_hash(projection),
                          consumed_decisions=payload_hash(rows))
    projection = previous.ledger.projection(book)
    require(restored is not None and previous.ledger.projection(restored) == projection
            and restored.minute_count == book.minute_count == 1110 and tuple(days) == shared.DAYS
            and len(rows) == len(crosses) == 83 and len(TRADING_PRODUCTS) == 15, 'TERMINAL_RESTORE')
    required_minutes = {d: {p: next(r['count'] for r in market['days'][p] if r['day'] == d)
                            for p in TRADING_PRODUCTS} for d in shared.DAYS}
    require(coverage == required_minutes and sum(sum(v.values()) for v in coverage.values()) == 9810,
            'PRODUCT_DAY_MINUTE_COVERAGE')
    return _wire(dict(run=RUN, market=previous.inputs.MARKET_SHA, signal_sha256=payload_hash(decisions),
                      coverage=coverage, clocks=len(clocks), days=days, decisions=rows,
                      actions=Counter(r['action'] for r in rows), reasons=Counter(r['reason'] for r in rows),
                      account_results=Counter(r['account']['result'] for r in rows),
                      tape_sha256=payload_hash(commands), commands=Counter(c['kind'] for c in commands),
                      account=projection, restart=prefix | dict(suffix_matches=True),
                      e8='NO_AUTONOMOUS_SHARED_EXECUTION_PROVEN', independent_score=None))


def study():
    from scripts.research import subing_original_shared84 as signal

    market = signal.load_market()
    decisions = signal.build(market)
    report = replay(market, decisions)
    at = AT(report['restart']['at'])
    prefix = signal.build(market, until=at + TICK)
    require(len(prefix['timeline']) == report['restart']['clocks']
            and bind_signals(prefix['rows'], independent_crosses(market, until=at))
            and list(prefix['rows']) == [r for r in decisions['rows'] if AT(r['bar_end']) <= at],
            'TRUNCATED_STRICT_DECISION_PARITY')
    report['restart']['strict_signal_prefix_sha256'] = payload_hash(prefix['rows'])
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    digest = sha256(raw).hexdigest()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / (digest + '.json')
    if not path.exists():
        path.write_bytes(raw)
    require(path.read_bytes() == raw, 'REPORT_READBACK')
    return digest


if __name__ == '__main__':
    print(study(), flush=True)
