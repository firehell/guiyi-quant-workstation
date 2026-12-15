"""Audit three independent Backtest Center accounts against the prior V5 runs."""
from collections import Counter
import csv
from decimal import Decimal as D
from statistics import median

from scripts.research.subing_v5_audit import AT, CST, JM, OUT, PINS, ROOT, check, export, load, reconcile

DIRECTIONS = ROOT / 'docs/research/subing-v5-directions.csv'
FULL = ROOT / 'output/subing-jm-v257'
MODES = ('V5', 'V5_LONG', 'V5_SHORT')


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def match_control(previous, current):
    check(previous['equity'] == current['equity'], 'V5_DAILY')
    a, b = previous['report'], current['report']
    check(a['applications'] == b['applications'] and a['filters'] == b['filters'], 'V5_APPLICATIONS')
    fields = ('origin contract trading_day direction position_effect quantity price fee role '
              'signal_bar_end signal_available_at native_order_at modeled_fill_at native_fill_at').split()
    for x, y in zip(a['native_fills'], b['native_fills'], strict=True):
        check(all(x[k] == y[k] for k in fields), 'V5_NATIVE_FILL')


def audit():
    prior = {(r['product'], int(r['ticks'])): r['V5'] for r in rows(PINS)}
    required = {(product, 300, t) for product, t in prior} | {('jm',783,t) for t in (1,2)}
    check(len(required) == 20, 'PRODUCT_SCOPE')
    summary, paired, counts, jm = [], [], Counter(), {}
    for row in rows(DIRECTIONS):
        p, days, t = row['product'], int(row['days']), int(row['ticks'])
        required.remove((p,days,t))
        full = days == 783
        base, previous = load(JM['V5', t], FULL) if full else load(prior[p,t])
        common = dict(product=p, days=days, ticks=t)
        rounds, apps = {}, {}
        for v in MODES:
            s, result = load(row[v], FULL if full else OUT / 'directions')
            check(s['variant'] == v and s['slippage_ticks'] == t and
                  s['decision_policy'].endswith(v), 'RUN_POLICY')
            if v == 'V5':
                baseline = s
                for key in ('input_sha256', 'inputs', 'market', 'v2', 'signals') if full else (
                        'signals','source','files','factors','rank','minutes','start','end','product'):
                    check(s[key] == base[key], 'HISTORICAL_INPUT_' + key)
                match_control(previous, result)
            else:
                check(all(s[k] == baseline[k] for k in baseline if k not in
                          ('variant','strategy','decision_policy')), 'PAIR_INPUT')
            report = result['report']
            check(report['filters'] == previous['report']['filters'], 'V5_FILTERS')
            if p == 'jm':
                jm[days,t,v] = result['equity']
            stats, trades, applied = reconcile(result, v, jm_full=full)
            rounds[v], apps[v] = trades, applied
            wins = sum(net > 0 and done for net,done,_ in trades.values())
            check(not stats['closed'] or abs(D(wins)/stats['closed'] -
                  D(result['summary']['metrics']['win_rate']['value'])) < D('1e-15'), 'WIN_RATE')
            summary.append(dict(**common, mode=v, applications=len(applied), wins=wins,
                                unclosed=len(trades)-stats['closed'], **stats, run_id=row[v]))
            counts.update(fills=len(report['native_fills']), settlements=len(report['native_settlements']))
        check(set(apps['V5_LONG']).isdisjoint(apps['V5_SHORT']) and
              set(apps['V5_LONG']) | set(apps['V5_SHORT']) == set(apps['V5']), 'DIRECTION_UNION')
        for at, signal in apps['V5'].items():
            mode = 'V5_' + signal['side']
            left = rounds['V5'].get(at, ('', None, None))[0]
            right = rounds[mode].get(at, ('', None, None))[0]
            paired.append(dict(**common, signal=AT(at).astimezone(CST).isoformat(),
                               contract=signal['contract'], side=signal['side'], color=signal['color'],
                               both_status=signal['status'], only_status=apps[mode][at]['status'],
                               both_net=left, only_net=right, change=(right or D(0)) - (left or D(0))))
    check(not required, 'MISSING_RUN')
    for t in (1,2):
        for v in MODES:
            curve = jm[783,t,v]
            check(curve[:300] == jm[300,t,v], 'JM_PREFIX_EQUITY')
            print('JM', t, v, curve[300]['trading_day'], D(curve[-1]['equity']) - D(curve[299]['equity']))
    print(counts)
    export('direction-accounts.csv', summary)
    export('direction-signals.csv', paired)
    for t in (1,2):
        for v in MODES:
            group = [r for r in summary if r['product'] != 'jm' and r['mode'] == v and r['ticks'] == t]
            print(t, v, {k:sum(r[k] for r in group) for k in ('wins','closed','losses','unclosed','net')},
                  'positive', sum(r['net'] > 0 for r in group), 'median dd%', round(median(
                      r['dd_pct'] for r in group), 3))


if __name__ == '__main__':
    audit()
