"""Read the fixed account receipts and compare complete rounds by their original signal."""
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
from html import escape
import json
from zoneinfo import ZoneInfo

from scripts.research import subing_adaptive_account47 as replay
from scripts.research.subing_adaptive_study45 import table

INDEX = {'2023': '9d9170ce8261cc74c1b43f7f9cc4d2b86a14c7c8ff8894c6647ec197523924db',
         '2024q1': 'e00128b3f45b7a1b776ba32d3d8cdb5ca394a69d196bd02519182a71118af7e2'}
LANES = dict(timed='半倍参照', relative04='相对近零 04', budget44='信号预算', budget48='成交再核预算')
WINDOWS = {'2023': '2023 年', '2024q1': '2024 年一季度'}
COST = dict(base='原费率 · 1 跳', medium='1.5 倍 · 2 跳', high='2 倍 · 3 跳')
OUTPUT = replay.inputs.ROOT / 'output/subing-adaptive-48/attribution'


def read(folder, digest):
    replay.check(len(digest) == 64 and not set(digest)-set('0123456789abcdef'), 'REPORT_ID')
    content = (folder / (digest+'.json')).read_bytes()
    replay.check(sha256(content).hexdigest() == digest, 'REPORT_HASH')
    return json.loads(content)


def rounds(report):
    replay.check(not report['ending_lots'] and not report['pending_orders'], 'INCOMPLETE_ACCOUNT')
    fills = {f['fill_id']: f for f in report['fills']}
    requests = {r['request_id']: r for r in report['attempts'] if r.get('request_id')}
    matched = {}
    for r in report['closed']:
        legs = [fills.pop(fid) for fid in r['legs']]
        open_leg = legs[0]
        signal = requests[open_leg['decision_id']]
        key = (signal['contract'], signal['side'], signal['at'])
        replay.check(key not in matched and key[:2] == (r['contract'], r['side']) and
                     open_leg['action'] == 'OPEN' and open_leg['fill_at'] == r['entry'] and
                     datetime.fromisoformat(signal['known_at']) < datetime.fromisoformat(r['entry']) and
                     sum(D(x['gross'])-D(x['fee']) for x in legs) == D(r['net']), 'SIGNAL_FILL_ATTRIBUTION')
        matched[key] = D(r['net'])
    replay.check(not fills and sum(matched.values()) == D(report['settled_net']) ==
                 D(report['gross']) - D(report['fees']), 'NET')
    return matched


def compare(base, target):
    shared = base.keys() & target.keys()
    lost, added = base.keys()-shared, target.keys()-shared
    delta = sum((target[k]-base[k] for k in sorted(shared)), D(0))
    removed = -sum((base[k] for k in sorted(lost)), D(0))
    extra = sum((target[k] for k in sorted(added)), D(0))
    replay.check(delta+removed+extra == sum(target.values())-sum(base.values()), 'PAIR_TOTAL')
    return dict(shared=len(shared), shared_change=delta, lost=len(lost), lost_change=removed,
                added=len(added), added_change=extra, difference=delta+removed+extra)


def assemble():
    windows = {}
    runs = set()
    for name, digest in INDEX.items():
        index = read(replay.OUTPUT / 'index', digest)
        replay.check((index['window'], index['protocol']) == (name, replay.PLAN48), 'WINDOW')
        rows = {}
        for profile in COST:
            ledgers = {}
            for lane in LANES:
                source = index['results'][lane][profile]
                r = read(replay.OUTPUT, source)
                replay.check((r['window'], r['lane'], r['costs']) == (name, lane, profile) and
                             (r['terms'], r['factors']) == replay.ARCHIVES[name] and r['run_id'] not in runs,
                             'PROFILE')
                runs.add(r['run_id'])
                own = ledgers[lane] = rounds(r)
                net = D(r['settled_net'])
                last = [item['day'] for item in r['daily']]
                replay.check(last == sorted(set(last)) and len(last) == (242 if name == '2023' else 58)
                             and D(r['daily'][-1]['equity'])-1000000 == net, 'DAILY_MARKS')
                rows[lane, profile] = dict(receipt=source, signals=r['signals'], qualified=len(r['attempts']),
                    submitted=sum(a['status']=='QUEUED' for a in r['attempts']), n=len(own), net=net,
                    wins=sum(p > 0 for p in own.values()), gross=D(r['gross']), fees=D(r['fees']),
                    dd=D(r['minute_drawdown']), without_best=net-max(own.values()) if own else None,
                    comparison=compare(ledgers['timed'], own),
                    rounds=[dict(contract=k[0], side=k[1], at=k[2], net=v) for k, v in own.items()],
                    pending_evidence=sum(m['status']=='WAIT_EVIDENCE' for m in r['management']),
                    budget_veto=sum(c['reason']=='P48_FILL_RISK_EXCEEDS_BUDGET' for c in r.get('budget_checks', [])),
                    carry=sum(s['remaining'] > 0 for s in r['switches']))
        for lane in LANES:
            replay.check(len({rows[lane, c]['signals'] for c in COST}) == 1, 'COST_DEPENDENT_SIGNALS')
        replay.check(len({rows[lane, 'base']['signals'] for lane in ('timed', 'budget44', 'budget48')}) == 1,
                     'SIZING_DEPENDENT_SIGNAL')
        windows[name] = {lane: {cost: rows[lane, cost] for cost in COST} for lane in LANES}
    return windows


def cash(v):
    return '—' if v is None else f'{v:,.2f}'


def local(stamp):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M')


def render(windows):
    html = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:,">
