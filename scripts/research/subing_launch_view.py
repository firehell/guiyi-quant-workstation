"""Local, immutable viewer of one reconciled launch report. No access to the execution engine."""
import argparse
from decimal import Decimal as D
from html import escape
import json
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_view as ui, subing_four_view as cases, subing_launch_report as report
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_view import PIN, cash, grid, rate

NAMES = dict(probe='原完整入场', lead='前十根均线同向', daily='顺日线方向筛选',
             swing='即刻突破前高低', confirm='突破或等三根')
WHY = dict(LEAD_SLOPE='前十根斜率未同向', DAILY_WARMUP='日线预热不足', DAILY_OPPOSED='日线同时反向',
           SWING_NOT_BROKEN='结构突破未确认', OBSERVE_THREE='观察三根')
DEFAULT = 'confirm'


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
                    check([r['case'] for r in cards] == [f'D{i:02}' for i in range(1, 13)]
                          and all(accounts[r['product']]['run_id'] == r['run_id'] for r in cards), 'VIEW_CARDS')
    check(data['counts'] == dict(all=len(seen), new=len(seen) // len(NAMES) * len(report.run.ARMS)), 'VIEW_COUNT')
    return data


def sheet(data, arm, t):
    return [r for r in data['review'] if r['arm'] == arm and r['tick'] == int(t)]


def later_receipt(later):
    if not later:
        return '—'
    at = cases.local(later['at'])
    if later['action'] != 'OPEN':
        return at + ' 复核放弃'
    if later['filled']:
        check(later['selected'] and later['ordered'] and report.AT(later['fill_at']) > report.AT(later['at']),
              'LATER_CLOCK')
        result = cases.local(later['fill_at']) + ' 成交'
    else:
        result = '未选中' if not later['selected'] else '已下单未成交' if later['ordered'] else '未下单'
    return at + ' 复核通过，' + result


def calibration(rows):
    matrix = []
    for r in rows:
        more = later_receipt(r.get('later'))
        title = f"{escape(r['case'])}　{escape(r['contract'])} {escape(r['frequency'])}"
        matrix.append((title, cases.LABEL[r['side']], cases.LABEL[r['target']],
                       WHY.get(r['reason'], cases.action(r)), '是' if r['selected'] else '否',
                       '是' if r['ordered'] else '否', cases.receipt(r), more))
    same = sum(r['target'] == r['prediction'] for r in rows)
    return (f'<h2>批注复核 · 原时刻动作一致 {same} / 12</h2>'
            '<p>观察与放弃分开计。第三根的动作单独列出，已有持仓不算本次新开。批注已用于校准。</p>'
            + grid(('案例', '方向', '批注', '原时刻判断', '选中', '下单', '本次首开', '第三根复核'), matrix))


def outcomes(cell, arm):
    parts = cell['outcomes']
    items = []
    for key, label in [('edge', '原四根边界'), ('ema', 'EMA21')]:
        g = parts['all'][key]
        back, kept = g['returned'], g['held']
        count = back['closed'] + kept['closed']
        items.append((label, f"{back['closed']} / {count}", rate(dict(wins=back['closed'], closed=count)),
                      rate(back), cash(back['net']), rate(kept), cash(kept['net']), g['unknown']['closed']))
    explanation = ('<h2>三根内是否收回</h2><p>只看已平轮次。从实际首开的信号决策后算同级三根，'
                   '延迟入场从新决策重新计。收盘碰线或回到另一侧算收回。两行独立分类，缺证的轮次不计入比例。'
                   '这是事后归因，当时无法预知。</p>')
    note = ''
    if arm == 'confirm':
        s = cell['stages']
        r = parts['delayed']['total']
        note = (f"<aside>等待 {s.get('waiting', 0)} 个信号，抵达第三根 {s.get('third', 0)} 个，"
                f"复核允许 {s.get('third_pass', 0)} 个。延迟首开 {r['closed']+r['open']} 轮，"
                f"已平 {r['closed']} 轮，净赢 {r['wins']} 轮，已平净额 {cash(r['net'])} 元。"
                "与立即突破组的总差额还受持仓占用影响。</aside>")
    return note + explanation + grid(('判定依据', '收回 / 可验', '收回比例', '收回组胜率', '收回组净额',
                                      '守住组胜率', '守住组净额', '缺证'), items)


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
        r = cell['outcomes']['frequency'][f]['total']
        periods.append((f, f"{r['wins']} / {r['closed']}", rate(r), cash(r['net']), r['open']))
    by_time = grid(('首开周期', '净赢 / 已平', '净胜率', '已平净额', '未平'), periods)
    extra = calibration(sheet(data, arm, t)) if w == 'forward' else ''
    amount = cash(cell['without_trade']) if cell['without_trade'] is not None else '—'
    hidden = '' if arm == DEFAULT else ' hidden'
    return (f'<section data-arm="{arm}"{hidden}><h2>{NAMES[arm]} · 入场与持续性</h2>'
            f'{outcomes(cell, arm)}{extra}<h2>品种和周期</h2>{by_time}'
            f'<p>各周期共用本品种账户。按首开归类。全组剔除净额最高的一轮后，已平净额为 {amount} 元。</p>'
            f'{listing}</section>')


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
                          f'<section><h2>四种判断与原完整入场对照</h2>{summary}</section>{views}</article>')
    return (ui.PAGE.replace('入场质量与跨品种检验', '趋势启动与假突破')
            .replace('</style>', 'section h2:not(:first-child){margin-top:22px}</style>')
            .replace('@@FILTERS@@', controls).replace('@@PANELS@@', ''.join(panels)).replace('@@PIN@@', pin))


def main(pin):
    raw = render(read(pin), pin).encode()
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
    main(parser.parse_args().pin)
