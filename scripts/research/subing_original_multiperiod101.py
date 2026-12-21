"""Offline JM. Require a finalized same-close cohort and clocked neighbors before JM15 preflight."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from hashlib import sha256

from scripts.research import subing_original_clock97 as clock
from scripts.research import subing_original_environment101 as env
from scripts.research import subing_original_route93 as route

chain, periods = route.chain, route.periods
OUTPUT = chain.ROOT / 'output/subing-original-101/multiperiod'
PLAN = 'c5fdee9731cfd7cad2ceab23d1c7c5d6bccb1b010c30080091d2d582573db482'
VERSION = 'subing_original_jm15_multiperiod101_v1'
BASELINE = '416088219c2974944ba7961c47f1c47f3d9686847047130163d39b0e9e61a4b1'


def require(ok, reason):
    if not ok:
        raise ValueError('MULTIPERIOD101_' + reason)


def protocol():
    env.protocol()
    for name, pin in (('multiperiod101', PLAN), ('clock97', clock.PLAN)):
        raw = (chain.ROOT / f'docs/research/subing-original-{name}.md').read_bytes()
        require(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest() == pin, 'PLAN')


def completed(tape, sessions, when):
    """Only today's completed endpoints and up to two predecessors of each frequency."""
    series = {}
    for f in clock.FREQUENCIES:
        ends = tape.ends[f]
        first = max(0, bisect_left(ends, sessions[0].start) - 2)
        series[f] = dict(bars=tape.rows[f][first:bisect_right(ends, when)])
    return route.adm.TAPE(dict(product=tape.product, physical_contract=tape.contract, frequencies=series))


def gate(record, proofs):
    """Hypothetical flat eligibility only. Never substitutes for the account's own checks."""
    signals = {s['frequency']: s for s in record['signals']}
    require(signals and len(signals) == len(record['signals']) and signals.keys() == proofs.keys(), 'COHORT')
    for f, row in signals.items():
        p = proofs[f]
        require(p['frequency'] == f and p['contract'] == row['contract'] == record['contract']
                and p['at'] == row['at'] == record['at'] and p['source'] == row['source']
                and p['side'] == row['side'] and p['known_at'] == row['confirmed_at'] == record['confirmed_at']
                and p['day'] == row['day'] == str(record['day']), 'PROOF')
    if record['unavailable'] or not record.get('finalization'):
        return 'WAIT_INCOMPLETE_ENDPOINT'
    if record['relation'] == 'OPPOSITE_SIDES' or len({r['side'] for r in signals.values()}) > 1:
        return 'WAIT_OPPOSITE_PERIOD_CROSSES'
    qualified = tuple(sorted(f for f, r in signals.items() if r['action'] == 'OPEN_' + r['side']))
    require(qualified == record['qualified'], 'QUALIFICATIONS')
    if any(p['status'] != 'VERIFIED' or p['missing'] for p in proofs.values()):
        return 'WAIT_ADJACENT_EVIDENCE'
    if not qualified:
        return 'NO_QUALIFIED_PERIOD'
    require(all(proofs[f]['scope'] == 'REVIEWED' for f in qualified), 'SCOPE')
    largest = max(qualified, key=clock.FREQUENCIES.index)
    if len(qualified) > 1:
        require(record['review'] == 'A26_OPEN_ONCE_MANAGED_BY_LARGEST'
                and record['manager'] == largest, 'SELECTION')
    return 'CHECK_JM15_ACCOUNT' if largest == '15m' else 'HIGHER_EXECUTION_UNSUPPORTED'


def inventory(prepared):
    ex, parts, _ = prepared
    windows = route.adm._calendar(ex)
    targets = defaultdict(dict)
    for key, part in parts.items():
        for f in clock.FREQUENCIES:
            for x in periods.verify_crosses(part, f, windows):
                when = clock.AT(x['bar_end'])
                require(f not in targets[when] and ex.rank1_by_day[clock.DAY(x['trading_day'])] == key, 'RANK')
                targets[when][f] = x
    return dict(sorted(targets.items()))


