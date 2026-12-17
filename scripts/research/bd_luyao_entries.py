"""Read-only attribution of frozen F cycles. No order submission, simulation or parameter search."""
import argparse
from bisect import bisect_right
from collections import defaultdict
import csv
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

from app.backtest_center.codec import digest
from app.backtest_center.luyao_native import LuyaoLeg
from app.backtest_center.native_plus import _input_identity
from app.backtest_center.native_signal_bars import execution_days
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import NativeConfig, preflight
from app.backtest_center.store import RunStore
from app.services.strategy_center.bd_luyao import ARCHIVE_SHA256
from guiyi_quant.bd_luyao import AnchorBook, structure_stop
from scripts.research.bd_luyao_study import ARCHIVE, START, END, FUSION, ROOT, audit, settings


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


class History(LuyaoLeg):
    """Reuse the exact native leg constructor, including short session buckets and warmup."""
    def build_signals(self, identity, history):
        self.identity, self.history = identity, history


def contexts(leg, entries, tick):
    # Record the signal only at its original prefix, before observing execution or the exit.
    book = AnchorBook(leg.identity)
    indices, output = {}, {}
    for j, bar in enumerate(leg.history):
        book.advance(bar)
        indices[bar.bar_end.isoformat()] = j
        a = entries.get(bar.bar_end.isoformat())
        if a is None:
            continue
        close = D(str(bar.close))
        direction = a['direction']
        sign = 1 if direction == 'LONG' else -1
        event, value = book.select(direction, close)
        obstacle = book.pivots.nearest(close, direction)
        stop = structure_stop(value, tick, sign)
        check(a['trading_day'] == str(bar.trading_day) and j >= 21 and book.engine.prefix_digest == a['input_prefix_digest']
              and event.pattern_id == a['pattern_id'] and event.geometry.kind == a['pattern_kind']
              and ('TOUCH' if event.reason == 'TOUCH' else event.state.value) == a['trigger']
              and event.available_at.isoformat() == a['anchor_available_at']
              and event.available_at <= bar.available_at and bar.available_at.isoformat() == a['signal_available_at']
              and event.bar_end.isoformat() == a['anchor_at'] and value == D(a['anchor_price'])
              and stop == D(a['initial_stop']) and sign * (close - stop) > 0
              and (str(obstacle) if obstacle is not None else None) == a['reference_obstacle'], 'ENTRY_PREFIX')
        output[a['signal_id']] = signal_context(leg.history[j-21:j], close, sign, tick, stop, obstacle,
                                                j - indices[a['anchor_at']])
    check(len(output) == len(entries), 'MISSING_SIGNAL')
    return output


def signal_context(history, close, sign, tick, stop, obstacle, age):
    # All baselines end one completed bar before the signal.
    closes = [D(str(b.close)) for b in history]
    hi = [D(str(b.high)) for b in history[1:]]
    lo = [D(str(b.low)) for b in history[1:]]
    tr = sum(max(h, c) - min(l, c) for h, l, c in zip(hi, lo, closes[:-1], strict=True)) / 20
    width = max(hi) - min(lo)
    check(width > 0 and tr > 0 and age >= 0, 'UNDEFINED_CONTEXT')
    pos = (close - min(lo) if sign == 1 else max(hi) - close) / width
    r = sign * (close - stop)
    room = sign * (obstacle - close) / r if obstacle is not None else None

    def trend(period):
        delta = sign * (closes[-1] - closes[-1-period])
        return 'with' if delta > 0 else 'against' if delta < 0 else 'flat'

    return dict(signal_close=close, anchor_age=age, age_group='same' if not age else '1-6' if age <= 6 else '7+',
                trend6=trend(6), trend20=trend(20), location20=pos,
                location_group='beyond' if pos > 1 else 'edge' if pos >= D('.75') else 'inside',
                prior_tr20=tr, stop_ticks=r/tick, stop_tr=r/tr,
                width_group='<1' if r < tr else '1-2' if r < 2*tr else '2+',
                room_r=room, room_group='unknown' if room is None else '<2' if room < 2 else '2+')


