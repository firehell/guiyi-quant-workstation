"""Check whether the confirmed entry close leaves the last known 30m range."""
from collections import Counter
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_context67 as context
from scripts.research import subing_adaptive_holding53 as archive

use, tape61, entry = context.use, context.physical61, context.entry
ROOT, AT, TICK, D = context.ROOT, context.AT, context.TICK, context.D
OUTPUT = ROOT / 'output/subing-adaptive-68/stall'
PLAN = '5fdd63cb855c8ffefa0f4e7ded6381e371016d292cef9c90fe9ecf0ae158d881'
REFERENCE = '0c615e58bcdc5db8f0c3d09a89ccb2e5ff2a65dabd06669ccc5ed6a303cdafc5'
MARKET = 'a2465b23c9b75de290df28f35724a2d98326d60ca2af4e8361163c4fca1cbd4b'
IN_RANGE = 'WAIT_CLOSE_IN_LAST_30M_RANGE'


def require(ok, reason):
    if not ok:
        raise ValueError('STALL68_' + reason)


def protocol():
    raw = (ROOT / 'docs/research/subing-adaptive-stall68.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')


def last_line(rows, known, at):
    index = use.box.clock_scope(known, at)
    if index is None:
        return None
    raw = rows[index]
    end, recorded = AT(raw['bar_end']), AT(raw['confirmed_at'])
    require(end + TICK == recorded == known[index] < at, 'STRICT_PRIOR')
    result = {k:raw[k] for k in ('bar_end','confirmed_at','high','low','source','quality','completed')}
    high, low = D(raw['high']), D(raw['low'])
    result['valid'] = (raw['quality'] == 'VERIFIED' and raw['completed'] is True and bool(raw['source'])
                       and low.is_finite() and high.is_finite() and 0 < low <= high)
    return result


def close_position(prior, close):
    if not prior or not prior['valid']:
        return 'UNPROVEN'
    require(close.is_finite() and close > 0, 'SIGNAL_CLOSE')
    if close > D(prior['high']):
        return 'ABOVE'
    if close < D(prior['low']):
        return 'BELOW'
    return 'INSIDE'


def classify(was_wait, prior, close, side):
    require(side in ('LONG','SHORT'), 'SIDE')
    if not was_wait:
        return 'NO_66_WAIT'
    position = close_position(prior, close)
    if position == 'UNPROVEN':
        return 'PRIOR_30M_UNPROVEN'
    if position == 'INSIDE':
        return IN_RANGE
    if (side == 'LONG') == (position == 'ABOVE'):
        return 'DIRECTIONAL_BREAK'
    return 'OPPOSITE_BREAK'


def market(prepared):
    """Seal all market decisions without loading any action or answer archives."""
    protocol()
    expected = tape61._coverage(prepared)
    _, physical, seam = prepared
    targets = {}
    for contract, tape in physical.items():
        tape61._rows(tape,contract,expected)
        prior_rows = tape.data['30m']
        trace = use.Context(prior_rows,use.pivot.drive(contract, prior_rows))
        for at, raw, side in tape61._targets(tape):
            require(at not in targets and AT(raw['confirmed_at']) == at + TICK, 'TARGET_CLOCK')
            prior = last_line(prior_rows, trace.known, at)
            index = use.box.clock_scope(trace.known,at)
            view = trace.view(index,D(raw['close']))
            require((prior['confirmed_at'] if prior else None) ==
                    (view['known'].isoformat() if view['known'] else None), 'VIEW_CLOCK')
            decision = classify(view['after'] in use.WAITS, prior, D(raw['close']), side)
            targets[at] = dict(at=at, confirmed_at=raw['confirmed_at'], trading_day=raw['trading_day'], side=side,
                               contract=contract, close=raw['close'], source=raw['source'], early=at<seam,
                               original_box=view['after'], prior_30=prior, result=decision)
    require(len(targets) == 1379 and len(physical) == 10, 'MARKET_COVERAGE')
    return _wire(dict(protocol=PLAN, contracts={key:tape.identity for key,tape in physical.items()},
                      targets=[targets[key] for key in sorted(targets)]))


def _indexed(result):
    require(result['protocol'] == PLAN and len(result['contracts']) == 10, 'MARKET_IDENTITY')
    points = {}
    for row in result['targets']:
        at = AT(row['at'])
        prior = row['prior_30']
        require(at.utcoffset() is not None and at < use.box.STOP and at not in points
                and AT(row['confirmed_at']) == at + TICK
                and (not prior or AT(prior['bar_end'])+TICK == AT(prior['confirmed_at']) < at), 'MARKET_CLOCK')
        require(row['result'] == classify(row['original_box'] in use.WAITS, prior, D(row['close']), row['side']),
                'MARKET_DECISION')
        points[at] = row
    require(len(points) == 1379 and list(points) == sorted(points), 'MARKET_COVERAGE')
    return points


def blocked():
    """Read the pinned pure market seal and return every aware wait timestamp."""
    protocol()
    return {at for at,row in _indexed(archive.read(OUTPUT,MARKET)).items() if row['result'] == IN_RANGE}


def review(prepared, result):
    """Attach exact answers and old admission only after the pure-market seal."""
    require(payload_hash(result) == MARKET, 'MARKET_PIN')
    points = _indexed(result)
    fixed = archive.read(context.OUTPUT,REFERENCE)
    counts = Counter()
    for row in fixed['targets']:
        verdict = points[AT(row['at'])]
        require((row['contract'],row['trading_day'],row['source'],row['side'],D(row['price']),row['view']['after']) ==
                (verdict['contract'],verdict['trading_day'],verdict['source'],verdict['side'],D(verdict['close']),
                 verdict['original_box']), 'REFERENCE_IDENTITY')
        counts[verdict['result'],verdict['early'],row['original'] in context.OPEN] += 1
    require(sum(counts.values()) == len(points), 'REFERENCE_COVERAGE')

    def link(row):
        return points[AT(row['at'])] if row else None

    cases = [dict(label=row['label'], original=row['target']['original'], prior_wait=row['target']['stage'],
                  current=link(row['target'])) for row in fixed['cases']]
    p18 = [dict(at=row['at'],answer=row['answer'],p17=row['p17_reason'],current=link(row['frozen_target']),
                original=row['frozen_target']['original'] if row['frozen_target'] else None) for row in fixed['p18']]
    _, physical, _ = prepared
    charts = {}
    for name,row in fixed['charts'].items():
        contract, at = row['contract'], AT(row['at'])
        prior = physical[contract].data['30m']
        known = [AT(x['confirmed_at']) for x in prior]
        line = last_line(prior,known,at)
        require(line and line['confirmed_at'] == row['strict']['known'], 'CHART_CLOCK')
        current = points.get(at)
        chart_price = D(row['price'])
        if current is not None:
            require((current['contract'],D(current['close'])) == (contract,chart_price), 'CHART_SIGNAL')
        charts[name] = dict(at=at, contract=contract, position=close_position(line,chart_price),
                            prior_30=line, price=chart_price, holding=row['holding'],
                            old_context=row['strict']['after'], signal_at=current['at'] if current else None)
    return _wire(dict(protocol=PLAN, market=MARKET, reference=REFERENCE, cases=cases,p18=p18,charts=charts,
                      counts=[dict(result=k[0],early=k[1],technical_open=k[2],count=v) for k,v in sorted(counts.items())]))


if __name__ == '__main__':
    prepared = use.history.prepare(market_only=True)
    result = market(prepared)
    seal = entry.store(OUTPUT,result)
    print(seal,flush=True)
    print(entry.store(OUTPUT,review(prepared,result)))
