"""Quarterly JM research replay with two predeclared, equally observable entry policies."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_common50 as common
from scripts.research import subing_adaptive_tapes50 as tapes
from scripts.research import subing_adaptive_execution50 as execution

f = common.f
base = f.baseline
OUTPUT = f.ROOT / 'output/subing-adaptive-51'
PLAN = '74dbc86b2bb0f3dc25829da3297d0261f60e81f93540d795acb3a7cba040a940'
VERSION = 'subing_adaptive51_jm15_walk_quarterly_v1'
ARMS = ('ref','A')
TERMS = {
    2: '068f642f999f34eabd141e56210a0b106be1f4579ce04356d6b8102839445085',
    3: 'e701f6f6e7c6d15a813f8257b5670911d441faffa376d2da3033b26ee968622b',
    4: '4673825eac661946acdcbebecf111d0731c6c48630ca185162f4bc8631d94fdd',
    5: 'af7f7e0b483fed9b9464b77c8f8d80e605c3868f308f9bacaf5b2c76c7169c80',
    6: 'adb82ca5f23f53debb4a3187f77d535a345c7cd6b46d06f4f12c54da51957457',
    7: '1c467721bb95c7c93ca114e5c9c202255af2b6f76a726f62c365ab21fdf3db26',
    8: 'd084693d62a2e604b9fd4b81c3ad425956f05c18f1da058b93e0649ac9147c63',
    9: 'caa3205cc6d84bb4c2227a6ccf5c44e822b92c7d16d9e1f199f3ed1975ab01d9',
}
FOLDS = {
    2: '68631d6db7af441e77d88f45075f0c4864648cac0f0da172464325fb926e3dea',
    3: 'ce1f8a9d1cfa0a553fbb1a918066007ceff1f368a71d09f9d54b696aa94edda7',
    4: '30d506e3eec47b449325e02f3f812c060851b3dc4c5bae992f07244d32e4bf51',
    5: 'b4dd08eacbf839e9cc280a2ef4988c1e1cec1d6e98d90d5db7deb6945584ea4e',
    6: '0bd730f673ba8edb39797e43d386ee53d710feed9df260d39d6c5e4b2727f6ac',
    7: '6c7b55e26c4ed0259fe800803a2363e713bbf51bce946e2b8628cab3f76acd57',
    8: '44473b1da78d6c5fc23ae7679c1287fbd72c5d36d5f207abca625d4ddf0c4300',
    9: '691d95763455376454702c58b96516365ca7d34825dbff805d9b670aefbd1547',
}


def check(ok, tag):
    if not ok:
        raise ValueError('WALK51_' + tag)


def protocol():
    raw = (f.ROOT/'docs/research/subing-adaptive-walk51.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    f.protocol()
    tapes.check_plan()
    execution.check_plan()


class Physical(base.management.PhysicalEvidence):
    def __init__(self, item):
        check(item['protocol'] == tapes.PLAN and item['walk46_15m_verified'], 'SEGMENT')
        first, last = item['test_since'], item['test_through']
        # Retain the true prehistory for EMA, prior-low and prior-high lookup only.
        streams, coverage = {}, {}
        for freq, stream in item['frequencies'].items():
            bars = stream['bars']
            check(bars and all(b['trading_day'] <= last for b in bars), 'END')
            test = [r for r in bars if first <= r['trading_day'] and r['phase']=='OWNED']
            check(test and all(r['quality']=='VERIFIED' and r['factor_ready'] for r in test), 'TEST')
            streams[freq] = dict(stream, bars=[dict(r, phase='WARMUP') if r['trading_day'] < first else r for r in bars])
            coverage[freq] = dict(owned_status='VERIFIED')
        data = dict(item, frequencies=streams)
        self._index(data, sha256(tapes.universe._bytes(data)).hexdigest(), coverage)


def prepare(number):
    protocol()
    check(type(number) is int and number in TERMS and number in FOLDS, 'NUMBER')
    fold = tapes.load_fold(number)
    check(sha256(tapes.universe._bytes(fold)).hexdigest() == FOLDS[number]
          and fold['status']=='HISTORICAL_DATA_VERIFIED', 'FOLD')
    ex = execution.read_fold(TERMS[number])
    check(ex.sources['fold']==number and ex.sources['coverage']=='EXECUTION_INPUTS_COMPLETE'
          and not ex.sources['missing_outgoing'] and list(map(str,sorted(ex.rank1_by_day))) == fold['test_days'],
          'CALENDAR')
    names = set(ex.rank1_by_day.values())
    physical = {}
    for item in tapes.iter_fold_segments(number):
        key = item['physical_contract']
        if key in names:
            check(key not in physical and item['fold']==number and item['test_since']==fold['test_since']
                  and item['test_through']==fold['test_through'], 'DUPLICATE')
            physical[key] = Physical(item)
    check(set(physical)==names, 'OWNERS')
    return ex, physical


def signals(rows, crosses, scales, policy, arm):
    check(arm in ARMS and set(scales)=={(x['contract'],'15m',t) for t,x in rows.items()}, 'SCALE_SET')
    revised, withheld = {}, []
    for at, row in rows.items():
        s = scales[row['contract'],'15m',at]
        both = common.eligible(row, s, policy=policy)
        candidate = f.apply_rules(row, crosses[at], scale=s)
        check(both or not candidate['action'].startswith('OPEN_'), 'UNQUALIFIED')
        if not both and row['action'].startswith('OPEN_'):
            withheld.append(at)
            row = dict(row, action='WAIT_COMMON_HISTORY', evidence=payload_hash((VERSION, row['evidence'], s['source'])))
        revised[at] = row if arm=='ref' else candidate
    return revised, withheld


class Replay(base.Replay):
    def _inputs(self, window):
        return TERMS[self.number], {name: tape.identity for name,tape in self.tapes.items()}

    def _physical(self, window, path):
        return self.tapes[path]

    def __init__(self, number, ex, physical, cost, arm, scales, policy):
        self.tapes, self.number = physical, number
        super().__init__(dict(window='fold'+str(number)), ex, cost, 'timed', require_p9_handover=True)
        self.rows, self.withheld = signals(self.rows, self.crosses, scales, policy, arm)
        self.signal_hash = payload_hash(list(self.rows.values()))
        self.policy = ':'.join((VERSION, PLAN, base.management.P9_GATE_POLICY, policy, arm))
        self.scale_hash = payload_hash([scales[k] for k in sorted(scales)])
        run_id = payload_hash((self.book.run_id, self.policy, self.signal_hash, FOLDS[number], self.scale_hash))
        self.book = type(self.book)(run_id, self.book.policy, calendar=ex.calendar)


def replay(number, ex, physical, cost, arm, scales, policy):
    runner = Replay(number, ex, physical, cost, arm, scales, policy).drive()
    return base.entry.store(OUTPUT/'accounts', audited_report(runner, arm)).stem


def audited_report(runner, arm):
    number = runner.number
    report = base.audit(runner)
    book = runner.book
    for r in report['attempts']:
        if 'stop' in r:
            _, candle = runner.segments[r['contract']][0].pair('15m',r['at'])
            check(r['stop'] == D(candle['ema']) + (15 if r['side']=='SHORT' else -15), 'P6')
    report.update(protocol=PLAN, fold=number, fold_sha=FOLDS[number], arm=arm, scale=runner.scale_hash,
                  withheld=runner.withheld, signal_decisions=list(runner.rows.values()),
                  positions=[asdict(x) for x in book.positions.values()],
                  pending=[asdict(x) for x in (*book.pending_opens.values(), *book.pending_exits.values())])
    return report


def study(number):
    from scripts.research import subing_adaptive_training51 as training
    ex, physical = prepare(number)
    scales = training.verdicts(number)
    ids = {}
    for arm in ARMS:
        for cost in f.PROFILES:
            digest = replay(number, ex, physical, cost, arm, scales, training.POLICY)
            ids[number,arm,cost] = digest
            print(number,arm,cost,digest,flush=True)
    return ids


def inspect(r, end):
    """Value any still-open physical position independently at both end marks."""
    last = r['daily'][-1]
    cash = D(last['cash'])
    net = D(r['settled_net'])
    lots = r['ending_lots']
    bar, terms = end.execution.bar, end.execution.facts
    check(last['day']==str(bar.trading_day) and f.clock(last['at'])==bar.bar_end and end.active_rank1
          and last['open_quantity']==lots and r['pending_orders']==len(r['pending'])
          and len(r['positions'])==int(bool(lots)), 'TERMINAL')
    settled, marked = D(0), D(0)
    if lots:
        pos, = r['positions']
        check(pos['contract']==bar.physical_contract and sum(x['quantity'] for x in pos['lots'])==lots
              and pos['side'] in ('LONG', 'SHORT'), 'PHYSICAL')
        multiplier = terms.multiplier * (1 if pos['side']=='LONG' else -1)
        def floating(price):
            return sum((price-D(x['price'])) * multiplier * x['quantity'] for x in pos['lots'])
        settled, marked = floating(D(last['settlement'])), floating(bar.close)
    check(cash + settled == D(last['equity']) == net + 1_000_000 and cash + marked == D(last['close_equity'])
          and cash-1_000_000 == D(r['gross'])-D(r['fees']), 'MARKS')
    legs = {leg['fill_id']: D(leg['gross'])-D(leg['fee']) for leg in r['fills']}
    check(len(legs)==len(r['fills']), 'FILL_ID')
    closed = []
    for trade in r['closed']:
        value = sum(legs.pop(i) for i in trade['legs'])
        check(value == D(trade['net']), 'TRADE')
        closed.append(value)
    open_ids = r['projections']['open_round_fills']
    check(set(open_ids)=={p['contract'] for p in r['positions']}
          and set(legs)=={leg for ids in open_ids.values() for leg in ids}
          and sum(closed)+sum(legs.values())==cash-1_000_000, 'OPEN_ROUND')
    complete = not lots and not r['pending_orders']
    if complete:
        f.matched.rounds(r)
    return dict(net=net, close=D(last['close_equity'])-1_000_000, realized=cash-1_000_000, fees=D(r['fees']),
                floating=settled, close_floating=marked, open_realized=sum(legs.values(), D(0)), lots=lots,
                pending=r['pending_orders'], complete=complete, drawdown=D(r['minute_drawdown']),
                days=len(r['daily']), closed=f._quality(closed), signals=len(r['attempts']), withheld=len(r['withheld']),
                filtered=Counter(x['status'] for x in r['attempts']), switches=r['switches'],
                waiting=sum(d['status']=='WAIT_EVIDENCE' for d in r['management']),
                recoveries=sum(d['allowed'] for d in r['projections']['recoveries']))


def blockers(r):
    reasons = []
    if r['days'] < 60:
        reasons.append('DAYS_BELOW_60')
    if r['closed']['closed'] < 30:
        reasons.append('CLOSED_BELOW_30')
    if not r['complete']:
        reasons.append('POSITION_OR_ORDER_AT_END')
    return reasons


def evaluate(ids):
    protocol()
    expected = {(n,a,c) for n in FOLDS for a in ARMS for c in f.PROFILES}
    check(set(FOLDS)==set(TERMS)==set(range(2,10)) and set(ids)==expected and
          len(set(ids.values()))==len(expected), 'MATRIX')
    results, runs = {}, set()
    for n in FOLDS:
        ex = execution.read_fold(TERMS[n])
        end = next(r for r in reversed(ex.minutes) if r.active_rank1)
        fold = tapes.load_fold(n)
        check(sha256(tapes.universe._bytes(fold)).hexdigest()==FOLDS[n], 'FOLD')
        day_keys = fold['test_days']
        groups, anchors, originals, factors, scales = {}, {}, set(), set(), set()
        for a in ARMS:
            groups[a] = {}
            for cost in f.PROFILES:
                digest = ids[n,a,cost]
                r = f.matched.read(OUTPUT/'accounts', digest)
                check((r['fold'],r['arm'],r['costs'],r['protocol'],r['terms'],r['fold_sha']) ==
                      (n,a,cost,PLAN,TERMS[n],FOLDS[n]) and r['version'].startswith(VERSION+':') and
                      r['run_id'] not in runs and r['minute_count']==len(ex.minutes) and
                      [d['day'] for d in r['daily']]==day_keys and all(
                        D(d['settlement'])==ex.settlement[tapes.DAY(d['day'])] for d in r['daily']), 'SCOPE')
                runs.add(r['run_id'])
                scales.add(r['scale'])
                factors.add(payload_hash(r['factors']))
                rows = r['signal_decisions']
                check(len(rows)==fold['totals']['15m']['test_crosses'] and payload_hash(rows)==r['signals']
                      and anchors.setdefault(a,r['signals'])==r['signals'], 'SIGNALS')
                originals.add(payload_hash([(x['contract'],x['at'],x['source'],x['side']) for x in rows]))
                summary = inspect(r,end)
                groups[a][cost] = dict(account=digest, sample_blockers=blockers(summary), **summary)
        check(len(originals)==len(factors)==len(scales)==1, 'PAIR')
        results[str(n)] = dict(since=day_keys[0], through=day_keys[-1], groups=groups)
    return base.entry.store(OUTPUT, dict(protocol=PLAN, version=VERSION, results=results))


if __name__ == '__main__':
    print(evaluate({k:v for n in FOLDS for k,v in study(n).items()}))
