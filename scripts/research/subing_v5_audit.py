"""Read-only reconciliation of pinned Backtest Center outputs. No order or fill model."""
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
import os
from pathlib import Path
import sqlite3
import sys
import sysconfig

from app.backtest_center.codec import digest
from scripts.research.newow_jm60_five import DB, ROOT

OUT = ROOT / 'output/subing-v5-transfer'
PINS = ROOT / 'docs/research/subing-v5-runs.csv'
JM = {
    ('V2', 1): '60f69401cc837a9cf163927cab59a17afc8b2752d298ceeef13df283fa81a81b',
    ('V5', 1): '3b6f122bdba360639f16944533a3d1ed0be5ebc20dcb45dc149dfd87be489f09',
    ('V2', 2): '29fa6e981dc3805a5b3f2f5b2da3e54dcfbfd14797ad83e3c9f0719341b72929',
    ('V5', 2): '1b1051e68c43a859475bd7b5d7b8456e65138cad79a07ebcbc151440e4d9cc7b',
}
AT = datetime.fromisoformat
CST = timezone(timedelta(hours=8))
INITIAL = D(1000000)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(uid, folder=OUT):
    obj = json.loads((folder / (uid+'.json')).read_bytes())
    check(uid == obj['run_id'] == digest(obj['snapshot']) and
          digest(obj['result']) == obj['result_sha256'], 'RUN_INTEGRITY')
    return obj['snapshot'], obj['result']


def control(variant, ticks, report):
    _, original = load(JM[variant, ticks], ROOT / 'output/subing-jm-v257')
    for name, fields in [('applications', 'at side status'),
                         ('native_fills', 'contract trading_day direction position_effect price quantity fee modeled_fill_at'),
                         ('native_settlements', 'equity trading_day fees')]:
        old = [x for x in original['report'][name] if x.get('trading_day', x.get('at', '')[:10]) <= '2024-03-29']
        check([[row[f] for f in fields.split()] for row in old] ==
              [[row[f] for f in fields.split()] for row in report[name]], 'JM_PREFIX_' + name)


def marker_check(db, uid, signals):
    raw, = db.execute("SELECT report FROM bt_runs WHERE run_id=? AND status='SUCCEEDED'", (uid,)).fetchone()
    by_contract = defaultdict(list)
    for row in json.loads(raw)['attempts']:
        if row.get('signal_bar_end'):
            check(row['action'] in ('BUILD', 'CLEAR'), 'MARKER_ACTION')
            by_contract[row['contract']].append((AT(row['signal_available_at']), row['action']))
    count = 0
    for row in signals:
        changes = by_contract[row['contract']]
        i = bisect_left([at for at, _ in changes], AT(row['at'])) - 1
        if i >= 0:
            check(row['color'] == ('LONG' if changes[i][1] == 'BUILD' else 'SHORT'), 'MARKER_COLOR')
            count += 1
    return count


