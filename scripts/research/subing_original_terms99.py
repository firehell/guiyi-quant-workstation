"""Bind physical execution terms to the reviewed market-order limits of the exact trading day."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_cost99 as center
from scripts.research import subing_original_execution94 as prior

x, roll, require = prior.execution, prior.roll, prior.require
POLICY = 'subing_original99_jm_center_market_bounds_v1'


@dataclass(frozen=True, kw_only=True)
class Receipt:
    """Availability refers to the full phase packet including actual prices, not a rate announcement."""
    before: str
    known_at: datetime
    after: str
    settled_at: datetime
    trading_available: datetime
    settlement_available: datetime
    changes: tuple[tuple[str, str, datetime, datetime], ...]
    evidence_sha256: str


# No December receipt has been observed. Never take user-supplied paths or clocks via the CLI.
FORWARD_RECEIPTS: dict[tuple[str, date], Receipt] = {}
CLOCK_ROOT = roll.ROOT/'output/subing-original-99/forward-execution/clocks'


def _verified_file(pin):
    require(isinstance(pin, str) and center.SHA.fullmatch(pin), 'CLOCK_SOURCE')
    path = CLOCK_ROOT/pin
    require(path.is_file() and not path.is_symlink(), 'CLOCK_SOURCE_MISSING')
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == pin, 'CLOCK_SOURCE_DRIFT')
    return raw


def _verify_clock_sources(cost, receipt):
    body = json.loads(_verified_file(receipt.evidence_sha256))
    expected = asdict(receipt)
    expected.pop('evidence_sha256')
    require(body['receipt'] == _wire(expected) and body['contract'] == cost.contract
            and body['day'] == str(cost.trading_day), 'CLOCK_RECEIPT_CONFLICT')
    require(set(body['sources']) == {'trading','settlement'} and
            len(set(body['sources'].values())) == 2, 'CLOCK_PHASE_SOURCES')
    for pin in body['sources'].values():
        require(bool(_verified_file(pin)), 'EMPTY_CLOCK_SOURCE')


def _clocks(cost, receipt):
    """Bind reviewed instants only for the exact phase, field, and raw cost row."""
    lookup = {(stage, field): (effective, available)
              for stage, field, effective, available in receipt.changes}
    expected = {(stage, change.field) for stage in ('trading','settlement')
                for change in getattr(cost, stage+'_changes')}
    require(len(lookup) == len(receipt.changes) and lookup.keys() == expected, 'CHANGE_COVERAGE')

    def attach(stage):
        return tuple(replace(change, effective_at=lookup[stage, change.field][0],
                             available_at=lookup[stage, change.field][1])
                     for change in getattr(cost, stage+'_changes'))
    return replace(cost, available_at=receipt.trading_available, settlement_available_at=receipt.settlement_available,
                   trading_changes=attach('trading'), settlement_changes=attach('settlement'))


def _prices(term, previous):
    f = term.facts
    require(all(n.is_finite() and n > 0 and n % f.tick_size == 0 for n in
                (f.limit_down, f.limit_up, f.prev_settlement, term.settlement))
            and f.limit_down <= term.settlement <= f.limit_up, 'DAILY_PRICE_OR_TICK')
    require(previous is None or previous == f.prev_settlement, 'PREVIOUS_PHYSICAL_SETTLEMENT')


def _bind(term, cost, active, windows, receipt, *, historical):
    f = term.facts
    day = f.trading_day
    start, close = windows[0]['start'], windows[-1]['end']
    require((cost.contract, cost.trading_day) == (f.physical_contract, day)
            and cost.rank1 is active and (active or cost.switch_close_candidate), 'COST_LEG_IDENTITY')
    require((term.minimum_qty, term.maximum_qty) == (cost.minimum_order, cost.maximum_order)
            and (f.long_margin_ratio, f.short_margin_ratio) == (cost.long_margin_ratio, cost.short_margin_ratio)
            and replace(cost.fees, source_id=f.fees.source_id) == f.fees, 'COST_ARCHIVE_CONFLICT')
    lo, hi, cap = cost.market_minimum_order, cost.market_maximum_order, cost.daily_opening_cap
    require(cost.market_order_status == 'EXACT_DAY_REVIEWED_MARKET_ORDER_RULE'
            and cost.order_terms_sha256 and all(type(q) is int and q > 0 for q in (lo, hi, cap))
            and cost.minimum_order <= lo <= hi <= cost.maximum_order, 'MARKET_ORDER_BOUNDS')
    require(all(c.phase=='preceding_close_settlement' and c.field in center.MARGINS
                for c in cost.trading_changes), 'INTRADAY_CHANGE_UNSUPPORTED')
    # No post-close value in the minute's decision identity.
    visible = asdict(f)
    visible.pop('source_id')
    visible['fees'].pop('source_id')
    before = payload_hash((POLICY, visible, active, windows, lo, hi, cap))
    after = payload_hash((before, term.settlement, cost.settlement_long_margin_ratio,
                          cost.settlement_short_margin_ratio, term.terms_source_id, asdict(cost)))
    if historical:
        require(prior.REHEARSAL[0] <= day <= prior.REHEARSAL[1] and receipt is None, 'PROXY_SCOPE')
        known, settled = start - prior.TICK, None
    else:
        require(receipt and (before, after) == (receipt.before, receipt.after), 'RECEIPT_BINDING')
        _verify_clock_sources(cost, receipt)
        cost = _clocks(cost, receipt)
        known, settled = receipt.known_at, receipt.settled_at
        require(known.utcoffset() is not None and settled.utcoffset() is not None and
                known < start < close <= settled <= prior._now(), 'TERMS_PHASE_CLOCK')
        cost.require_as_of(known, trading_day=day)
        cost.require_as_of(settled, trading_day=day, phase='settlement')
        require(close <= cost.settlement_available_at <= settled, 'SETTLEMENT_AVAILABILITY')
        require(all(c.effective_at >= close for c in cost.settlement_changes), 'SETTLEMENT_CHANGE_BEFORE_CLOSE')
    ident = payload_hash((before, known))
    facts = replace(f, fees=replace(cost.fees, source_id=ident), source_id=ident)
    witness = dict(contract=f.physical_contract, day=day, rank1=active, before=before, after=after,
                   known_at=known, settled_at=settled, cost=asdict(cost),
                   clock_source=receipt.evidence_sha256 if receipt else None)
    return facts, witness


def _costs(roles):
    by_contract = defaultdict(list)
    for contract, day, _ in roles:
        by_contract[contract].append(day)
    index = center.default_index()
    costs = {}
    for k, days in by_contract.items():
        dated = center.cost_days(index, k, days)
        center.transitions(dated)
        for a, b in zip(days, days[1:]):
            transitions = dated[a].settlement_changes
            require(all(t.successor == b for t in transitions) and
                    {t.field for t in transitions} == {t.field for t in dated[b].trading_changes},
                    'COST_TRANSITION_GAP')
        costs.update({(k, d): c for d, c in dated.items()})
    require(len(costs) == len(roles) and len({c.index_sha256 for c in costs.values()}) == 1,
            'COST_INDEX_OR_COVERAGE')
    return costs


def capture(market, rank):
    """Called after execution94 checks the calendar, rank1 and completed sessions."""
    rank = prior._rank1(rank)
    roles = tuple(prior._roles(rank))
    keys = {(k, d) for k, d, _ in roles}
    historical = next(iter(rank)) < prior.FORWARD[0]
    if historical:
        require(rank == dict.fromkeys(center.DAYS, center.CONTRACT), 'CENTER_REHEARSAL_SCOPE')
        root = roll.ARCHIVE
    else:
        require((next(iter(rank)), next(reversed(rank))) == prior.FORWARD and
                prior._now() > datetime.combine(prior.FORWARD[-1], time(15), roll.SHANGHAI), 'FORWARD_WINDOW')
        if keys != FORWARD_RECEIPTS.keys():
            raise prior._forward_term_gaps(rank)
        root = roll.ROOT/'output/subing-original-99/forward-execution'
    outgoing = {day: k for k, day, active in roles if not active}
    table, files = x._terms(rank, outgoing, root=root)
    require(table.terms.keys() == keys, 'PHYSICAL_TERMS_COVERAGE')
    if historical:
        require(files == prior.archived(rank).sources['terms'], 'CENTER_REHEARSAL_LINEAGE')
    costs = _costs(roles)
    minutes, calendar, gaps, proofs, packets = [], [], [], [], []
    prices, turnover, active_turnover, last = {}, {}, {}, {}
    last_settled = {}
    for k, day, active in roles:
        key = k, day
        term, cost = table.terms[key], costs[key]
        _prices(term, last.get(k))
        prices[key] = last[k] = term.settlement
        p = roll._capture_jm_day(market, table, k, day)
        windows = p['sessions']
        facts, row = _bind(term, cost, active, windows, FORWARD_RECEIPTS.get(key), historical=historical)
        if not historical:
            require(k not in last_settled or last_settled[k] <= row['known_at'], 'LATE_PREVIOUS_SETTLEMENT')
            last_settled[k] = row['settled_at']
        row.update(query=p['query_sha256'], bars=p['bar_sha256'], count=p['minute_count'])
        proofs.append(row)
        known = row['known_at']
        sessions = tuple(x.SessionProof(day, s['start'], s['end'], known, facts.source_id) for s in windows)
        calendar.append(x.InstrumentDay(k, sessions))
        # Route93 opens at most once per minute, with exactly 4 x minimum. Reject if this
        # conservative bound cannot prove the cumulative cap even before the run.
        require(not active or 4 * cost.market_minimum_order * len(p['bars']) <= cost.daily_opening_cap,
                'DAILY_OPENING_CAP_NOT_PROVEN')
        amounts = []
        for raw in p['bars']:
            at = raw['bar_end']
            require(raw['trading_day'] == day and (k, at) not in turnover and
                    (not active or at not in active_turnover), 'PHYSICAL_MINUTE')
            if raw.get('limit_up') is not None:
                require((raw['limit_down'], raw['limit_up']) == (facts.limit_down, facts.limit_up),
                        'CANONICAL_LIMIT_CONFLICT')
            start = next(s.start for s in sessions if s.start < at <= s.end)
            bar = x.StrategyBar('jm', k, '1m', at, day, *(raw[f] for f in roll.FIELDS), raw['open_interest'],
                                payload_hash((k, raw)), at, session_open_at=start, session_close_at=sessions[-1].end)
            minutes.append(x.ExecutionMinute(x.ExecutionBar(bar, facts), at, known, active,
                                             cost.market_minimum_order, cost.market_maximum_order))
            turnover[k, at] = raw['turnover']
            if active:
                active_turnover[at] = raw['turnover']
                amounts.append(raw['turnover'])
        if active:
            packets.append(dict(day=day, query=p['query_sha256'], amounts=amounts, physical=p['bar_sha256']))
        gaps.extend((k, day, g['at']) for g in p['gaps'])
    minutes.sort(key=lambda m: (m.received_at, not m.active_rank1))
    sources = dict(policy=POLICY, source='MDS_CANONICAL_CENTER_MARKET_ORDERS', terms=files, witnesses=proofs,
                   terms_clock='HISTORICAL_COMPLETION_PROXY' if historical else 'REVIEWED_DATED_RECEIPTS')
    sources['snapshot'] = payload_hash(sources)
    return roll.JMExecutionInput(tuple(minutes), tuple(calendar), {d: prices[k, d] for d, k in rank.items()},
                                 active_turnover, tuple(packets), sources, prices, turnover, rank, tuple(gaps))


def audit_settlement(ex, report):
    """Settlement is a separate post-close check and never an input to the entry policy."""
    rank = ex.rank1_by_day
    rows = {(r['contract'], str(r['day'])): r['cost'] for r in ex.sources['witnesses']}
    require([v['day'] for v in report['daily']] == list(rank), 'SETTLEMENT_COVERAGE')
    by_day = {m.execution.bar.trading_day: m.execution.facts for m in ex.minutes if m.active_rank1}
    opened, lots, side, owner, results = Counter(), 0, None, None, []
    fills = defaultdict(list)
    for fill in report['fills']:
        fills[fill['trading_day']].append(fill)
    require(fills.keys() <= rank.keys(), 'FILL_DAY')
    for v in report['daily']:
        d = v['day']
        k, f = rank[d], by_day[d]
        cost = rows[k, str(d)]
        for leg in fills[d]:
            q = leg['quantity']
            if leg['action'] == 'OPEN':
                require(not lots and leg['contract'] == k and leg['side'] in ('LONG','SHORT')
                        and q == 4 * cost['market_minimum_order'], 'OPEN_LEG')
                opened[k, d] += q
                side, lots, owner = leg['side'], q, k
            else:
                require(leg['action'] in ('REDUCE','CLEAR') and leg['side'] == side
                        and leg['contract'] == owner and (owner, str(d)) in rows and 0 < q <= lots, 'EXIT_LEG')
                lots -= q
        require(opened[k, d] <= cost['daily_opening_cap'] and lots == v['open_quantity'] and (not lots or k == owner)
                and v['settlement'] == ex.physical_settlement[k, d], 'DAILY_LEDGER')
        ratio = D(cost['settlement_'+side.lower()+'_margin_ratio']) if lots else None
        margin = v['settlement'] * f.multiplier * lots * ratio if lots else D(0)
        require(not lots or margin <= v['equity'], 'SETTLEMENT_MARGIN_DEFICIT')
        results.append(dict(day=d, contract=k, opened=opened[k,d], lots=lots, side=side if lots else None,
                            ratio=ratio, settlement_margin=margin, equity=v['equity']))
    return results
