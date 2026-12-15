"""Read back JM native results and compare them with the frozen, non-executable page."""
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import sys

from app.backtest_center import newow_jm60_study
from app.backtest_center.native_signal_bars import intraday_endpoints, next_published_open
from app.backtest_center.plus_inputs import MINUTE, local
from app.backtest_center.plus_reconcile import MONEY_CONTEXT, candidate_quote
from app.backtest_center.rollover_trial import settlement_attribution
from newow_jm60_five import (
    OUT, ROOT, SOURCE, bundle_access, code_digest, digest, inputs, rollover_code_digest,
)
from phase1_newow_history import timing_audit, require


def check_lines(specs, report, segments):
    from phase1_newow_prefix import group_signal_bars
    by_end = {(x['contract'], x['end']): x for x in report['lines']}
    require(len(by_end) == len(report['lines']) == 1673, 'LINE_COUNT')
    for (cfg, packet, _), segment in zip(specs, segments, strict=True):
        history = []
        for data in group_signal_bars(packet.minutes, cfg, packet.slice_hash):
            bar = data.bar.bar
            if cfg.start <= bar.trading_day and str(bar.trading_day) <= segment['end']:
                row = by_end[cfg.contract, local(bar.bar_end).isoformat()]
                nine = history[-9:]
                require(len(nine) == 9 and datetime.fromisoformat(row['known']) == history[-1].bar_end
                        + timedelta(seconds=2), 'LINE_CLOCK')
                require(D(row['lower']) == min(b.low for b in nine) and D(row['upper']) == max(b.high for b in nine)
                        and D(row['trend']) == sum(b.low + b.close + b.high for b in nine) / 27, 'LINE_VALUE')
            history.append(bar)
    return by_end


def reconcile(result, specs, segments, group, slip):
    from phase1_newow_prefix import costs_audit
    report = result['report']
    fills = report['native_fills']
    by_contract = {cfg.contract: packet for cfg, packet, _ in specs}
    terms = {(cfg.contract, str(day)): row for cfg, _, costs in specs for day, row in costs.rows.items()}
    fees = costs_audit(report, terms, 60)
    require(fees['counts'].get('matches_raw_provider') == len(fills), 'FEE')
    timing = timing_audit(report, 60)['clocks']
    require(timing['complete_fill_clock'] == len(fills) and not any(
        k.endswith(('error', 'unverified')) for k in timing), 'CLOCK')
    for f in fills:
        packet = by_contract[f['contract']]
        minute = packet.minutes[datetime.fromisoformat(f['native_fill_at'])]
        opened = datetime.fromisoformat(f['modeled_fill_at'])
        price, blocked = candidate_quote(minute, packet.days[minute.session.day], D('0.5'), slip,
                                         buying=f['side'] == 'BUY')
        require(not blocked and price == D(f['price']) and minute.end == opened + MINUTE and f['quantity'] == 1,
                'QUOTE')
        if f['role'] != 'ROLL_CLOSE_OLD':
            known = datetime.fromisoformat(f['signal_available_at'])
            require(known == datetime.fromisoformat(f['signal_bar_end']) + timedelta(seconds=2)
                    and next_published_open(packet.sessions, known, 0) == opened, 'FIRST_OPEN')
            if group == 'C':
                require(packet.minutes[datetime.fromisoformat(f['signal_bar_end'])].session == minute.session, 'SESSION')
    positions, equity = {}, D(100000)
    require(len(result['equity']) == 241 and len(report['rollovers']) == 3, 'WINDOW')
    for mark, point in zip(report['native_settlements'], result['equity'], strict=True):
        day = mark['trading_day']
        daily = [f for f in fills if f['trading_day'] == day]
        equity += settlement_attribution([dict(m) for m in mark['marks']], daily, positions, multiplier=60)
        require(day == point['trading_day'] and equity == D(point['equity']) == D(mark['equity'])
                and abs(equity - D(mark['after']['native_equity']['repr'])) <= D('0.00001'), 'SETTLEMENT')
        positions = mark['positions']
    summary = result['summary']['metrics']
    stats = dict(net=equity - 100000, fees=sum(D(f['fee']) for f in fills), fills=len(fills),
                 closed=summary['trade_count']['value'], drawdown=D(summary['max_drawdown']['value']) * 100,
                 terminal=positions, carried=sum(bool(a.get('carried')) for a in report['attempts']))
    if not group.startswith('E'):
        return stats, {}, {}
    rows = check_lines(specs, report, segments)
    endpoints = {c: sorted(intraday_endpoints(p.sessions, '60m')) for c, p in by_contract.items()}
    actual = {}
    for a in report['attempts']:
        if a.get('role') == 'ROLL_CLOSE_OLD':
            continue
        c, stamp = a['contract'], datetime.fromisoformat(a['signal_bar_end'])
        key = c, local(endpoints[c][bisect_left(endpoints[c], stamp)]).isoformat()
        level, minute = rows[key], by_contract[c].minutes[stamp]
        require(key not in actual and minute.volume > 0 and level['known'] == a['line_known_at']
                and datetime.fromisoformat(level['known']) < stamp - MINUTE, 'TOUCH_CLOCK')
        buy = a['action'] == 'BUILD'
        if 'trend' in a['trigger_sources']:
            require(level['yellow'] != buy and (minute.high >= D(level['trend']) if buy
                    else minute.low < D(level['trend'])), 'TREND_TOUCH')
        if 'oscillation' in a['trigger_sources']:
            require(minute.low <= D(level['lower']) if buy else minute.high >= D(level['upper']), 'CHANNEL_TOUCH')
        actual[key] = a
    return stats, rows, actual


