"""One immutable, network-free reader for a named Backtest Center entry study."""
import argparse
from decimal import Decimal as D
from html import escape
import json
from statistics import median
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from app.backtest_center.native_products import PRODUCT_LABELS
from scripts.research import subing_entrylab_external as external, subing_entrylab_replay as replay
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_view import PIN, cash, grid, rate

WINDOWS = dict(universe='开发前窗　2023.01.03 – 2024.03.29', forward='开发后窗　2024.07.01 – 2026.06.30',
               transfer='跨品种迁移　2025.01.08 – 2026.04.08')
NAMES = dict(rules='原共同规则', location='位置筛选', impulse='放量突破', force='位置＋放量',
             align='位置＋放量＋上级同向', flow='位置＋放量＋持仓量增加',
             clock='位置＋同时段放量', trail='位置＋放量＋六成保护')
COSTS = {'1': '一跳', '2': '两跳'}
PERIODS = ('15m', '30m', '60m')
REASONS = dict(WARMUP_SM2603_1d='SM2603 日线连续预热不足',
               REPEATED_PHYSICAL_SEGMENTS='同一实月合约多次成为主力，当前撮合核验不支持分段回归')
EXTRA = dict(wide='混合周期 · 放量突破＋六成保护', hour_rules='60 分钟 · 共同规则',
             hour='60 分钟 · 位置＋放量', hour_trail='60 分钟 · 位置＋放量＋六成保护')


def products(window):
    return external.PRODUCTS if window == 'transfer' else replay.study.PRODUCTS


def validate(data, expanded=False):
    check(data['development'] == replay.identity() and data['transfer'] == external.identity(), 'VIEW_IDENTITY')
    check(data['tables'].keys() == WINDOWS.keys() and tuple(NAMES) == external.ARMS
          and set(data['missing']) < set(external.PRODUCTS), 'VIEW_SCOPE')
    seen = set()
    for window, costs in data['tables'].items():
        scope = products(window)
        absent = set(data['missing']) if window == 'transfer' else set()
        check(costs.keys() == COSTS.keys(), 'VIEW_COSTS')
        for table in costs.values():
            names = NAMES | EXTRA if expanded and window != 'transfer' else NAMES
            check(table.keys() == names.keys(), 'VIEW_ARMS')
            for item in table.values():
                total, accounts = item['total'], item['accounts']
                rows = accounts.values()
                check(set(accounts) == set(scope) - absent and total['expected'] == len(scope)
                      and total['missing'] == sorted(absent) and total['products'] == len(rows), 'VIEW_COVERAGE')
                for row in rows:
                    uid, parts = row['run_id'], row['frequency']
                    check(PIN.fullmatch(uid) and uid not in seen, 'VIEW_RUN')
                    seen.add(uid)
                    check(set(parts) == set(PERIODS) and all(
                        type(r['wins']) is int and type(r['closed']) is int and 0 <= r['wins'] <= r['closed']
                        for r in (row, *parts.values())) and all(
                        row[k] == sum(x[k] for x in parts.values()) for k in ('wins', 'closed')), 'VIEW_PERIOD')
                nets = [D(r['closed_net']) for r in rows]
                check(all(total[k] == sum(r[k] for r in rows) for k in ('wins', 'closed', 'open_rounds'))
                      and all(D(total[k]) == sum(D(r[k]) for r in rows) for k in ('net', 'closed_net'))
                      and D(total['median_dd']) == median(D(r['drawdown_pct']) for r in rows)
                      and total['positive'] == sum(D(r['net']) > 0 for r in rows)
                      and total['closed_positive'] == sum(n > 0 for n in nets)
                      and D(total['closed_without_best']) == sum(nets) - max(nets), 'VIEW_SUM')


def read(pin):
    check(PIN.fullmatch(pin), 'VIEW_PIN')
    path = replay.ROOT / f'report-{pin}.json'
    check(path.resolve() == path and path.is_file(), 'VIEW_PATH')
    data = json.loads(path.read_bytes())
    check(digest(data) == pin, 'VIEW_DIGEST')
    validate(data)
    return data


def supplement(data, pin, extra):
    from scripts.research import subing_entrylab_sensitivity as lab
    check(pin == lab.PARENT and PIN.fullmatch(extra), 'SUPPLEMENT_PIN')
    path = lab.ROOT / f'summary-{extra}.json'
    check(path.resolve() == path and path.is_file(), 'SUPPLEMENT_FILE')
    result = json.loads(path.read_bytes())
    check(digest(result) == extra and result['identity'] == lab.identity()
          and set(result['tables']) == set(replay.WINDOWS), 'SUPPLEMENT_SOURCE')
    for w in replay.WINDOWS:
        for tick in COSTS:
            source = result['tables'][w][tick]
            table = data['tables'][w][tick]
            check(all(table[a]['accounts'] == source[a]['accounts'] for a in ('impulse', 'force')), 'VIEW_PAIR')
            for key in EXTRA:
                table[key] = source['trail' if key == 'hour_trail' else key]
    validate(data, expanded=True)


