"""Local review of reconciled rounds. Never opens a blind-review input."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from html import escape

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_comparison36 as first
from scripts.research import subing_joint_audit37 as second
from scripts.research import subing_window37 as window

AUDIT = '55fccaf3fd5e2918218d570e6819561812926c7a01edf88d11f0b4383354515d'
NAMES = {'base': '半倍参照', 'candidate': '候选一 · 一倍', 'aligned': '候选二 · 双上级同向'}
COLORS = ('#185b9d', '#af5210', '#147763')
ACTIONS = {'OPEN': '开', 'REDUCE': '减', 'CLEAR': '平'}
LOCAL = timezone(timedelta(hours=8))
CASH = D(1000000)


def stamp(value):
    return datetime.fromisoformat(value).astimezone(LOCAL).strftime('%m-%d %H:%M')


def checked(batch, folder, digest):
    root = window.OUTPUT.parent / f'subing-original-evidence-{batch}'
    return first._checked(root / folder / (digest + '.json'), digest)


def curve(accounts):
    days = [r['day'] for r in accounts['base']['days']]
    values = [D(d['close_equity']) - CASH for a in accounts.values() for d in a['days']]
    low, high = min(*values, D(0)), max(*values, D(0))
    y = lambda v: 18 + 156 * (high - v) / max(D(1), high-low)
    x = lambda i: 86 + 805 * D(i) / (len(days)-1)
    chart = ['<svg viewBox="0 0 914 214" role="img" aria-label="每日末分钟权益相对期初的变化，单位元">']
    for v in sorted({low, high, D(0), (high+low)/2}):
        height = y(v)
        chart.append(f'<path d="M86 {height:.1f}H891" stroke="#d4dee5" stroke-dasharray="4 3"/>')
        if not v or abs(height-y(D(0))) > 15:
            chart.append(f'<text y="{height+4:.1f}" x="75" text-anchor="end">{v:,.0f}</text>')
    for i in (0, len(days)//2, len(days)-1):
        chart.append(f'<text y="201" x="{x(i):.1f}" text-anchor="middle">{days[i][5:]}</text>')
    for (key, name), color in zip(NAMES.items(), COLORS, strict=True):
        rows = accounts[key]['days']
        if [r['day'] for r in rows] != days:
            raise ValueError('REVIEW37_DAY_SCOPE')
        points, marks = [], []
        for i, row in enumerate(rows):
            amount = D(row['close_equity']) - CASH
            pos, height = x(i), y(amount)
            points.append(f'{pos:.1f},{height:.1f}')
            marks.append(f'<circle cx="{pos:.1f}" cy="{height:.1f}" r="3"><title>{name} · '
                         f'{days[i]} · {amount:,.3f} 元</title></circle>')
        chart.append(f'<g class="{key}" fill="{color}"><polyline fill="none" stroke="{color}" '
                     f'stroke-width="2.4" points="{" ".join(points)}"/>{"".join(marks)}</g>')
    return ''.join(chart) + '</svg>'


def rounds(run, verified):
    legs = {leg['fill_id']: leg for leg in verified['legs']}
    requests = {c['request_id']: c for c in run['candidates'] if 'request_id' in c}
    items = []
    for row in verified['rounds']:
        signal = requests[row['round_id']]
        direction = {'SHORT': '空', 'LONG': '多'}[row['side']]
        fills = [legs.pop(f) for f in row['fill_ids']]
        steps = [f"{stamp(leg['at'])}　{ACTIONS[leg['action']]} {leg['size']} 手 × {D(leg['price']):,.1f}"
                 for leg in fills]
        items.append(f"<tr><td>{stamp(signal['at'])}　{direction}</td><td>{'<br>'.join(steps)}</td>"
                     f"<td>{D(row['fees']):,.3f}</td><td>{D(row['net']):+,.3f}</td></tr>")
    if legs or sum(D(r['net']) for r in verified['rounds']) != D(verified['final_equity']) - CASH:
        raise ValueError('REVIEW37_ROUND_SCOPE')
    return ('<div class="scroll"><table><thead><tr><th>信号 · 北京时间</th><th>模拟成交 · 手数与价格</th>'
            '<th>手续费</th><th>整笔净额</th></tr></thead><tbody>' + ''.join(items) + '</tbody></table></div>')


def panel(batch, name, source, audit, note):
    accounts = checked(batch, 'joint', source)['accounts']
    evidence = checked(batch, 'audit', audit)
    if evidence['input_sha256'] != source:
        raise ValueError('REVIEW37_INPUT')
    verified = evidence['accounts']
    days = verified['base']['days']
    parts = [f'<section><p>{name}　·　{len(days)} 个交易日</p><h2>{days[0]["day"]} 至 {days[-1]["day"]}</h2>',
             '<p>日末分钟权益相对期初的变化，单位元。点击色标可隐藏曲线。</p>']
    for (key, label), color in zip(NAMES.items(), COLORS, strict=True):
        parts.append(f'<label style="color:{color}"><input type="checkbox" class="show-{key}" checked '
                     f'style="accent-color:{color}">{label}</label>')
    parts.append(curve(verified))
    for (key, label), color in zip(NAMES.items(), COLORS, strict=True):
        book, proof = accounts[key], verified[key]
        if (not proof['reconciled'] or proof['input_sha256'] != payload_hash(book)
                or D(book['summary']['initial_equity']) != CASH):
            raise ValueError('REVIEW37_RECONCILIATION')
        wins = sum(D(r['net']) > 0 for r in proof['rounds'])
        parts.append(f'<details><summary style="color:{color}">{label}　'
                     f'{len(proof["rounds"])} 轮，{wins} 盈利　净额 {D(proof["final_equity"])-CASH:,.3f}　'
                     f'最大分钟回撤 {D(proof["max_drawdown"]):,.3f}</summary>'
                     f'{rounds(book, proof)}</details>')
    parts.append(f'<p class="note">{escape(note)}</p><a href="../subing-original-evidence-{batch}/audit/{audit}.json">'
                 '查看逐日对账原件</a></section>')
    return ''.join(parts)


def render():
    one = panel(36, '开发窗一', first.JOINT, first.AUDIT,
                '三组 22 轮中，18 轮由主管 EMA21 越线全清，其中 17 轮亏损。同一信号可能出现在多组。')
    two = panel(37, '开发窗二', second.JOINT, AUDIT,
                '候选二六次实际开仓均为空单。三组共同的 3 月 16 日开多申请因滑点越界未成交。')
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>苏冰 · JM2605 两段开发回放</title><style>
*{box-sizing:border-box}body{font:16px/1.6 system-ui,sans-serif;background:#f0f4f6;color:#17304a;margin:auto;padding:24px;max-width:1060px;font-variant-numeric:tabular-nums}
h1,h2,p{margin:4px 0 14px}section{margin:24px 0;background:white;padding:clamp(14px,3vw,34px);border-radius:18px}
p,a{color:#466079}label{font-weight:650;white-space:nowrap;margin-right:16px}label,summary,input{cursor:pointer}
svg{display:block;width:100%;min-width:0;margin:16px auto}text{font-size:14px;fill:#466079}
section:has(.show-base:not(:checked)) .base,section:has(.show-aligned:not(:checked)) .aligned,section:has(.show-candidate:not(:checked)) .candidate{display:none}
details{border-top:1px solid #d6e1e9;padding:14px 0}summary{font-weight:650}.scroll{overflow:auto}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px}th,td{padding:10px;text-align:right;border-bottom:1px solid #dde5eb}td:nth-child(-n+2),th:nth-child(-n+2){text-align:left}
.note{padding:14px;background:#eef5f6;border-left:3px solid #147763;margin:14px 0}
@media(max-width:600px){body{padding:12px;font-size:14px}h1{font-size:24px}h2{font-size:18px}label{display:block}
svg{overflow:visible}text{font-size:25px}text[text-anchor=end]{transform:translateX(4px)}
text[text-anchor=middle]{transform:translateY(9px)}
thead{display:none}tbody,tr,table{display:block}tr{padding:10px 0;border-bottom:1px solid #dde5eb}
td,td:nth-child(n){display:block;text-align:left;padding:2px 0;border:0;font-size:13px}
td:first-child{font-weight:700}td:first-child::before{content:"信号　"}
td:nth-child(3)::before{content:"手续费　"}td:last-child::before{content:"整笔净额　"}td:last-child{font-weight:700}}
</style><main><p>苏冰研究　/　JM2605　/　15 分钟</p><h1>两段回放都亏损，双周期过滤的效果并不稳定</h1>
<p>各组每段独立从 100 万元开始，多空共用账户。已计手续费和一跳不利滑点。点击策略名称可展开整笔成交，时间均为北京时间。两段均为开发数据，不能合并为持续账户或视为样本外表现。</p>''' + one + two + '''
<p>半倍参照采用历史交点归一距离中位数的一半。候选一放宽到一倍。候选二另要求在先 30 分钟和 60 分钟 EMA21 斜率同向。原版复刻完成度与回测盈亏分开评价。</p>
<p>空头部分前高破位的处理仍缺证。相关轮次按已实现分支回放，不能当作原版的确定行为。</p></main></html>'''


if __name__ == '__main__':
    path = window.OUTPUT / 'jm2605.html'
    data = render().encode()
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(data)
    if path.read_bytes() != data:
        raise ValueError('REVIEW37_OUTPUT_DRIFT')
    print(path)
