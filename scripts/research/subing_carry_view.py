"""Local, immutable viewer of one reconciled carry report. No access to the execution engine."""
import argparse
from decimal import Decimal as D
from html import escape
import json
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_view as ui, subing_four_view as cases, subing_carry_report as report
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_view import PIN, cash, grid, rate

NAMES = dict(probe='原管理', short_time='短做 · 第三根无浮盈退出', short_warn='短做 · 首次反破退出',
             trend_time='顺势 · 第五根无浮盈退出', trend_floor='顺势 · 达标后保护成本',
             trend_early='顺势 · 三根后可交接', trend_local='顺势 · 全程本级')
DEFAULT = 'probe'
PATHS = dict(TACTICAL='日内短做', TREND='顺势持有', FAR='延伸试仓')
THIRD = dict(positive='仍持有 · 浮盈', negative='仍持有 · 浮亏', flat='仍持有 · 持平',
             unknown='仍持有 · 缺少可比收盘', by_third='此前或同刻已平', not_opened='尚未收到首开成交')
REASONS = dict(B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21='管理周期收破 EMA21', TRAILING_CLOSE='收盘触及移动保护',
               C017_R05_COMPLETED_CLOSE_ABOVE_FIXED_PRE_ENTRY_DAY_HIGH='收破入场前当日高点',
               BREADTH_MEAN_RANGE_CLOSE='短目标止盈', RANK1_CHANGED_CLOSE_OLD='换月清旧仓',
               COUNTERTREND_CLEAR_AT_1450='逆势尾盘清仓', TACTICAL_CLEAR_AT_1450='短做尾盘清仓',
               P11_60M_HELD_SIX_OR_MORE_CURRENT_REMAINING_LOSS='60 分钟六根后浮亏',
               P9_MANAGEMENT_CLOSE_REACHED_INITIAL_PROTECTION='初始止损', DAILY_NO_PROFIT='日线三根未盈利',
               P14_CURRENT_15M_OR_30M_LOSS_AT_1450='15 或 30 分钟尾盘浮亏',
               P12_SHORT_PERIOD_PRE_CLOSE_CURRENT_REMAINING_LOSS='尾盘浮亏',
               S2_OPPOSITE_EDGE_AFTER_REENTRY_PROXY='重回平台后破反侧边界',
               T6_SIX_FULL_60M_AFTER_HANDOVER_CURRENT_REMAINING_LOSS='接管后六小时浮亏',
               SHORT_FIRST_ADVERSE_CLOSE='短做首次反破', SHORT_THIRD_CLOSE_NO_PROFIT='短做第三根无浮盈',
               TREND_FIFTH_CLOSE_NO_PROFIT='顺势第五根无浮盈')


