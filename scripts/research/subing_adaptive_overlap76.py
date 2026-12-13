"""Audit same-clock JM15/JM30 eligibility independently of the frozen books."""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_entry29 as answer
from scripts.research import subing_original_range75 as short30

AT, ENTRY, scope = short30.AT, short30.ENTRY, short30.scope
ROOT = chain.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-76/overlap'
PLAN = '93878f7e4bea2b3e12d6ef7bcd391470dbfcb42a6771984e86c6ea694ca5238f'
CLOCK_PROXY = timedelta(microseconds=1)


def require(ok, detail):
    if not ok:
        raise ValueError('OVERLAP76_' + detail)


def raw_identity(cross, contract, frequency, at):
    close, known = AT(cross['bar_end']), AT(cross['confirmed_at'])
    require((cross['product'], cross['physical_contract'], cross['frequency'], close) ==
            ('jm', contract, frequency, at) and at.utcoffset() is not None and close + CLOCK_PROXY == known
            and cross['direction'] in ('LONG', 'SHORT') and cross['source'], 'CROSS_IDENTITY')
    return close, known, cross['trading_day']


def entry30(tape, estimator, raw, expected):
    if raw['direction'] == 'SHORT':
        evidence = short30.qualify(tape, estimator, raw, expected)
        return dict(evidence, independent_technical_qualification=evidence['rank_technical'])
    at, known = map(AT, (raw['bar_end'], raw['confirmed_at']))
    previous, current = tape.pair('30m', at)
    require(current['source'] == raw['source'] and current['trading_day'] == raw['trading_day'], 'LONG_SOURCE')
    slope = Decimal(current['ema']) - Decimal(previous['ema'])
    geometry = estimator.evaluate(raw, as_of=known)
    prefix = tape.rows['30m'][:bisect_right(tape.ends['30m'], at)]
    require(geometry == short30.rank.RankTape(prefix, contract=tape.contract, frequency='30m').evaluate(raw, as_of=known),
            'LONG_PREFIX')
    return dict(stage='JM30_LONG_ENTRY_SCOPE_UNCONFIRMED', local_slope=slope, rank59=geometry,
                original_scope='REVIEWED_SCOPE_REQUIRED', p17=short30.opening(tape, raw, expected),
                independent_technical_qualification=None, local_alignment_observed=slope > 0,
                current_source=current['source'], previous_source=previous['source'])


def category(smaller, bigger, context):
    """Return pair-local eligibility and the A26 limit imposed by wider scope."""
    if smaller['side'] != bigger['side']:
        return 'OPPOSITE_15M_30M'
    if smaller['action'] != 'OPEN_' + smaller['side']:
        return '15M_NOT_QUALIFIED'
    if bigger['independent_technical_qualification'] is None:
        return '30M_LONG_UNPROVEN'
    if not bigger['independent_technical_qualification']:
        return '30M_SHORT_NOT_QUALIFIED'
    if any(point['direction'] != smaller['side'] for point in context):
        return 'OPPOSITE_OTHER_PERIOD'
    if any(point['frequency'] in ('60m', '1d') for point in context):
        return 'HIGHER_SAME_CLOCK_UNRESOLVED'
    return 'A26_30M_WITHIN_OBSERVED_PERIODS'


def qualified_pairs(report):
    """Map (contract, aware bar end, side) to the evidence for a known 15m/30m technical pair."""
    rows = {}
    for row in report['rows']:
        if row['category'] != 'A26_30M_WITHIN_OBSERVED_PERIODS':
            continue
        at = row['at'] if hasattr(row['at'], 'utcoffset') else AT(row['at'])
        key = row['contract'], at, row['15m']['side']
        require(key not in rows and at.utcoffset() is not None, 'QUALIFIED_KEY')
        rows[key] = row
    return rows


def bind_15(tape, raw, estimator, frozen, expected):
    known = AT(raw['confirmed_at'])
    scale = estimator.evaluate(raw, as_of=known)
    at = AT(raw['bar_end'])
    prefix = tape.rows['15m'][:bisect_right(tape.ends['15m'], at)]
    require(scale == short30.rank.RankTape(prefix, contract=tape.contract, frequency='15m').evaluate(raw, as_of=known),
            '15M_PREFIX')
    native = chain.h.w.f.apply_rules(tape.judge(raw), raw, scale=scale)
    require(_wire(native) == frozen and
            (scale['last_reference'] is None or scale['last_reference'] < native['at']), '15M_FROZEN')
    p17 = short30.opening(tape, raw, expected)
    require((p17['reason'], p17['first_exit_at']) == (native['range_reason'], native['range_exit']), '15M_P17')
    return dict(frozen, p17=p17, rank59=scale)


