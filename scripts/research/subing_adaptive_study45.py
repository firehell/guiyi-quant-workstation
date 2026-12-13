"""Read-only comparison of sealed development paths, grouped by the original decision."""
from datetime import datetime
from decimal import Decimal as D
from html import escape
from zoneinfo import ZoneInfo

from scripts.research import subing_adaptive_cost46 as cost
from scripts.research import subing_adaptive_evaluation as audit
from scripts.research import subing_adaptive_walk46 as walk
from scripts.research import subing_adaptive_price43 as price

COST = 'f9edcd018a7f0a45e5e7cd34891e63c752c99d5d5fa9083d40d7fb05bb8356e6'
EVENTS = 'aca5015b15d191755f8869b55ccb4c1dca27fefda391f193468ca6597bb96a10'
SENSITIVITY = 'b54cda82b24b3fc1b029a8365478bbf5dda177420ec37210539e868083046466'
PRICE = 'c23d05a7816ddde321754e9f0bf8da401199d6c297d507d0bc4dc80a2a5042bb'
INTERSECTION = '5d675d7769e984e2ab978d157ea9c87ca3d5888768255037bb40d4d417d16a1e'
OUT = audit.ROOT / 'output/subing-adaptive-45'
DATES = {'36':'2025-12-05 至 2026-02-05', '37':'2026-02-06 至 03-16', '40':'2026-03-17 至 04-10'}
NAMES = {'timed':'时钟参照', 'relative04':'04 相对近零', 'trend05':'05 上级方向'}
COST_NAMES = {'base':'原费率 · 1 跳', 'medium':'1.5 倍费 · 2 跳', 'high':'2 倍费 · 3 跳'}


def paths(item):
    run = item['run']
    check = audit.evaluate(run, item['proof'])
    if audit.payload_hash(check) != audit.payload_hash(item['metrics']) or check['terminal_quantity']:
        raise ValueError('STUDY45_RECONCILIATION')
    signals = {run['run_id']+(':GIVEN:' if x['side']=='LONG' else ':SIGNAL:')+x['at']: x
               for x in run['candidates']}
    rounds = {}
    for row in item['proof']['rounds']:
        signal = signals[row['round_id']]
        if signal['side'] != row['side'] or row['contract'] != 'JM2605':
            raise ValueError('STUDY45_SIDE')
        key = (row['contract'], signal['source'], signal['at'], row['side'])
        if key in rounds:
            raise ValueError('STUDY45_DUPLICATE')
        rounds[key] = D(row['net'])
    if sum(rounds.values()) != check['settlement_net']:
        raise ValueError('STUDY45_RESIDUAL')
    return check, rounds


def attribution(before, after):
    common = before.keys() & after.keys()
    missed = before.keys() - common
    added = after.keys() - common
    parts = (sum((after[k]-before[k] for k in common),D(0)),
             -sum((before[k] for k in missed),D(0)), sum((after[k] for k in added),D(0)))
    if sum(parts) != sum(after.values()) - sum(before.values()):
        raise ValueError('STUDY45_BRIDGE')
    return dict(shared=len(common), missed=len(missed), added=len(added), common_change=parts[0],
                dropped_change=parts[1], added_change=parts[2], total=sum(parts))