def metrics(r):
    return (f"{r['wins']} / {r['closed']}", rate(r), cash(r['closed_net']), cash(r['net']))


def periods(rows):
    cells = []
    for f in PERIODS:
        stats = [r['frequency'][f] for r in rows]
        s = {k: sum(r[k] for r in stats) for k in ('wins', 'closed')}
        cells.append(f"{s['wins']} / {s['closed']}　{rate(s)}")
    return cells


def overview(table, names=NAMES):
    rows = []
    for arm, name in names.items():
        r = table[arm]['total']
        rows.append((f'<button data-pick="{arm}">{name}</button>', *metrics(r),
                     f"{r['closed_positive']} / {r['expected']}", f"{r['positive']} / {r['expected']}",
                     cash(r['closed_without_best']), f"{D(r['median_dd']):.2f}%"))
    return grid(('点击查看品种', '净赢 / 已平', '净胜率', '已平净额', '含未平净额',
                 '已平盈利品种', '估值盈利品种', '去最强后已平净额', '回撤中位数'), rows)


def ledger(window, arm, table, default='force'):
    accounts = table[arm]['accounts']
    baseline = 'hour_rules' if arm.startswith('hour') else 'rules'
    heading = '较60分共同规则已平增减' if baseline == 'hour_rules' else '较原规则已平增减'
    rows = []
    for p in products(window):
        if p not in accounts:
            continue
        r = accounts[p]
        delta = D(r['closed_net']) - D(table[baseline]['accounts'][p]['closed_net'])
        label = f'<details><summary>{escape(PRODUCT_LABELS[p])}</summary><code>Run ID<br>{r["run_id"]}</code></details>'
        rows.append((label, *metrics(r), cash(delta), f"{D(r['drawdown_pct']):.2f}%", *periods([r])))
    by_period = grid(('入场周期', '15 分钟', '30 分钟', '60 分钟'),
                     [('净赢 / 已平　净胜率', *periods(accounts.values()))])
    listing = grid(('展开查看 Run ID', '净赢 / 已平', '净胜率', '已平净额', '含未平净额',
                    heading, '日末最大回撤', '15 分钟', '30 分钟', '60 分钟'), rows)
    name = (NAMES | EXTRA)[arm]
    return (f'<section data-arm="{arm}"{" hidden" if arm != default else ""}><h2>{name} · 品种明细</h2>'
            f'{by_period}<p>按实际入场周期归因，各周期共用本品种账户。无已平交易时胜率显示为 —。</p>{listing}</section>')


def render(data, pin, extra=None):
    panels = []
    default = 'hour_trail' if extra else 'force'
    names = NAMES | EXTRA if extra else NAMES
    for window in WINDOWS:
        note = ''
        if window == 'transfer' and data['missing']:
            gaps = {p: str(gap.get('reason', '缺证') if isinstance(gap, dict) else gap)
                    for p, gap in data['missing'].items()}
            labels = '、'.join(f'{PRODUCT_LABELS[p]}（{escape(REASONS.get(code, code))}）'
                              for p, code in sorted(gaps.items()))
            note = f'<aside>{labels}。未完成品种仍计入品种分母，不计作零交易。金额和回撤仅汇总已核验账户。</aside>'
        for tick in COSTS:
            table = data['tables'][window][tick]
            hidden = '' if (window, tick) == ('forward', '1') else ' hidden'
            details = ''.join(ledger(window, a, table, default) for a in names if a in table)
            more = ''
            if extra and window != 'transfer':
                more = ('<aside>以下四组在看过开发结果后补做。只有标明 60 分钟的三组严格限制入场周期。'
                        '样本量小，仍需独立前瞻。</aside><section><h2>补充对照</h2>' + overview(table, EXTRA) + '</section>')
            panels.append(f'<article data-window="{window}" data-cost="{tick}"{hidden}>{note}{more}'
                          f'<section><h2>八组对照</h2>{overview(table)}</section>{details}</article>')

    def select(key, label, choices, default):
        options = ''.join(f'<option value="{k}"{" selected" if k == default else ""}>{v}</option>'
                          for k, v in choices.items())
        return f'<label>{label}<select id="{key}">{options}</select></label>'

    controls = (select('period', '研究窗口', WINDOWS, 'forward') + select('cost', '单边滑点', COSTS, '1')
                + select('arm', '查看方案', names, default))
    page = PAGE.replace('@@FILTERS@@', controls).replace('@@PANELS@@', ''.join(panels))
    if extra:
        page = page.replace('function update(){', '''function update(){
  const picker=get("arm");
  for(const option of picker.options){
    option.disabled=!document.querySelector('article[data-window="'+get("period").value+'"] [data-arm="'+option.value+'"]');
  }
  if(picker.selectedOptions[0]?.disabled) picker.value="force";''')
        pin += '<br>补充摘要　' + extra
    return page.replace('@@PIN@@', pin)


