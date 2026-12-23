"""Read-only review of original chart prefixes and native, cost-specific receipts."""
import argparse
from decimal import Decimal as D
from html import escape
import json
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from app.backtest_center.native_products import PRODUCT_LABELS
from scripts.research import subing_entrylab_view as prior, subing_four_report as report
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_view import PIN, cash, grid, rate

NAMES = dict(rules='原共同规则', discretion='早期宽松组', hour_rules='原 60 分钟规则',
             previous60='上轮 60 分钟放量＋保护', core='顺势突破', local='加区间短做',
             probe='完整入场', trail='完整入场＋六成保护', hour='仅 60 分钟＋六成保护')
EXTRA = dict(only='只做放量延伸', split='仅常规与短做加保护')
HOUR = dict(plain60='仅 60 分钟＋原管理')
PATH = dict(TREND='顺势突破', TACTICAL='日内短做', FAR='延伸试仓', BLOCK='放弃')
FAIL = dict(LOCAL_EMA='本级均线方向或斜率不符', TOUCH_EMA='距均线不足一跳', NO_LOCAL_BREAK='未收破此前四根',
            INTRADAY_DIRECTION='分时方向未证实', TACTICAL_OFF='该组不做短线', FAR_OFF='该组不试远交点',
            HOUR_ONLY='该组仅看 60 分钟', RANGE='平台内', FAR='交点远', PASS='通过')
LABEL = dict(NEAR='近', FAR='远', UNPROVEN='未知', LONG='多', SHORT='空', **report.old.answers.ACTIONS)
ROLE = dict(OPEN='开', REDUCE='减', CLEAR='清', ADD='加')
DEFAULT = 'probe'


def read(pin, supplement=None, hour=None):
    check(PIN.fullmatch(pin), 'VIEW_PIN')
    path = report.lab.ROOT / f'report-{pin}.json'
    check(path.resolve() == path, 'VIEW_PATH')
    data = json.loads(path.read_bytes())
    check(digest(data) == pin and data['identity'] == report.lab.identity()
          and data['sensitivity'] == report.SENSITIVITY, 'VIEW_ID')
    scores, groups = report.old.answers.collect(report.old.answers.ANSWERS.read_bytes())
    check(scores == data['original'], 'VIEW_ANSWERS')
    count = dict(data['counts'])
    if hour:
        from scripts.research import subing_four_hour as pure
        check(supplement and PIN.fullmatch(hour) and pin == pure.split.PARENT, 'HOUR_PIN')
        extra_path = pure.ROOT / f'summary-{hour}.json'
        check(extra_path == extra_path.resolve(), 'VIEW_HOUR_PATH')
        isolated = json.loads(extra_path.read_bytes())
        check(digest(isolated) == hour and isolated['identity'] == pure.identity(), 'VIEW_HOUR')
        for k in count:
            count[k] += isolated['counts']['new']
    if supplement:
        from scripts.research import subing_four_split as split
        check(PIN.fullmatch(supplement) and pin == split.PARENT, 'VIEW_SUPPLEMENT')
        extra_path = split.ROOT / f'summary-{supplement}.json'
        check(extra_path == extra_path.resolve(), 'VIEW_SPLIT_PATH')
        added = json.loads(extra_path.read_bytes())
        check(digest(added) == supplement and added['identity'] == split.identity() and added['parent'] == pin
              and added['missing'] == data['missing'] and tuple(EXTRA) == split.ARMS, 'VIEW_SPLIT')
        for k in count:
            count[k] += added['counts']['new']
    ids, new = set(), 0
    for w in prior.WINDOWS:
        expected = set(NAMES) if w != 'transfer' else {'rules', *report.ARMS}
        products = set(prior.products(w)) - (data['missing'].keys() if w == 'transfer' else set())
        for tick in prior.COSTS:
            table = data['tables'][w][tick]
            check(table.keys() == expected, 'VIEW_GROUP')
            if supplement:
                extra = added['tables'][w][tick]
                check(all(extra[a]['accounts'] == table[a]['accounts'] for a in ('probe', 'trail')), 'VIEW_CONTROLS')
                table.update({a: extra[a] for a in EXTRA})
            if hour:
                table[pure.ARM] = isolated['tables'][w][tick]
            for arm, cell in table.items():
                check(cell['accounts'].keys() == products, 'VIEW_SCOPE')
                rows, total = cell['accounts'].values(), cell['total']
                check(sum(D(r['closed_net']) for r in rows) == D(total['closed_net'])
                      and sum(D(r['net']) for r in rows) == D(total['net'])
                      and sum(r['closed'] for r in rows) == total['closed']
                      and sum(r['wins'] for r in rows) == total['wins'], 'VIEW_SUM')
                for r in rows:
                    uid = r['run_id']
                    check(PIN.fullmatch(uid) and uid not in ids, 'VIEW_ACCOUNT')
                    ids.add(uid)
                    new += int(arm in report.ARMS or arm in EXTRA or arm in HOUR)
    check(count == dict(new=new, all=len(ids)), 'VIEW_COUNT')
    return data, groups