def reconcile(result, variant, *, jm_full=False):
    report = result['report']
    signals, apps = report['filters'], report['applications']
    if jm_full:
        check(len(signals) == 121 and all(len(trace['checks']) == 1 for trace in signals), 'JM_V5_TRACE')
        signals = [trace['checks'][0] for trace in signals]
    check(variant in ('V2', 'V5', 'V5_LONG', 'V5_SHORT'), 'UNKNOWN_POLICY')
    expected = [s for s in signals if variant == 'V2' or s['side'] == 'LONG' or s['color'] == 'SHORT']
    if variant in ('V5_LONG', 'V5_SHORT'):
        expected = [s for s in expected if s['side'] == variant.removeprefix('V5_')]
    check(len({s['at'] for s in signals}) == len(signals) and
          all(AT(s['known60']) < AT(s['at']) and s['wait'] == 0 and s['color'] in ('LONG', 'SHORT')
              for s in signals), 'SIGNAL_CLOCK')
    check(sorted(expected, key=lambda s: s['at']) ==
          [{k: v for k,v in a.items() if k != 'status'} for a in apps], 'V5_POLICY')
    applied = {a['origin']: a for a in apps}
    fills, daily = report['native_fills'], report['native_settlements']
    entries, exits, fees = {}, {}, Counter()
    for f in fills:
        check(AT(f['signal_bar_end']) < AT(f['signal_available_at']) < AT(f['native_order_at'])
              <= AT(f['modeled_fill_at']) < AT(f['native_fill_at']), 'FILL_CLOCK')
        fees[f['trading_day']] += D(f['fee'])
        target = entries if f['position_effect'] == 'OPEN' else exits
        target[f['native_trade_id']] = f
    check(len(entries) + len(exits) == len(fills) and not entries.keys() & exits.keys(), 'DUPLICATE_FILL')
    pnl, qty, unclosed = Counter(), Counter(), set()
    for t in result['trades']:
        uid = t['native_entry_id']
        entry = entries[uid]
        qty[uid] += t['quantity']
        check(entry['contract'] == t['contract'] and entry['direction'] == t['direction'], 'TRADE_ID')
        if t['status'] == 'CLOSED':
            ex = exits.pop(t['native_exit_id'])
            check(ex['contract'] == entry['contract'] and ex['quantity'] == t['quantity'] and
                  AT(ex['modeled_fill_at']) > AT(entry['modeled_fill_at']), 'EXIT')
            pnl[uid] += D(t['net_pnl'])
        else:
            check(t['status'] == 'OPEN' and not t.get('native_exit_id'), 'OPEN')
            unclosed.add(uid)
            pnl[uid] += D(t['unrealized_pnl']) - D(t['fees'])
    check(not exits and sum(fees.values()) == sum(D(t['fees']) for t in result['trades']), 'FEE_OR_EXIT')
    rounds = {}
    for uid, f in entries.items():
        at = f['origin']
        a = applied[at]
        check(at not in rounds and a['status'] == 'QUEUED' and a['contract'] == f['contract']
              and a['side'] == f['direction'] and qty[uid] == f['quantity'], 'ENTRY')
        rounds[at] = (pnl[uid], uid not in unclosed, f['direction'])
    check(len(daily) == len({d['trading_day'] for d in daily}) == (783 if jm_full else 300), 'CALENDAR')
    equity = peak = INITIAL
    dd = D(0)
    for d, e in zip(daily, result['equity'], strict=True):
        day = d['trading_day']
        check(day == e['trading_day'] and d['equity'] == e['equity'] and
              equity == D(d['previous_equity']) and fees[day] == D(d['fees']), 'SETTLEMENT')
        equity = D(d['equity'])
        peak = max(peak, equity)
        dd = max(dd, (peak - equity) / peak)
    m = result['summary']['metrics']
    check(abs(dd - D(m['max_drawdown']['value'])) < D('1e-15') and
          equity - INITIAL == sum(pnl.values()) == D(m['net_return']['value']) * INITIAL and
          len(rounds) - len(unclosed) == m['trade_count']['value'], 'METRICS')
    short = [x for x, done, side in rounds.values() if side == 'SHORT' and done]
    stats = dict(net=equity-INITIAL, dd_pct=dd*100, closed=len(rounds)-len(unclosed),
                 losses=sum(x < 0 and done for x,done,_ in rounds.values()),
                 short_net=sum(x for x,_,side in rounds.values() if side == 'SHORT'),
                 short_closed=len(short), short_losses=sum(x < 0 for x in short))
    return stats, rounds, applied


def export(name, rows):
    with (OUT / name).open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def verify_colors(*, universe=False, revision=False):
    """Independently advance the full Newow state up to each decision, including pre-roll warmup."""
    from dataclasses import replace
    from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2
    from guiyi_quant.newow.trend_band import initial_trend_band_state, step_trend_band
    from scripts.research.phase1_newow_prefix import group_signal_bars
    from scripts.research.subing_v5_transfer import inputs, bundle_access, AVAILABILITY

    bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']).parent / '.guiyi-plus-previous'
    total = 0
    pins = PINS
    if revision:
        from scripts.research.subing_v5_revision import BUNDLE, PRODUCTS, VERIFIED
        from scripts.research.subing_v5_universe import OUT as directory, scope
        bundle = BUNDLE
        selected = scope()
        pins = ROOT / 'docs/research/subing-v5-universe.csv'
        new_ids = json.loads(pins.with_name('subing-v5-revision.json').read_bytes())
        check(set(new_ids)==set(PRODUCTS),'REVISION_SCOPE')
    elif universe:
        from scripts.research.subing_v5_universe import OUT as directory, scope
        selected = scope()
        pins = ROOT / 'docs/research/subing-v5-universe.csv'
    with bundle_access(bundle), pins.open() as file:
        for pin in csv.DictReader(file):
            if revision:
                p = pin['product']
                if p not in new_ids:
                    continue
                snapshot, result = load(new_ids[p]['1'], directory/'runs')
                specs, _, _ = inputs(p, bundle, selected=dict(selected[p],revision=VERIFIED))
            elif universe:
                if pin['status'] != 'COMPLETE':
                    continue
                snapshot, result = load(pin['tick1'], directory/'runs')
                specs, _, _ = inputs(pin['product'], bundle, selected=selected[pin['product']])
            else:
                if pin['ticks'] != '1' or pin['product'] == 'jm':
                    continue
                snapshot, result = load(pin['V2'])
                specs, _, _ = inputs(pin['product'], bundle)
            check(snapshot['files'] == [[c.contract,p.slice_hash,t.artifact_sha256,t.rows_sha256]
                                        for c,p,t in specs], 'PRECHECK_INPUT')
            signals = result['report']['filters']
            seen = 0
            for c, packet, _ in specs:
                state = initial_trend_band_state()
                bars = iter(group_signal_bars(packet.minutes, replace(c, signal_frequency='60m'), packet.slice_hash))
                bar = next(bars, None)
                last = None
                for x in sorted((s for s in signals if s['contract'] == c.contract), key=lambda s: s['at']):
                    while bar and bar.bar.bar.bar_end + AVAILABILITY < AT(x['at']):
                        last = bar.bar.bar.bar_end + AVAILABILITY
                        state = step_trend_band(state, bar.bar.bar, profile=NEWOW_TREND_D1_PAGE_V2).state
                        bar = next(bars, None)
                    check(last == AT(x['known60']) and state.previous_state.name ==
                          ('BLUE' if x['color'] == 'SHORT' else 'YELLOW'), 'PREFIX_COLOR')
                    seen += 1
            check(seen == len(signals), 'PREFIX_COVERAGE')
            total += seen
    print('Verified Newow prefixes', total)


