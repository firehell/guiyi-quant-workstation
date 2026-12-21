"""Independent audit and local comparison of the ten JM15 development accounts."""
from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal as D
from html import escape
from zoneinfo import ZoneInfo

from scripts.research import subing_original_blocks94 as quarters
from scripts.research import subing_original_concentration94 as audit
from scripts.research import subing_original_replay89 as reference
from scripts.research import subing_original_replay98 as bridge
from scripts.research import subing_candidate_trend102 as trend
from scripts.research import subing_candidate_replay102 as archive

ROOT = reference.chain.ROOT / 'output/subing-candidate-102'
LOCAL = ZoneInfo('Asia/Shanghai')
NAMES = {'V0':'中位数基线', 'V1':'原始角度', 'V2':'确认趋势', 'V3':'60 分钟主导', 'V4':'确认趋势＋箱体'}
VERSIONS = tuple(NAMES)
TICKS = ('1', '2')
AT = reference.at
ZERO = D(0)


def check(ok, why):
    if not ok:
        raise ValueError('ANALYSIS102_' + why)


def admitted(e):
    """Re-derive the permission set from signed higher-period readings."""
    sign = 1 if e['side'] == 'LONG' else -1
    check(e['side'] in ('LONG', 'SHORT'), 'SIDE')
    raw, confirmed = [], []
    for interval in ('30','60'):
        p = e['evidence' + interval]
        check(AT(p['at']) < AT(p['confirmed_at']) < AT(e['at']) < AT(e['confirmed_at'])
              and p['source'] and p['at'] == e['at'+interval], 'FUTURE_OR_SOURCE')
        angle = D(str(p['angle']))
        check(angle.is_finite(), 'ANGLE')
        direction = 'UP' if angle > 5 else 'DOWN' if angle < -5 else 'NEUTRAL'
        check(direction == p['direction'] == e['raw'+interval] and p['regime'] == e['state'+interval], 'DIRECTION')
        raw.append(sign * {'UP':1, 'DOWN':-1, 'NEUTRAL':0}[direction])
        confirmed.append(sign * {'TREND_UP':1, 'TREND_DOWN':-1, 'RANGE':0}[p['regime']])
    upper = e['evidence60']
    box = upper['box']
    active = upper['phase'] in ('RANGE_ACTIVE','RANGE_EXPANDING')
    if active:
        check(box and AT(box['confirmed_at']) <= AT(upper['at']) and D(box['lower']) <= D(box['upper']), 'BOX')
    inside = active and D(box['lower']) <= D(e['close']) <= D(box['upper'])
    confirmed_ok = min(confirmed) >= 0 and max(confirmed) == 1
    flags = (True, min(raw) >= 0 and max(raw) == 1, confirmed_ok,
             confirmed_ok and confirmed[1] == 1, confirmed_ok and not inside)
    expected = dict(zip(VERSIONS, flags, strict=True))
    check(e['inside60'] is inside and e['allow'].keys() == expected.keys()
          and all(e['allow'][v] is ok for v, ok in expected.items()), 'FILTER')
    return expected


def expected_requests(events, base):
    check(len(events) == len(base['signal_decisions']) == 1379, 'SCOPE')
    result = {v:[] for v in VERSIONS}
    for e, r in zip(events, base['signal_decisions'], strict=True):
        check(all(e[k] == r[k] for k in ('contract','at','confirmed_at','side','source')), 'CROSS')
        flags = admitted(e)
        if r['action'] == 'OPEN_' + r['side']:
            for v in VERSIONS:
                if flags[v]:
                    result[v].append((r['contract'], r['side'], r['at']))
    check(len(result['V0']) == 341, 'BASELINE')
    return result


