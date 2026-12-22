"""Build one network-free reader from two explicitly named, sealed Backtest Center summaries."""
import argparse
from decimal import Decimal as D
from html import escape
import json
import re
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from scripts.research import subing_evolve_report as report
from scripts.research.subing_course_market import check

STAGES = {'history': (report.out, 76), 'development': (report.dev, 400)}
WINDOWS = {'history': '历史留出　2026.08.19 – 2026.12.02', 'universe': '开发前窗　2023.01.03 – 2024.03.29',
           'forward': '开发后窗　2024.07.01 – 2026.06.30'}
NAMES = dict(resonance='四项共振', rules='共同规则', near='交点远近', protect='浮盈保护',
             early='提前交接', add='回探再加仓', amount='分时成交额', price='价格比例', bounds='价量边界')
PRODUCTS = dict(ap='苹果', c='玉米', cf='棉花', cj='红枣', fg='玻璃', i='铁矿石', j='焦炭', jm='焦煤',
                lh='生猪', m='豆粕', ma='甲醇', oi='菜油', p='棕榈油', pk='花生', pp='聚丙烯', sa='纯碱',
                sr='白糖', ta='PTA', ur='尿素', v='PVC')
GATES = dict(complete='覆盖全部品种', enough='双方均满 30 轮', profitable='净额为正',
             diversified='去掉最强品种仍盈利', majority='过半品种盈利', wins='胜率提高',
             net='净额提高', breadth='盈利品种增加', drawdown='回撤中位数不升')
PIN = re.compile('[a-f0-9]{64}')


def _validate(stage, data, identity):
    spec, count = STAGES[stage]
    check(data['stage'] == stage and data['count'] == count and data['identity'] == identity, 'VIEW_IDENTITY')
    check(set(data['tables']) == set(spec.WINDOWS) and PIN.fullmatch(data['template']), 'VIEW_WINDOWS')
    history = stage == 'history'
    missing = {'pk'} if history else set()
    check(set(data.get('missing', {})) == missing and (not history or data['subset'] == report.index.SUBSET),
          'VIEW_COVERAGE')
    arms = set(spec.ARMS) | (set() if history else set(report.CONTROLS))
    ids, fresh = set(), 0
    for costs in data['tables'].values():
        check(set(costs) == {'1', '2'}, 'VIEW_COST')
        for table in costs.values():
            check(set(table) == arms, 'VIEW_ARMS')
            for arm, item in table.items():
                accounts = item['accounts']
                check(set(accounts) == set(report.PRODUCTS) - missing, 'VIEW_PRODUCTS')
                for row in accounts.values():
                    uid = row['run_id']
                    check(PIN.fullmatch(uid) and uid not in ids and all(
                        type(row[k]) is int and row[k] >= 0 for k in ('wins', 'closed', 'open_rounds', 'additions'))
                        and row['wins'] <= row['closed'], 'VIEW_RUN')
                    ids.add(uid)
                    fresh += int(arm in spec.ARMS)
                scopes = [('total', report.PRODUCTS)]
                if history:
                    scopes.append(('subset', data['subset']))
                for scope, products in scopes:
                    total = item[scope]
                    rows = [accounts[p] for p in products if p not in missing]
                    check(total['expected'] == len(products) and total['missing'] == sorted(missing)
                          and total['products'] == len(rows)
                          and all(total[k] == sum(r[k] for r in rows) for k in ('closed', 'wins', 'open_rounds'))
                          and all(D(total[k]) == sum(D(r[k]) for r in rows) for k in ('net', 'closed_net'))
                          and total['positive'] == sum(D(r['net']) > 0 for r in rows), 'VIEW_TOTAL')
                if arm in spec.ARMS and arm != 'rules':
                    peers = ('price', 'bounds') if arm == 'amount' else ('rules',)
                    metrics = item['diagnostics']
                    counters = [metrics.get(k, 0) for k in ('transfers', 'early', 'profit_floor', 'add_loss',
                                                             'add_approved', 'additions')]
                    for group in [metrics[k] for k in ('geometry', 'intervals')] + list(item['changes'].values()):
                        counters.extend(group.values())
                    check(set(item['changes']) == set(peers) and all(type(n) is int and n >= 0 for n in counters),
                          'VIEW_COUNTER')
                    check(item['comparisons'] == {b: report.compare(item['total'], table[b]['total']) for b in peers}
                          and (not history or item['subset_comparison'] == report.compare(
                              item['subset'], table['rules']['subset'])), 'VIEW_COMPARISON')
    check(fresh == count, 'VIEW_RUN_COUNT')
    return ids


