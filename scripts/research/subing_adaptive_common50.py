"""Re-run the half-median controls with the same data availability as the prior-month estimate."""
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_factorial49 as f
from scripts.research import subing_adaptive_scale49 as scale
from scripts.research import subing_adaptive_discipline49 as opening

PLAN = '6fee78803334e72e92a1f1efae766625a44ed4c1ddaedabf3aba72ee4a884a53'
MARKET = '7d64430db7a9cd33918d76a78dab3137203178301f9fad143094058fa05f923e'
PARENT = '109a6ebbc2b8c501b85977ca355ef79be77a367ed5e8de657b9164386c80fdea'
VERSION = 'subing_jm15_common_history50_v1'
OUTPUT = f.ROOT / 'output/subing-adaptive-50/common'
PAIRS = {'ref': 'A', 'B': 'AB', 'C': 'AC', 'BC': 'ABC'}


def check(ok, code):
    if not ok:
        raise ValueError('COMMON50_' + code)


def source():
    text = (f.ROOT/'docs/research/subing-adaptive-common50.md').read_bytes()
    check(sha256(text.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')
    f.protocol()
    old = f.matched.read(f.OUTPUT, PARENT)
    check((old['protocol'], old['version']) == (f.PLAN, f.VERSION), 'PARENT')
    return old['results']


def eligible(row, observation, *, policy=scale.POLICY):
    s = observation
    check(s['policy'] == policy and s['source'] and s['target_source'] == row['source']
          and (s['contract'], s['frequency'], s['direction']) == (row['contract'], '15m', row['side'])
          and f.clock(s['bar_end']) == f.clock(row['at']) and f.clock(s['known_at']) == f.clock(row['confirmed_at'])
          and all(scale._month(c) < scale._month(row['contract']) for c in s['reference_contracts'])
          and (s['last_reference'] is None or f.clock(s['last_reference']) < f.clock(row['at'])), 'BINDING')
    if s['count'] < scale.MIN_REFERENCES or not s['atr20'] or D(s['atr20']) <= 0 or not D(s['height']):
        return False
    check(s['reference_contracts'] and s['reference_median'] is not None and s['last_reference']
          and s['distance'] is not None, 'MISSING_SOURCE')
    return Fraction(s['reference_median']) > 0


def restrict(row, observation):
    if eligible(row, observation) or not row['action'].startswith('OPEN_'):
        return row
    return dict(row, action='WAIT_COMMON_HISTORY',
                evidence=payload_hash((VERSION, row['evidence'], observation['source'], observation['count'])))


def gate(rows, other, scales):
    kept, missing = [], Counter()
    for row, alt in zip(rows, other, strict=True):
        key = row['contract'], '15m', f.clock(row['at'])
        s = scales[key]
        allowed = eligible(row, s)
        check((alt['scale_source'], alt['geometry']) == (s['source'], s['verdict']), 'SCALE_DRIFT')
        check(allowed == eligible(alt, s) and (allowed or not alt['action'].startswith('OPEN_')), 'UNQUALIFIED_A')
        if not allowed:
            missing[row['contract']] += 1
        kept.append(restrict(row, s))
    return kept, missing


def rerun(w, cost, arm, execution, openings, scales, parent, expected):
    trial = f.Trial(w, execution, cost, arm, openings=openings)
    check(trial.signal_hash == parent['signals'], 'CONTROL_SOURCE')
    for at, row in trial.rows.items():
        trial.rows[at] = restrict(row, scales[row['contract'], '15m', at])
    trial.signal_hash = payload_hash(list(trial.rows.values()))
    check(trial.signal_hash == payload_hash(expected) != parent['signals'], 'GATE')
    trial.policy += ':' + VERSION + ':' + PLAN
    run_id = payload_hash((trial.book.run_id, trial.policy, trial.signal_hash))
    trial.book = type(trial.book)(run_id, trial.book.policy, calendar=trial.book.calendar)
    result = f.baseline.audit(trial.drive())
    result.update(experiment=VERSION, protocol=PLAN, arm=arm, parent=parent['run_id'],
                  signal_decisions=list(trial.rows.values()), p7_crosschecks=trial.p7_checked)
    digest = f.baseline.entry.store(OUTPUT / 'accounts', result).stem
    return digest, f.matched.read(OUTPUT / 'accounts', digest)


def compare(old, control, new):
    x, y, z = (f.matched.rounds(r) for r in (old, control, new))
    qualification = f.matched.compare(x, y)
    classification = f.matched.compare(y, z)
    total = sum(z.values()) - sum(x.values())
    check(qualification['difference'] + classification['difference'] == total, 'RECONCILE')
    return dict(qualification=qualification, classification=classification, total=total)


def study(w, arms=tuple(PAIRS)):
    previous = source()[w]
    scale.check_plan()
    market = f.matched.read(scale.OUTPUT/'market', MARKET)
    check(market['protocol'] == scale.PLAN and market['universe_sha256'] == scale.answered.UNIVERSE, 'SCALE')
    scales = {(r['contract'], r['frequency'], f.clock(r['bar_end'])):r for r in market['entries']}
    check(len(scales) == market['crosses'], 'DUPLICATE')
    execution = openings = None
    receipts = {}
    for arm in arms:
        for cost in f.PROFILES:
            metrics = previous[cost]['metrics']
            old_id, alt_id = (metrics[a]['account'] for a in (arm, PAIRS[arm]))
            old, alt = (f.matched.read(f.OUTPUT/'accounts', d) for d in (old_id, alt_id))
            rows, missing = gate(old['signal_decisions'], alt['signal_decisions'], scales)
            withheld = sum(r['action'] == 'WAIT_COMMON_HISTORY' for r in rows)
            if withheld:
                if execution is None:
                    execution = f.baseline.inputs.read_jm(f.baseline.ARCHIVES[w][0], window=w)
                if 'C' in arm and openings is None:
                    openings = opening.decisions(w, execution)
                digest, control = rerun(w, cost, arm, execution, openings, scales, old, rows)
            else:
                digest, control = old_id, old
            check(all((r['window'], r['costs'], r['terms'], r['factors'], r['minute_count']) ==
                      (w, cost, *f.baseline.ARCHIVES[w], old['minute_count']) and
                      [d['day'] for d in r['daily']] == [d['day'] for d in old['daily']]
                      for r in [old, control, alt]) and control['signal_decisions'] == rows, 'ACCOUNT')
            report = dict(old=old_id, target=alt_id, control=digest, common_signals=control['signals'],
                          reused=digest == old_id, withheld=withheld, missing=missing,
                          metrics=f.inspect_account(control), **compare(old, control, alt))
            receipts[w, cost, arm] = report
            print(w, cost, arm, digest, report['metrics']['net'], report['classification']['difference'], flush=True)
    return receipts


def evaluate(receipts):
    previous = source()
    expected = {(w,c,a) for w in f.WINDOWS for c in f.PROFILES for a in PAIRS}
    check(set(receipts) == expected and len({r['control'] for r in receipts.values()}) == len(expected), 'MATRIX')
    results = {}
    for w in f.WINDOWS:
        results[w] = {}
        for cost in f.PROFILES:
            data = {a: receipts[w,cost,a] for a in PAIRS}
            metrics = previous[w][cost]['metrics']
            for a, r in data.items():
                check(r['common_signals'] == receipts[w,'base',a]['common_signals']
                      and r['old'] == metrics[a]['account'] and r['target'] == metrics[PAIRS[a]]['account']
                      and r['reused'] == (r['withheld'] == 0) == (r['control'] == r['old'])
                      and r['total'] == D(metrics[PAIRS[a]]['net'])-D(metrics[a]['net']), 'PAIR')
            nets = {k: data[k]['metrics']['net'] if k in data else D(metrics[k]['net']) for k in f.ARMS}
            results[w][cost] = dict(pairs=data, contributions=f.decompose(nets))
    return f.baseline.entry.store(OUTPUT, dict(parent=PARENT, market=MARKET, protocol=PLAN, version=VERSION, results=results))


if __name__ == '__main__':
    print(evaluate({k: v for w in f.WINDOWS for k, v in study(w).items()}))