def check_fill_events(book):
    """Reconcile the archived order events without submitting or matching orders."""
    events = Counter((e['decision_id'], e['contract'], AT(e['at']), e['reason'])
                     for e in book['order_events'] if e['status'] == 'FILLED')
    fills = book['fills']
    check(len({f['fill_id'] for f in fills}) == len(fills), 'DUPLICATE_FILL')
    for fill in fills:
        key = (fill['decision_id'], fill['contract'], AT(fill['fill_at']), fill['action'])
        check(events.pop(key, 0) == 1 and key[2] == AT(fill['bar_end'])
              and fill['bar_source'] and fill['execution_source']
              and type(fill['quantity']) is int and fill['quantity'] > 0, 'FILL_EVENT')
    check(not events, 'UNPAIRED_FILLED_EVENT')


def check_account(book, base, restoration, requests, ticks):
    check_fill_events(book)
    check(book['slippage_ticks'] == int(ticks) and D(book['fee_factor']) == 1
          and all(book[k] == base[k] for k in ('terms','window','factors','costs','management_policy','discipline'))
          and [(r['day'],r['at'],r['settlement']) for r in book['daily']] ==
              [(r['day'],r['at'],r['settlement']) for r in base['daily']]
          and [(r['at'],r['previous'],r['current']) for r in book['switches']] ==
              [(r['at'],r['previous'],r['current']) for r in base['switches']], 'ACCOUNT_INPUT')
    check([(a['contract'],a['side'],a['at']) for a in book['attempts']] == requests, 'REQUESTS')
    check(restoration['minutes'] == book['minute_count'] and restoration['fills'] == len(book['fills'])
          and restoration['quantity'] == book['ending_lots'] and restoration['pending'] == book['pending_orders']
          and D(restoration['equity']) == audit.INITIAL + D(book['settled_net'])
          and restoration['commands'] == len(book['ledger_commands']), 'RESTORED')


def verify_stream(version, events, base, book, record):
    rows = []
    for prior, event in zip(base['signal_decisions'], events, strict=True):
        if prior['action'].startswith('OPEN_') and not event['allow'][version]:
            digest = reference.digest((prior['evidence'], archive.PLAN, version, event))
            prior = dict(prior, action='DO_NOT_OPEN', reason=archive.VETO, evidence=digest)
        rows.append(prior)
    check(book['signal_decisions'] == rows and book['signals'] == record['signal'] == reference.digest(rows)
          and record['proof'] == book['proof'], 'SIGNAL_DRIFT')
    archive.check_applications(book, {r['at']: r for r in rows})
    if version != 'V0':
        seal = audit.read(ROOT/'signals',book['proof'])
        check(seal == dict(protocol=archive.PLAN, arm=reference.chain.PROBE, original=reference.chain.original.SEALED,
                           geometry=reference.chain.h.rank.POLICY, scale=base['scale'], rows=rows), 'SEAL')


def friction(baseline, stress, books):
    """Reconcile both execution paths without fabricating a PnL for missing fills."""
    def statuses(book):
        ledger = audit.Ledger(book)
        return {(a['contract'],a['side'],a['at']): (
            ledger.orders[a['request_id']][-1]['reason'] if a['status']=='QUEUED' else a['status']
        ) for a in book['attempts']}

    reasons = [statuses(b) for b in books]
    removed = []
    for anchor in sorted(baseline.keys() - stress.keys()):
        removed.append(dict(key=anchor,net=baseline[anchor],reason=reasons[1][anchor]))
    added = []
    for anchor in sorted(stress.keys() - baseline.keys()):
        added.append(dict(key=anchor,net=stress[anchor],reason=reasons[0][anchor]))
    shared = baseline.keys() & stress.keys()
    common_change = sum((stress[k]-baseline[k] for k in shared),ZERO)
    check(common_change+sum(x['net'] for x in added)-sum(x['net'] for x in removed)
          == sum(stress.values())-sum(baseline.values()), 'STRESS_BRIDGE')
    return dict(shared=len(shared),common_change=common_change,only_one=removed,only_two=added)


