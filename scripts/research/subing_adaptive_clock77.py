"""Independent execution, P6/P9 and P7 audit of the six JM30 manager changes."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import _quote
from guiyi_quant.subing_original.holding import HoldingPeriod
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_overlap76 as overlap
from scripts.research import subing_adaptive_pause70 as pause
from scripts.research import subing_original_chain71 as chain

PLAN = '78f94edf4499b56bda1a9f9eb407f18f2721fc6b17ac99f03c8fa0937d74574c'
PARENT = 'd455c534ff1ed5b47912fd26a724d9a82379efb711d5ca07eb6d40dbc2321bac'
ROOT, AT, TICK, p9 = chain.ROOT, pause.AT, pause.TICK, chain.base.p9
TIMING = chain.base.management.timing
OUTPUT = ROOT/'output/subing-adaptive-77/clock'


def require(ok, why):
    if not ok:
        raise ValueError('CLOCK77_' + why)


def target_stream(old, new, selected):
    """Require all 71 signals verbatim except two field additions at the six anchors."""
    require(len(old) == len(new) and len(selected) == 6, 'SIGNAL_COVERAGE')
    result, seen = {}, set()
    for ref, row in zip(old, new, strict=True):
        key = ref['contract'], AT(ref['at']), ref['side']
        target = selected.get(key)
        expected = ref
        if target is not None:
            require(ref['frequency'] == '15m' and ref['action'] == 'OPEN_SHORT' and
                    target['confirmed_at'] == ref['confirmed_at'] and target['15m']['evidence'] == ref['evidence'],
                    'ANCHOR_BINDING')
            expected = dict(ref, entry_frequency='30m', entry_evidence=payload_hash(target['30m']))
            seen.add(key)
        require(expected == row and key[1] not in result, 'ONLY_MANAGER_FIELDS')
        result[key[1]] = row
    require(seen == selected.keys(), 'ANCHOR_COVERAGE')
    return result


def physical_pair(physical, contract, frequency, at):
    pair = physical[contract].pair(frequency, at)
    require(pair is not None and pair[0].known_at < at <= pair[1].known_at == at + TICK, 'PHYSICAL_PREFIX')
    return pair[1]


def check_basis(account, physical, market, signals, selected, ticks):
    """Reprice the raw P6 reference and bind it to the independently selected completed EMA."""
    pause.legs.check_plans(account, market, (ticks, ticks))
    _, requests, bases = pause.s57.commands(account)
    planned = account['projections']['opening_plans']
    attempts = {AT(x['at']):x for x in account['attempts']}
    chosen = {}
    for at, attempt in attempts.items():
        row = signals[at]
        contract, side = row['contract'], row['side']
        frequency = row.get('entry_frequency', '15m')
        key = contract, at, side
        candle = physical_pair(physical,contract,frequency,at)
        minute = market.rows[contract,at]
        bar = minute.execution.bar
        require(minute.active_rank1 and candle.close == bar.close and candle.trading_day == bar.trading_day
                and AT(row['confirmed_at']) == candle.known_at == AT(attempt['known_at']), 'BASIS_CLOCK')
        source = payload_hash((chain.base.entry.POLICY, row, bar.source_identity))
        formula = candle.ema + (15 if side == 'SHORT' else -15)
        if 'stop' in attempt:
            require(D(attempt['stop']) == formula and attempt['planned'] == 4 * minute.minimum_order, 'ATTEMPT_P6')
        if at in bases:
            after, index, basis = bases[at]
            decision_id = attempt.get('request_id')
            offset, submitted, request = requests[decision_id]
            require(offset == after and index < submitted and
                    (basis['bar_end'], basis['frequency'], basis['contract'], basis['side'], D(basis['ema']),
                     basis['source_identity'], request['evidence_id'], D(request['risk_stop'])) ==
                    (row['at'], frequency, contract, side, candle.ema, source, source, formula) and
                    planned[decision_id][0] == basis, 'BASIS_FULL_PROOF')
        else:
            require(attempt.get('request_id') is None, 'UNPROVEN_BASIS')
        if key in selected:
            require(frequency == '30m' and selected[key]['30m']['current_source'] == candle.source and
                    selected[key]['30m']['p17']['reason'] == row['range_reason'], '30M_P17_OR_SOURCE')
            chosen[key] = dict(candle=asdict(candle), formula_price=formula, source=source, attempt=attempt,
                               submitted_plan=planned.get(attempt.get('request_id')))
    require(set(chosen) == set(selected), '30M_ATTEMPT_COVERAGE')
    return chosen


def p7_adapter(account, risk_market, signals):
    """Reuse 70 only after proving its 15m eligibility and the authentic period agree."""
    reviews, _, _ = pause.s57.commands(account)
    evidence = {}
    for at, row in signals.items():
        frequency = row.get('entry_frequency', '15m')
        known = AT(row['confirmed_at'])
        minute, after = risk_market.active[at]
        session, legacy = pause.completion(risk_market, minute, at, known)
        native = chain.base.recovery.Completion(row['contract'], frequency, at, known, session)
        allowed = chain.base.recovery._current_completion(
            native, contract=row['contract'], frequency=frequency, day=minute.execution.bar.trading_day,
            endpoint=at, at=known)
        require(known == at+TICK and legacy == allowed, 'P7_ELIGIBILITY_DIFFERS')
        if known not in reviews:
            continue
        offset, _, received = reviews[known]
        source = payload_hash((chain.base.entry.POLICY, row, minute.execution.bar.source_identity))
        expected = _wire(dict(contract=row['contract'], day=minute.execution.bar.trading_day, bar_end=at,
                              known_at=known, source_identity=source, independently_qualified=True,
                              completion=asdict(native)))
        require(allowed and offset == after and received == expected, 'P7_PERIOD_RECEIPT')
        evidence[known] = received
    require(evidence.keys() == reviews.keys(), 'P7_RECEIPT_COVERAGE')

    def as_15m(ev):
        return dict(ev, completion=dict(ev['completion'], frequency='15m'))

    projections = dict(account['projections'])
    mapped = []
    seen = set()
    for record in projections['recoveries']:
        original = record['evidence']
        known = AT(original['known_at'])
        require(known not in seen and original == evidence[known] and record['allowed'] is True, 'P7_PROJECTION')
        seen.add(known)
        mapped.append(dict(record, evidence=as_15m(original)))
    require(seen == evidence.keys(), 'P7_PROJECTION_COVERAGE')
    projections['recoveries'] = mapped
    commands = []
    for item in account['ledger_commands']:
        if item['command']['kind'] == 'ReviewOpportunity':
            item = dict(item, command=dict(item['command'], value=dict(
                evidence=as_15m(item['command']['value']['evidence']))))
        commands.append(item)
    return dict(account, projections=projections, ledger_commands=commands), evidence


def pending_clear_intervals(book, position):
    intervals = []
    for ident, receipts in book['ledger'].orders.items():
        opening = next((r for r in receipts if r['status'] == 'PENDING'), None)
        if opening is None:
            continue
        order = book['orders'].get(ident)
        owned_clear = (order is not None and order['position_id'] == position and order['action'] == 'CLEAR')
        p7_clear = ident.startswith(position+':'+pause.DAILY+':') and opening['reason'] == pause.DAILY
        if owned_clear or p7_clear:
            terminal = next((r for r in receipts if r['status'] in pause.TERMINAL), None)
            intervals.append((AT(opening['at']), AT(terminal['at']) if terminal else None))
    return intervals


def tail_exits(account, book, market, round_, history, start, end, skips):
    """P14 uses the 14:50 minute and the remaining gross mark, even before a 30m close."""
    path = round_.path
    minute_ends = market.active[path.contract]
    expected = {}
    for at in minute_ends[bisect_right(minute_ends,start-TICK):bisect_right(minute_ends,end-TICK)]:
        if at.astimezone(TIMING.LOCAL).time() != TIMING.TAIL_CLOCK or any(
                lo<=at and (hi is None or hi>at) for lo,hi in skips):
            continue
        active = next(x for x in reversed(history) if x.active_since <= at)
        if active.active_frequency not in ('15m','30m'):
            continue
        bar, facts = (market.rows[path.contract,at].execution.bar, market.rows[path.contract,at].execution.facts)
        final = book['sessions'][path.contract,bar.trading_day][-1]
        if not final.start < at < final.end:
            continue
        held = path.opening['quantity'] - sum(x['quantity'] for x in path.exits if AT(x['fill_at'])<=at)
        floating = (D(path.opening['price'])-bar.close)*held*facts.multiplier
        reason = TIMING.tail_reason(active.active_frequency,observed_at=at,final_session_open=final.start,
                                    day_close=final.end,remaining_gross=floating)
        if reason:
            order = TIMING.clear_obligation(position_id=path.position,contract=path.contract,quantity=held,
                bar_end=at,reason=reason,evidence_ids=(bar.source_identity,final.source_identity))
            require(book['orders'][order.intent_id] == _wire(asdict(order)), 'P14_OBLIGATION')
            expected[at] = dict(order=_wire(asdict(order)),frequency=active.active_frequency,floating=floating)
    actual = {AT(r['at']):r for r in account['management'] if r['contract']==path.contract and
              start<=AT(r['at'])<end and r['status']=='TIME_CLEAR' and r['reasons']==[TIMING.TAIL_REASON]}
    require(actual.keys()==expected.keys() and all(actual[at]['frequency']==r['frequency']
                for at,r in expected.items()), 'P14_COVERAGE')
    return list(expected.values())


def check_management(account, book, selected, physical, market):
    """Verify selected position-management clocks, earlier clear precedence and exact P9 inputs."""
    chain.transfers(account)
    clears = defaultdict(list)
    for r in account['projections']['management_closes']:
        clears[r['command']['position_id']].append(r)
    results = {}
    for k, basis in selected.items():
        round_ = book['rounds'].get((k[0],k[2],k[1]))
        if round_ is None:
            continue
        path = round_.path
        start = AT(path.opening['fill_at'])
        end = AT(round_.legs[-1]['fill_at']) if path.closed else market.end.execution.bar.bar_end + TICK
        contract = path.contract
        require(path.position == path.opening['decision_id'] and basis['submitted_plan'][0]['frequency']=='30m',
                'INITIAL_MANAGER')
        period = HoldingPeriod('30m','30m',start)
        history = [period]
        for obj in book['ledger'].approvals.get(path.position, ()):
            approval = obj['approval']
            stamp = AT(approval['known_at'])
            require(approval['contract'] == contract and start < stamp < end and history[-1].active_since < stamp
                    and approval['from_frequency'] == history[-1].active_frequency, 'HANDOVER_SEQUENCE')
            target = physical[contract].upper(history[-1].active_frequency,stamp-TICK,path.side)
            require(target is not None and _wire(asdict(target)) == obj['target'], 'HANDOVER_MARKET_PREFIX')
            history.append(HoldingPeriod('30m', approval['to_frequency'], stamp, approval['evidence_id']))
        skips = pending_clear_intervals(book,path.position)
        clocks = {}
        for i, active in enumerate(history):
            next_at = history[i+1].active_since if i+1 < len(history) else end
            archive = physical[contract]
            ends = archive.ends[active.active_frequency]
            for at in ends[bisect_right(ends,active.active_since):bisect_right(ends,next_at)]:
                minute = market.rows.get((contract,at))
                if at >= end or minute is None or not minute.active_rank1:
                    continue
                windows = book['sessions'][contract,minute.execution.bar.trading_day]
                if p9._eligible_endpoint(active,windows,at) and not any(
                    lo <= at and (hi is None or hi > at) for lo,hi in skips
                ):
                    require(at not in clocks, 'DUPLICATE_EXPECTED_MANAGEMENT')
                    clocks[at] = active.active_frequency
        projected = clears[path.position]
        actual = {AT(r['command']['bar_end']):r for r in projected}
        require(len(projected) == len(actual) and set(actual) == set(clocks), 'MANAGEMENT_COVERAGE')
        for at, row in actual.items():
            cmd = row['command']
            candle = physical_pair(physical,contract,clocks[at],at)
            minute = market.rows[contract,at]
            require((cmd['contract'], cmd['frequency'], AT(cmd['confirmed_at']), D(cmd['close']),
                     cmd['source_identity']) == (contract, clocks[at], candle.known_at, candle.close,candle.source)
                    and minute.execution.bar.close == candle.close, 'MANAGEMENT_CLOSE_FACT')
            protection = basis['formula_price']
            triggered = candle.close >= protection
            require(row['status'] == ('CLEAR_QUEUED' if triggered else 'MANAGEMENT_CLOSE_NOT_AT_PROTECTION') and
                    (row['obligation'] is not None) == triggered, 'P9_PROTECTION')
            if triggered:
                order = row['obligation']
                held = path.opening['quantity'] - sum(x['quantity'] for x in path.exits if AT(x['fill_at'])<=at)
                require((order['action'], order['position_id'], order['contract'], order['quantity'],
                         order['confirmed_at'], order['reasons']) ==
                        ('CLEAR',path.position,contract,held,cmd['confirmed_at'],[p9.REASON]), 'P9_EXIT_OBLIGATION')
        results[k] = dict(start=start, terminal=end if path.closed else None, open=path.opening,
                          initial_frequency='30m', management=projected, handovers=[asdict(x) for x in history[1:]],
                          time_exits=tail_exits(account,book,market,round_,history,start,end,skips), exit_legs=path.exits)
    return results


def outcome(book, key, basis, market, ticks):
    contract, at, side = key
    received = cohort.request_at(book,(contract,side,at),market)
    terminal = received['terminal']
    quote = None
    if received['first'] is not None and received['issued']:
        minute = market.rows[contract,received['first']]
        bar = minute.execution.bar
        price, reason = _quote(minute,side,True,ticks)
        quote = dict(at=bar.bar_end, day=bar.trading_day, price=price, reason=reason,
                     low=bar.low, high=bar.high, source=bar.source_identity)
        if terminal['status'] == 'FILLED' or terminal['reason'] == 'SLIPPAGE_OUTSIDE_BAR':
            require(reason == (None if terminal['status']=='FILLED' else terminal['reason']), 'OPEN_FIRST_QUOTE')
    return dict(contract=contract, at=at, side=side, basis=basis, issued=received['issued'],
                status=terminal['status'] if terminal else received['attempt']['status'],
                terminal=terminal, first_quote=quote)


def audit(prepared, book, ticks):
    """Return a JSON-ready verification of one 77 account report, without replaying a strategy."""
    protocol = (ROOT/'docs/research/subing-adaptive-clock77.md').read_bytes().split('\n## 结果\n'.encode(), 1)[0]
    require(sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')
    require(ticks in (1,2) and book['slippage_ticks'] == ticks and D(book['fee_factor']) == 1, 'COST')
    account = _wire(book)
    execution, physical, _ = prepared
    source = chain.read(overlap.OUTPUT, PARENT)
    require(source['market'] == overlap.scope.PHYSICAL == payload_hash({k:p.identity for k,p in physical.items()})
            and account['terms'] == execution.sources['snapshot'] and len(account['daily']) == 783
            and account['minute_count'] == len(execution.minutes), 'MARKET_SCOPE')
    reference = chain.read(chain.OUTPUT/'accounts', chain.PINS[chain.PROBE,ticks])
    chain.verify(chain.PROBE,ticks,reference)
    selected = overlap.qualified_pairs(source)
    signals = target_stream(reference['signal_decisions'],account['signal_decisions'],selected)
    market = chain.grid.retry.Market(execution)
    priced = cohort.exits.group_book(account,market,(D(1),ticks,ticks))
    priced['requests'] = chain.grid.retry.attempts(account)[2]
    counts = chain.check_clocks(account,market,priced['rounds'])
    basis = check_basis(account,physical,market,signals,selected,ticks)
    risk_market = pause.s57.Market(execution)
    priced['sessions'] = risk_market.sessions
    adapted, reviews = p7_adapter(account,risk_market,signals)
    p7_proof = pause.audit(adapted,risk_market,coords=(ticks,ticks))
    managed = check_management(account,priced,basis,physical,market)
    targets = [dict(outcome(priced,k,basis[k],market,ticks), management=managed.get(k))
               for k in sorted(basis,key=lambda k:k[1])]
    require(all((r['status']=='FILLED') == (r['management'] is not None) for r in targets), '30M_FILL_BINDING')
    return _wire(dict(protocol=PLAN, evidence=PARENT, run_id=account['run_id'], costs=ticks, signals=len(signals),
                      full_book=counts, target_status=Counter(r['status'] for r in targets),
                      settlement=account['settled_net'], ending_lots=account['ending_lots'],
                      recoveries=list(reviews.values()), p7=p7_proof, targets=targets))


if __name__ == '__main__':
    from scripts.research import subing_adaptive_manager77 as manager

    prepared = chain.h.prepare(market_only=True)
    for ticks, pin in manager.ACCOUNTS.items():
        report = chain.read(manager.OUTPUT/'accounts',pin)
        print(chain.store(OUTPUT,dict(account=pin,**audit(prepared,report,ticks))), flush=True)