def page(name, result, rows, actual):
    path = ROOT / 'output/newow-jm60-diagnosis-20261107' / f'semantic-page-{name}.json'
    raw = path.read_bytes()
    trades = [t for t in json.loads(raw)['ordinary']['trades'] if not t['forceClose']]
    bars = {(b['contract'], b['at']): D(b['close']) for b in result['bars']}
    outcome = dict(page_sha256=sha256(raw).hexdigest(), pairs=len(trades), A=D(0), B=D(0))
    attempts = {a["signal_id"]: k for k, a in actual.items()}
    paired = {(attempts[t["entry_signal_id"]], attempts[t["exit_signal_id"]]): t
              for t in result["trades"] if t["entry_signal_id"] in attempts and t["exit_signal_id"] in attempts}
    joined = Counter()
    for trade in trades:
        contract = trade["segment_id"].split("|")[0]
        pair = tuple((contract, local(datetime.fromisoformat(trade[side + "Date"])).isoformat())
                     for side in ("buy", "sell"))
        if pair in paired:
            fill = paired[pair]
            if name == 'oscillation':
                joined.update(entry_to_line=(D(rows[pair[0]]['lower']) - D(trade['buyPrice'])) * 60,
                              exit_to_line=(D(trade['sellPrice']) - D(rows[pair[1]]['upper'])) * 60)
            joined.update(pairs=1, page=(D(trade["sellPrice"]) - D(trade["buyPrice"])) * 60,
                          entry_loss=(D(fill["entry_price"]) - D(trade["buyPrice"])) * 60,
                          exit_loss=(D(trade["sellPrice"]) - D(fill["exit_price"])) * 60,
                          fees=D(fill["fees"]), net=D(fill["net_pnl"]))
    require(joined["page"] - joined["entry_loss"] - joined["exit_loss"] - joined["fees"] == joined["net"],
            "PAIR_DECOMPOSITION")
    outcome["same_pair"] = joined
    both = Counter()
    for side, field, action, sign in [('buy', 'lower', 'BUILD', -1), ('sell', 'upper', 'CLEAR', 1)]:
        deviations = []
        counts = Counter()
        for i, trade in enumerate(trades):
            key = trade['segment_id'].split('|')[0], local(datetime.fromisoformat(trade[side+'Date'])).isoformat()
            price, line = D(trade[side+'Price']), rows[key]
            outcome['A'] += sign * price * 60
            outcome['B'] += sign * bars[key] * 60
            # For fusion, the closer of two thresholds is an optimistic distance bound only.
            candidates = {'trend': [line['trend']], 'oscillation': [line[field]],
                          'dual_fusion': [line['trend'], line[field]]}[name]
            deviations.append(min(abs(price - D(v)) for v in candidates))
            attempt = actual.get(key)
            if attempt and attempt['action'] == action:
                counts['trigger'] += 1
                both[i] += 1
                if attempt['reason'] == 'NATIVE_FILLED':
                    counts['filled'] += 1
        outcome[side] = dict(counts, within_tick=sum(v <= D('0.5') for v in deviations), median_abs=median(deviations))
    outcome['both_triggered'] = sum(x == 2 for x in both.values())
    return outcome


def verify(bundle):
    cases = {}
    for path in OUT.glob('*.json'):
        data = json.loads(path.read_bytes())
        s = data['snapshot']
        require(digest(s) == path.stem == data['run_id'] and digest(data['result']) == data['result_sha256'], 'SHA')
        require(s['runner'] == sha256(Path(__file__).with_name('newow_jm60_five.py').read_bytes()).hexdigest()
                and s['code'] == code_digest() and s['rollover_code'] == rollover_code_digest(), 'CODE')
        if s['group'] != 'C':
            require(s['policy_sha256'] == sha256(Path(newow_jm60_study.__file__).read_bytes()).hexdigest(), 'POLICY')
        key = s['strategy'], s['group']
        require(key not in cases, 'DUPLICATE')
        cases[key] = data
    for name in SOURCE:
        specs, _, segments, rank, snapshot = inputs(name, bundle)
        for group in ('C', 'D', 'E', 'E1'):
            obj = cases[name, group]
            s, result = obj['snapshot'], obj['result']
            require(all(s[k] == v for k, v in snapshot.items()) and s['slippage_ticks'] == int(group == 'E1')
                    and result['report']['evaluation_trading_days'] == [r['trading_day'] for r in rank]
                    and result['bars'] == cases[name, 'C']['result']['bars'], 'COMPARABILITY')
            stats, rows, actual = reconcile(result, specs, segments, group, s['slippage_ticks'])
            print(name, group, obj['run_id'], json.dumps(stats, default=str))
            if group == 'E':
                print(name, json.dumps(page(name, result, rows, actual), default=str))


if __name__ == '__main__':
    if '--native' not in sys.argv:
        from app.api.workstation_settings import PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-u', __file__, '--native', values['GUIYI_BACKTEST_PLUS_BUNDLE']], os.environ)
    archive = Path(sys.argv[2]).parent / '.guiyi-plus-previous'
    with bundle_access(archive), localcontext(MONEY_CONTEXT):
        verify(archive)