def closed_stats(values):
    gains = sum((x for x in values if x > 0), ZERO)
    losses = -sum((x for x in values if x < 0), ZERO)
    n = len(values)
    wins = sum(x > 0 for x in values)
    return dict(closed=n, wins=wins, closed_net=gains-losses, win_rate=D(wins)*100/n if n else None,
                factor=gains/losses if losses else None, mean=(gains-losses)/n if n else None)


def summarize(book, terms):
    rounds, costs = audit._account(book, terms)
    paths = audit.Ledger(book).rounds.values()
    rows = []
    for r, p in zip(rounds, paths, strict=True):
        check(r.anchor == (p.contract,p.side,p.signal_at) and bool(r.remainder) == (p.closed is None), 'ROUND')
        rows.append(dict(contract=p.contract, side=p.side, at=p.signal_at, entry=p.opening['fill_at'],
                         price=p.opening['price'], qty=p.opening['quantity'], exits=len(p.exits),
                         exit=p.closed['exit'] if p.closed else None, remainder=r.remainder, net=r.net))
    values = {r.anchor:r.net for r in rounds}
    closed = closed_stats([r.net for r in rounds if not r.remainder])
    net = D(book['settled_net'])
    check(len(values) == len(rows) and closed['closed_net'] + sum(r.net for r in rounds if r.remainder) == net,
          'NET')
    moves = quarters.changes(book['daily'],net)
    stats = dict(net=net, ret=net*100/audit.INITIAL, ending=book['ending_lots'], pending=book['pending_orders'],
                 floating=sum((r.floating for r in rounds),ZERO), attempts=len(book['attempts']),
                 rounds=len(rows), statuses=Counter(r['status'] for r in book['attempts']),
                 positive=sum(x > 0 for x in moves), quarters=moves,
                 ex_best=net-max([ZERO,*values.values()]),
                 longs=sum((r.net for r in rounds if r.anchor[1]=='LONG'),ZERO),
                 shorts=sum((r.net for r in rounds if r.anchor[1]=='SHORT'),ZERO), **closed, **costs)
    return stats, values, rows


def analyze(pin):
    check(pin == archive.ARCHIVE, 'ARCHIVE_ONLY')
    archive.protocol()
    run = audit.read(ROOT,pin)
    gate = audit.read(ROOT/'trend',run['trend'])
    check(run['protocol'] == gate['protocol'] == archive.PLAN and gate['policy'] == trend.POLICY
          and set(run['accounts']) == set(VERSIONS)
          and all(set(a) == set(TICKS) for a in run['accounts'].values())
          and run['baseline'] == {str(k):v for k,v in reference.PINS.items()}
          and run['market'] == gate['market'] and run['version'] == archive.VERSION, 'PLAN_OR_CONTROL')
    books = {(v,t):audit.read(ROOT/'accounts',run['accounts'][v][t]) for v in VERSIONS for t in TICKS}
    check(len({b['run_id'] for b in books.values()}) == 10, 'RUN_COLLISION')
    wanted = expected_requests(gate['rows'],books['V0','1'])
    terms = audit._market(books.values())
    scores, details, panels = {}, {}, {}
    for (v,t), book in books.items():
        check(book['entry_gate'] == run['trend'] and book['candidate_version'] == v
              and book['candidate_protocol'] == archive.PLAN and book['baseline'] == run['baseline'][t]
              and book['run_id'] == run['execution'][v][t]['run'], 'IDENTITY')
        if v == 'V0':
            metadata = ('candidate_protocol','candidate_version','entry_gate','baseline')
            check(reference.digest({k:r for k,r in book.items() if k not in metadata}) == book['baseline'],
                  'CONTROL_DRIFT')
        check_account(book,books['V0',t],run['restoration'][v][t],wanted[v],t)
        verify_stream(v,gate['rows'],books['V0',t],book,run['execution'][v][t])
        check(book['signal_decisions'] == books[v,'1']['signal_decisions'], 'COST_CHANGED_SIGNALS')
        stats,panel,rows = summarize(book,terms)
        panels[v,t] = panel
        stats['account'] = run['accounts'][v][t]
        stats['difference'] = bridge.compare(panels['V0',t],panel)['differing']
        stats['daily'] = [D(d['equity'])-audit.INITIAL for d in book['daily']]
        scores.setdefault(v,{})[t] = stats
        details[v,t] = rows
    friction_report = {v:friction(panels[v,'1'],panels[v,'2'],[books[v,t] for t in TICKS]) for v in VERSIONS}
    marginal = {t:bridge.compare(panels['V2',t],panels['V4',t]) for t in TICKS}
    return dict(run=pin, source='ARCHIVED_SUBING_RESEARCH_ACCOUNT', backtest_center_run=False,
                results=scores, days=[d['day'] for d in books['V0','1']['daily']],
                friction=friction_report, box_vs_confirmed=marginal), details