def requests_at(book, contract, side, at, *, open_action, market):
    key = contract, side, at
    require((key in book['snapshot'][0]) == open_action, 'OFFER_COVERAGE')
    if not open_action:
        return dict(status='NO_POLICY_OFFER', actual_open=None)
    proof = cohort.request_at(book, key, market)
    path = book['rounds'].get(key)
    terminal = proof['terminal']
    basis = book['bases'].get(key)
    if path is not None:
        require(basis is not None and basis['frequency'] == '15m' and proof['issued']
                and proof['request']['decision_id'] == path.legs[0]['decision_id'], 'OPEN_BASIS')
    mark = market.rows[contract,proof['first']].execution.bar if proof['first'] is not None else None
    return dict(status=terminal['status'] if terminal else proof['attempt']['status'],
                reason=terminal['reason'] if terminal else proof['attempt']['status'],
                attempt=proof['attempt'], minute_source=mark.source_identity if mark is not None else None,
                decision_id=proof['attempt'].get('request_id'), issued=proof['issued'],
                checked_minute=proof['first'], basis=basis,
                actual_open=path.legs[0] if path is not None else None)


def books_for(reports, market):
    books = []
    for ticks, report in enumerate(reports, 1):
        chain.verify(chain.PROBE, ticks, report)
        require(report['terms'] == market.execution.sources['snapshot'], 'MINUTES_IDENTITY')
        book = cohort.exits.group_book(report, market, (Decimal(1), ticks, ticks))
        chain.check_clocks(report, market, book['rounds'])
        book['requests'] = chain.grid.retry.attempts(report)[2]
        book['bases'] = {}
        for item in report['ledger_commands']:
            cmd = item['command']
            if cmd['kind'] == 'Basis':
                value = cmd['value']
                key = value['contract'], value['side'], AT(value['bar_end'])
                require(key not in book['bases'], 'DUPLICATE_BASIS')
                book['bases'][key] = value
        books.append(book)
    require(reports[0]['signal_decisions'] == reports[1]['signal_decisions'] and
            reports[0]['proof'] == reports[1]['proof'], 'SAME_SIGNALS')
    return books


def attach_account_state(rows, books):
    """Inspect the ledger immediately before submission, after processing its minute."""
    for index, book in enumerate(books):
        events, fills_at = cohort.state_events(book)
        clocks = sorted(events)
        state, cursor = cohort.View(), 0
        for row in rows:
            while cursor < len(clocks) and clocks[cursor] < row['confirmed_at']:
                state.apply(events[clocks[cursor]])
                cursor += 1
            account = row['accounts'][index]
            snapshot = state.snapshot()
            legs = fills_at.get(row['at'], [])
            account.update(before_confirmation=snapshot, same_bar_legs=legs)
            if account.get('reason') == 'SAME_CLOCK_CHANGE_OR_OCCUPIED':
                require(snapshot['inventory'] or snapshot['pending'] or legs, 'OCCUPANCY_PROOF')
            if account.get('reason') == 'P7_PRODUCT_NET_LOSS_STREAK':
                require(snapshot['risk'][0] >= 3 and snapshot['risk'][1] is not None, 'P7_PROOF')


def session_groups(execution):
    groups = defaultdict(list)
    for instrument in execution.calendar:
        for session in instrument.sessions:
            if execution.rank1_by_day.get(session.trading_day) == instrument.contract:
                groups[instrument.contract, str(session.trading_day)].append(session)
    return groups


def context_at(archive, at, known, day, indexes):
    result = []
    for frequency, index in indexes.items():
        raw = index.get(at)
        if raw is not None and raw_identity(raw, archive.contract, frequency, at) == (at, known, day):
            result.append({k:raw[k] for k in ('frequency', 'direction', 'source', 'confirmed_at')})
    return result