class Replay(route.Replay):
    directory = OUTPUT

    def __init__(self, prepared):
        protocol()
        ex, parts, _ = prepared
        require(ex.sources['snapshot'] == route.TERMS and chain.digest(
            {k:p.identity for k, p in parts.items()}) == route.adm.SCOPE.PHYSICAL, 'ARCHIVES')
        self.environment = env.from_execution(ex)
        first = min(ex.rank1_by_day)
        self.prior = {**self.environment.previous, first: periods.preheat_day(parts[ex.rank1_by_day[first]])}
        self.targets = inventory(prepared)
        super().__init__(prepared)
        self.mode = VERSION
        self.policy = ':'.join((VERSION, PLAN, env.POLICY, env.PLAN, self.environment.source,
                                clock.VERSION, clock.PLAN, self.policy))
        b = self.book
        self.book = type(b)(chain.digest((b.run_id, self.policy)), b.policy, calendar=b.calendar)
        self.clocks, self.cohorts = {}, []
        self._eligible = None

    def _review(self, minute):
        bar = minute.execution.bar
        when, key, day = bar.bar_end, bar.physical_contract, bar.trading_day
        require(minute.received_at == when, 'RECEIPT')
        sessions = self.calendar[key, day].sessions
        full = self.segments[key][0]
        tape = completed(full, sessions, when)
        if key not in self.clocks:
            self.clocks[key] = clock.PriorityCursor('jm', key, chain.digest((VERSION, key, day))), None
        cursor, previous = self.clocks[key]
        args = when, self.prior[day], sessions, cursor, previous
        record, updated = clock.same_close(tape, *args)
        require((record, updated) == clock.same_close(full, *args), 'PREFIX')
        proofs = {}
        for f, x in self.targets[when].items():
            event = clock.crossing(tape, f, when)
            require(event and all(event[k] == x[k] for k in event)
                    and (f == '1d' or clock.D(event['close']) == bar.close), 'BINDING')
            proofs[f] = env.inspect(tape, event, self.environment)
            require(proofs[f] == env.inspect(full, event, self.environment), 'ADJACENT_PREFIX')
            if f == '15m' and proofs[f]['status'] == 'VERIFIED':
                require(env.admit(tape, event, self.environment, self.library) == self.rows[when], 'JM15')
        status = gate(record, proofs)
        self.clocks[key] = updated, when if updated is not cursor else previous
        return dict(record, environment=proofs, flat_gate=status)

    def _process(self, batch):
        minute, = (m for m in batch if m.active_rank1)
        at = minute.execution.bar.bar_end
        if at not in self.targets:
            require(at not in self.crosses, 'MISSING_COHORT')
            return super()._process(batch)
        require(max(m.received_at for m in batch) == at, 'BATCH_CLOCK')
        group = self._review(minute)
        self._eligible = (minute, group)
        try:
            super()._process(batch)
            self.cohorts.append(group)
        finally:
            self._eligible = None

    def attempt(self, minute, row, changed):
        require(self.confirm_original(minute, row) and self._eligible is not None
                and self._eligible[0] is minute, 'OUTSIDE_CLOCK')
        group = self._eligible[1]
        local, = (s for s in group['signals'] if s['frequency'] == '15m')
        require(all(local[k] == row[k] for k in ('at','contract','side','source','action','confirmed_at')), 'BYPASS')
        if group['flat_gate'] == 'CHECK_JM15_ACCOUNT':
            return super().attempt(minute, row, changed)
        reason = group['flat_gate']
        self.reviews.append(dict(at=row['at'], contract=row['contract'], verdict=reason))
        self.attempts.append(dict(at=row['at'], contract=row['contract'], known_at=row['confirmed_at'],
                                  side=row['side'], evidence=row['evidence'], status=reason))

    def checkpoint(self):
        require(self._eligible is None, 'PARTIAL_CLOCK')
        return dict(super().checkpoint(), groups=chain.digest(self.cohorts),
                    cursors=chain.digest(route._stable(self.clocks)))

    def drive(self):
        super().drive()
        require([g['at'] for g in self.cohorts] == list(self.targets), 'COVERAGE')
        return self


def compare(groups):
    baseline = chain.read(periods.OUTPUT / 'signals', clock.REFERENCE)['rows']
    rows = {(r['contract'], r['frequency'], clock.AT(r['at'])): r for r in baseline}
    require(len(rows) == len(baseline), 'REFERENCE')
    for group in groups:
        for s in group['signals']:
            b = rows.pop((s['contract'], s['frequency'], s['at']))
            require(all(s[k] == b[k] for k in ('source','day','side','range_reason','geometry','reason','action'))
                    and s['confirmed_at'] == clock.AT(b['confirmed_at'])
                    and s['range_exit'] == (clock.AT(b['range_exit']) if b['range_exit'] else None)
                    and all(s[k] == clock.D(b[k]) for k in ('slope','close','height','volume')), 'REFERENCE_DRIFT')
    require(not rows, 'MISSING_REFERENCE')
    return len(baseline)


def study():
    q = chain.h.prepare(market_only=True)
    ex = q[0]
    split = next(i for i, m in enumerate(ex.minutes) if m.execution.bar.bar_end == q[2])
    run = Replay(q).through(split)
    witness = run.checkpoint()
    run.drive()
    count = compare(run.cohorts)
    terminal = run.checkpoint()
    report = chain.h.c.audited_report(run)
    cohort = chain.store(OUTPUT / 'cohorts', dict(plan=PLAN, rows=run.cohorts)).stem
    report.update(protocol=PLAN, proof=run.proof, cohort=cohort, preflight=run.reviews,
                  fee_factor=clock.D(1), slippage_ticks=1)
    pin = chain.store(OUTPUT / 'accounts', report).stem
    current = chain.read(OUTPUT / 'accounts', pin)
    base = chain.read(route.OUTPUT / 'accounts', BASELINE)
    require(current['mode'] == VERSION and current['run_id'] != base['run_id']
            and all(current[k] == base[k] for k in ('terms','factors','signal_decisions','attempts','order_events',
                    'fills','ledger_commands','daily','closed','minute_count','fees','settled_net','positions',
                    'pending','management','switches','preflight')), 'REGRESSION')
    restored = route.audit.restore_native(current, ex, 1)
    require(Replay.recover(q, witness).drive().checkpoint() == terminal, 'RESTART')
    return chain.store(OUTPUT, dict(plan=PLAN, version=VERSION, baseline=BASELINE, account=pin,
        cohort=cohort, restart=witness, terminal=terminal, restored=restored,
        minutes=current['minute_count'], days=len(current['daily']), switches=len(current['switches']),
        crosses=count, groups=len(run.cohorts), relations=Counter(g['relation'] for g in run.cohorts),
        checks=Counter(g['flat_gate'] for g in run.cohorts), attempts=len(run.attempts),
        adjacent=Counter(p['status'] for g in run.cohorts for p in g['environment'].values())))


if __name__ == '__main__':
    print(study())