def number(value, digits=2):
    return '—' if value is None else f'{value:,.{digits}f}'


def table(headings, rows):
    head = ''.join(f'<th>{escape(k)}</th>' for k in headings)
    body = ''.join('<tr>'+''.join(f'<td>{escape(str(v))}</td>' for v in row)+'</tr>' for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


COLORS = ('#59657b','#956128','#055cc7','#843dac','#00806e')


def curve(scores, days):
    low = min(0, *(min(s['daily']) for s in scores.values()))
    high = max(0, *(max(s['daily']) for s in scores.values()))
    span = high-low or D(1)

    def x(i):
        return 80+960*i/(len(days)-1)

    def y(v):
        return 20+226*float((high-v)/span)

    parts = ['<svg viewBox="0 0 1080 282" role="img" aria-label="按日结算的累计净盈亏，单位元">']
    for v in (high, low, ZERO):
        parts.append(f'<path d="M80 {y(v)}H1040" stroke="#cad3db"/>'
                     f'<text x="72" y="{y(v)+4}" text-anchor="end">{number(v,0)}</text>')
    for i, day in enumerate(days):
        if i == 0 or i == len(days)-1 or days[i-1][:4] != day[:4]:
            parts.append(f'<text x="{x(i)}" y="270" text-anchor="middle">{day[:7]}</text>')
    for color, (v, s) in zip(COLORS, scores.items(), strict=True):
        pts = ' '.join(f'{x(i):.1f},{y(e):.1f}' for i,e in enumerate(s['daily']))
        parts.append(f'<polyline points="{pts}" stroke="{color}" fill="none" stroke-width="1.9">'
                     f'<title>{v} {NAMES[v]}</title></polyline>')
    legend = ''.join(f'<b style="color:{c}">━ {v} {NAMES[v]}</b> ' for c,v in zip(COLORS,scores,strict=True))
    return ''.join(parts)+'</svg><div class="legend">'+legend+'</div>'


def local(at):
    return AT(at).astimezone(LOCAL).strftime('%Y-%m-%d %H:%M') if at else '期末持有'


def section(result, details, tick):
    scores = {v:result['results'][v][tick] for v in VERSIONS}
    label = '一跳主基准' if tick == '1' else '两跳压力测试'
    out = [f'<section id="t{tick}"><h2>{label}　 /　 累计净盈亏 · 元</h2>', curve(scores,result['days']),
           '<h2>账户表现</h2>']
    out.append(table('方案 申请 开仓轮 已平 胜率 净额 收益率 分钟最大回撤 盈利季度 去掉最佳轮'.split(),
                     ((v+' '+NAMES[v],s['attempts'],s['rounds'],s['closed'],number(s['win_rate'],1)+'%',
                       number(s['net']),number(s['ret'])+'%',number(s['drawdown']),str(s['positive'])+'/13',
                       number(s['ex_best'])) for v,s in scores.items())))
    out.append('<p>胜率只计全平轮。去掉最佳轮仅扣除该轮贡献，不重排交易。回撤按分钟估值，曲线按日结算。</p>')
    out.append(table('版本 手续费 滑点折价 盈利因子 已平单轮均值 多单净额 空单净额 期末手数 期末浮盈亏 待单'.split(),
                     ((v,number(s['fees']),number(s['traded_slippage']),number(s['factor'],3),number(s['mean']),
                       number(s['longs']),number(s['shorts']),s['ending'],number(s['floating']),s['pending'])
                      for v,s in scores.items())))
    out.append('<p>滑点折价已经反映在成交中。盈利因子为已平轮净盈利之和除以净亏损绝对值之和。净额含期末余仓结算估值。</p>')
    out.append('<h2>净额改善来自哪里？</h2><p>以 V0 为参照，正数表示贡献。按各自已发生的模拟成交还原分钟收盘参考价，'
               '价格项包含成交集合、持仓路径和期末估值差异。仅作账面分解，不代表去掉交易成本后的重新撮合结果。</p>')
    control = scores['V0']
    def attribute(s):
        net = s['net']-control['net']
        fee = control['fees']-s['fees']
        slip = control['traded_slippage']-s['traded_slippage']
        return map(number, (net-fee-slip,fee,slip,net))
    out.append(table(['版本','参考价格与交易路径','节省手续费','减少滑点折价','合计净差'],
                     ((v,*attribute(s)) for v,s in scores.items() if v != 'V0')))
    out.append('<h2>相对 V0 的变化</h2><p>按同实月、方向和信号时间配对。只在基线成交的轮次取其净额的相反数，只在新账成交的取实际净额。各列为笔数和净贡献，不推算未成交收益。</p>')
    out.append(table(['版本','仅基线成交','仅新账成交','共同成交且净额变化','合计净差'],
                     ((v,*(f"{s['difference'][g]['n']} 笔 / {number(s['difference'][g]['net_delta'])}"
                           for g in ('REMOVED','ADDED','SHARED')),number(s['net']-scores['V0']['net']))
                      for v,s in scores.items() if v != 'V0')))
    out.append('<h2>60 分钟箱体过滤的实际影响 · V4 对比 V2</h2>')
    out.append(table(['实月','信号时间','方向','V2 净额','V4 净额','差额'],
                     ((r['identity'][0],local(r['identity'][2]),'多' if r['identity'][1]=='LONG' else '空',
                       number(r['baseline']),number(r['vote']),number(r['delta']))
                      for r in result['box_vs_confirmed'][tick]['records'])))
    out.append('<h2>滑点改变后，哪些开仓发生变化？</h2><p>两跳减一跳。仅一跳成交栏取原净额的相反数，'
               '仅两跳成交栏保留该账净额。成交集合和持仓路径同时变化，不能把全部差额视为多付的滑点。</p>')
    out.append(table(['版本','共同开仓轮','共同开仓净差','仅一跳成交贡献','仅两跳成交贡献','合计净差'],
                     ((v,f['shared'],number(f['common_change']),
                       number(-sum(r['net'] for r in f['only_one'])),number(sum(r['net'] for r in f['only_two'])),
                       number(result['results'][v]['2']['net']-result['results'][v]['1']['net']))
                      for v,f in result['friction'].items())))
    out.append('<p>下表只看一跳开仓、两跳因报价越出分钟高低价范围而被拒的信号。净额取一跳实际模拟结果，'
               '不能推断当时买一卖一的成交情况。</p>')
    out.append(table(['版本','报价越界失去的轮数','对应一跳净额'],
                     ((v,len(lost),number(sum(r['net'] for r in lost)))
                      for v,f in result['friction'].items()
                      for lost in [[r for r in f['only_one'] if r['reason']=='SLIPPAGE_OUTSIDE_BAR']])))
    out.append('<h2>季度结算增量 · 元</h2>')
    out.append(table(['季度',*VERSIONS],((f'{2023+i//4} Q{i%4+1}',
                 *(number(s['quarters'][i]) for s in scores.values())) for i in range(13))))
    out.append('<h2>逐笔明细 · 北京时间</h2>')
    for v,s in scores.items():
        out.append(f'<details><summary>{v} {NAMES[v]}　{s["rounds"]} 轮</summary>'
                   f'<p><a href="accounts/{s["account"]}.json">查看账户原件</a></p>')
        out.append(table('实月 方向 信号时间 开仓成交 开仓价 手数 退出成交数 清仓成交 余仓 净额'.split(),
                         ((r['contract'],'多' if r['side']=='LONG' else '空',local(r['at']),local(r['entry']),
                           number(D(r['price']),1),r['qty'],r['exits'],local(r['exit']),r['remainder'],
                           number(r['net'])) for r in details[v,tick])))
        out.append('</details>')
    return ''.join(out)+'</section>'


def render(result, details):
    body = ''.join(section(result,details,t) for t in TICKS)
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>焦煤 · 趋势过滤历史研究档案</title>
<style>
body{max-width:1150px;margin:0 auto;padding:32px 3%;background:#f5f7fa;color:#172a40;font:15px/1.6 system-ui;
font-variant-numeric:tabular-nums}h1{font-size:clamp(24px,4vw,35px);margin:.25em 0}
h2{font-size:18px;margin:28px 0 9px}p{color:#54657a;font-size:14px}small,a{color:#185890}
.scroll,svg{background:white;overflow:auto;border-radius:9px}svg{width:100%;margin-top:4px}
text{font:13px system-ui;fill:#47566c}.legend{display:flex;flex-wrap:wrap;gap:16px;font-size:13px}
table{border-collapse:collapse;width:100%;white-space:nowrap;text-align:right;font-size:14px}
th,td{padding:9px 12px;border-bottom:1px solid #e6ebf0}th{background:#e5edf6}tr:hover{background:#eff6ff}
th:first-child,td:first-child{text-align:left;font-weight:600}details{margin:10px 0}summary,label{cursor:pointer}
summary{background:#fff;border-radius:6px;padding:10px}input{position:absolute;opacity:0}
label{display:inline-block;padding:9px 17px;border:1px solid #cad3db;border-radius:8px;margin:5px 5px 0 0}
input:checked+label{background:#154974;color:white}input:focus-visible+label{outline:3px solid #228ae8}
section{display:none}#one:checked~#t1,#two:checked~#t2{display:block}@media print{section{display:block}label{display:none}}
</style><body><small>归一量化　 /　 苏冰 Candidate　 /　 焦煤 JM 15m</small>
<h1>焦煤趋势过滤 · 历史研究档案</h1>
<p><strong>仅供核查旧账。以下结果来自苏冰独立研究账户，未通过回测中心撮合，不纳入回测中心绩效比较。</strong></p>
<p>2023-01-03 — 2026-03-31　 ·　 783 个交易日　 ·　 每账初始权益 100 万元　 ·　 10 个实月</p>
<p>V0 为第 89 批中位数候选。V1、V2 要求 30 或 60 分钟至少一个支持且另一个不反对，分别使用原始角度和确认趋势。
V3 在 V2 基础上要求 60 分钟支持，V4 在 V2 基础上排除 60 分钟有效箱内信号。</p>
<p>旧账按下一可执行分钟收盘加减滑点，报价超出该分钟高低区间会被拒绝。未模拟对手价盘口。</p>
<input id="one" type="radio" name="cost" checked><label for="one">一跳 · 主基准</label>
<input id="two" type="radio" name="cost"><label for="two">两跳 · 压力测试</label>""" + body + '</body></html>'


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('pin', help='Sealed replay summary SHA-256')
    result, details = analyze(parser.parse_args().pin)
    path = reference.store(ROOT/'analysis',result)
    (ROOT/'index.html').write_text(render(result,details),encoding='utf-8')
    print(path)
