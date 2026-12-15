"""Read-only, entry-level reconciliation of six JM Backtest Center native archives."""
from collections import Counter, defaultdict
from datetime import datetime as dt
from decimal import Decimal as D
import json
import csv
import sqlite3
from bisect import bisect_left
from contextlib import closing
from zoneinfo import ZoneInfo
from pathlib import Path
import sys

from app.backtest_center.codec import digest
from app.backtest_center.rollover_trial import _require

OUT = Path(__file__).resolve().parents[2] / 'output/subing-jm-v257'


def read(pin):
    _require(len(pin) == 64 and all(c in '0123456789abcdef' for c in pin), 'JM_PIN')
    data = json.loads((OUT / (pin + '.json')).read_bytes())
    s, r = data['snapshot'], data['result']
    _require(digest(s) == pin == data['run_id'] and digest(r) == data['result_sha256'], 'JM_SEAL')
    report, metrics = r['report'], r['summary']['metrics']
    variant = s['variant']
    _require(len(report['native_settlements']) == len(r['equity']) == 783 and len(report['rollovers']) == 9
             and report['terminal_position'] is None, 'JM_SCOPE_OR_OPEN_POSITION')
    decisions = {x['origin']: x for x in report['applications']}
    traces = {x['origin']: x for x in report['filters']}
    _require(len(traces) == 121 and len(decisions) == len(report['applications']), 'JM_APPLICATION_COUNT')
    for key, trace in traces.items():
        for i, check in enumerate(trace['checks']):
            allowed = check['v2'] and (variant == 'V2' or variant == 'V5' and check['side'] == 'LONG'
                                      or check['side'] == check['color'])
            _require(i == check['wait'] <= (4 if variant == 'V7' else 0)
                     and dt.fromisoformat(check['known60']) < dt.fromisoformat(check['at'])
                     and (i > 0 or check['at'] == key)
                     and allowed == (key in decisions and decisions[key]['at'] == check['at']), 'JM_LOOKAHEAD')
    fees, fills, exits = Counter(), {}, defaultdict(list)
    for f in report['native_fills']:
        _require(dt.fromisoformat(f['signal_bar_end']) < dt.fromisoformat(f['signal_available_at'])
                 < dt.fromisoformat(f['native_order_at']) == dt.fromisoformat(f['modeled_fill_at'])
                 < dt.fromisoformat(f['native_fill_at']) and f['native_trade_id'] not in fills, 'JM_FILL_CLOCK')
        fills[f['native_trade_id']] = f
        fees[f['trading_day']] += D(f['fee'])
    for trade in r['trades']:
        start, end = fills[trade['native_entry_id']], fills[trade['native_exit_id']]
        _require(start['position_effect'] == 'OPEN' and end['position_effect'] in ('CLOSE', 'CLOSE_TODAY')
                 and start['contract'] == end['contract'] == trade['contract'] and end['quantity'] == trade['quantity']
                 and start['direction'] == end['direction'] == trade['direction']
                 and start['modeled_fill_at'] < end['modeled_fill_at'], 'JM_LEGS')
        exits[trade['native_entry_id']].append(trade)
    pnl, waits = {}, {}
    for uid, trades in exits.items():
        start = fills[uid]
        key = start['origin']
        decision = decisions[key]
        _require(sum(t['quantity'] for t in trades) == start['quantity'] and key not in pnl
                 and dt.fromisoformat(decision['at']) == dt.fromisoformat(start['signal_bar_end'])
                 and decision['status'] == 'QUEUED', 'JM_ENTRY')
        pnl[key] = sum(D(t['net_pnl']) for t in trades)
        waits[key] = decision['wait']
    cash = peak = D(s['money_policy']['initial'])
    drawdown = D(0)
    yearly = Counter()
    for mark, e in zip(report['native_settlements'], r['equity'], strict=True):
        day = mark['trading_day']
        _require(day == e['trading_day'] and D(mark['previous_equity']) == cash
                 and fees[day] == D(mark['fees']) and D(e['equity']) == D(mark['equity']), 'JM_SETTLEMENT')
        value = D(e['equity'])
        yearly[day[:4]] += value - cash
        peak = max(value, peak)
        drawdown = max(drawdown, 1 - value / peak)
        cash = value
    _require(len(pnl) == metrics['trade_count']['value'] and len(fills) == len(pnl) + len(r['trades'])
             and sum(pnl.values()) == sum(yearly.values()) == cash - D(s['money_policy']['initial'])
             and abs(drawdown - D(metrics['max_drawdown']['value'])) < D('1e-20'), 'JM_TOTAL')
    print(variant, s['slippage_ticks'], 'fills', len(fills), 'fees', sum(fees.values()), 'rounds', stats(pnl),
          'DD%', round(drawdown * 100, 5), 'annual', dict(yearly), 'waits', Counter(waits.values()))
    return s, pnl, waits, traces, decisions


def stats(pnl):
    return (len(pnl), sum(x < 0 for x in pnl.values()), sum(x > 0 for x in pnl.values()), sum(pnl.values()))