def account_rows(store, env, record):
    r = store.research_publication(record['run_id'])
    snapshot, report = r['snapshot'], r['report']
    audited = record.copy()
    audit(audited, r, record.get('start', START), record.get('end', END))
    check(audited == record, 'PUBLICATION_CHANGED')
    proof = store.get(r['run_id'])['submission_identity']['selection_proof']
    roll = proof['rollover']
    check(digest(roll) == snapshot['input_sha256'] == proof['input_sha256'], 'INPUT_BINDING')
    tick, multiplier = D(snapshot['tick_size']), D(snapshot['contract_multiplier'])
    attempts = {a['signal_id']: a for a in report['attempts']}
    cycles = defaultdict(list)
    for trade in r['trades']:
        cycles[trade['cycle_id']].append(trade)
    fills = defaultdict(list)
    for f in report['native_fills']:
        fills[f['cycle_id']].append(f)
    check(fills.keys() == cycles.keys(), 'CYCLE_BINDING')
    # Exclude entire open cycles, including any previously realised tactical leg.
    pending = {t['cycle_id'] for t in r['trades'] if t['status'] == 'OPEN'}
    check(len(pending) == record['open_cycles'] and (not pending or 'start' in record), 'OPEN_COUNT')
    marked = sum(D(t['unrealized_pnl']) - D(t['fees']) if t['status'] == 'OPEN' else D(t['net_pnl'])
                 for key in pending for t in cycles.pop(key))
    rows = []
    for index, (leg, segment) in enumerate(zip(roll['legs'], snapshot['contract_segments'], strict=True)):
        cfg = NativeConfig.from_effective(leg['config'])
        sessions = {d: v for d,v in snapshot['selection_sessions'].items()
                    if str(cfg.warmup_start) <= d <= str(cfg.end)}
        packet = preflight(cfg, env.bundle_path(), sessions=sessions)
        costs = DatedCosts.load(env.costs_for(cfg.contract, FUSION), cfg.contract, execution_days(cfg, packet),
                                signal_frequency='30m', minimum_order_size=cfg.minimum_order_size,
                                verified_sessions=packet.sessions, fusion=True)
        check(cfg.contract == segment['contract'] and _input_identity(packet, costs) == leg['input_sha256']
              and packet.dataset_revision == leg['data_revision'], 'PHYSICAL_INPUT_CHANGED')
        engine = History(None, index, cfg, packet, costs, date.fromisoformat(segment['end']))
        entries = {attempts[k]['signal_bar_end']: attempts[k] for k in cycles
                   if attempts[k]['contract'] == cfg.contract
                   and attempts[k]['trading_day'][:10] >= segment['start']
                   and attempts[k]['trading_day'][:10] <= segment['end']}
        signals = contexts(engine, entries, tick)
        ends = list(packet.minutes)
        for cycle, context in signals.items():
            row = attribute(attempts[cycle], cycles[cycle], fills[cycle], ends, packet.minutes,
                            tick, multiplier, record['slippage_ticks'], engine.through, context)
            rows.append(dict(product=record['product'], run_id=r['run_id'], cycle_id=cycle, **row))
        costs.verify_unchanged()
        packet.verify_unchanged()
    check(len(rows) == record['trade_count'] and abs(sum(t['net'] for t in rows)+marked-D(record['net_pnl'])) < D('.01'),
          'CYCLE_RECONCILIATION')
    return rows