def local(at):
    return report.AT(at).astimezone(report.signals.common.timing.LOCAL).strftime('%m-%d %H:%M')


def receipt(row):
    if row['filled']:
        return f"成交 {row['quantity']} 手 · {D(row['price']):f}"
    if row['selected'] and row['held_qty']:
        side = '同向' if row['position'] == 'SAME' else '反向'
        return f"已有{side} {row['held_qty']} 手，未重复开"
    if row['ordered']:
        return '未成交'
    if row['selected']:
        return '未下单'
    if row['prediction'] == 'OPEN':
        return '同刻未选中'
    return '—'


def net(row):
    cycle = row.get('round')
    if not cycle:
        return '—'
    label = '原持仓 ' if cycle['origin'] == 'HELD' else ''
    return label + (cash(cycle['net']) if cycle['closed'] else '未平')


def order_chain(row):
    fills = row.get('round', {}).get('fills', [])
    return '<br>'.join(f"{local(x['native_fill_at'])}　{ROLE.get(x['role'], escape(x['role']))}"
                       f" {x['quantity']} 手 × {D(x['price']):f}" for x in fills) or '—'


def action(row):
    if row['prediction'] == 'OPEN':
        return PATH.get(row.get('path'), '开仓') + (' · 轻' if row['light'] else '')
    return FAIL.get(row['reason'], LABEL[row['prediction']])