def compare(baseline, candidate):
    base, p, _, _, _ = baseline
    s, q, waits, traces, decisions = candidate
    for k in ('source_run', 'inputs', 'rank1_digest', 'signals', 'v2', 'market', 'runner', 'adapter', 'execution',
              'rollover', 'research', 'money_policy'):
        _require(base[k] == s[k], 'JM_IDENTITY_' + k)
    skipped = {i: p[i] for i in p.keys() - q.keys() if i not in decisions}
    other = {i: p[i] for i in p.keys() - q.keys() if i in decisions}
    new = {i: q[i] for i in q.keys() - p.keys()}
    common = p.keys() & q.keys()
    waited = {i: q[i] for i in common if waits[i]}
    _require(all(p[i] == q[i] for i in common if not waits[i]), 'JM_COMMON_DRIFT')
    print(s['variant'], 'filtered', stats(skipped), 'other absent', stats(other), 'new', stats(new),
          'delayed before', stats({i: p[i] for i in waited}), 'after', stats(waited),
          'filter reasons', Counter(t['outcome'] for t in traces.values()))
    for side in ('LONG', 'SHORT'):
        keys = {k for k, v in traces.items() if v['side'] == side}
        print(side, 'before', stats({i: p[i] for i in p.keys() & keys}), 'after',
              stats({i: q[i] for i in q.keys() & keys}))


def check_colors(traces):
    """Compare every initial and waiting color to the center's independently published H1 transitions."""
    db_path = Path.home() / '.local/state/guiyi/backtest-center/research.sqlite3'
    with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)) as db:
        report, = db.execute("select report from bt_runs where run_id=? and status='SUCCEEDED'",
                             ('05cd623f11a848ffa029eddf2738a9d5',)).fetchone()
    flips = defaultdict(list)
    for row in json.loads(report)['attempts']:
        if row.get('signal_bar_end'):
            _require(row['action'] in ('BUILD', 'CLEAR'), 'JM_H1_ACTION')
            flips[row['contract']].append((dt.fromisoformat(row['signal_available_at']), row['action']))
    count = 0
    for trace in traces.values():
        events = flips[trace['contract']]
        times = [at for at, _ in events]
        for check in trace['checks']:
            i = bisect_left(times, dt.fromisoformat(check['at'])) - 1
            _require(i >= 0 and events[i][1] == ('BUILD' if check['color'] == 'LONG' else 'CLEAR'), 'JM_H1_COLOR')
            count += 1
    print('H1 matched', count)


def write_comparison(accounts, path):
    zone = ZoneInfo('Asia/Shanghai')
    statuses = {'QUEUED': '成交', 'SAME_CLOCK_CHANGE_OR_OCCUPIED': '占仓或同刻变动',
                'P7_PRODUCT_NET_LOSS_STREAK': '连亏暂停', 'REVERSED': '反向交叉', 'EXPIRED': '等待到期'}
    versions = ('V2', 'V5', 'V7')
    with path.open('w', encoding='utf-8-sig', newline='') as out:
        writer = csv.writer(out)
        writer.writerow(['单边滑点跳数', '原始信号北京时间', '实月', '方向', '原始牛哇60分钟'] +
                        [v + col for v in versions for col in ('结果', '等待根数', '整笔净损益元')])
        for ticks in (1, 2):
            for origin, trace in sorted(accounts['V2', ticks][3].items()):
                row = [ticks, dt.fromisoformat(origin).astimezone(zone).strftime('%Y-%m-%d %H:%M'),
                       trace['contract'], '多' if trace['side'] == 'LONG' else '空',
                       '黄' if trace['checks'][0]['color'] == 'LONG' else '蓝']
                for v in versions:
                    _, pnl, _, traces, decisions = accounts[v, ticks]
                    decision = decisions.get(origin)
                    if decision:
                        _require((decision['status'] == 'QUEUED') == (origin in pnl), 'JM_ORDER_DISPOSITION')
                        row.extend([statuses[decision['status']], decision['wait'], pnl.get(origin, '')])
                    else:
                        row.extend(['空头过滤' if v == 'V5' else statuses[traces[origin]['outcome']], '', ''])
                writer.writerow(row)


if __name__ == '__main__':
    accounts = {}
    for uid in sys.argv[1:]:
        record = read(uid)
        accounts[record[0]['variant'], record[0]['slippage_ticks']] = record
    _require(len(accounts) == len(sys.argv[1:]) == 6, 'JM_SIX_RUNS')
    check_colors(accounts['V7', 1][3])
    for variant in ('V2', 'V5', 'V7'):
        _require(accounts[variant, 1][3] == accounts[variant, 2][3], 'JM_FILTER_DRIFT')
    for ticks in (1, 2):
        for variant in ('V5', 'V7'):
            compare(accounts['V2', ticks], accounts[variant, ticks])
    write_comparison(accounts, OUT / 'JM-V2-V5-V7.csv')
