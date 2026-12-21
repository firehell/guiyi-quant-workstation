"""Cross three offline SuBing hypotheses on the two already observed JM development windows."""
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from itertools import permutations

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_account47 as baseline
from scripts.research.subing_adaptive_evaluation import _quality
from scripts.research import subing_adaptive_attribution48 as matched


PLAN = 'b7b95e6f5fb5827c4e48e33a66a7a503ba9998f8322aa04a99133b707369a785'
ROOT = baseline.inputs.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-49/factorial'
VERSION = 'subing_jm15_opened_development_scale_exit_discipline49_v1'
ARMS = ('ref', 'A', 'B', 'C', 'AB', 'AC', 'BC', 'ABC')
WINDOWS = tuple(matched.INDEX)
PROFILES = tuple(baseline.costs.PROFILES)


def require(condition, tag):
    if not condition:
        raise ValueError('FACTORIAL49_' + tag)


def protocol():
    raw = (ROOT / 'docs/research/subing-adaptive-factorial49.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'REGISTRATION')
    baseline.entry.check_plan()
    baseline.management.check_plan()


def clock(value):
    at = datetime.fromisoformat(value) if isinstance(value, str) else value
    require(isinstance(at, datetime) and at.utcoffset() is not None, 'CLOCK')
    return at


def apply_rules(ref, cross, *, scale=None, opening=None):
    """Only geometry-dependent decisions may change under A. Only an inside range can change under C."""
    at, known = ref['at'], ref['confirmed_at']
    require(ref['source'] == cross['source'] and at == clock(cross['bar_end']) and
            ref['contract'] == cross['physical_contract'] and ref['side'] == cross['direction'] and
            at <= known == clock(cross['confirmed_at']), 'BINDING')
    row = dict(ref)
    if scale is not None:
        last = scale['last_reference']
        require(scale['target_source'] == ref['source'] and scale['source'] and clock(scale['known_at']) == known
                and (last is None or clock(last) < at) and scale['verdict'] in ('NEAR', 'FAR', 'UNPROVEN')
                and (scale['verdict'] == 'UNPROVEN' or (last is not None and scale['count'] >= 20)),
                'SCALE')
        row.update(geometry=scale['verdict'], scale_source=scale['source'])
        if ref['reason'] == cross['half_median']['reason']:
            require(ref['aligned'], 'LOCAL_SLOPE_VETO')
            row.update(reason=scale['reason'], before_range={
                'NEAR': 'OPEN_' + ref['side'], 'FAR': 'DO_NOT_OPEN', 'UNPROVEN': 'WAIT_EVIDENCE'
            }[scale['verdict']])
    allow = ref['range_reason'] == 'P17_RANGE_EXIT_CONFIRMED'
    if opening is not None:
        require((opening['contract'], opening['side'], str(opening['trading_day'])) ==
                (ref['contract'], ref['side'], cross['trading_day']) and opening['source'] and
                clock(opening['known_at']) == known and opening['p17_reason'] == ref['range_reason'] and
                type(opening['allow']) is bool and (not allow or opening['allow']) and
                (allow == opening['allow'] or ref['side'] == 'LONG' and
                 opening['reason'] == 'VWAP_STRENGTH_RECHECK'), 'RANGE')
        allow = opening['allow']
        row.update(range_reason=opening['reason'], opening_source=opening['source'])
    action = row['before_range']
    row['action'] = 'WAIT_OPENING_RANGE' if action.startswith('OPEN_') and not allow else action
    if opening is None and scale is None:
        require(row == ref, 'REFERENCE_CHANGE')
    else:
        row['evidence'] = payload_hash((ref['evidence'], row.get('scale_source'), row.get('opening_source'), VERSION))
    return row


class Trial(baseline.Replay):
    def __init__(self, window, execution, profile, arm, *, scales=None, openings=None):
        require(arm in ARMS and window in WINDOWS and profile in PROFILES, 'DESIGN')
        super().__init__(dict(window=window), execution, profile, 'timed', require_p9_handover=True)
        self.arm = arm
        self.openings = openings if 'C' in arm else None
        self.p7_checked = []
        if 'A' in arm:
            require(scales is not None, 'SCALE_INPUT')
        if 'C' in arm:
            require(openings is not None and openings.keys() == self.rows.keys(), 'RANGE_INPUT')
        for at, base in self.rows.items():
            self.rows[at] = apply_rules(base, self.crosses[at],
                scale=scales[base['contract'], '15m', at] if 'A' in arm else None,
                opening=self.openings[at] if self.openings is not None else None)
        if arm == 'ref':
            return
        identity = [self.policy, VERSION, PLAN, arm]
        if 'B' in arm:
            from scripts.research import subing_adaptive_exit49 as exits
            self.managers = {key: exits.ManagementReplay('jm', key, m.sessions, require_p9_handover=True)
                             for key, m in self.managers.items()}
            identity.append(exits.POLICY)
        self.signal_hash = payload_hash(list(self.rows.values()))
        self.policy = ':'.join(identity)
        run_id = payload_hash((self.book.run_id, self.policy, self.signal_hash))
        self.book = type(self.book)(run_id, self.book.policy, calendar=self.book.calendar)

    def attempt(self, minute, row, changed):
        b = self.book
        before = len(b.reviews)
        should_check = self.openings is not None and 'jm' in dict(b.risk.halted_products)
        if should_check:
            from scripts.research import subing_adaptive_discipline49 as rule
            source = payload_hash((baseline.entry.POLICY, row, minute.execution.bar.source_identity))
            expected = rule.p7_review(b, self.openings[row['at']], entry_eligible=True, entry_source=source)
        super().attempt(minute, row, changed)
        if should_check:
            status = self.attempts[-1]
            if 'sizing' not in status:
                expected = None
            actual = list(b.reviews.values())[before:]
            require((not actual and expected is None) or
                    (len(actual) == 1 and expected is not None and actual[0][0] == expected.evidence
                     and actual[0][1] is True),
                    'P7_RECOVERY')
            self.p7_checked.append(dict(at=row['at'], reviewed=bool(actual), allowed=bool(actual and actual[0][1])))


def verify_reference(window, profile, report):
    index = matched.read(baseline.OUTPUT/'index', matched.INDEX[window])
    require(payload_hash(report) == index['results']['timed'][profile], 'REFERENCE_RECEIPT')


def run_one(window, execution, profile, arm, *, scales=None, openings=None):
    trial = Trial(window, execution, profile, arm, scales=scales, openings=openings).drive()
    report = baseline.audit(trial)
    if arm == 'ref':
        verify_reference(window, profile, report)
    else:
        report['lane'] = arm
    report.update(experiment=VERSION, arm=arm, protocol=PLAN, p7_crosschecks=trial.p7_checked,
                  signal_decisions=list(trial.rows.values()))
    return baseline.entry.store(OUTPUT / 'accounts', report).stem


def inspect_account(report):
    """Separate marked equity and net whole-round measures. Never infer a closing leg."""
    nets = list(matched.rounds(report).values())
    quality = _quality(nets)
    net = D(report['settled_net'])
    after = net
    if report['window'] == '2023':
        first, *_ = report['switches']
        earlier = [d for d in report['daily'] if clock(d['at']) < clock(first['at'])]
        require(earlier and earlier[-1]['day'] == '2023-04-13', 'COMMON_WINDOW')
        after = D(report['daily'][-1]['equity']) - D(earlier[-1]['equity'])
    return dict(net=net, net_after_first=after, days=len(report['daily']), rounds=len(nets), positive=sum(x>0 for x in nets),
                expected=quality['expected_net'], profit_factor=quality['profit_factor'],
                longest_loss_streak=quality['longest_losing_run'], without_best=net-max(nets) if nets else None,
                fees=D(report['fees']), drawdown=D(report['minute_drawdown']),
                waiting=Counter(reason for x in report['management'] if x['status']=='WAIT_EVIDENCE'
                                for reason in x['reasons']),
                attempted=len(report['attempts']), submitted=sum(x['status']=='QUEUED' for x in report['attempts']),
                recoveries=sum(x['allowed'] for x in report['projections']['recoveries']))


def group_name(items):
    return ''.join(sorted(items)) or 'ref'


def decompose(nets):
    """Exact order-averaged marginal attribution, in yuan. No rounding before total checks."""
    require(set(nets) == set(ARMS), 'INCOMPLETE_CUBE')
    effects = {k: Fraction(0) for k in 'ABC'}
    for order in permutations('ABC'):
        previous = 'ref'
        for n, letter in enumerate(order, 1):
            this = group_name(order[:n])
            effects[letter] += (Fraction(nets[this])-Fraction(nets[previous]))/6
            previous = this
    require(sum(effects.values()) == Fraction(nets['ABC'])-Fraction(nets['ref']), 'ATTRIBUTION_SUM')
    return {k: D(v.numerator)/D(v.denominator) for k,v in effects.items()}


def study(window, arms=ARMS):
    protocol()
    execution = baseline.inputs.read_jm(baseline.ARCHIVES[window][0], window=window)
    scales = openings = None
    if any('A' in arm for arm in arms):
        from scripts.research import subing_adaptive_scale49 as scale
        scales = scale.verdicts()
    if any('C' in arm for arm in arms):
        from scripts.research import subing_adaptive_discipline49 as discipline
        openings = discipline.decisions(window, execution)
    receipts = {}
    for arm in arms:
        for cost in PROFILES:
            sha = run_one(window, execution, cost, arm, scales=scales, openings=openings)
            print(window, arm, cost, sha, flush=True)
            receipts[window, arm, cost] = sha
    return receipts


def comparison(window, cost, receipts):
    measures, rounds, signal_hashes, decisions = {}, {}, {}, {}
    statuses, ids = set(), set()
    for arm in ARMS:
        digest = receipts[window, arm, cost]
        r = matched.read(OUTPUT / 'accounts', digest)
        require((r['experiment'], r['protocol'], r['window'], r['arm'], r['costs']) ==
                (VERSION, PLAN, window, arm, cost) and (r['terms'], r['factors']) == baseline.ARCHIVES[window]
                and r['run_id'] not in ids and payload_hash(r['signal_decisions']) == r['signals'], 'ARM_RECEIPT')
        if arm == 'ref':
            verify_reference(window, cost, {k: v for k, v in r.items()
                if k not in {'experiment','arm','protocol','p7_crosschecks','signal_decisions'}})
        require(all(x['reviewed'] == x['allowed'] for x in r['p7_crosschecks']), 'P7_RECEIPT')
        ids.add(r['run_id'])
        days = tuple(d['day'] for d in r['daily'])
        require(days == tuple(sorted(set(days))) and len(days) == (242 if window == '2023' else 58)
                and D(r['daily'][-1]['equity']) - 1_000_000 == D(r['settled_net']), 'DAY_COUNT')
        statuses.add(days)
        signal_hashes[arm] = r['signals']
        decisions[arm] = {(d['contract'], d['at'], d['side']): d['action'] for d in r['signal_decisions']}
        require(len(decisions[arm]) == len(r['signal_decisions']) == (466 if window=='2023' else 107)
                and decisions[arm].keys() == decisions['ref'].keys(), 'SIGNAL_UNIVERSE')
        measures[arm] = dict(inspect_account(r), account=digest,
                             p7_crosschecks=len(r['p7_crosschecks']),
                             transfers=sum(bool(m.get('handover')) for m in r['management']))
        rounds[arm] = matched.rounds(r)
    require(len(statuses) == 1, 'CALENDAR')
    pairs = {}
    for key in 'ABC':
        effects = {}
        for base in ARMS:
            if key in base:
                continue
            updated = group_name(set('' if base == 'ref' else base) | {key})
            if key == 'B':
                require(signal_hashes[base] == signal_hashes[updated], 'EXIT_ALTERED_SIGNAL')
            before, after = decisions[base], decisions[updated]
            introduced = sum(after[k].startswith('OPEN_') and before[k] != after[k] for k in before)
            removed = sum(before[k].startswith('OPEN_') and before[k] != after[k] for k in before)
            require(key != 'C' or not removed, 'P17_REMOVED')
            effects[base] = dict(target=updated, new_signals=introduced, removed_signals=removed,
                                 **matched.compare(rounds[base], rounds[updated]))
        pairs[key] = effects
    contributions = {name: decompose({k: m[name] for k, m in measures.items()}) for name in ('net','net_after_first')}
    return dict(metrics=measures, signals=signal_hashes, changes=pairs, contributions=contributions)


def evaluate(receipts):
    protocol()
    expected = {(w,a,c) for w in WINDOWS for a in ARMS for c in PROFILES}
    require(set(receipts) == expected and len(set(receipts.values())) == len(expected), 'ACCOUNT_MATRIX')
    results = {}
    for w in WINDOWS:
        windows = {cost: comparison(w, cost, receipts) for cost in PROFILES}
        require(all(s['signals'] == windows['base']['signals'] for s in windows.values()), 'COST_DEPENDENT_SIGNAL')
        results[w] = windows
    return baseline.entry.store(OUTPUT, dict(protocol=PLAN, version=VERSION, results=results))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--window', choices=WINDOWS)
    parser.add_argument('--arms', nargs='+', choices=ARMS)
    args = parser.parse_args()
    index = {}
    for window in (args.window,) if args.window else WINDOWS:
        index.update(study(window, args.arms or ARMS))
    if not args.window and not args.arms:
        print(evaluate(index))