def read_pair(history, development):
    documents, seen = {}, set()
    for stage, pin in (('history', history), ('development', development)):
        check(PIN.fullmatch(pin), 'VIEW_PIN')
        path = report.ROOT / f'{stage}-{pin}.json'
        check(path == path.resolve() and path.is_file(), 'VIEW_PATH')
        data = json.loads(path.read_bytes())
        check(digest(data) == pin, 'VIEW_DIGEST')
        if stage == 'development':
            check(data['settle'] == report.settle.identity(), 'VIEW_SETTLE')
        ids = _validate(stage, data, STAGES[stage][0].identity())
        check(not seen.intersection(ids), 'VIEW_RUN_REUSED')
        seen.update(ids)
        documents[stage] = data
    check(documents['history']['template'] == documents['development']['template'], 'VIEW_TEMPLATE')
    return documents


def cash(value):
    n = D(value)
    tone = 'gain' if n > 0 else 'loss' if n < 0 else ''
    return f'<span class="{tone}">{n:+,.2f}</span>' if n else '0.00'


def rate(r):
    return f"{D(100) * r['wins'] / r['closed']:.2f}%" if r['closed'] else '—'


def grid(headers, rows):
    head = ''.join(f'<th scope="col">{name}</th>' for name in headers)
    body = ''.join('<tr><th scope="row">' + label + '</th>' +
                   ''.join(f'<td>{x}</td>' for x in values) + '</tr>' for label, *values in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def comparison(items, arm, base, subset=False):
    scope = 'subset' if subset else 'total'
    tests = items[arm]['subset_comparison'] if subset else items[arm]['comparisons'][base]
    total = items[arm][scope]
    title = '预设留出子组' if subset else '全部品种'
    rows = []
    for k in (arm, base):
        r = items[k][scope]
        rows.append((NAMES[k], f"{r['wins']} / {r['closed']}", rate(r), cash(r['closed_net']), cash(r['net']),
                     f"{r['positive']} / {r['expected']}", cash(r['without_best']),
                     f"{D(r['median_dd']):.2f}% / {D(r['worst_dd']):.2f}%"))
    table = grid(('规则', '净赢 / 已平轮次', '净胜率', '已平净额', '含未平净额', '盈利品种', '去最强后净额',
                  '回撤中位 / 最深'), rows)
    verdict = '本档达标' if tests['passed'] else '本档未达标'
    failed = '、'.join(v for k, v in GATES.items() if not tests[k])
    note = f'<p class="note">尚未满足　{failed}</p>' if failed else ''
    return (f'<div class="line"><h3>{title} <small>有效 {total["products"]} / {total["expected"]}</small></h3>'
            f'<span class="tag">{verdict}</span></div>{table}{note}')


def diagnostics(item, arm, base):
    d, change = item['diagnostics'], item['changes'][base]
    if arm == 'resonance':
        text = '仅 60 分钟入场。日线同向，交点按价格比例判断，四项均有证据且至少三项支持。'
    elif arm == 'near':
        g = d['geometry']
        text = (f'交点高度不超过前 14 个真实波幅均值的一半算近。原远变近 {g.get("FAR_NEAR", 0)} 次，'
                f'原近变远 {g.get("NEAR_FAR", 0)} 次。')
    elif arm == 'protect':
        text = f'浮盈达到一份波幅后，{d["profit_floor"]} 次将后续保护提至成交均价。扣费后仍可能亏损。'
    elif arm == 'early':
        text = f'共交接 {d["transfers"]} 次，其中 {d["early"]} 次在连续 3 至 5 根安全收盘后提前交接。'
    elif arm == 'add':
        text = (f'日内突破、回探、再突破，放量增仓。获准追加 {d["add_approved"]} 次，'
                f'实际追加 {d["additions"]} 次，触发亏损减仓 {d["add_loss"]} 次。')
    else:
        x = d['intervals']
        text = (f'价格条件通过 {x.get("eligible", 0)} 次，其中成交额精确可用 {x.get("exact_eligible", 0)} 次。'
                '其余只检验累计均价误差在一跳以内的假设，未修补原始数据。')
    return (f'<p class="method">{text}</p><p class="note">同信号、同入场时刻的已平轮次共 {change.get("common", 0)} 轮，'
            f'其中转为净赢 {change.get("to_win", 0)} 轮，失去净赢 {change.get("lost_win", 0)} 轮。'
            f'仅候选有 {change.get("new_only", 0)} 轮，仅对照有 {change.get("base_only", 0)} 轮。</p>')


def product(code, candidate, control, names, in_subset):
    name = f'<b>{code.upper()}</b> {PRODUCTS[code]}'
    if candidate is None:
        return f'<div class="absent">{name}　缺少日线预热，仍计入品种分母，无成交结果。</div>'
    cells, detail, identifiers = [], [], []
    for prefix, row, label in zip(('候选', '对照'), (candidate, control), names, strict=True):
        cells.extend([f"{row['wins']} / {row['closed']}", rate(row), cash(row['net'])])
        detail.append((label, cash(row['closed_net']), row['open_rounds'], f"{D(row['fees']):,.2f}",
                       f"{D(row['drawdown_pct']):.2f}%", row['additions']))
        identifiers.append(f'<div>{prefix} Run ID　<code>{escape(row["run_id"])}</code></div>')
    cells.append(cash(D(candidate['net']) - D(control['net'])))
    data = ''.join(f'<span>{value}</span>' for value in cells)
    extra = grid(('规则', '已平净额', '未平轮次', '手续费', '最大回撤', '追加成交'), detail)
    marker = '<i>子组</i>' if in_subset else ''
    return (f'<details class="product"><summary class="row"><span>{name}{marker}</span>{data}</summary>'
            f'<div class="more">{extra}{"".join(identifiers)}</div></details>')


def panel(window, tick, items, arm, base, reason):
    history = window == 'history'
    entry, peer = items[arm], items[base]
    subset = report.index.SUBSET if history else ()
    missing = (f'<aside>花生 PK2703 日线预热不足。全池按 20 个、子组按 10 个品种评价，净额仅汇总可核验账户。'
               f'<small>　{escape(reason)}</small></aside>') if history else ''
    secondary = ''
    if history:
        secondary = comparison(items, arm, base, True)
        secondary += ('<p class="note">按既有研究接触记录事先划定，属于全池的一部分，不重复计样。'
                      + '、'.join(p.upper() for p in subset) + '。</p>')
    names = NAMES[arm], NAMES[base]
    products = ''.join(product(p, entry['accounts'].get(p), peer['accounts'].get(p), names, p in subset)
                       for p in report.PRODUCTS)
    headers = ('品种', '候选赢 / 平', '净胜率', '候选净额', '对照赢 / 平', '净胜率', '对照净额', '净额差')
    columns = ''.join(f'<span>{label}</span>' for label in headers)
    tag = '历史时间留出 · 60 分钟' if history else '开发样本 · 15 / 30 / 60 分钟混合入场'
    hidden = '' if history and tick == '1' else ' hidden'
    return f"""<article data-window="{window}" data-tick="{tick}" data-arm="{arm}" data-base="{base}"
      data-candidate="{names[0]}" data-control="{names[1]}"{hidden}>
      <section><div class="kicker">{tag}　／　单边 {tick} 跳</div>
      <h2>{names[0]} <small>对照</small> {names[1]}</h2>{missing}
      {comparison(items, arm, base)}{secondary}
      <div class="description">{diagnostics(entry, arm, base)}</div></section>
      <section><div class="line"><h3>分品种明细</h3><small>展开品种可查看费用、回撤与 Run ID</small></div>
      <p class="note">赢 / 平指净赢轮次与已平轮次。净额含未平估值，净额差为候选减对照。无已平轮次时胜率留空。</p>
      <div class="scroll"><div class="ledger"><div class="row headings">{columns}</div>{products}</div></div>
      </section></article>"""


def render(documents, pins):
    sections = []
    for stage in STAGES:
        data = documents[stage]
        reason = data.get('missing', {}).get('pk', {}).get('reason', '')
        for window in STAGES[stage][0].WINDOWS:
            for tick in ('1', '2'):
                items = data['tables'][window][tick]
                for arm in STAGES[stage][0].ARMS:
                    if arm != 'rules':
                        for base in sorted(items[arm]['comparisons']):
                            sections.append(panel(window, tick, items, arm, base, reason))
    options = ''.join(f'<option value="{key}">{label}</option>' for key, label in WINDOWS.items())
    head = PAGE.replace('@@WINDOWS@@', options).replace('@@HISTORY@@', pins['history'])
    return head.replace('@@DEVELOPMENT@@', pins['development']).replace('@@PANELS@@', ''.join(sections))


def main(history, development):
    documents = read_pair(history, development)
    pins = dict(history=history, development=development)
    path = report.ROOT / f'view-{digest(pins)}.html'
    check(path.resolve() == path, 'VIEW_PATH')
    raw = render(documents, pins).encode()
    if not path.exists():
        with NamedTemporaryFile(dir=report.ROOT) as tmp:
            tmp.write(raw)
            tmp.flush()
            try:
                path.hardlink_to(tmp.name)
            except FileExistsError:
                pass
    check(path.resolve() == path and path.read_bytes() == raw, 'VIEW_DRIFT')
    print(path)


PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>苏冰 · 五项复核 | 归一量化</title>
<style>
:root{--ink:#172f36;--teal:#09675e;--muted:#536970;--line:#dce5e3;--wash:#f2f6f5;--paper:#fff}
*{box-sizing:border-box}body{margin:0;font:15px/1.6 system-ui,"PingFang SC",sans-serif;color:var(--ink);
background:var(--wash);font-variant-numeric:tabular-nums}main,header>div{width:min(1230px,94%);margin:auto}
header{background:#13353b;color:#f6fffc;border-bottom:4px solid #b39b63;padding:28px 0}
.kicker{letter-spacing:.12em;font-size:13px;font-weight:600;color:var(--teal)}header .kicker{color:#9dd7c8}
h1,h2,h3,p{margin:0}h1{font:600 clamp(28px,4vw,40px)/1.45 system-ui;margin:7px 0}
h2{font-size:clamp(21px,3vw,29px);margin:4px 0 12px}h3{font-size:18px}small,.note{font-size:13px;color:var(--muted)}
header p{color:#d1e0e0}h2 small,h3 small{margin:0 7px;font-weight:450}
section,.limits{margin:16px 0;padding:23px 26px;background:var(--paper);border-radius:12px;border:1px solid var(--line)}
.toolbar{display:grid;grid-template-columns:2fr 1fr 1.2fr 1.2fr;gap:16px;padding:16px 0 0}
label{font-size:13px;color:var(--muted);font-weight:550}
select{display:block;font:500 15px system-ui;width:100%;padding:10px 11px;margin-top:5px;border:1px solid #bdccca;
border-radius:8px;background:white;color:var(--ink);cursor:pointer}select:disabled{color:var(--muted);opacity:1;cursor:default}
select:focus-visible,summary:focus-visible{outline:3px solid #c79b43;outline-offset:-3px}
.line{display:flex;gap:8px;flex-wrap:wrap;align-items:baseline;justify-content:space-between;margin:16px 0 9px}
section>.line:first-child{margin-top:0}.tag{font-size:13px;font-weight:600;color:#6b542c}.note{margin-top:7px}
aside{background:#fcf6e9;color:#71501a;padding:11px 14px;border-left:3px solid #c89d52;font-size:14px}
aside small{overflow-wrap:anywhere}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px}
th,td{padding:11px 12px;text-align:right;border-bottom:1px solid var(--line)}
th:first-child,td:first-child{text-align:left}thead th,.headings{color:var(--muted);background:var(--wash);font-size:13px;font-weight:550}
tbody tr:first-child{background:#f1faf7}tbody tr:first-child th{color:var(--teal)}
.gain{color:#ae4231}.loss{color:#08745e}.description{border-top:1px solid var(--line);padding-top:14px;margin-top:19px}
.method{font-size:14px}.ledger{min-width:890px;margin-top:12px;font-size:14px}
.row{display:grid;grid-template-columns:1.45fr 1fr .85fr 1.15fr 1fr .85fr 1.15fr 1.12fr;padding:11px 12px;gap:6px;text-align:right}
.row>span:first-child{text-align:left}.product{border-bottom:1px solid var(--line)}
summary{cursor:pointer;font-weight:560}summary.row{font-weight:450;list-style:none}summary.row::-webkit-details-marker{display:none}
.row b{display:inline-block;min-width:47px}.row b:before{content:'＋';color:#62847f;margin-right:6px}
details[open] b:before{content:'－'}summary:hover,.product[open]{background:#eef7f5}
i{color:var(--teal);font-size:11px;margin-left:5px;font-style:normal}.absent{padding:10px 14px;color:#806335;background:#fdfaf3}
.more{padding:0 12px 14px;color:var(--muted);font-size:13px}.more table{background:white;margin-bottom:9px}
code{overflow-wrap:anywhere;user-select:all;color:var(--ink)}.limits{font-size:14px;line-height:1.8;margin-bottom:40px}
.limits p{margin:8px 0}.limits summary{font-size:16px}.limits code{display:block;font-size:12px}
@media(max-width:780px){.toolbar{grid-template-columns:1.8fr 1fr;gap:9px}select{font-size:13px;padding:10px 5px}
section,.limits{padding:15px 13px}header{padding:20px 0}header p{font-size:13px}.row{padding:10px 6px}}
@media(max-width:510px){.toolbar{grid-template-columns:1fr 1fr}.toolbar label:first-child{grid-column:1/-1}
.toolbar label:nth-child(2){grid-column:1/-1}}
</style></head><body>
<header><div><div class="kicker">归一量化　／　回测中心　／　离线研究</div>
<h1>苏冰 · 五项复核</h1>
<p>先看 60 分钟四项共振的历史留出，再分窗检查交点、保护、交接、加仓和分时成交额。</p></div></header>
<main><div class="toolbar">
<label>研究窗口<select id="window">@@WINDOWS@@</select></label>
<label>单边滑点<select id="tick"><option value="1">一跳</option><option value="2">两跳</option></select></label>
<label>候选<select id="arm"></select></label><label>对照<select id="base"></select></label>
</div>
<noscript>请启用本地脚本切换条件。默认显示历史留出一跳。</noscript>
<div aria-live="polite">@@PANELS@@</div>
<p class="note">金额单位为元。每个品种独立使用 100 万元，净额合计不代表共享账户收益。历史留出仅相对上一轮选型，开发窗已经用于研究。小样本不足以判定品种适配。</p>
<details class="limits"><summary>计算口径与封存摘要</summary>
<p>实月成交按日期费率和所选滑点计算。首次开仓到完全平仓合为一轮，净胜率只计已平轮次，净额大于零才算赢。未平轮次计入账户估值。盈利品种按含未平净额统计，零交易账户保留。回撤取各账户日结最大回撤的中位数和最深值。</p>
<p>候选与对照需覆盖全部品种，且各满 30 轮。候选净额及去掉最强品种后的净额都应为正，过半品种盈利。净胜率、净额和盈利品种数须高于对照，回撤中位数不增加。每档分别判断，两档都达标才满足成本要求。两个开发窗单独比较，成交额假设须分别对照价格比例和价量边界。</p>
<p>历史留出仅验证既定规则，存在其他研究曾接触历史数据的可能。尚无自然前瞻验证。开发试验逐项改变一个条件，未组合寻优。结果仅供研究，不改变 Paper 或实盘。</p>
<p>历史留出 · 76 个回测中心账户<code>@@HISTORY@@</code></p>
<p>开发试验 · 400 个新增账户，另复用旧对照<code>@@DEVELOPMENT@@</code></p>
</details></main>
<script>
const byId = id => document.getElementById(id);
const panels = [...document.querySelectorAll('article')];
function change() {
  let rows = panels.filter(({dataset:d}) => d.window === byId('window').value && d.tick === byId('tick').value);
  for (const [id, label] of [['arm', 'candidate'], ['base', 'control']]) {
    const select = byId(id), old = select.value;
    const choices = new Map(rows.map(({dataset:d}) => [d[id], d[label]]));
    select.replaceChildren(...[...choices].map(([key, name]) => new Option(name, key)));
    if (choices.has(old)) select.value = old;
    select.disabled = choices.size === 1;
    rows = rows.filter(({dataset:d}) => d[id] === select.value);
  }
  panels.forEach(panel => panel.hidden = rows.length !== 1 || panel !== rows[0]);
}
document.querySelectorAll('select').forEach(control => control.addEventListener('change', change));
change();
</script></body></html>"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('history')
    parser.add_argument('development')
    args = parser.parse_args()
    main(args.history, args.development)
