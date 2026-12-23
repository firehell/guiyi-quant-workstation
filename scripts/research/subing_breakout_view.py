"""Local, immutable viewer of one reconciled 60m study. No access to the execution engine."""
import argparse
from decimal import Decimal as D
from html import escape
import json
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_view as ui, subing_four_view as cases, subing_breakout_report as report
from scripts.research import subing_carry_view as prior
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_view import PIN, cash, grid, rate

NAMES = dict(far_before='原组 · 保留分周期保护', short3='只加严短做至三倍', triple='全部要求三倍',
             inside='三倍或首破的 15 分钟放量', clock='高于同一时段常量', interest='持仓量同步增加',
             sync='短做须 30 分钟同向', start='顺势须符合启动条件', route='未启动时尝试转日内',
             joint='组合 · 分流加量价确认',
             skip_surge='补验 · 顺势三倍放弃', brief_surge='补验 · 顺势三倍尝试日内', unbacked='补验 · 三倍未增仓放弃')
DEFAULT = report.CONTROL
PATHS = prior.PATHS
BLOCKED = dict(BELOW_TRIPLE='本级不足三倍', INNER_UNKNOWN='内部分段缺证', NO_INNER_VOLUME='首破分段未放量',
               CLOCK_UNKNOWN='同一时段样本不足', CLOCK_LOW='未超过同时段常量',
               INTEREST_UNKNOWN='持仓量缺证', INTEREST_NOT_UP='持仓量没有增加',
               NO_TREND_START='启动条件未通过且未转短做', LOWER_UNKNOWN='30 分钟缺证', LOWER_CONFLICT='30 分钟不同向',
               TREND_SURGE='顺势三倍放弃', SURGE_NOT_BACKED='三倍量但持仓量未增')
EXPLAIN = dict(
    far_before='均线同侧收破前四根极值且增量，沿用原交叉、上级、空间及风险条件。延伸一手交给日线前反破即退，交接后按日线管理。',
    short3='只改变原日内短做，从两倍提高到三倍前量。普通顺势和延伸规则保持原样。',
    triple='普通顺势和日内均要求本根量至少达到前根三倍。原延伸仍须满足双重三倍条件。',
    inside='本级不足三倍时，只看首次收破同一边界的 15 分钟柱。同日可比且至少三倍前量才放行。仍等本级收完。',
    clock='本级量超过同实月连续主力段此前五个交易日同收盘时刻的中位数。',
    interest='本级末分钟持仓量高于上根末分钟。成交量和持仓量分别判断。',
    sync='日内短做要求严格在先的最近 30 分钟收盘也在 EMA21 的正确一侧。',
    start='普通顺势须收破已确认的最近同向摆动点，且 EMA21 刚转向或前一日线 DIF 与 DEA 之差同向。',
    route='未通过启动条件的普通顺势，若仍符合近交点、两倍前量等短做门槛，改走一手日内。否则放弃。',
    joint='先按启动条件分流，再要求本级或内部首次突破放量。所有日内短做还要 30 分钟同向。',
    skip_surge='事后补验。只放弃达到三倍前量的普通顺势机会，日内与延伸一手不变。',
    brief_surge='事后补验。达到三倍前量的普通顺势机会，符合原短做条件就转为一手日内，否则放弃。',
    unbacked='事后补验。所有路径只拦截达到三倍前量且可证持仓量未增的机会。持仓量缺证时保持原判。')