def audit():
    summary, details, sources, policies, pairs = [], [], set(), set(), {}
    totals = Counter()
    with PINS.open() as file, closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        for pin in csv.DictReader(file):
            p, t = pin['product'], int(pin['ticks'])
            check((p,t) not in sources, 'DUPLICATE')
            sources.add((p,t))
            row = dict(product=p, ticks=t)
            rounds, apps, inputs = {}, {}, set()
            for v in ('V2', 'V5'):
                s, r = load(pin[v])
                check((s['product'], s['slippage_ticks'], s['variant'], s['start'], s['end']) ==
                      (p, t, v, '2023-01-03', '2024-03-29'), 'RUN_KEY')
                report = r['report']
                inputs.add((s['input_sha256'], digest(report['filters'])))
                policies.add(tuple(s[k] for k in ('research','adapter','runner','execution','rollover')))
                stats, rounds[v], apps[v] = reconcile(r, v)
                if p == 'jm':
                    control(v, t, report)
                totals.update(fills=len(report['native_fills']), settlements=len(report['native_settlements']))
                row.update({v+'_'+k: x for k,x in stats.items()})
            check(len(inputs) == 1, 'PAIRED_INPUT')
            check(pairs.setdefault(p, inputs) == inputs, 'SLIPPAGE_INPUT')
            if p == 'jm':
                continue
            signals = report['filters']
            if t == 1:
                totals.update(signals=len(signals), markers=marker_check(db, pin['trend60'], signals))
            blocked = []
            for x in signals:
                at = x['at']
                info = dict(product=p, ticks=t, contract=x['contract'], signal=AT(at).astimezone(CST).isoformat(),
                            side=x['side'], color=x['color'], known60=AT(x['known60']).astimezone(CST).isoformat())
                for v in ('V2','V5'):
                    amount, done, _ = rounds[v].get(at, ('', None, None))
                    info.update({v+'_status': apps[v].get(at, {}).get('status', 'FILTERED'),
                                 v+'_pnl': amount, v+'_closed': done})
                before, after = info['V2_pnl'], info['V5_pnl']
                info['effect'] = ('NO_FILL' if before == after == '' else
                                  'DIRECT' if at not in apps['V5'] else
                                  'NEW' if before == '' else 'DISPLACED' if after == '' else
                                  'UNCHANGED' if before == after else 'CHANGED')
                info['delta'] = (after or D(0)) - (before or D(0))
                details.append(info)
                if at not in apps['V5'] and at in rounds['V2']:
                    blocked.append(rounds['V2'][at])
            row.update(filtered=len(signals)-len(apps['V5']), avoided=sum(x<0 and done for x,done,_ in blocked),
                       missed=sum(x>0 and done for x,done,_ in blocked),
                       saved=-sum(x for x,done,_ in blocked if x<0 and done),
                       forgone=sum(x for x,done,_ in blocked if x>0 and done),
                       open_blocked=sum(not done for _,done,_ in blocked),
                       short_delta=row['V5_short_net']-row['V2_short_net'], delta=row['V5_net']-row['V2_net'])
            paired = [d for d in details if (d['product'],d['ticks']) == (p,t)]
            check(sum(d['delta'] for d in paired) == row['delta'] and
                  sum(d['delta'] for d in paired if d['side'] == 'SHORT') == row['short_delta'], 'ATTRIBUTION')
            summary.append(row)
    check(len(policies) == 1 and sources == {(p,t) for p in 'cj fg jm ma oi sa ta ur v'.split() for t in (1,2)},
          'COHORT')
    export('comparisons.csv', summary)
    export('signals.csv', details)
    print(totals)
    for t in (1,2):
        group = [r for r in summary if r['ticks'] == t]
        print(t, {k:sum(r[k] for r in group) for k in group[0] if k not in ('product','ticks','V2_dd_pct','V5_dd_pct')})


if __name__ == '__main__':
    if '--colors' in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        flags = [f for f in ('--universe','--revision') if f in sys.argv]
        os.execve(exe, [exe, '-B', __file__, '--native-colors', *flags],
                  {**os.environ, **{k: values[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    if '--native-colors' in sys.argv:
        sys.path.append(os.environ['V5_API_LIB'])
        verify_colors(universe='--universe' in sys.argv,revision='--revision' in sys.argv)
    else:
        audit()
