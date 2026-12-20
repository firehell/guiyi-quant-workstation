"""Original JM multi-period replay. The diagnostic reads answers only after sealing decisions."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import pairwise

from app.market_data.aggregation import expected_intraday_ends
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_admission87 as adm
from scripts.research import subing_original_shared84 as shared

chain, gate, distance = adm.chain, adm.entry_input, adm.distance
AT, DAY = adm.AT, adm.DAY
VERSION = 'subing_original_market_periods90_v1'
OUTPUT = chain.ROOT / 'output/subing-original-90/periods'
PLAN = '8a7cc12a66f110658b794abad4fbb3e8d28ffd508e9e4c9b6e226f3a867bf695'
JM15 = '6e10c635faca0681a693dbaa7b2d9beb03c5746b0806e9ffc82ceb0c6d3344e3'
SHARED = '25bb0328d3486afc776a6ccc431c71b56c2ad23902e9a7d41893308f74486e73'
COUNTS = {'15m': 1379, '30m': 725, '60m': 395, '1d': 56}


def check(condition, reason):
    if not condition:
        raise ValueError('PERIODS90_' + reason)


def verify_crosses(part, freq, windows):
    """Reconstruct the whole crossing set including each first main day after listing warm-up."""
    rows = part.data[freq]
    expected = sorted((end, str(day)) for (contract, day), sessions in windows.items()
                      if part.contract == contract
                      for end in ((sessions[-1].end,) if freq == '1d' else expected_intraday_ends(sessions, freq)))
    check([(AT(b['bar_end']), b['trading_day']) for b in rows if b['phase'] == 'OWNED'] == expected,
          'OWNED_ENDPOINTS')
    events = part.item['crossings'][freq]
    indexed = {r['bar_end']: r for r in events}
    found = []
    for prev, cur in pairwise(rows):
        if cur['phase'] != 'OWNED':
            continue
        check(prev['epoch'] == cur['epoch'] and AT(prev['confirmed_at']) < AT(cur['bar_end'])
              and all(b['completed'] and b['factor_ready'] and b['quality'] == 'VERIFIED' and b['source']
                      and AT(b['confirmed_at']) == AT(b['bar_end']) + shared.TICK for b in (prev, cur)),
              'FACTOR_PREFIX')
        point = cross_point((float(prev['dif']), float(prev['dea'])), float(cur['dif']), float(cur['dea']))
        if point.cross not in ('GOLDEN', 'DEATH'):
            continue
        x = indexed.get(cur['bar_end'])
        side = 'LONG' if point.cross == 'GOLDEN' else 'SHORT'
        check(x and (x['physical_contract'], x['product'], x['frequency'], x['direction']) ==
              (part.contract, 'jm', freq, side) and D(x['height']) == D(str(point.height))
              and D(cur['ema']) - D(prev['ema']) == D(x['ema_slope'])
              and all(x[k] == cur[k] for k in ('trading_day', 'confirmed_at', 'source', 'close', 'ema', 'volume')),
              'PHYSICAL_CROSS')
        found.append(x)
    check(found == events, 'CROSS_SEQUENCE')
    return found


def assess(tape, x, sessions, previous_day, library):
    f, side, at = x['frequency'], x['direction'], AT(x['bar_end'])
    opening = shared.discipline.strict_opening(tape, x, sessions)
    check(opening != shared.discipline.UNPROVEN, 'SESSION')
    prev, cur = tape.pair(f, at)
    row = dict(contract=tape.contract, at=at, confirmed_at=AT(x['confirmed_at']), day=x['trading_day'],
               frequency=f, side=side, source=x['source'], previous_source=prev['source'],
               previous_at=AT(prev['bar_end']), height=D(x['height']), close=D(x['close']),
               ema=D(x['ema']), slope=D(x['ema_slope']), volume=D(x['volume']), previous_volume=D(prev['volume']),
               range_reason=opening.reason, range_exit=opening.first_exit_at, intent=None)
    check(cur['source'] == x['source'] and cur['phase'] == 'OWNED', 'SOURCE')
    if f == '1d':
        return dict(row, upper={}, action='WAIT_EVIDENCE', geometry='UNPROVEN',
                    reason='REVIEWED_SCOPE_REQUIRED', gap='SCOPE'), None
    facts, adjacent, local_range, upper = gate.inputs(tape, x)
    check(opening == local_range, 'RANGE')
    if f == '60m' and adjacent is not None:
        prior = tape.pair('1d', at, earlier=True)[1]
        check(previous_day is not None and prior['trading_day'] == str(previous_day), 'PRIOR_DAILY')
    if ('jm', f, side) not in shared.SUPPORTED:
        return dict(row, upper=upper, action='WAIT_EVIDENCE', geometry='UNPROVEN',
                    reason='REVIEWED_SCOPE_REQUIRED', gap='SCOPE'), None
    active = distance.selection(facts, library, distance.LIVE)
    check(all(r.known_by < facts.market.confirmed_at for r in active), 'ANSWER_CLOCK')
    proof = distance.calibrated(facts, adjacent, opening, active, distance.LIVE)
    gap = proof['reason']
    if gap == 'A24_SIGNED_GEOMETRY_UNPROVEN':
        gap = 'D3' if opening.reason == adm.opening.P17 else 'D3_AND_OPENING'
    return dict(row, upper=upper, action=proof['action'], geometry=proof['geometry'],
                reason=proof['reason'], gap=gap), facts


def prefix(tape, x):
    if x['frequency'] != '1d':
        return gate.cropped(tape, x)
    at = AT(x['bar_end'])
    today = [r for r in tape.days[x['trading_day']] if AT(r['bar_end']) <= at]
    return adm.TAPE(dict(product=tape.product, physical_contract=tape.contract,
                         frequencies={'1d': dict(bars=tape.pair('1d', at)), '15m': dict(bars=today)}))


def preheat_day(part):
    """The sealed archive retains every expected session endpoint, even if a bar is absent."""
    ends = set()
    for freq in COUNTS:
        series = part.item['frequencies'][freq]
        prefix_rows = [b for b in series['bars'] if b['phase'] == 'LISTING_PREFIX']
        check(prefix_rows and len(prefix_rows) == series['prefix_expected']
              and not series['prefix_failure'] and prefix_rows[-1]['quality'] == 'VERIFIED'
              and prefix_rows[-1]['completed'], 'PREHEAT')
        ends.add((DAY(prefix_rows[-1]['trading_day']), AT(prefix_rows[-1]['bar_end'])))
    check(len(ends) == 1, 'PREHEAT_END')
    return ends.pop()[0]


def collect(q):
    distance.protocol()
    reference = adm.build(q)
    check(adm.summary(reference)['evidence'] == JM15, 'IDENTITY')
    windows = adm._calendar(q[0])
    earlier = {b: a for a, b in pairwise(sorted(q[0].rank1_by_day))}
    first = min(q[0].rank1_by_day)
    earlier[first] = preheat_day(q[1][q[0].rank1_by_day[first]])
    check(earlier[first] < first, 'PREHEAT_DAY')
    library = distance.load_library(adm.LIBRARY)
    rows, missing = [], []
    for contract, part in q[1].items():
        tape = adm.TAPE(part.item)
        for f in COUNTS:
            for x in verify_crosses(part, f, windows):
                day = DAY(x['trading_day'])
                args = x, windows[contract, day], earlier[day], library
                r, facts = assess(tape, *args)
                check((r, facts) == assess(prefix(tape, x), *args), 'PREFIX')
                if f == '15m':
                    previous = reference[r['at']]
                    check(all(r[k] == previous[k] for k in previous.keys() & r.keys())
                          and r['upper'] == previous['upper_evidence'], 'JM15_PARITY')
                if r['gap'] == 'D3':
                    missing.append(facts)
                rows.append(r)
    rows.sort(key=lambda r: (r['confirmed_at'], tuple(COUNTS).index(r['frequency'])))
    check(Counter(r['frequency'] for r in rows) == COUNTS and
          all(r['intent'] is None and r['geometry'] == 'UNPROVEN' and
              not r['action'].startswith('OPEN') for r in rows), 'HISTORICAL_SCOPE')
    return rows, missing


def align(rows, comparison):
    days = {s['trading_day'] for s in comparison}
    def key(r):
        return r['contract'], r['frequency'], r['at']
    left = {key(r): r for r in rows if r['day'] in days}
    right = {(s['contract'], s['frequency'], AT(s['bar_end'])): s for s in comparison if s['product'] == 'jm'}
    check(left.keys() == right.keys() and left and len(right) == sum(s['product']=='jm' for s in comparison)
          and len(left) == sum(r['day'] in days for r in rows), 'OVERLAP')
    for k, a in left.items():
        b = right[k]
        check(all(a[t] == b[t] for t in ('side', 'action', 'reason', 'range_reason', 'geometry'))
              and a['day'] == b['trading_day'] and a['confirmed_at'] == AT(b['confirmed_at'])
              and a['previous_at'] == AT(b['previous_at'])
              and a['range_exit'] == (AT(b['range_exit']) if b['range_exit'] else None)
              and all(a[t] == D(b[t]) for t in ('close', 'ema', 'previous_volume'))
              and a['volume'] == D(b['actual_volume']) and a['slope'] == D(b['local_slope']), 'SHARED_FACTS')
        check(a['upper'].keys() == b['upper'].keys() and all(
            u['end'] == AT(v['end']) and u['known'] == AT(v['known']) and u['known'] < a['at']
            and all(u[t] == D(v[t]) for t in ('slope', 'close_minus_average'))
            for f, u in a['upper'].items() for v in (b['upper'][f],)), 'UPPER')
        check(a['height'] == D(b['height']), 'SHARED_HEIGHT')
    return dict(count=len(left), periods=Counter(k[1] for k in left))


def simultaneous(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r['contract'], r['confirmed_at']].append(r)
    joint = [g for g in groups.values() if len(g) > 1]
    check(all(len({r['frequency'] for r in g}) == len(g) for g in joint), 'DUPLICATE_FREQUENCY')
    return dict(clocks=len(groups), multiple=len(joint),
                opposite=sum(len({r['side'] for r in g}) > 1 for g in joint),
                combinations=Counter('/'.join(r['frequency'] for r in g) for g in joint))


def explain(missing):
    """Leave same-day reviews out. Never feed this report back into collect()."""
    library = distance.load_library(adm.LIBRARY)
    details = []
    for facts in missing:
        m = facts.market
        r = dict(source=m.source, contract=m.contract, frequency=m.frequency, at=m.bar_end, side=facts.side)
        for mode in (distance.EARLY, distance.BOTH):
            selected = distance.selection(facts, library, mode)
            witness = distance.explain(facts, selected)
            r[mode] = {k: witness[k] for k in ('geometry', 'near', 'far')}
        details.append(r)
    check(len({(r['contract'], r['frequency'], r['at']) for r in details}) == len(details),
          'DIAGNOSTIC_KEY')
    stats = {}
    for f in COUNTS:
        current = [r for r in details if r['frequency'] == f]
        if current:
            stats[f] = {mode: dict(results=Counter(r[mode]['geometry'] for r in current),
                                   single=sum(len(r[mode]['near'] + r[mode]['far']) == 1 for r in current))
                        for mode in (distance.EARLY, distance.BOTH)}
    return dict(purpose='RETROSPECTIVE_GEOMETRY_ONLY', statistics=stats, cases=details)


def legacy(rows):
    """Account for the original H7 witnesses on the same physical signal clocks."""
    import json
    from scripts.research import subing_original_training_chain as training

    folder = chain.ROOT / 'output/subing-original-training-chain/verified'
    raw = (folder / 'report.json').read_bytes()
    pin = sha256(raw).hexdigest()
    check(pin == '7ea2a3fd9db61f98f712c089f3b14ee26dd9eb621c98574f555eee3b1c95d63b', 'H7_PIN')
    report = json.loads(raw)
    _, bars, _, sources = training.load_inputs()
    check(sources == report['source_sha256'], 'H7_ARCHIVE')
    pairs = {AT(a['bar_end']): (b, a) for b, a in pairwise(bars['15m'])}
    old = {AT(c['bar_end']): c for c in report['candidates']}
    new = {r['at']: r for r in rows if r['contract'] == report['contract'] and r['frequency'] == '15m'
           and r['side'] == 'LONG' and report['since'] <= r['day'] <= report['through']}
    check(len(new) == len(old) == 35 and old.keys() == new.keys(), 'H7_SET')
    fills = {x['decision_id']: x for x in report['fills'] if x['action'] == 'OPEN'}
    cases = []
    for at, item in old.items():
        r, s = new[at], item['signal']
        prev, cur = pairs[at]
        point = cross_point((prev['dif'], prev['dea']), cur['dif'], cur['dea'])
        check(item['day'] == r['day'] == cur['trading_day'] and not s['counterfactual']
              and AT(prev['bar_end']) == r['previous_at'] and D(prev['volume']) == r['previous_volume']
              and all(D(str(cur[t])) == r[t] for t in ('close', 'ema', 'volume'))
              and point.cross == 'GOLDEN' and D(str(point.height)) == r['height']
              and (s['volume_ratio'] is None or D(s['volume_ratio']) == r['volume'] / r['previous_volume']),
              'H7_MARKET')
        if s['status'] != 'OPEN':
            continue
        fill = fills.get(item['simulation_only_intent_id'])
        if fill:
            check(fill['contract'] == r['contract'] and fill['side'] == r['side']
                  and r['confirmed_at'] < AT(fill['fill_at']), 'H7_FILL')
        cases.append(dict(at=at, previous_fill=fill and fill['fill_id'], old=s['reasons'],
                          current=r['action'], gap=r['gap'], opening=r['range_reason']))
    check(len(cases) == 11 and len(fills) == 9 and {c['previous_fill'] for c in cases if c['previous_fill']}
          == {x['fill_id'] for x in fills.values()}, 'H7_RECEIPTS')
    return dict(pin=pin, previous_model=report['model_sha256'], signals=len(old),
                previous_open=Counter(c['gap'] for c in cases),
                previous_filled=Counter(c['gap'] for c in cases if c['previous_fill']), cases=cases)


def study():
    raw = (chain.ROOT / 'docs/research/subing-original-periods90.md').read_bytes()
    head, sep, _ = raw.partition('\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest() == PLAN, 'PLAN')
    rows, missing = collect(chain.h.prepare(market_only=True))
    other = shared.build()
    check(other == chain.read(shared.OUTPUT, SHARED), 'SHARED_PIN')
    overlap = align(rows, other['rows'])
    by_period = {f: Counter(r['gap'] for r in rows if r['frequency'] == f) for f in COUNTS}
    summary = dict(policy=VERSION, plan=PLAN, market=adm.SCOPE.PHYSICAL, shared=SHARED, library=adm.LIBRARY,
                   jm15=JM15, entry=shared.ENTRY.POLICY, overlap=overlap, periods=by_period,
                   decisions=Counter(r['action'] for r in rows), timing=simultaneous(rows),
                   geometry_only=simultaneous([r for r in rows if r['gap'] == 'D3']))
    signals = chain.store(OUTPUT/'signals', dict(summary=summary, rows=rows)).stem
    diagnostic = explain(missing)
    historical = legacy(rows)
    result = dict(summary=summary, signals=signals, historical=historical, diagnostic=diagnostic)
    return chain.store(OUTPUT, result).stem


RESULT = '6fb5f4fc86479733addbf5c7c602f4e65616239286c3e86e52da374c92d55e63'


def render(pin):
    from html import escape
    from zoneinfo import ZoneInfo

    check(pin == RESULT, 'RESULT')
    report = chain.read(OUTPUT, pin)
    market = chain.read(OUTPUT/'signals', report['signals'])
    check(market['summary'] == report['summary'] and report['summary']['plan'] == PLAN, 'DISPLAY')
    legacy_by_time = {c['at']: c for c in report['historical']['cases']}
    by_id = {(r['contract'], r['frequency'], r['at']): r for r in report['diagnostic']['cases']}
    labels = dict(D3='待证 · 近零', D3_AND_OPENING='待证 · 近零和开盘', SCOPE='待证 · 规则范围',
                  A16_OPPOSITE_30M_AND_60M_AVERAGES='拒开 · 上级斜率相反',
                  A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE='拒开 · 上级收在均线上',
                  LOCAL_AVERAGE_NOT_WITH_TRADE='拒开 · 本级斜率')
    parts = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>焦煤四周期复算</title>
<style>body{margin:3% auto;padding:0 18px;max-width:1130px;background:#f4f6f8;color:#153147;
font:16px/1.6 system-ui,sans-serif}h1{font-size:1.65em}p{max-width:58em}
details{margin:10px 0;background:white;border:1px solid #d9e3e5;border-radius:8px}
summary{cursor:pointer;padding:12px 16px;font-weight:600}div{overflow:auto;max-height:68vh}
table{border-collapse:collapse;font-size:14px;width:100%;font-variant-numeric:tabular-nums}
th,td{border-top:1px solid #e5eaef;text-align:left;white-space:nowrap;padding:7px 11px}
th{background:#dfe9ec;position:sticky;top:0}td:last-child{background:#f5faf4;color:#28553e}
tr:hover td{background:#fff5de}a{color:#00625a}</style>
<body><h1>焦煤 · 同一根交叉，当前规则会怎样处理？</h1>
<p>2023-01-03 至 2026-03-31　·　北京时间　·　离线开发回放</p>
<p>2,555 个交点中明确拒开 1,023 个，待证 1,532 个，自主开仓 0 个。
第一表回看旧模型有开仓资格的 11 个信号。下方按合约展开全部记录，包含第一表的原时点。</p>
<p>绿色列只用于事后对照。只用更早交易日、不同实月的已答图，同周期同方向同轴侧。判断时尚未收到批注。
“缺证”表示找不到足够的图，“—”表示还有其他限制，未做该项对照。</p>''']
    groups = defaultdict(list)
    for r in market['rows']:
        c, f, at = r['contract'], r['frequency'], r['at']
        key = c, f, at
        proof = by_id.get(key)
        check((r['gap'] == 'D3') == bool(proof), 'DISPLAY_JOIN')
        note = '—'
        if proof:
            check(proof['source'] == r['source'] and proof['side'] == r['side'], 'DISPLAY_SOURCE')
            g = proof[distance.BOTH]
            text = {'NEAR': '近', 'FAR': '远', 'UNPROVEN': '缺证', 'CONFLICT': '冲突'}[g['geometry']]
            note = text + ' ' + '、'.join(g['near'] + g['far'])
        old = legacy_by_time.get(at) if f == '15m' and c == 'JM2605' else None
        cells = [AT(at).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M'), f,
                 '金叉' if r['side'] == 'LONG' else '死叉', f"{D(r['height']):+.4f}",
                 f"{D(r['close']):.1f}", f"{D(r['slope']):+.4f}", labels[r['gap']],
                 ('已成交' if old['previous_fill'] else '未成交') if old else '—', note]
        html = '<tr>' + ''.join('<td>'+escape(v)+'</td>' for v in cells) + '</tr>'
        if old:
            groups['旧版开仓 · JM2605'].append(html)
        groups[c].append(html)
    first = '旧版开仓 · JM2605'
    check(len(groups[first]) == 11 and sum(map(len, groups.values())) == 2566, 'DISPLAY_ROWS')
    for name in [first] + sorted(set(groups)-{first}):
        expanded = ' open' if name == first else ''
        parts.append(f'<details{expanded}><summary>{escape(name)}　{len(groups[name])} 个交点</summary><div>'
                     '<table><thead><tr><th>完成时刻</th><th>周期</th><th>类型</th><th>交点</th><th>收盘</th>'
                     '<th>均线斜率</th><th>当前严格判断</th><th>旧版模拟</th><th>事后跨合约对照</th></tr>'
                     '</thead><tbody>' + ''.join(groups[name]) + '</tbody></table></div></details>')
    parts.append(f'<a href="signals/{report["signals"]}.json">逐根决策依据</a>　'
                 f'<a href="{pin}.json">跨合约对照依据</a></body></html>')
    path = OUTPUT/'index.html'
    page = '\n'.join(parts)
    if not path.exists() or path.read_text() != page:
        temp = path.with_suffix('.tmp')
        temp.write_text(page)
        temp.replace(path)
    return path


if __name__ == '__main__':
    print(render(study()))