SLICES = {
    '比较前量': dict(small='增量但不足两倍', two='两倍至不足三倍', three='三倍及以上',
                 inner_yes='不足三倍 · 首破分段三倍', inner_no='不足三倍 · 首破分段未达', inner_unknown='不足三倍 · 首破分段缺证'),
    '辨认常量与增仓': dict(clock_yes='高于同时段常量', clock_no='未高于常量', clock_unknown='同一时段缺证',
                    triple_clock_yes='三倍且高于常量', triple_clock_no='三倍但未高于常量',
                    triple_clock_unknown='三倍但常量缺证', interest_yes='增仓', interest_no='持仓量不变或持仓减少',
                    interest_unknown='持仓量缺证', triple_interest_yes='三倍且增仓', triple_interest_no='三倍但未增仓'),
    '日内短做': dict(TACTICAL_two='短做 · 两倍至不足三倍', TACTICAL_three='短做 · 三倍及以上',
                 lower_yes='30 分钟同向', lower_no='30 分钟不同向', lower_unknown='30 分钟缺证'),
    '普通顺势': dict(TREND_small='顺势 · 增量不足两倍', TREND_two='顺势 · 两倍至不足三倍', TREND_three='顺势 · 三倍及以上',
                 swing_yes='突破最近摆动点', swing_no='未破摆动点', turn_yes='均线刚转向', turn_no='均线未刚转向',
                 day_yes='日线动能同向', day_no='日线动能不同向', start='符合启动条件', nonstart='不符合启动条件',
                 can_route='未启动 · 可试日内', no_route='未启动 · 无法转日内')}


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
    check(data['counts'] == dict(all=len(seen), new=n * (len(NAMES)-1), control=n,
                                 supplement=n * len(report.surge.ARMS))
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


def split(cell):
    rows = []
    for k, label in PATHS.items():
        r = cell['paths'][k]
        c = cell['causes'][k]
        held = c['total']
        wins = rate(dict(wins=r['wins'], closed=r['count']))
        rows.append((label, f"{r['wins']} / {r['count']}", wins, cash(r['net']), len(r['positive']),
                     cash(r['without_best']), rate(held), held['losses'], c['third_mark']['positive']['losses']))
    table = grid(('首开类型', '全部净赢 / 已平', '净胜率', '已平净额', '盈利品种', '去最强后', '守住组胜率',
                  '守住后亏损', '其中第三根浮盈'), rows)
    return table


def diagnostic(cell, arm):
    s, e, t = cell['signals'], cell['effects'], cell['total']
    counts = '　'.join(f'{v} {s[k]}' for k, v in BLOCKED.items() if s.get(k))
    check(sum(s.get(k, 0) for k in BLOCKED) == s['rejected'], 'VETO_LABEL')
    extra = f'<p>{counts}</p>' if counts else ''
    if arm == 'unbacked':
        extra += (f"<p>三倍量但持仓量缺证时保留 {s['missing_oi']} 个信号，"
                  f"实际首开 {s['missing_oi_opened']} 轮，已平 {s['missing_oi_closed']} 轮。</p>")
    return (f"<p>{EXPLAIN[arm]}</p><p>允许开仓 {s['approved']} 次，其中顺势转为日内 {s['rerouted']} 次。"
            f"相对原组放弃 {s['rejected']} 次。实际首开 {t['closed']+t['open_rounds']} 轮，期末未平 {t['open_rounds']} 轮。"
            f"延伸一手首次反破申请 {e['far_exit_requests']} 次，成交 {e['far_exit_fills']} 次。"
            f"延伸交日线 {cell['counts'].get('transfer_FAR', 0)} 次。</p>{extra}")


def slices(cell):
    def group(r):
        return f"{r['wins']} / {r['count']}", rate(dict(r, closed=r['count']))

    tables = []
    for name, labels in SLICES.items():
        rows = []
        for key, label in labels.items():
            r = cell['slices'].get(key)
            if r:
                rows.append((label, *group(r), cash(r['net']), cash(r['without_trade']), *group(r['held']),
                             r['unknown'], f"{r['positive']} / {r['active']}"))
            else:
                rows.append((label, '0 / 0', *['—'] * 7))
        tables.append(grid((name, '净赢 / 已平', '净胜率', '已平净额', '去最大单后',
                            '守住组净赢 / 已平', '守住组胜率', '后续缺证', '盈利 / 有交易品种'), rows))
    return ('<details class="diagnosis"><summary>按原组实际成交拆解放量、日内和趋势</summary>'
            '<p>分组可以重叠。守住指信号后连续三根同级收盘都在突破边界外，仅供事后分析。后续不足三根单列。'
            '分组没有重跑账户，筛选后的账户见上表。</p>' + ''.join(tables) + '</details>')


def contrast(table):
    def pair(r):
        return f"{r['wins']} / {r['count']}　{cash(r['net'])}"

    rows = []
    for arm, name in NAMES.items():
        if arm == DEFAULT:
            continue
        item = table[arm]
        for field in ('compare', 'increment'):
            if field not in item:
                continue
            r = item[field]['rounds']
            label = name if field == 'compare' else f"{name} 相对 {NAMES[item[field]['reference']]}"
            common = D(r['shared_current']['net']) - D(r['shared_base']['net'])
            rows.append((label, pair(r['removed']), pair(r['added']), cash(common), cash(r['delta']), r['largest_missing']))
    return ('<details><summary>查看放弃、新增和共同交易的净额变化</summary>'
            '<p>默认相对原组。单列小周期放量和转日内带来的增量。按合约、方向、周期、信号和首开成交时刻对应已平轮，'
            '共同交易的数量或后续管理可能变化。最后一列统计参照组各品种最大盈利交易中缺少对应已平轮的笔数，含并列。</p>'
            + grid(('调整项', '仅参照组 · 赢 / 平及净额', '仅本组 · 赢 / 平及净额', '共同轮净额差',
                    '全部净额差', '缺少最大盈利单'), rows) + '</details>')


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
    outcomes = prior.outcomes(cell).replace(report.run.control.previous.WARN, '延伸一手收破前根极值')
    return (f'<section data-arm="{arm}"{hidden}><h2>{NAMES[arm]} · 信号和成交</h2>{diagnostic(cell, arm)}'
            f'<h2>突破守住以后</h2>{outcomes}<h2>区分短做和持有</h2>'
            f"{split(cell)}{extra}"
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
            summary = ui.overview(data['tables'][w][t], {k: NAMES[k] for k in report.INITIAL})
            supplement = ui.overview(data['tables'][w][t], {k: NAMES[k] for k in report.surge.ARMS})
            views = ''.join(detail(w, t, a, data) for a in NAMES)
            panels.append(f'<article data-window="{w}" data-cost="{t}"{hidden}>{gap}'
                          f'<section><h2>原组与九项入场对照</h2>{summary}'
                          f'<h2>事后补验 · 同一原组</h2><p>这三项源于上表样本的归因，不能算作独立验证。</p>{supplement}'
                          f'{contrast(data["tables"][w][t])}{slices(data["tables"][w][t][DEFAULT])}</section>'
                          f'{views}</article>')
    return (ui.PAGE.replace('入场质量与跨品种检验', '60 分钟放量突破与趋势启动')
            .replace('两个开发窗均已使用。', '沿用分周期盈利保护，只调整入场。九项初试后追加三项事后检验。两个开发窗均已使用。')
            .replace('</style>', 'section h2:not(:first-child){margin-top:22px}section>details{margin:18px 0}section>details>summary{font-weight:bold;cursor:pointer}</style>')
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