def cases(data, groups):
    entries = [r for r in data['review'] if r['case'].startswith('D')]
    lookup = {(r['case'], r['arm'], r['tick']): r for r in entries}
    check(len(lookup) == len(entries) == 12 * (2 + len(report.ARMS)) * 2, 'VIEW_SHEET')
    summary, panels = [], []
    for item in groups['blind']:
        card = item['card']
        code = card['case']
        row = lookup[code, DEFAULT, 1]
        old = lookup[code, 'rules', 1]
        other = lookup[code, DEFAULT, 2]
        check(row['source'] == item['model']['source'] and row['target'] == item['owner']['action']
              and row['run_id'] == data['tables']['forward']['1'][DEFAULT]['accounts'][row['product']]['run_id'],
              'VIEW_CARD')
        chosen = row['target'] == 'OPEN'
        if chosen:
            summary.append((f'<a href="#{code}">{code}　{row["contract"]} · {row["frequency"]}</a>',
                            LABEL[row['side']], action(old), action(row), receipt(row), net(row), net(other)))
        choices = []
        for arm in ('rules', 'discretion', *report.ARMS):
            for t, cost in prior.COSTS.items():
                r = lookup[code, arm, int(t)]
                check(PIN.fullmatch(r['run_id']), 'VIEW_RUN')
                label = f'<details><summary>{NAMES[arm]} · {cost}</summary><code>{r["run_id"]}</code></details>'
                choices.append((label, LABEL[r['near']], action(r), '是' if r['selected'] else '否',
                                '是' if r['ordered'] else '否', receipt(r), order_chain(r), net(r)))
        chain = grid(('展开看回测编号', '交点', '判断', '选中', '下单', '首开', '原生回报时间及价格', '整轮净额'), choices)
        note = f"　{escape(item['owner']['note'])}" if item['owner']['note'] else ''
        shape = row['evidence']['geometry']
        level = row['evidence']['edge']
        ratio = D(row['volume']) / D(row['previous']) if D(row['previous']) else None
        volume = f'{ratio:.2f} 倍' if ratio is not None else '无基准'
        chart = report.old.answers.entry._chart(card['candles'])
        title = (f"{code}　{row['contract']} · {row['frequency']}　"
                 f"批注 {LABEL[row['expected']]} / {LABEL[row['target']]}　"
                 f"完整入场 {LABEL[row['near']]} / {action(row)}")
        panels.append(f"""<details id="{code}" class="case"><summary>{title}</summary>
<p>{local(row['at'])}　方向 {LABEL[row['side']]}　收盘 {D(row['close']):f}　EMA21 {D(row['ema']):.4f}　
前四根边界 {D(level):f}　前量比 {volume}　交点 {D(shape['height']):.3f}　前置波幅 {D(shape['tr']):.3f}</p>
<p>紫线为 EMA21，蓝线为 DIF，橙线为 DEA，黄色底为信号当根。原图只到判断时刻。{note}</p>
{chart}{chain}<p><a href="#top">回到四图对照 ↑</a></p></details>""")
    scoring = [r for r in entries if r['arm'] == DEFAULT and r['tick'] == 1]
    actions = sum(r['prediction'] == r['target'] for r in scoring)
    geometry = sum(r['near'] == r['expected'] for r in scoring)
    overview = grid(('原图与周期', '方向', '原共同规则', '完整入场', '一跳回报', '一跳净额', '两跳净额'), summary)
    return f"""<section id="top"><h2>四个开仓判断 · 开发后窗</h2>
<p>固定显示完整入场组。12 张已答图共 {actions} 张动作一致，{geometry} 张交点远近一致。答案参与了规则校准。</p>
{overview}<p>“原持仓”从更早的首开算起，不能算到本图的开仓结果。成交时间均为北京时间的原生回报时点，非信号时刻。</p>
{''.join(panels)}</section>"""


def details(window, table, arm):
    cell = table[arm]
    rows, accounts = [], cell['accounts']
    for p in prior.products(window):
        if p in accounts:
            r = accounts[p]
            label = f'<details><summary>{escape(PRODUCT_LABELS[p])}</summary><code>{r["run_id"]}</code></details>'
            rows.append((label, *prior.metrics(r), f"{D(r['drawdown_pct']):.2f}%", *prior.periods([r])))
    listing = grid(('展开看回测编号', '净赢 / 已平', '净胜率', '已平净额', '含未平净额', '日末最大回撤',
                    '15 分钟', '30 分钟', '60 分钟'), rows)
    split = ''
    if arm in report.ARMS or arm in EXTRA or arm in HOUR:
        parts = []
        for key in report.PATHS:
            r = cell['paths'][key]
            parts.append((PATH[key], f"{r['wins']} / {r['count']}", rate(dict(r, closed=r['count'])), cash(r['net'])))
        flow = cell.get('flow')
        if flow is None:
            flow = {k: sum(x['flow'].get(k, 0) for x in cell['checks'].values())
                    for k in ('eligible', 'selected', 'queued', 'opened')}
        split = (f"<p>可开 {flow.get('eligible', 0)} 次　同刻选中 {flow.get('selected', 0)} 次　"
                 f"进入队列 {flow.get('queued', 0)} 次　实际首开 {flow.get('opened', 0)} 轮</p>"
                 + grid(('按实际首开归类', '净赢 / 已平', '净胜率', '已平净额'), parts))
    if arm in EXTRA or arm in HOUR:
        remaining = cell['closed_without_top_trade']
        text = cash(remaining) if remaining is not None else '—'
        split += f'<aside>事后补验。去掉全池最大一笔盈利后，已平净额为 {text} 元。此项仅作集中度诊断。</aside>'
    average = grid(('同账户按首开分组', '15 分钟', '30 分钟', '60 分钟'),
                   [('净赢 / 已平　净胜率', *prior.periods(accounts.values()))])
    return (f'<section data-arm="{arm}"{" hidden" if arm != DEFAULT else ""}><h2>{(NAMES | EXTRA | HOUR)[arm]} · 品种与周期</h2>'
            f'{split}{average}<p>各周期共用本品种账户。没有已平轮次的胜率显示为 —。</p>{listing}</section>')