def market_overlap(prepared,signals):
    execution, physical, _ = prepared
    expected = scope._coverage(prepared)
    require(payload_hash({k:p.identity for k,p in physical.items()}) == scope.PHYSICAL, 'PHYSICAL')
    market = chain.grid.retry.Market(execution)
    frozen = {(r['contract'], AT(r['at'])):r for r in signals}
    require(len(frozen)==len(signals), 'UNIQUE_15M_SIGNALS')
    sessions = session_groups(execution)
    opening = defaultdict(list)
    for contract in physical:
        for end, day in expected[contract, '15m']:
            opening[contract,day].append(end)
    rows, seen15, left30 = [], set(), 0
    for contract, archive in sorted(physical.items()):
        scope._rows(archive, contract, expected)
        tape = ENTRY.Tape(archive.item)
        rank30 = short30.rank.RankTape(tape.rows['30m'], contract=contract, frequency='30m')
        originals30 = short30.align_crosses(archive,tape,rank30)
        left30 += len(originals30)
        crosses15 = {AT(c['bar_end']):c for c in archive.item['crossings']['15m']}
        endpoints = {at for at,_,_ in scope._targets(archive)}
        require(crosses15.keys() == endpoints, '15M_SCOPE')
        seen15.update((contract, at) for at in endpoints)
        rank15 = short30.rank.RankTape(tape.rows['15m'], contract=contract, frequency='15m')
        bars = short30.make_bars(contract,tape.rows['30m'])
        _, points = short30.scan(bars)
        breaks = {p.bar_end:p.box_break for p in points if p.box_break}
        indexes = {frequency:{AT(r['bar_end']):r for r in group}
                   for frequency,group in archive.item['crossings'].items() if frequency not in ('15m','30m')}
        for at in sorted(crosses15.keys() & originals30.keys()):
            left, right = crosses15[at], originals30[at]
            _, known, day = raw_identity(left, contract, '15m', at)
            require(raw_identity(right, contract, '30m', at) == (at, known, day), 'DUAL_CLOCK')
            owner = market.rows[contract,at]
            require(owner.active_rank1 and str(owner.execution.bar.trading_day) == day, 'TRADE_DAY')
            session, = (s for s in sessions[contract,day] if s.start < at <= s.end)
            size = (at-session.start)//timedelta(minutes=1)
            width30 = size%30 or 30
            require(width30 == 30 or at == session.end, 'NATIVE_BAR_WINDOW')
            base15 = bind_15(tape,left,rank15,frozen[contract,at],opening[contract,day])
            base30 = entry30(tape,rank30,right,opening[contract,day])
            base30.update(side=right['direction'], source=right['source'], first_box_break=at in breaks)
            extras = context_at(archive,at,known,day,indexes)
            rows.append({'contract':contract, 'at':at, 'confirmed_at':known, 'day':day,
                         'minutes_in_30m':width30, '15m':base15, '30m':base30, 'other_crosses':extras,
                         'category':category(base15,base30,extras)})
    require(seen15 == frozen.keys() and len(seen15) == 1379 and left30 == 725, 'WHOLE_SCOPE')
    rows.sort(key=lambda row:row['at'])
    return rows, len(seen15), left30


def study(prepared=None):
    protocol = (ROOT/'docs/research/subing-adaptive-overlap76.md').read_bytes().split('\n## 结果\n'.encode(), 1)[0]
    require(sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')
    if prepared is None:
        prepared = chain.h.prepare(market_only=True)
    execution = prepared[0]
    pins = [chain.PINS[chain.PROBE, ticks] for ticks in (1, 2)]
    reports = [chain.read(chain.OUTPUT/'accounts', pin) for pin in pins]
    market = chain.grid.retry.Market(execution)
    books = books_for(reports, market)
    rows, count15, left30 = market_overlap(prepared,reports[0]['signal_decisions'])
    for row in rows:
        side = row['15m']['side']
        row['accounts'] = [requests_at(book, row['contract'], side, row['at'],
                           open_action=row['15m']['action']=='OPEN_'+side, market=market) for book in books]
    attach_account_state(rows, books)
    return _wire(dict(protocol=PLAN, market=scope.PHYSICAL, account_pins=pins, a26=answer.ANSWER26,
                      a27=answer.ANSWER27, answer_source=answer.RULE_SHA, rank59=short30.rank.POLICY,
                      evaluated_frequencies=['15m','30m'], observed_context=['60m','1d'], unobserved=['5m'],
                      days=len(execution.rank1_by_day), crosses15=count15, crosses30=left30,
                      counts=Counter(r['category'] for r in rows), rows=rows))


if __name__ == '__main__':
    print(chain.store(OUTPUT, study()), flush=True)