<title>苏冰 · 焦煤多实月对照</title><style>
body{background:#f3f5f5;color:#183543;font:16px/1.65 system-ui;margin:auto;padding:22px;max-width:1080px}
section,header{border:1px solid #dce4e5;background:white;border-radius:15px;margin-bottom:18px;padding:20px 25px}
header{background:#133946;color:white}header p{color:#d0e4e9}header b{color:#9ce3cc}
h1,h2,h3{line-height:1.4}h1{font-size:29px}h2{font-size:22px}h3{font-size:18px}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{padding:9px 11px;border-bottom:1px solid #dce4e5;text-align:right}td:first-child,th:first-child{text-align:left}
th{background:#eaf4f0}tr:hover{background:#fff6da}summary,a{color:#006854;cursor:pointer}summary{padding:6px 0}
p{color:#415a64}.pair{display:flex;align-items:center;gap:10px;font-variant-numeric:tabular-nums}
.pair span{width:9em}.pair strong{min-width:7.3em;text-align:right}.track{background:#edf1f1;flex:auto}
.mark{background:#bd593c;height:13px}.pos{background:#007759}
@media(max-width:600px){body{padding:8px}section,header{padding:14px}h1{font-size:24px}.pair{font-size:13px}}
</style><body><header><b>归一量化　/　苏冰 Adaptive　/　第 47–48 批</b>
<h1>焦煤 15 分钟 · 开仓到平仓的成本检验</h1>
<p>两个开发窗口分别以 100 万元空仓开始。逐笔模拟按实月、平今平昨和单边不利滑点计算。净额、手续费及回撤单位为元。
独立盲验、正式策略与真实账户保持原状。</p></header>"""
    for name, lanes in windows.items():
        html += f'<section><h2>{WINDOWS[name]}　原成本下的净变化</h2>'
        limit = max(abs(c['base']['net']) for c in lanes.values()) or D(1)
        for lane, scenarios in lanes.items():
            value = scenarios['base']['net']
            width = 100*abs(value)/limit
            color = 'pos' if value >= 0 else ''
            html += (f'<div class="pair"><span>{LANES[lane]}</span><div class="track">'
                     f'<div class="mark {color}" style="width:{width:.3f}%"></div></div>'
                     f'<strong>{cash(value)}</strong></div>')
        html += '<p>各窗单独缩放，绿为正，棕为负。下表的回撤按已完成分钟权益最高点到随后最低点计算。</p>'
        html += table(['研究规则','可尝试','已报','平仓笔数','盈利笔数','毛额','手续费','净额','最大回撤','去掉最佳一笔'],
                      [[LANES[k], b['qualified'], b['submitted'], b['n'], b['wins'],
                        *[cash(b[t]) for t in ('gross','fees','net','dd','without_best')]]
                       for k, cases in lanes.items() for b in [cases['base']]])
        html += '<h3>同一信号配对 · 04 相对半倍参照</h3>'
        parts = lanes['relative04']['base']['comparison']
        html += table(['比较口径','笔数','对净额差的贡献'],
                      [[label, parts[n], cash(parts[v])] for label, n, v in [
                          ('共同成交','shared','shared_change'),('04 不再成交','lost','lost_change'),
                          ('04 新增','added','added_change')]] + [['合计', '—', cash(parts['difference'])]])
        html += '<p>以合约、方向、信号时间配对。差额包含持仓占用、风险暂停及之后发生的路径变化。</p>'
        html += '<h3>抬高交易成本后</h3>' + table(['规则','成本','成交闭轮','净额','最大回撤','预算拒绝'],
                  [[LANES[k], COST[c], r['n'], cash(r['net']), cash(r['dd']), r['budget_veto'] if k=='budget48' else '—']
                   for k, cases in lanes.items() for c,r in cases.items()])
        html += '<p>0 笔代表没有成交，不能用零盈亏证明规则较好。预算拒绝只计成交前复核拦下的超额订单。</p>'
        for k, cases in lanes.items():
            rows = cases['base']['rounds']
            html += f'<details><summary>{LANES[k]} · 原成本下的 {len(rows)} 笔已平交易</summary>'
            html += table(['信号完成时间（北京）','实月','方向','净额'],
                          [[local(r['at']),r['contract'],'多' if r['side']=='LONG' else '空',cash(r['net'])] for r in rows])
            html += '</details>'
        html += '<details><summary>逐笔成交、账本和日结原件</summary>'
        for k, cases in lanes.items():
            for c, r in cases.items():
                key = escape(r['receipt'])
                html += f'<p><a href="../../subing-adaptive-47/account/{key}.json">{LANES[k]} · {COST[c]}</a></p>'
        html += '</details></section>'
    return html + """<section><h2>如何理解这组结果</h2>
<p>半倍参照用同实月、同周期、严格在先 20 个交点的相对距离中位数。04 按方向和零轴侧分组，分别看价格和 ATR 尺度。
信号预算按 5,000 元筛查，成交前再核会计入当时拟成交价和保护价。实际亏损仍可因跳空、成交延迟和成本继续变化。</p>
<p>待确认的持仓动作按既有义务继续回放，不能认定已复刻人工处理。区间内开仓、历史条款首次可知时间和独立样本外评价仍有缺口。
所有结果属于历史开发研究。</p></section></body></html>"""


if __name__ == '__main__':
    results = assemble()
    path = replay.entry.store(OUTPUT, dict(index=INDEX, windows=results))
    page = path.with_suffix('.html')
    page.write_text(render(results), encoding='utf-8')
    print(page)
