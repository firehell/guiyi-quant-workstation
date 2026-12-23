"""Local, immutable viewer of one reconciled 60m study. No access to the execution engine."""
import argparse
from decimal import Decimal as D
from html import escape
import json
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_view as ui, subing_four_view as cases, subing_quality_report as report
from scripts.research import subing_carry_view as prior
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_view import PIN, cash, grid, rate

NAMES = dict(trend_local='原组 · 顺势留本级', room='入场 · 已知空间须两倍', range='入场 · 震荡加严',
             harvest='顺势 · 早期减一手', handover='顺势 · 有条件交日线', quick='短做 · 一份波幅全退',
             no_tactical='取消日内短做', light='顺势 · 远离均线改一手',
             far_warn='补验 · 延伸反破离场', far_local='补验 · 延伸不交日线',
             far_before='分拆 · 仅交接前反破离场')
DEFAULT = report.CONTROL
PATHS = prior.PATHS
BLOCKED = dict(LIMITED_SPACE='剩余空间不足', RANGE_UNRESOLVED='震荡条件未通过', SKIP_TACTICAL='去掉日内短做')
SLICES = dict(clear='未发现已知阻力', limited='已知空间不足两倍', known_room='已知空间至少两倍',
              range_blocked='震荡规则会否决', range_pass='震荡规则放行', extended_trend='顺势且距均线超过一份波幅')


def read(pin):
    check(PIN.fullmatch(pin), 'VIEW_PIN')
    path = report.run.ROOT / f'report-{pin}.json'
    check(path == path.resolve() and path.is_file(), 'VIEW_SOURCE')
    data = json.loads(path.read_bytes())
    check(digest(data) == pin and data['identity'] == report.identity()
          and tuple(NAMES) == report.ARMS and data['tables'].keys() == ui.WINDOWS.keys()
          and data['stability'] == report.stability(data['tables']), 'VIEW_ID')
    seen = set()
    for w, costs in data['tables'].items():
        scope = set(ui.products(w)) - (set(data['missing']) if w == 'transfer' else set())
        check(costs.keys() == ui.COSTS.keys(), 'VIEW_TICKS')
        for t, table in costs.items():
            check(table.keys() == NAMES.keys(), 'VIEW_ARMS')
            for arm, cell in table.items():
                accounts, total = cell['accounts'], cell['total']
                check(accounts.keys() == scope and total['expected'] == len(ui.products(w))
                      and total['products'] == len(scope) and total['closed'] == sum(a['closed'] for a in accounts.values())
                      and D(total['closed_net']) == sum(D(a['closed_net']) for a in accounts.values()), 'VIEW_SCOPE')
                for a in accounts.values():
                    uid = a['run_id']
                    check(PIN.fullmatch(uid) and uid not in seen, 'VIEW_UID')
                    seen.add(uid)
                if w == 'forward':
                    cards = sheet(data, arm, t)
                    check([r['case'] for r in cards] == [
                        'D05', 'D06', 'D11', 'D12', 'H01', 'H02'], 'VIEW_MATRIX')
                    check(len(cards) == 6
                          and all(accounts[r['product']]['run_id'] == r['run_id'] for r in cards
                                  if r['case'].startswith('D')), 'VIEW_CARDS')
    n = len(seen) // len(NAMES)
    check(data['counts'] == dict(all=len(seen), new=n * (len(NAMES)-1), supplement=n * len(report.extension.ARMS),
                                 timing=n * len(report.timing.ARMS))
          and len(data['review']) == 6 * len(NAMES) * len(ui.COSTS), 'VIEW_COUNT')
    return data


def sheet(data, arm, t):
    return [r for r in data['review'] if r['arm'] == arm and r['tick'] == int(t)]


def calibration(rows):
    entries = [r for r in rows if r['case'].startswith('D')]
    matrix = []
    for r in entries:
        title = f"{escape(r['case'])}　{escape(r['contract'])} {escape(r['frequency'])}"
        matrix.append((title, cases.LABEL[r['side']], cases.LABEL[r['target']], BLOCKED.get(r['reason'], cases.action(r)),
                       '是' if r['selected'] else '否', '是' if r['ordered'] else '否', cases.receipt(r)))
    same = sum(r['target'] == r['prediction'] for r in entries)
    holding = []
    for r in rows:
        if r['case'].startswith('H'):
            action = cases.LABEL[r['prediction']] if r['prediction'] else '无相同持仓，不评分'
            holding.append((r['case'], cases.LABEL[r['target']], action))
    return (f'<h2>原批注 · 入场动作一致 {same} / 4</h2>'
            '<p>仅四张 60 分钟入场图可比，另八张周期不同。旧图已用于校准。原时刻选中后仍需核对下单与实际首开。持仓图要求相同首开和管理时点。</p>'
            + grid(('案例', '方向', '批注', '原时刻判断', '选中', '下单', '本次首开'), matrix)
            + grid(('持仓图', '批注', '可比动作'), holding))