def render(data, groups, pin, supplement=None, hour=None):
    def select(key, label, choices, default):
        options = ''.join(f'<option value="{k}"{" selected" if k == default else ""}>{v}</option>'
                          for k, v in choices.items())
        return f'<label>{label}<select id="{key}">{options}</select></label>'

    panels = []
    added = EXTRA | HOUR if hour else EXTRA
    choices = NAMES | added if supplement else NAMES
    for w in prior.WINDOWS:
        note = ''
        if w == 'transfer':
            note = ('<aside>原定五品种。硅锰预热不足，工业硅同一合约重复成为主力，当前撮合不支持。'
                    '净额与回撤仅汇总已核验的三个品种。</aside>')
        for tick in prior.COSTS:
            table = data['tables'][w][tick]
            names = {k: v for k, v in choices.items() if k in table}
            main = {k: v for k, v in NAMES.items() if k in table}
            hidden = '' if (w, tick) == ('forward', '1') else ' hidden'
            body = ''.join(details(w, table, arm) for arm in names)
            extra = ''
            if supplement:
                note60 = '第三组沿用纯 60 分信号，保留原管理，取消额外六成保护。' if hour else ''
                extra = ('<section><h2>事后补验</h2><p>放量延伸包括远交点、大幅偏离均线或同向末段。'
                         f'第二组保留全部信号，只给常规与短做加六成保护。{note60}</p>'
                         + prior.overview(table, added) + '</section>')
            panels.append(f'<article data-window="{w}" data-cost="{tick}"{hidden}>{note}'
                          f'<section><h2>方案对照</h2>{prior.overview(table, main)}</section>{extra}{body}</article>')
    controls = (select('period', '研究窗口', prior.WINDOWS, 'forward') + select('cost', '单边滑点', prior.COSTS, '1')
                + select('arm', '下方品种明细', choices, DEFAULT))
    page = prior.PAGE.replace('苏冰 · 入场质量与跨品种检验', '苏冰 · 四图入场复核')
    page = page.replace('</style>', """
.case{border-top:1px solid #dae6e4;padding:9px 0}.case>summary{font-weight:600}
a{color:#07665d}svg{display:block;width:100%;max-width:940px;margin:auto}
</style>""").replace('<main><nav>', '<main>' + cases(data, groups) + '<h2>回测中心 · 跨品种对照</h2><nav>')
    page = page.replace('function update(){', """function reveal(){
  const item=document.getElementById(location.hash.slice(1));
  if(item && item.matches('details.case')){item.open=true;item.scrollIntoView()}
}
window.addEventListener('hashchange',reveal);
reveal();
function update(){
  const picker=get('arm');
  for(const option of picker.options){
    option.disabled=!document.querySelector('article[data-window="'+get('period').value+'"] [data-arm="'+option.value+'"]');
  }
  if(picker.selectedOptions[0]?.disabled) picker.value="probe";""")
    proof = pin + ('<br>补充摘要　' + supplement if supplement else '')
    if hour:
        proof += '<br>周期对照　' + hour
    return page.replace('@@FILTERS@@', controls).replace('@@PANELS@@', ''.join(panels)).replace('@@PIN@@', proof)


def main(pin, supplement=None, hour=None):
    data, groups = read(pin, supplement, hour)
    raw = render(data, groups, pin, supplement, hour).encode()
    path = report.lab.ROOT / f'view-{hour or supplement or pin}.html'
    check(path.resolve() == path, 'VIEW_OUTPUT')
    if not path.exists():
        with NamedTemporaryFile(dir=report.lab.ROOT) as f:
            f.write(raw)
            f.flush()
            try:
                path.hardlink_to(f.name)
            except FileExistsError:
                pass
    check(path.resolve() == path and path.read_bytes() == raw, 'VIEW_DRIFT')
    print(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('pin')
    parser.add_argument('--supplement')
    parser.add_argument('--hour')
    args = parser.parse_args()
    main(args.pin, args.supplement, args.hour)