def review():
    cost._check_plan()
    walk.check()
    q = cost.evidence._checked(audit.ROOT, 'output/subing-adaptive-46/cost/'+COST+'.json', COST)
    events = walk.archive.load('walk46', EVENTS)
    sensitivity = walk.archive.load('walk46', SENSITIVITY)
    candidate = walk.archive.load('price43', PRICE)
    subset = cost.evidence._checked(audit.ROOT, 'output/subing-adaptive-45/intersection/'+INTERSECTION+'.json', INTERSECTION)
    if subset['cost_sha256'] != COST or subset['learning_sha256'] != cost.LEARNING or subset['independent_score'] is not None:
        raise ValueError('STUDY45_INTERSECTION')
    if (q['plan'] != cost.PLAN or not q['development_only'] or q['learning_sha256'] != cost.LEARNING
            or set(q['windows']) != set(DATES) or candidate['protocol'] != price.PLAN
            or any(x['tape'] != walk.TAPE or x['protocol'] != walk.PLAN for x in (events,sensitivity))
            or 'exploratory_sensitivity' not in sensitivity or 'exploratory_sensitivity' in events):
        raise ValueError('STUDY45_PROTOCOL')
    windows = {}
    for batch in DATES:
        profiles = q['windows'][batch]
        rows = {}
        for tier, (fees,ticks) in cost.PROFILES.items():
            scenarios = profiles[tier]['policies']
            if (set(scenarios) != set(NAMES) or profiles[tier]['profile_id'] != cost._profile_identity(fees,ticks)
                    or profiles[tier]['original_minute_sha256'] != profiles['base']['original_minute_sha256']):
                raise ValueError('STUDY45_PROFILE')
            rows[tier] = {}
            for name in NAMES:
                m, rounds = paths(scenarios[name])
                if tier == 'base' and not scenarios[name]['identical_to_archived_base']:
                    raise ValueError('STUDY45_BASE')
                base = rows['base'].get(name)
                if base:
                    cost._comparison(profiles['base']['policies'][name], scenarios[name])
                reference = rows[tier].get('timed')
                if reference:
                    audit.paired(reference['metrics'],m)
                rows[tier][name] = dict(metrics=m, rounds=rounds, rejected=len(scenarios[name]['rejections']),
                    cost_effect=attribution(base['rounds'],rounds) if base else None,
                    rule_effect=attribution(reference['rounds'],rounds) if reference else None)
            paired = subset['windows'][batch]['profiles'][tier]
            item = paired['candidate']
            control = rows[tier]['timed']
            if (paired['reference_sha256'] != control['metrics']['account_sha256']
                    or paired['derived_input_sha256'] != profiles[tier]['derived_minute_sha256']
                    or paired['original_input_sha256'] != profiles[tier]['original_minute_sha256']):
                raise ValueError('STUDY45_SUBSET_SOURCE')
            m, rounds = paths(item)
            audit.paired(control['metrics'],m)
            rows[tier]['intersection'] = dict(metrics=m, rounds=rounds, rejected=len(item['rejections']),
                rule_effect=attribution(control['rounds'],rounds))
        extra = candidate['windows'][batch]
        m = audit.evaluate(extra['run'], extra['proof'])
        if audit.payload_hash(m) != audit.payload_hash(extra['metrics']):
            raise ValueError('STUDY45_MARK')
        windows[batch] = dict(profiles=rows, price=m)
    return windows, events, sensitivity


def money(value):
    return format(value, ',.2f')


def breakdown(parts):
    return ' · '.join(f'{label} {parts[k]} 笔 {money(parts[amount])} 元' for label,k,amount in [
        ('共有','shared','common_change'),('不再成交','missed','dropped_change'),('新增','added','added_change')])