def split(cell, arm, stable):
    rows, effects = [], []
    for k, label in PATHS.items():
        r = cell['paths'][k]
        c = cell['causes'][k]
        held = c['total']
        wins = rate(dict(wins=r['wins'], closed=r['count']))
        rows.append((label, f"{r['wins']} / {r['count']}", wins, cash(r['net']), len(r['positive']),
                     cash(r['without_best']), rate(held), held['losses'], c['third_mark']['positive']['losses']))
    table = grid(('首开类型', '全部净赢 / 已平', '净胜率', '已平净额', '盈利品种', '去最强后', '守住组胜率',
                  '守住后亏损', '其中第三根浮盈'), rows)
    if arm == DEFAULT:
        return table
    matched = cell['matched']
    for k, label in dict(all='合计', **PATHS).items():
        m = matched[k]
        effects.append((label, m['count'], m['changed'], m['fixed'], m['lost'], cash(m['net'])))
    a = matched['all']
    return (table + '<h2>与原组对照 · 同一笔首开</h2>'
            '<p>只配对两组都守住且已平的轮次，要求合约、方向、信号时点、首开周期、路径、成交时点、价和量相同。'
            f"另有原组独有 {a['removed']} 轮、本组独有 {a['added']} 轮、首开明细不同 {a['different']} 轮。"
            '净额差只涵盖配对部分。</p>'
            + grid(('类型', '可配对', '净额变化轮数', '非赢转赢', '赢转非赢', '配对净额差（元）'), effects)
            + f"<p>两个开发窗口各两档成本中，本方案同时改善胜率、两种净额、已平盈利品种数且回撤中位数不升的有 "
            f"{stable['combined']} / 4 组。迁移组另外核对。</p>")


def recover(table):
    rows = []
    for arm, name in NAMES.items():
        r = table[arm]['fixed']
        rows.append((name, r['matched'], r['matched_losses'], r['fixed'], r['lost'], r['missing_losses'],
                     r['different_losses'], cash(r['net'])))
    ref = table[DEFAULT]['fixed']
    return (f"<h2>原组第三根浮盈的 {ref['count']} 笔，换规则会怎样</h2>"
            f"<p>这批交易都守住了突破位，原有 {ref['losses']} 笔最终净亏。"
            f"其中顺势且首开至少两手的有 {ref['trend_multi_losses']} 笔。"
            "只跟踪相同首开且都已平的交易，提前平仓仍可比。无对应已平轮或成交不同的亏损单不计作转赢。</p>"
            + grid(('方案', '同首开', '其中原亏', '亏转赢', '赢转非赢', '原亏无对应已平轮', '原亏首开不同', '配对净额差'), rows))


def diagnostics(cell):
    s, e, t = cell['signals'], cell['effects'], cell['total']
    flags = (f"<p>开仓候选 {s['approved']} 次，另被本项否决 {s['veto']} 次。"
             f"仲裁、仓位和执行限制后实际首开 {t['closed']+t['open_rounds']} 轮，"
             f"未平 {t['open_rounds']} 轮，追加成交 {t['additions']} 次。"
             f"顺势交日线 {e['day_transfers']} 次，延伸试仓交日线 {cell['counts'].get('transfer_FAR', 0)} 次。</p>")
    actions = []
    for k, label in [('harvest', '顺势减一手'), ('quick', '短做达标清仓'), ('far_exit', '延伸首次反破')]:
        if k + '_requests' in e:
            actions.append((label, *(e[k + '_' + x] for x in ('requests', 'fills', 'unfilled'))))
    slices = []
    for k, label in SLICES.items():
        r = cell['slices'][k]
        slices.append((label, f"{r['wins']} / {r['count']}", rate(dict(r, closed=r['count'])), cash(r['net'])))
    return (flags + grid(('新增动作', '申请', '原生成交', '未成交'), actions)
            + '<h2>入场质量 · 实际已平交易</h2><p>前三行按空间分组，随后两行按震荡条件分组。'
              '最后一行单列顺势追价，组间有重叠。未发现阻力不能证明空间足够。</p>'
            + grid(('信号时的条件', '净赢 / 已平', '净胜率', '已平净额'), slices))