def read(pin):
    check(PIN.fullmatch(pin), 'VIEW_PIN')
    path = report.run.ROOT / f'report-{pin}.json'
    check(path == path.resolve() and path.is_file(), 'VIEW_SOURCE')
    data = json.loads(path.read_bytes())
    check(digest(data) == pin and data['identity'] == report.run.identity()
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
                        *[f'D{i:02}' for i in range(1, 13)], 'H01', 'H02'], 'VIEW_MATRIX')
                    check(len(cards) == 14
                          and all(accounts[r['product']]['run_id'] == r['run_id'] for r in cards
                                  if r['case'].startswith('D')), 'VIEW_CARDS')
    check(data['counts'] == dict(all=len(seen), new=len(seen) // len(NAMES) * len(report.run.ARMS)), 'VIEW_COUNT')
    return data


def sheet(data, arm, t):
    return [r for r in data['review'] if r['arm'] == arm and r['tick'] == int(t)]


def calibration(rows):
    entries = [r for r in rows if r['case'].startswith('D')]
    matrix = []
    for r in entries:
        title = f"{escape(r['case'])}　{escape(r['contract'])} {escape(r['frequency'])}"
        matrix.append((title, cases.LABEL[r['side']], cases.LABEL[r['target']], cases.action(r),
                       '是' if r['selected'] else '否', '是' if r['ordered'] else '否', cases.receipt(r)))
    same = sum(r['target'] == r['prediction'] for r in entries)
    holding = []
    for r in rows:
        if r['case'].startswith('H'):
            action = cases.LABEL[r['prediction']] if r['prediction'] else '无相同持仓，不评分'
            holding.append((r['case'], cases.LABEL[r['target']], action))
    return (f'<h2>原批注 · 入场动作一致 {same} / 12</h2>'
            '<p>批注已用于校准。原时刻选中后仍需核对下单与实际首开。持仓图要求相同首开和管理时点。</p>'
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
    counts, matched = cell['counts'], cell['matched']
    note = (f"<p>按首开信号归类。顺势接管 {counts.get('transfer_TREND', 0)} 次，其中提前接管 "
            f"{counts.get('early', 0)} 次。延伸接管 {counts.get('transfer_FAR', 0)} 次。"
            f"本次新增退出条件触发 {counts.get('exit_signal', 0)} 次，收紧成本保护 {counts.get('floor', 0)} 次。</p>")
    if arm == DEFAULT:
        return table + note
    for k, label in dict(all='合计', **PATHS).items():
        m = matched[k]
        effects.append((label, m['count'], m['changed'], m['fixed'], m['lost'], cash(m['net'])))
    a = matched['all']
    return (table + note + '<h2>与原管理对照 · 同一笔首开</h2>'
            '<p>只配对两组都守住且已平的轮次，要求合约、方向、信号时点、首开周期、路径、成交时点、价和量相同。'
            f"另有原组独有 {a['removed']} 轮、本组独有 {a['added']} 轮、首开明细不同 {a['different']} 轮。"
            '净额差只涵盖配对部分。</p>'
            + grid(('类型', '可配对', '净额变化轮数', '非赢转赢', '赢转非赢', '配对净额差（元）'), effects)
            + f"<p>两个开发窗口各两档成本中，本方案同时改善胜率、两种净额、已平盈利品种数且回撤中位数不升的有 "
            f"{stable['combined']} / 4 组。迁移组另外核对。</p>")


def outcomes(cell):
    g = cell['causes']['all']
    total, timing, fee = g['total'], g['timing'], g['fee_erased']['yes']
    rows, reasons = [], []
    for k, label in THIRD.items():
        r = g['third_mark'][k]
        rows.append((label, r['closed'], r['wins'], r['losses'], r['flat'], rate(r), cash(r['loss_net']), cash(r['net'])))
    for k, r in sorted(g['reason'].items(), key=lambda pair: -pair[1]['losses']):
        after = g['timed_reason'].get('after_third/' + k, {})
        up = g['third_reason'].get('positive/' + k, {})
        name = escape('、'.join(REASONS.get(z, z) for z in k.split('、')))
        reasons.append((name, r['closed'], r['losses'], after.get('losses', 0), up.get('losses', 0),
                        cash(r['loss_net']), cash(r['net'])))
    return (f"<aside>首开信号后连续三根同级收盘守住此前四根边界的已平交易共 {total['closed']} 轮，"
            f"净赢 {total['wins']} 轮，净亏 {total['losses']} 轮，持平 {total['flat']} 轮。"
            f"第三根收完仍持仓 {timing['after_third']['closed']} 轮。"
            f"整轮含滑点、扣费前盈利但扣费后未赢 {fee['closed']} 轮。</aside>"
            '<p>第三根的浮盈按当时剩余仓位的实际成本计算，未扣费，不含已减仓的盈亏。收盘处于成交交接期间则不推测。'
            '净额按最终已平整轮计算。守住与否只作事后归因。</p>'
            + grid(('第三根收盘时', '已平', '净赢', '净亏', '持平', '净胜率', '亏损轮合计', '全部净额'), rows)
            + '<h2>最后一次平仓的原因</h2><p>以清掉剩余仓位的实际成交为准。原因可以定位亏损落在哪里，'
              '提前退出的效果要另看同一首开配对和全部账户。</p>'
            + grid(('最终退出原因', '已平', '净亏', '其中第三根仍持仓', '其中第三根浮盈', '亏损轮合计', '全部净额'), reasons))


def footprint(cell, stable, window):
    rows = []
    for p in ui.products(window):
        if p not in cell['checks']:
            continue
        parts = cell['checks'][p]['paths']
        stats = []
        for k in PATHS:
            r = parts[k]
            stats.extend((f"{r['wins']} / {r['count']}", cash(r['net'])))
        rows.append((escape(ui.PRODUCT_LABELS[p]), *stats))
    title = ['品种']
    for label in PATHS.values():
        title.extend((label + ' · 赢 / 平仓', '净额'))
    note = ''
    if window != 'transfer':
        items = []
        for k, label in dict(all='整组', **PATHS).items():
            products = stable['positive'] if k == 'all' else stable['path_positive'][k]
            names = '、'.join(escape(ui.PRODUCT_LABELS[p]) for p in products) or '无'
            items.append(label + '　' + names)
        note = ('<aside>两个开发窗、两档成本都已平净盈利的品种<br>' + '<br>'.join(items)
                + '<br>交集是历史描述，单笔大盈利也可能改变结果。不同路径占用同一账户，不代表拆开运行的收益。</aside>')
    return ('<h2>品种与首开类型</h2>' + note + grid(title, rows))


def detail(w, t, arm, data):
    cell = data['tables'][w][t][arm]
    rows = []
    for p in ui.products(w):
        if p not in cell['accounts']:
            continue
        r = cell['accounts'][p]
        label = f'<details><summary>{escape(ui.PRODUCT_LABELS[p])}</summary><code>{r["run_id"]}</code></details>'
        rows.append((label, *ui.metrics(r), f"{D(r['drawdown_pct']):.2f}%", *ui.periods([r])))
    listing = grid(('展开看回测编号', '净赢 / 已平', '净胜率', '已平净额', '含未平净额', '日末最大回撤',
                    '15 分钟', '30 分钟', '60 分钟'), rows)
    periods = []
    for f in ui.PERIODS:
        r = cell['by']['frequency'].get(f, dict(count=0, wins=0, net='0'))
        r = dict(r, closed=r['count'])
        periods.append((f, f"{r['wins']} / {r['closed']}", rate(r), cash(r['net'])))
    by_time = grid(('首开周期', '净赢 / 已平', '净胜率', '已平净额'), periods)
    extra = calibration(sheet(data, arm, t)) if w == 'forward' else ''
    amount = cash(cell['without_trade']) if cell['without_trade'] is not None else '—'
    hidden = '' if arm == DEFAULT else ' hidden'
    return (f'<section data-arm="{arm}"{hidden}><h2>{NAMES[arm]} · 突破守住以后</h2>'
            f'{outcomes(cell)}<h2>区分短做和持有</h2>'
            f"{split(cell, arm, data['stability'][arm])}{extra}"
            f'<h2>品种和周期</h2>{by_time}'
            f'<p>各周期共用本品种账户。按首开归类。全组剔除净额最高的一轮后，已平净额为 {amount} 元。</p>'
            f"{listing}{footprint(cell, data['stability'][arm], w)}</section>")


def supplement(pin, hour, data):
    from scripts.research import subing_carry_hour as run
    check(PIN.fullmatch(hour) and pin == run.OBSERVATION, 'HOUR_PIN')
    path = run.ROOT / f'summary-{hour}.json'
    check(path == path.resolve() and path.is_file(), 'HOUR_PATH')
    raw = json.loads(path.read_bytes())
    check(digest(raw) == hour and raw['identity'] == run.identity()
          and raw['tables'].keys() == data['tables'].keys(), 'HOUR_DIGEST')
    seen = {a['run_id'] for costs in data['tables'].values() for table in costs.values()
            for row in table.values() for a in row['accounts'].values()}
    initial = len(seen)
    for w, costs in raw['tables'].items():
        check(costs.keys() == ui.COSTS.keys(), 'HOUR_COSTS')
        for t, cells in costs.items():
            check(cells.keys() == {'plain60', 'trend_local'}, 'HOUR_ARMS')
            for row in cells.values():
                ref = data['tables'][w][t]['probe']
                check(row['accounts'].keys() == ref['accounts'].keys()
                      and row['total']['expected'] == ref['total']['expected'], 'HOUR_ACCOUNTS')
                for a in row['accounts'].values():
                    uid = a['run_id']
                    check(PIN.fullmatch(uid) and uid not in seen and a['closed'] == a['frequency']['60m']['closed'],
                          'HOUR_RUN')
                    seen.add(uid)
    check(raw['counts'] == dict(all=len(seen)-initial, new=(len(seen)-initial)//2), 'HOUR_COUNT')
    return raw


def hour_detail(extra, w, t):
    if not extra:
        return ''
    table = extra['tables'][w][t]
    summary, ledger = [], []
    for key, name in [('plain60', '原管理'), ('trend_local', '顺势留本级')]:
        cell = table[key]
        total = cell['total']
        marks = cell['causes']['all']['third_mark']['positive']
        summary.append((name, *ui.metrics(total), f"{marks['losses']} / {marks['closed']}", f"{total['closed_positive']} / {total['expected']}",
                        cash(total['closed_without_best']), cash(cell['without_trade']), f"{D(total['median_dd']):.2f}%"))
    for p in ui.products(w):
        if p not in table['plain60']['accounts']:
            continue
        a, b = (table[k]['accounts'][p] for k in ('plain60', 'trend_local'))
        label = (f'<details><summary>{escape(ui.PRODUCT_LABELS[p])}</summary>原管理<code>{a["run_id"]}</code>'
                 f'顺势留本级<code>{b["run_id"]}</code></details>')
        ledger.append((label, *ui.metrics(a)[:3], *ui.metrics(b)[:3], cash(D(b['closed_net']) - D(a['closed_net']))))
    return ('<section class="hour"><h2>补验 · 只用 60 分钟入场</h2><p>看到混合账户的周期归因后追加。单独重跑，只关闭顺势到日线的交接。'
            '两组都允许延伸试仓按原规则交接。方案选择只影响主比较。</p>'
            + grid(('管理方式', '净赢 / 已平', '净胜率', '已平净额', '含未平净额', '转亏 / 守住且第三根浮盈',
                    '已平盈利品种', '去最强品种',
                    '去最佳单笔', '回撤中位数'), summary)
            + '<details><summary>展开纯 60 分钟品种对照与回测编号</summary>'
            + grid(('品种', '原组赢 / 平仓', '原胜率', '原已平净额', '留本级赢 / 平仓', '新胜率', '新已平净额', '净额增减'),
                   ledger) + '</details></section>')


def render(data, pin, extra=None, hour=None):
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
                          f'<section><h2>六种退出与原管理对照 · 全部首开</h2>{summary}</section>'
                          f'{hour_detail(extra, w, t)}{views}</article>')
    if hour:
        pin += '</code><br>60 分钟补验摘要　<code>' + escape(hour)
    return (ui.PAGE.replace('入场质量与跨品种检验', '突破后的止损与持仓')
            .replace('</style>', 'section h2:not(:first-child){margin-top:22px}</style>')
            .replace('@@FILTERS@@', controls).replace('@@PANELS@@', ''.join(panels)).replace('@@PIN@@', pin))


def main(pin, hour=None):
    data = read(pin)
    extra = supplement(pin, hour, data) if hour else None
    raw = render(data, pin, extra, hour).encode()
    path = report.run.ROOT / f'view-{hour or pin}.html'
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
    parser.add_argument('--hour')
    args = parser.parse_args()
    main(args.pin, args.hour)
