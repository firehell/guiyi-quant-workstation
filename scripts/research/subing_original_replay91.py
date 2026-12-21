"""Offline paired JM replay for the first short high on a new management period."""
from decimal import Decimal as D
from hashlib import sha256
from statistics import median

from scripts.research import subing_original_quarter89 as quarter
from scripts.research import subing_original_replay89 as prior
from scripts.research import subing_original_short90 as inventory

chain, base, transfer = prior.chain, prior.base, prior.low.transfer
read, store, at = prior.read, prior.store, prior.at
VERSION = 'subing_candidate91_jm_short_first_v2'
OUTPUT = chain.ROOT / 'output/subing-original-91/replay'
PLAN = '8a9ae7a12d3da853a39cc5e9b0629b046ebcae96559607156f1d6233928cf6ef'
INVENTORY = '4112b19a9268663424e3701f115f6c0256893a4b69977b9dfdd8585dfc3099cf'
ARMS = ('zero', 'one')


def check(condition, reason):
    if not condition:
        raise ValueError('REPLAY91_' + reason)


def protocol():
    prior.protocol()
    head, sep, _ = (chain.ROOT / 'docs/research/subing-original-replay91.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest() == PLAN, 'PLAN')


def build(q, t, bundle, arm):
    from scripts.research import subing_original_short91 as short
    protocol()
    check(arm in ARMS and t in (1, 2), 'ARM')
    run = base.Replay(q, chain.PROBE, t, bundle)
    run.mode = VERSION
    run.policy = ':'.join((VERSION, PLAN, short.POLICY, arm, prior.VERSION, prior.PLAN,
                           quarter.POLICY, prior.prior.VERSION, prior.prior.PLAN, run.policy))
    prior.manager.install(run)
    quarter.install(run)
    short.install(run, arm)
    check(short.POLICY in run.policy and not run.book.tape, 'POLICY')
    report = chain.h.c.audited_report(run.drive())
    check(len(run.reviews) == len(run.attempts) == 341 and not run.withheld, 'PREFLIGHT')
    report.update(protocol=PLAN, proof=run.proof, management_policy=short.POLICY,
                  discipline=base.discipline.PLAN, preflight=run.reviews, fee_factor=D(1), slippage_ticks=t,
                  dif_overrides=run.dif_overrides, quarter_reviews=run.quarter_reviews,
                  short_arm=arm, short_reviews=run.short_reviews)
    return store(OUTPUT/'accounts', report).stem


def rebuild(q):
    bundle = base.signal_inputs(q, chain.PROBE)
    pins = {}
    for t in (1, 2):
        for arm in ARMS:
            pin = build(q, t, bundle, arm)
            pins[t, arm] = pin
            print(t, arm, pin, len(read(OUTPUT/'accounts', pin)['short_reviews']), flush=True)
    return pins


def baseline_events(t):
    raw = read(inventory.OUTPUT, INVENTORY)
    old = raw['results'][str(t)]
    check(raw['protocol'] == inventory.PLAN and old['pin'] == prior.PINS[t], 'INVENTORY')
    events = {}
    for x in old['concerns']:
        if x['reduction_context'] != 'OLDER_S1_FIRST_RECEIPT':
            continue
        contract, side, stamp = x['anchor']
        anchor = contract, side, at(stamp)
        check(anchor not in events and len(x['reductions']) == 1 and x['remaining'] == 3
              and side == 'SHORT' and not x['live_orders'] and x['cross'] != 'GOLDEN'
              and D(x['previous_high']) < D(x['close']) <= D(x['ema'])
              and at(x['known']) == at(x['at']) + prior.stress.TICK, 'PRIOR_SCOPE')
        events[anchor] = x
    check(len(events) == {1: 8, 2: 9}[t], 'INVENTORY_COUNT')
    return events


def sensitivity(deltas, total):
    check(deltas and all(isinstance(d, D) and d.is_finite() for d in [*deltas, total]), 'DELTAS')
    top, bottom = max([D(0), *deltas]), min([D(0), *deltas])
    return dict(n=len(deltas), improved=sum(x > 0 for x in deltas), worse=sum(x < 0 for x in deltas),
                unchanged=deltas.count(0), median=median(deltas), direct=sum(deltas), other=total-sum(deltas),
                without_largest_gain=total-top, without_largest_loss=total-bottom)


def validate_book(old, new, t, arm):
    from scripts.research import subing_original_short91 as short
    check((new['mode'], new['protocol'], new['management_policy'], new['short_arm']) ==
          (VERSION, PLAN, short.POLICY, arm) and new['run_id'] != old['run_id'] and
          new['arm'] == chain.PROBE and new['slippage_ticks'] == t and not new['withheld'] and
          len(new['daily']) == 783 and len(new['attempts']) == len(new['preflight']) == 341, 'ACCOUNT')
    check(all(old[k] == new[k] for k in ('costs', 'terms', 'factors', 'minute_count', 'window',
              'signals', 'scale', 'signal_decisions', 'proof', 'fee_factor', 'slippage_ticks', 'discipline',
              'switches')), 'INPUTS')


def matched(t, books):
    old, zero, one = books
    events = baseline_events(t)
    result = []
    evidence = []
    for book in (zero, one):
        reviews = book[0]['short_reviews']
        index = {(r['contract'], r['known_at']): r for r in reviews}
        check(len(reviews) == len(index), 'DUPLICATE_REVIEW')
        evidence.append(index)
    for k, hit in events.items():
        known = at(hit['known'])
        before = transfer.state_prefix(old, old[3][k], known)
        item = dict(anchor=k, at=hit['at'], known=hit['known'], period=hit['frequency'],
                    previous=D(hit['previous_high']), close=D(hit['close']), ema=D(hit['ema']),
                    reference=prior.timeline(old, old[3][k], known))
        for arm, book, reviews in zip(ARMS, (zero, one), evidence, strict=True):
            path = book[3].get(k)
            review = reviews.pop((k[0], hit['known']), None)
            if path is None:
                item[arm] = dict(gap='POSITION_ABSENT', new_trigger=review)
                continue
            gap = transfer.first_difference(before, transfer.state_prefix(book, path, known))
            if gap:
                item[arm] = dict(gap='POSITION_PREFIX_CHANGED', difference=gap, new_trigger=review)
                continue
            check(review and review['arm'] == arm and review['position_id'] == path.position
                  and review['frequency'] == hit['frequency'] and review['basis_since'] == hit['active_since']
                  and review['quantity'] == path.quantity(at(hit['at'])) == 3
                  and review['requested'] == int(arm == 'one'), 'ELIGIBLE_EVENT')
            result_path = prior.timeline(book, path, known)
            first = result_path['after'][0]
            if arm == 'one':
                check(at(first['known']) == known and first['action'] == 'REDUCE' and first['lots'] == 1
                      and first['reasons'] == [review['reason']], 'REDUCTION')
            else:
                check(at(first['known']) > known and review['order'] is None, 'NO_REDUCTION')
            item[arm] = result_path
        if 'net' in item['zero'] and 'net' in item['one']:
            item['delta'] = item['one']['net'] - item['zero']['net']
        result.append(item)
    return result, {arm: list(index.values()) for arm, index in zip(ARMS, evidence, strict=True)}


def distribution(rows, key):
    by_period = {}
    for f in ('30m', '60m'):
        values = [r[key] for r in rows if key in r and r['period'] == f]
        by_period[f] = dict(count=len(values), net=sum(values, D(0)))
    return by_period


def check_transitions(reference, changed, cases, arm):
    """Bind any changed fill to a newly recognized break and the corresponding order."""
    def legs(path):
        return [(r['fill'], r['action'], r['lots'], D(r['price']), D(r['fee'])) for r in path['after']]
    changed_rows = []
    for row in cases:
        current, prior_path = row[arm], row['reference']
        check('gap' not in current, 'POSITION_DRIFT')
        row[arm + '_vs_prior'] = current['net'] - prior_path['net']
        if legs(current) != legs(prior_path):
            check(at(current['after'][0]['known']) >= at(row['known'])
                  and at(prior_path['after'][0]['known']) > at(row['known']), 'EARLY_FILL_CHANGE')
            if arm == 'zero':
                check(at(current['after'][0]['known']) > at(row['known']), 'ZERO_SAME_BAR_ORDER')
            changed_rows.append(row['anchor'])
        else:
            check(not row[arm + '_vs_prior'], 'SAME_LEGS_NET')
    delta = D(changed['settled_net']) - D(reference['settled_net'])
    local = sum(row[arm + '_vs_prior'] for row in cases)
    return dict(delta=delta, changes=changed_rows, matched=local, outside=delta-local,
                periods=distribution(cases, arm+'_vs_prior'))


def compare(q, market, t):
    original = transfer.read_book(prior.OUTPUT/'accounts', prior.PINS[t])
    old = original[0]
    books = [transfer.read_book(OUTPUT/'accounts', PINS[t, arm]) for arm in ARMS]
    check(len({b[0]['run_id'] for b in (original, *books)}) == 3, 'RUN_ID')
    arms = {}
    for arm, book in zip(ARMS, books, strict=True):
        target = book[0]
        validate_book(old, target, t, arm)
        proof = base.continuous(q, market, chain.PROBE, t, old, target)
        proof.update(account=PINS[t, arm])
        arms[arm] = dict(money=prior.prior.money(target), audit=proof, triggers=len(target['short_reviews']))
    zero, one = (book[0] for book in books)
    bridge = prior.stress.trace.attribute(zero, one, market)
    total = D(bridge['net'])
    cases, extra = matched(t, [original, *books])
    for arm, book in zip(ARMS, books, strict=True):
        arms[arm]['impact'] = check_transitions(old, book[0], cases, arm)
    index = {tuple(row['anchor']): row for row in bridge['rows']}
    check(len(index) == len(bridge['rows']) == 341 and sum(D(r['net']) for r in index.values()) == total
          and total == arms['one']['audit']['delta'] - arms['zero']['audit']['delta'], 'FULL_BRIDGE')
    deltas = {}
    for row in cases:
        if 'delta' in row:
            anchor = tuple(prior.wire(row['anchor']))
            check(row['delta'] == D(index[anchor]['net']), 'POSITION_BRIDGE')
            deltas[anchor] = row['delta']
    result = sensitivity(list(deltas.values()), total)
    other = [r for key, r in index.items() if key not in deltas and D(r['net'])]
    check(sum(D(x['net']) for x in other) == result['other'], 'OTHER_NET')
    return dict(ticks=t, prior=prior.PINS[t], original_money=prior.prior.money(old),
                arms=arms, cases=cases, extra=extra, delta=total, periods=distribution(cases, 'delta'),
                concentration=result, other=other, contribution=prior.prior.contribution(zero, one),
                bridge=store(OUTPUT/'bridges', bridge).stem)


PINS = {
    (1, 'zero'): 'c9af83d8d6925986453c748738925809ca0fd33fc1365366fff70e4e3bf0b7c2',
    (1, 'one'): 'eddd8aa3c865c099dee64ba1c1ea38df9762add5299909a05953f46e2eda4b3c',
    (2, 'zero'): '314068cad6a07a9ee49465541a8b43c987abc844aecaa0250138b17cce8e4a9e',
    (2, 'one'): '91804ed99e7f5021fb875265be45872ef2adaca9b06c3244af557bbe25423aeb',
}


def price_effect(case, multiplier):
    """Verify that only one short buyback moved and that every fee has been paid once."""
    zero, one = case['zero']['after'], case['one']['after']
    check(len(one) == len(zero)+1 and one[0]['lots'] == 1 and one[0]['action'] == 'REDUCE'
          and zero[-1]['action'] == 'CLEAR' and D(multiplier) > 0, 'PARTIAL_EXIT')
    for i, (x, y) in enumerate(zip(zero, one[1:], strict=True)):
        check(all(x[k] == y[k] for k in ('known', 'fill', 'price', 'action', 'reasons'))
              and x['lots'] - y['lots'] == int(i == len(zero)-1), 'CHANGED_REMAINDER')
    difference = D(zero[-1]['price']) - D(one[0]['price'])
    fee = sum(D(r['fee']) for r in one) - sum(D(r['fee']) for r in zero)
    check(difference*D(multiplier) - fee == case['delta'], 'BUYBACK_VALUE')
    return dict(points=difference, gross=difference*D(multiplier), extra_fees=fee, multiplier=D(multiplier))


def study(*, rerun=True):
    from scripts.research import subing_original_verify91 as reviewer
    from scripts.research import subing_original_transfer91 as geometry
    protocol()
    reviewer.protocol()
    q = chain.h.prepare(market_only=True)
    if rerun:
        check(rebuild(q) == PINS, 'REBUILD')
    market = chain.grid.retry.Market(q[0])
    results = []
    for t in (1, 2):
        case = compare(q, market, t)
        old = read(prior.OUTPUT/'accounts', prior.PINS[t])
        for arm in ARMS:
            candidate = read(OUTPUT/'accounts', PINS[t, arm])
            proof = reviewer.verify(q, old, candidate, arm)
            target = case['arms'][arm]
            check(proof['accounts'] == [prior.PINS[t], PINS[t, arm]]
                  and D(proof['delta']) == target['impact']['delta']
                  and len(proof['roots']) == len(case['cases']) == target['triggers'] and not case['extra'][arm],
                  'INDEPENDENT_REVIEW')
            target['independent'] = store(OUTPUT/'checks', proof).stem
        for row in case['cases']:
            execution = market.rows[row['anchor'][0], at(row['one']['after'][0]['fill'])].execution
            row['price_effect'] = price_effect(row, execution.facts.multiplier)
        results.append(case)
        print('verified', t, flush=True)
    independent = {(r['anchor'], r['period'], r['at']) for result in results for r in result['cases']}
    # Existing geometry answers are evaluated only after both execution tapes have been sealed.
    external = geometry.study()
    check(external['sha256'] == 'c16b5082566e48bf38c8b966952ecb1af4910e31db6ed955f2dba82a4c1d8006',
          'GEOMETRY')
    return store(OUTPUT, dict(plan=PLAN, version=VERSION, inventory=INVENTORY, distinct=len(independent),
                              results=results, geometry=store(OUTPUT/'diagnostic', external).stem)).stem


RESULT = 'fc80818f1b4f014bec1d3484703f696d5abeaf178c0b22ffca9758368d39a9f6'


def render(pin):
    from zoneinfo import ZoneInfo

    check(pin == RESULT, 'RESULT')
    report = read(OUTPUT, pin)
    check(report['plan'] == PLAN and report['version'] == VERSION and report['distinct'] == 9, 'DISPLAY')
    local = ZoneInfo('Asia/Shanghai')

    def stamp(value):
        return at(value).astimezone(local).strftime('%Y-%m-%d %H:%M')

    table = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>焦煤换周期后的首破 · 9 笔对照</title><style>
body{background:#f1f5f7;color:#193349;font:16px/1.6 system-ui;margin:3% auto;max-width:1050px;padding:0 14px}
article{background:white;border-radius:14px;margin:15px 0;padding:18px}
h1{font-size:1.7em}h2{font-size:1.26em;margin:0}details{border-top:1px solid #d9e5e8}
summary{cursor:pointer;padding:13px 0;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
summary:before{content:'＋'}details[open] summary:before{content:'−'}b{margin-left:auto}
table{width:100%;border-collapse:collapse}td,th{font-size:14px;white-space:nowrap;padding:7px 9px;text-align:right}
td:first-child,th:first-child{text-align:left}tr{border-bottom:1px solid #dae4e8}
a,.gain{color:#006c59}.loss{color:#ab4028}small{color:#506275}div{overflow:auto}
i{display:inline-block;background:currentColor;height:9px;border-radius:7px}
p{max-width:55em}body{font-variant-numeric:tabular-nums}</style>
<body><small>苏冰 Candidate　/　第 91 批　/　历史开发回放</small>
<h1>空头交给更大周期后，首次收破前高要不要减一手？</h1>
<p>原来 4 手，旧周期减 1 手已成交。新周期首次收破前高时余 3 手，仍守住 EMA21。
记零和减一都会解除该次等待，后续反向交叉可以重新触发减仓。原对照保留未决状态。</p>
<p>共 9 个不同信号。两档各自完整重放，减一相对记零的差额都被 JM2309 一笔左右。
展开一行可以核对本次触发后每个退出决定和模拟成交。</p>
<small>焦煤 10 个实月　·　2023-01-03 至 2026-03-31　·　北京时间　·　初始 100 万元
·　金额为元，含费及期末 3 手空头估值</small>''']
    titles = {'reference': '原对照', 'zero': '记零', 'one': '减一'}
    for result in report['results']:
        t, arms, diff = result['ticks'], result['arms'], result['concentration']
        table.append(f'<article><h2>单边 {t} 跳　减一相对记零 {D(result["delta"]):+,.2f} 元</h2>'
                     '<div><table><tr><th>方案</th><th>结算净额</th><th>最大回撤</th><th>手续费</th>'
                     '<th>成交笔数</th><th>复核</th></tr>')
        for name, title in titles.items():
            origin = name == 'reference'
            money = result['original_money'] if origin else arms[name]['money']
            account = result['prior'] if origin else arms[name]['audit']['account']
            folder = '../../subing-original-89/quarter/' if origin else ''
            audit = '第 89 批' if origin else f'<a href="checks/{arms[name]["independent"]}.json">逐笔核验</a>'
            table.append(f'<tr><td><a href="{folder}accounts/{account}.json">{title}</a></td>'
                         f'<td>{D(money["net"]):+,.2f}</td><td>{D(money["drawdown"]):,.2f}</td>'
                         f'<td>{D(money["fees"]):,.2f}</td><td>{money["legs"]}</td><td>{audit}</td></tr>')
        table.append(f'</table></div><p>改善 {diff["improved"]} 笔，变差 {diff["worse"]} 笔。'
                     f'去掉最大负贡献，余下合计 {D(diff["without_largest_loss"]):+,.2f} 元。</p>')
        for c in result['cases']:
            delta, effect = D(c['delta']), c['price_effect']
            style = 'gain' if delta > 0 else 'loss'
            width = abs(delta)/75
            table.append(f'<details><summary>{c["anchor"][0]}　{stamp(c["at"])}　{c["period"]}'
                         f'<b class="{style}"><i style="width:{width:.2f}px"></i>　{delta:+,.2f}</b></summary>'
                         f'<small>收盘 {D(c["close"]):.1f}　前高 {D(c["previous"]):.1f}　'
                         f'EMA21 {D(c["ema"]):.4f}　提前买平一手价差 {D(effect["points"]):+.1f} 点，'
                         f'乘数 {effect["multiplier"]}，手续费变化 {D(effect["extra_fees"]):+.3f} 元</small>'
                         '<div><table><tr><th>方案</th><th>原因</th><th>确认时刻</th><th>模拟成交</th>'
                         '<th>买平价</th><th>手数</th><th>剩余</th><th>成交费用</th></tr>')
            for arm, title in titles.items():
                remaining = 3
                for x in c[arm]['after']:
                    remaining -= x['lots']
                    why = '新主管首破' if x['known'] == c['known'] else (
                        '均线保护' if x['action'] == 'CLEAR' else '反向交叉')
                    table.append(f'<tr><td>{title}</td><td>{why}</td><td>{stamp(x["known"])}</td>'
                                 f'<td>{stamp(x["fill"])}</td><td>{D(x["price"]):.1f}</td>'
                                 f'<td>{x["lots"]}</td><td>{remaining}</td><td>{D(x["fee"]):.4f}</td></tr>')
                check(remaining == 0, 'DISPLAY_LOTS')
            table.append('</table></div></details>')
        table.append('</article>')
    table.append(f'<a href="{pin}.json">完整对比结果</a>　'
                 f'<a href="diagnostic/{report["geometry"]}.json">独立的历史近零对照</a></body></html>')
    path = OUTPUT/'index.html'
    text = '\n'.join(table)
    if not path.exists() or path.read_text() != text:
        tmp = path.with_suffix('.tmp')
        tmp.write_text(text)
        tmp.replace(path)
    return path


if __name__ == '__main__':
    print(render(study()))