def main(pin, extra=None):
    data = read(pin)
    if extra:
        supplement(data, pin, extra)
    raw = render(data, pin, extra).encode()
    path = replay.ROOT / f'view-{extra or pin}.html'
    check(path == path.resolve(), 'VIEW_PATH')
    if not path.exists():
        with NamedTemporaryFile(dir=replay.ROOT) as temp:
            temp.write(raw)
            temp.flush()
            try:
                path.hardlink_to(temp.name)
            except FileExistsError:
                pass
    check(path.resolve() == path and path.read_bytes() == raw, 'VIEW_DRIFT')
    print(path)


PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>苏冰 · 入场质量与跨品种检验</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f6f5;color:#163238;font:15px/1.55 system-ui,sans-serif;
font-variant-numeric:tabular-nums}header{padding:28px 0;background:#14353b;color:white;border-bottom:4px solid #c6a25d}
main,header div{width:min(1320px,95%);margin:auto}h1,h2,p{margin:0}h1{font-size:clamp(26px,3.8vw,38px)}
header small{color:#a7e3d6}header p{color:#d2e6e5}h2{font-size:21px;margin-bottom:13px}
main p,footer,label{color:#4e646a;font-size:14px}main p{margin:10px 0}footer{padding:0 0 30px}
nav{display:grid;gap:14px;grid-template-columns:2fr 1fr 1.4fr;margin:17px 0}
select{display:block;width:100%;padding:9px 10px;font:500 15px system-ui;background:white;
color:#163238;border:1px solid #b1c4c1;border-radius:6px;margin-top:4px}
section{padding:20px 22px;background:white;margin:16px 0;border:1px solid #dce5e3;border-radius:10px}
aside{border-left:3px solid #cf9e45;background:#fff8e7;color:#775019;padding:12px;overflow-wrap:anywhere}
.scroll{overflow:auto}table{border-collapse:collapse;font-size:14px;width:100%;white-space:nowrap}
th,td{padding:10px;text-align:right;border-bottom:1px solid #e4ebe9}th:first-child{text-align:left}
thead th{font-size:13px;background:#f5f8f7;color:#526970}tr:has(button[aria-pressed=true]){background:#e1f5ee}
tbody tr:hover{background:#f0f7f5}button,summary,select{cursor:pointer}summary,button{color:#08675e}
button{font:inherit;padding:0;border:0;background:none}button:hover,summary:hover{text-decoration:underline}
.gain{color:#ab422e}.loss{color:#04745a}code{overflow-wrap:anywhere;user-select:all}
td,th{vertical-align:top}details code{display:block;white-space:normal;width:17em;color:#526970;font:12px/1.6 monospace}
@media(max-width:750px){section{padding:13px}nav{grid-template-columns:1fr 1.5fr;gap:8px}
label:first-child{grid-column:1/-1}select{font-size:13px}header p{font-size:14px}}
</style></head><body>
<header><div><small>归一量化　／　回测中心　／　离线研究</small><h1>苏冰 · 入场质量与跨品种检验</h1>
<p>两个开发窗均已使用。迁移窗口与旧研究重叠，独立样本外表现仍待验证。</p></div></header>
<main><nav>@@FILTERS@@</nav><noscript>启用本地脚本可切换方案。当前为开发后窗一跳。</noscript>
<p>单位为元。每品种独立使用 100 万元，合计不代表共享账户收益。只统计已平整轮的净胜率，扣费后净额严格大于零计赢。含未平净额按期末结算估值。</p>
<div aria-live="polite">@@PANELS@@</div><footer>去最强后已平净额扣除了已平净额最高的一个品种。回撤取各品种日末最大回撤的中位数。<br>
封存摘要　<code>@@PIN@@</code></footer></main>
<script>
const get=id=>document.getElementById(id);
function update(){
  for(const panel of document.querySelectorAll('article')){
    panel.hidden=panel.dataset.window!==get('period').value || panel.dataset.cost!==get('cost').value;
    if(panel.hidden) continue;
    for(const el of panel.querySelectorAll('[data-arm]')) el.hidden=el.dataset.arm!==get('arm').value;
    for(const el of panel.querySelectorAll('button')) el.setAttribute('aria-pressed',el.dataset.pick===get('arm').value);
  }
}
document.querySelectorAll('select').forEach(el=>el.onchange=update);
document.querySelectorAll('button').forEach(el=>el.onclick=()=>{
  get('arm').value=el.dataset.pick;update();
  document.querySelector('article:not([hidden]) section[data-arm]:not([hidden])').scrollIntoView();
});
update();
</script></body></html>"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('pin')
    parser.add_argument('--supplement')
    args = parser.parse_args()
    main(args.pin, args.supplement)