def detail(w, t, arm, data):
    table = data['tables'][w][t]
    cell = table[arm]
    rows = []
    for p in ui.products(w):
        if p not in cell['accounts']:
            continue
        r = cell['accounts'][p]
        label = f'<details><summary>{escape(ui.PRODUCT_LABELS[p])}</summary><code>{r["run_id"]}</code></details>'
        delta = D(r['closed_net']) - D(table[DEFAULT]['accounts'][p]['closed_net'])
        rows.append((label, *ui.metrics(r), cash(delta), f"{D(r['drawdown_pct']):.2f}%", cash(r['fees'])))
    listing = grid(('展开看回测编号', '净赢 / 已平', '净胜率', '已平净额', '含未平净额', '较原组已平增减',
                    '日末最大回撤', '费用'), rows)
    extra = calibration(sheet(data, arm, t)) if w == 'forward' else ''
    amount = cash(cell['without_trade']) if cell['without_trade'] is not None else '—'
    hidden = '' if arm == DEFAULT else ' hidden'
    time = '　／　'.join(map(cash, cell['total']['thirds']))
    outcomes = prior.outcomes(cell).replace(report.extension.WARN, '延伸一手收破前根极值')
    return (f'<section data-arm="{arm}"{hidden}><h2>{NAMES[arm]} · 信号和成交</h2>{diagnostics(cell)}'
            f'<h2>突破守住以后</h2>{outcomes}<h2>区分短做和持有</h2>'
            f"{split(cell, arm, data['stability'][arm])}{extra}"
            f'<h2>各品种独立账户</h2><p>剔除净额最高的一轮后，已平净额为 {amount} 元。'
            f'按交易日将本窗口分为三段，含未平净额依次为 {time} 元。各段延续同一账户。</p>'
            f"{listing}{prior.footprint(cell, data['stability'][arm], w)}</section>")


def render(data, pin):
    def select(key, label, choices, default):
        options = ''.join(f'<option value="{k}"{" selected" if k == default else ""}>{v}</option>'
                          for k, v in choices.items())
        return f'<label>{label}<select id="{key}">{options}</select></label>'

    controls = (select('period', '研究窗口', ui.WINDOWS, 'forward') + select('cost', '单边滑点', ui.COSTS, '1')
                + select('arm', '下方品种明细', NAMES, DEFAULT))
    panels = []
    for w in ui.WINDOWS:
        gap = ''
        if w == 'transfer':
            gaps = [escape(ui.PRODUCT_LABELS[p] + ' · ' + ui.REASONS.get(v['reason'], v['reason']))
                    for p, v in data['missing'].items()]
            gap = '<aside>缺证品种仍计入品种分母，不计作零交易。' + '。'.join(gaps) + '</aside>'
        for t in ui.COSTS:
            hidden = '' if (w, t) == ('forward', '1') else ' hidden'
            summary = ui.overview(data['tables'][w][t], NAMES)
            views = ''.join(detail(w, t, a, data) for a in NAMES)
            panels.append(f'<article data-window="{w}" data-cost="{t}"{hidden}>{gap}'
                          f'<section><h2>十项单独调整与原组对照</h2>{summary}'
                          f'{recover(data["tables"][w][t])}</section>'
                          f'{views}</article>')
    return (ui.PAGE.replace('入场质量与跨品种检验', '60 分钟入场与盈利保护')
            .replace('两个开发窗均已使用。', '各项单独对照原组。两项延伸补验与最后的分拆来自已见样本。两个开发窗均已使用。')
            .replace('</style>', 'section h2:not(:first-child){margin-top:22px}</style>')
            .replace('@@FILTERS@@', controls).replace('@@PANELS@@', ''.join(panels)).replace('@@PIN@@', pin))


def main(pin):
    data = read(pin)
    raw = render(data, pin).encode()
    path = report.run.ROOT / f'view-{pin}.html'
    check(path == path.resolve(), 'VIEW_PATH')
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent) as temp:
            temp.write(raw)
            temp.flush()
            try:
                path.hardlink_to(temp.name)
            except FileExistsError:
                pass
    check(path.resolve() == path and path.read_bytes() == raw, 'VIEW_DRIFT')
    print(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('pin')
    args = parser.parse_args()
    main(args.pin)