def attribute(signal, trades, fills, ends, minutes, tick, mult, slips, through, context):
    core = [f for f in fills if f['sleeve'] == 'core']
    first, last = core[0], core[-1]
    check(all(f['direction'] == signal['direction'] for f in fills)
          and first['signal_id'] == signal['signal_id'] and all(t['status'] == 'CLOSED' for t in trades),
          'WRONG_CYCLE')
    check(first['position_effect'] == 'OPEN' and sum(f['position_effect'] == 'OPEN' for f in core) == 1
          and last['position_effect'] != 'OPEN' and all(f['contract'] == signal['contract'] for f in fills),
          'CORE_ENTRY_OR_SCOPE')
    entry, stop = D(first['price']), D(signal['initial_stop'])
    sign = 1 if signal['direction'] == 'LONG' else -1
    risk = sign * (entry - stop)
    check(risk > 0 and entry + sign*risk == D(first['one_r']), 'INVALID_R')
    start, end = [datetime.fromisoformat(f['modeled_fill_at']) for f in (first, last)]
    lo, hi = bisect_right(ends, start), bisect_right(ends, end)
    path = [minutes[t] for t in ends[lo:hi] if minutes[t].volume]
    check(path and end > start, 'EMPTY_HOLDING')
    extremes = [sign*(px-entry)/risk for m in path for px in (m.high, m.low)]
    # Keep all original fills and lots when attributing the modeled tick costs.
    open_pnl = slip = fees = D(0)
    for f in fills:
        minute = minutes[datetime.fromisoformat(f['native_fill_at'])]
        side = 1 if f['side'] == 'BUY' else -1
        check(minute.open + side*tick*slips == D(f['price']) and minute.volume > 0, 'PRICE_BRIDGE')
        open_pnl -= side*minute.open*f['quantity']*mult
        slip += tick*slips*f['quantity']*mult
        fees += D(f['fee'])
    net = sum(D(t['net_pnl']) for t in trades)
    tactical = sum((D(t['net_pnl']) for t in trades if t['sleeve']=='tactical'), D(0))
    check(abs(open_pnl-slip-fees-net) < D('.01'), 'NET_BRIDGE')
    check(ends[lo].isoformat() == first['native_fill_at'], 'ENTRY_MINUTE')

    def forward(n):
        if lo+n > len(ends):
            return None
        m = minutes[ends[lo+n-1]]
        if m.session.day > through or not m.volume:
            return None
        return sign*(m.close - minutes[ends[lo]].open)/risk
    price_risk = sign * (context['signal_close'] - stop) * mult
    friction = (D(signal['risk_per_lot']) - price_risk) / price_risk
    check(friction > 0, 'MISSING_COST')
    return dict(est_friction=friction, contract=signal['contract'], direction=signal['direction'], signal_at=signal['signal_bar_end'],
                bd=signal['bd_signal'], pattern=signal['pattern_kind'], trigger=signal['trigger'],
                anchor_at=signal['anchor_at'], anchor=signal['anchor_price'], obstacle=signal['reference_obstacle'],
                **context, entry_at=first['modeled_fill_at'], entry=entry, lots=first['quantity'],
                lag_ticks=sign*(minutes[ends[lo]].open-context['signal_close'])/tick,
                entry_shift_ticks=sign*(entry-context['signal_close'])/tick, stop=stop, initial_r=risk,
                exit_at=last['modeled_fill_at'], exit=last['price'], exit_reason=last['role'],
                holding_minutes=hi-lo, mfe_r=max(D(0), max(extremes)), mae_r=min(D(0), min(extremes)),
                forward30_r=forward(30), forward120_r=forward(120), open_pnl=open_pnl, slippage=slip,
                fees=fees, tactical=tactical, net=net, budget=D(signal['risk_budget']),
                net_budget=net/D(signal['risk_budget']), trade_ids='|'.join(t['trade_id'] for t in trades))