def table(headers, rows):
    head = ''.join('<th>'+escape(x)+'</th>' for x in headers)
    body = ''.join('<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)
    return '<div class="scroll"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div>'


def block(batch, data):
    profiles = data['profiles']
    html = f'<section><h2>交易日　{DATES[batch]}</h2><p>每组独立从 100 万元开始，金额单位为元。最大回撤按完成分钟权益计算。</p>'
    rows = []
    for tier, label in COST_NAMES.items():
        for name, title in {**NAMES,'intersection':'交集 · 事后探索'}.items():
            record = profiles[tier][name]
            m = record['metrics']
            rows.append([label,title,m['entries'],record['rejected'],money(m['fees']),money(m['settlement_net']),
                         money(m['max_minute_drawdown']),money(m['closed']['without_winners']['total'])])
    html += table(['成本','规则','开仓','拒绝','费用','日结净额','最大回撤','去赢家净额'], rows)
    html += '<p>去赢家净额只看已闭合交易，移除最强的一笔赢家，若无赢家就保留原数。成交价已经包含滑点。</p>'
    html += '<h3>哪些交易改变了结果</h3>'
    html += '<p>原成本下，04 相对参照的净额变化<br>'+breakdown(profiles['base']['relative04']['rule_effect'])+'</p>'
    html += '<p>参照从原成本升到最高档的净额变化<br>'+breakdown(profiles['high']['timed']['cost_effect'])+'</p>'
    m = data['price']
    html += '<h3>05B 单独改变空头价格观察时点</h3>'+table(['闭合交易净额','已实现扣费','期末余仓（手）','末分钟浮盈亏','末分钟净额','日结净额'],
        [[money(m['closed']['total']),money(m['realized_net']),m['terminal_quantity'],money(m['remaining_mark']),
          money(m['net']),money(m['settlement_net'])]])
    html += '<details><summary>逐笔核查原成本下的参照、04 与交集</summary>'
    subset = profiles['base']['intersection']['rounds']
    original, alternative = (profiles['base'][k]['rounds'] for k in ('timed','relative04'))
    rows = []
    for key in sorted(original.keys() | alternative.keys() | subset.keys(),key=lambda k:k[2]):
        at = datetime.fromisoformat(key[2]).astimezone(ZoneInfo('Asia/Shanghai'))
        rows.append([at.strftime('%Y-%m-%d %H:%M'), '多' if key[3]=='LONG' else '空',
                     money(original[key]) if key in original else '—',money(alternative[key]) if key in alternative else '—',
                     money(subset[key]) if key in subset else '—'])
    html += table(['信号时间（北京）','方向','参照净额','04 净额','交集净额'],rows)
    return html+'</details></section>'


def render(windows, events, sensitivity):
    html = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>苏冰研究 · 焦煤 15 分钟</title><link rel="icon" href="data:,">
<style>body{background:#f3f5f4;color:#162f3a;margin:auto;padding:24px;max-width:1030px;font:16px/1.65 system-ui}
h1,h2,h3{line-height:1.4}h1{font-size:30px}h2{font-size:22px}section{background:white;padding:20px 26px;border-radius:12px;margin:18px 0}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{padding:8px 12px;border-bottom:1px solid #dae2e3;text-align:right}td:first-child,th:first-child{text-align:left}
th{background:#edf4f2}tr:hover{background:#faf7e8}a,summary,b{color:#006957}summary{cursor:pointer}p{color:#405666}
@media(max-width:600px){body{padding:10px}section{padding:14px}}@media print{details{display:block}section{break-inside:avoid}}</style>
<body><b>归一量化　/　苏冰 Adaptive　/　离线研究</b>
<h1>相对近零减少了两段亏损，第三段少赚</h1>
<p>JM2605 · 15 分钟 · 各窗口独立重放。04 可以继续研究，暂未达到替换参照的证据要求。05 未改变实际成交。</p>
<p>看过逐笔结果后追加的交集试验只保留参照准入且 04 明确判近的机会。被过滤的 11 次均为 04 无法判断。前两窗亏损收窄，第三窗不变。该变化可能来自减少交易，不能据此断定判别更准。</p>
<section><h2>第三窗的盈利来自哪里</h2>
<p>3 月 30 日的空单在原成本下净赚 19,983.90 元。提高到每腿 3 跳后，11:01 的卖出报价为 1209.5，低于实月当分钟最低价 1210，按既有撮合规则拒绝开仓。参照账户失去了这笔交易，第三窗净额转负。</p>
<p>三个开发窗都少于 30 笔闭合交易和 60 个交易日。仓位、成本和结算均为历史模拟。不同档次实际成交不同，不能从费用变化直接推算账户结果。部分持空日缺独立结算保证金。</p></section>"""
    html += ''.join(block(b, windows[b]) for b in DATES)
    html += '<section><h2>近零判断在更多实月上的表现</h2><p>按交叉后的第 8 根收盘判断方向。各列为同向次数 / 判为近零的次数。两组选择的交叉不同。没有开平仓和费用，不能按交易胜率解释。</p>'
    def rate(group):
        n = group['n']
        return f"{group['moves']['8'].get('WITH',0)} / {n}" if n else '无可用样本'
    rows = []
    for fold in events['folds']:
        if 'counts' not in fold:
            continue
        c = fold['counts']
        rows.append([fold['first']+' 至 '+fold['through'], c['raw'], c['kept'], rate(c['base']['NEAR']),
                     rate(c['relative04']['NEAR'])])
    for label, record in [('合计',events),('仅以转主力后的交叉建立背景',sensitivity)]:
        c = record['counts']
        rows.append([label,c['raw'],c['kept'],rate(c['base']['NEAR']),rate(c['relative04']['NEAR'])])
    html += table(['测试期','交叉','去重后','半倍参照','04 相对近零'],rows)
    html += '<p>第十折含未答盲验窗口，整折未读。交易账户滚动验证尚未完成，2027 年第一季度前向窗口继续保留。</p></section>'
    return html+'<p>独立人工复刻、开发账户、事件方向分开评价。未晋升策略或改变运行账户。</p></body></html>'


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    body = render(*review())
    path = OUT / ('study-'+audit.sha256(body.encode()).hexdigest()[:16]+'.html')
    if not path.exists():
        with path.open('x', encoding='utf-8') as source:
            source.write(body)
    if path.read_text(encoding='utf-8') != body:
        raise ValueError('STUDY45_REPORT')
    print(path)