def write_csv(path, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def summaries(name, rows):
    # These dimensions overlap. Do not add the groups from different dimensions.
    groups = defaultdict(list)
    for row in rows:
        groups['all', '*'].append(row)
        for field in ('product', 'direction', 'bd', 'pattern', 'trigger', 'age_group', 'trend6', 'trend20',
                      'location_group', 'width_group', 'room_group', 'exit_reason'):
            groups[field, row[field]].append(row)
        groups['breakout_and_tight', (row['trigger'] == 'BREAKOUT', row['stop_tr'] < 1)].append(row)
    for (field, group), batch in groups.items():
        yield dict(sample=name, field=field, group=group, cycles=len(batch),
                   wins=sum(x['net'] > 0 for x in batch),
                   structure_stops=sum(x['exit_reason'] == 'STRUCTURE_STOP' for x in batch),
                   median_hold=median(x['holding_minutes'] for x in batch),
                   median_est_friction=median(x['est_friction'] for x in batch),
                   **{k: sum(x[k] for x in batch) for k in ('open_pnl', 'fees', 'slippage', 'net')})


def ledger(rows):
    labels = dict(rb='螺纹', ur='尿素', i='铁矿', jm='焦煤', LONG='多', SHORT='空',
                  RANGE_BREAK='区间突破', GAP_UP='跳空向上', CROSS_UPPER='下穿上沿', CROSS_LOWER='上穿下沿',
                  BREAKOUT='突破', RETEST='回试', TOUCH='触线', rectangle='矩形', double_top='双顶',
                  double_bottom='双底', head_shoulders='头肩顶', inverse_head_shoulders='头肩底',
                  rising_trendline='上升趋势线', falling_trendline='下降趋势线', symmetric_triangle='对称三角',
                  flat='持平', against='逆向', STRUCTURE_STOP='结构止损', BREAKEVEN_STOP='保本止损',
                  BAND_EXIT='趋势带退出', SPECIAL_BAND_EXIT='特殊带退出', ROLL_CLOSE_OLD='换月平旧')
    labels['with'] = '同向'
    fields = dict(product='品种', contract='实月', direction='方向', signal_at='信号收盘时间', bd='BD首仓',
                  pattern='形态', trigger='锚线状态', anchor_at='锚线事件时间', anchor_age='锚线间隔根数',
                  anchor='锚线投影价', signal_close='信号收盘价', trend6='前6根方向', trend20='前20根方向',
                  location20='顺向区间位置', prior_tr20='前20根平均真实波幅', stop='初始止损价',
                  stop_ticks='信号止损跳数', stop_tr='信号止损距离除以平均真实波幅',
                  obstacle='前方阻挡价', room_r='信号空间倍数', est_friction='预估往返成本占止损距离比例',
                  entry_at='入场时间', entry='核心仓入场价', lots='核心仓手数', initial_r='实际1R价差',
                  lag_ticks='入场滑点前偏移跳数', entry_shift_ticks='入场含滑点偏移跳数',
                  exit_at='核心仓退出时间', exit='核心仓退出价', exit_reason='退出原因', holding_minutes='持有交易分钟',
                  mfe_r='持仓最大有利波动R', mae_r='持仓最大不利波动R', forward30_r='30分钟方向变化R',
                  forward120_r='120分钟方向变化R', open_pnl='原分钟开盘价差额元', slippage='滑点元',
                  fees='手续费元', net='净盈亏元', tactical='其中机动仓净额元', budget='风险预算元',
                  net_budget='净额除以风险预算', run_id='Run编号', cycle_id='持仓周期编号', trade_ids='成交配对编号')
    for x in sorted(rows, key=lambda r: (r['entry_at'], r['product'])):
        def display(v):
            if isinstance(v, D):
                rounded = v.quantize(D('0.000001'), rounding=ROUND_HALF_UP)
                return format(rounded.normalize(), 'f') if rounded else '0'
            return labels.get(v, v)
        yield {title: display(x[k]) for k, title in fields.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--preview', type=Path, default=ROOT/'.run/backtest-preview')
    parser.add_argument('--out', type=Path, default=ROOT/'output/bd-luyao-entries')
    parser.add_argument('--bundle', type=Path, help='Exact archived Plus bundle, verified against each leg')
    args = parser.parse_args()
    env = settings()
    if args.bundle:
        env = replace(env, bundle=args.bundle.resolve(strict=True))
    libs = subprocess.check_output([str(env.python), '-I', '-B', '-c',
                                    'import sysconfig;print(sysconfig.get_path("purelib"))'], text=True)
    sys.path.append(libs.strip())
    store = RunStore.open_reader(args.preview/'runs.sqlite3')
    raw = ARCHIVE.read_bytes()
    check(sha256(raw).hexdigest() == ARCHIVE_SHA256, 'ARCHIVE_DIGEST')
    study = json.loads(raw)['items']
    quarterly = (args.preview/'rolling-bd-luyao-3.json').read_bytes()
    check(sha256(quarterly).hexdigest() == '8e8f2d984b01d83499bcfdcb6667196f8e1fc4a1276e4ac3b54b2e7c366aba29',
          'QUARTERLY_DIGEST')
    quarters = json.loads(quarterly)
    args.out.mkdir(parents=True, exist_ok=True)
    groups, common = [], {}
    for name, pool, ticks in [('annual',study,1), ('stress',study,2), ('earlier',quarters,1)]:
        batch = [x for x in pool if x['stage']=='F' and x['direction']=='BOTH' and x['slippage_ticks']==ticks
                 and ('end' not in x or x['end'] < START)]
        check(len(batch) == (28 if name == 'earlier' else 4), 'ACCOUNT_SCOPE')
        with bundle_access(env.bundle_path()):
            rows = [t for x in batch for t in account_rows(store, env, x)]
        print(name, len(rows), sum(t['net'] for t in rows), flush=True)
        if name != 'earlier':
            common[name] = {(x['contract'], x['direction'], x['signal_at']): x for x in rows}
            check(len(common[name]) == len(rows), 'DUPLICATE_SIGNAL')
        write_csv(args.out / (name+'.csv'), rows)
        groups.extend(summaries(name, rows))
        if name == 'annual':
            write_csv(args.out/'bd-luyao-entries.csv', list(ledger(rows)))
    paired = common['annual'].keys() & common['stress'].keys()
    for name, items in common.items():
        for match in (True, False):
            cohort = [row for key, row in items.items() if (key in paired) == match]
            print(name, 'paired' if match else 'unpaired', len(cohort), sum(x['net'] for x in cohort))
    write_csv(args.out/'groups.csv', groups)


if __name__ == '__main__':
    main()
