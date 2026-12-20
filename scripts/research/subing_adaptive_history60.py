"""Replay the same two JM15 hypotheses across all thirteen previously opened quarters."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import chain

from scripts.research import subing_adaptive_account59 as acc

c, w, d, rank = acc.c, acc.w, acc.d, acc.rank
base = c.base
PLAN = 'dcd6dcd3dff040270031de316ddebb4fa9093b6a8bd7a3d8904107184c9d2172'
PARENT = 'dbbcaa7bbb33b0d85d2925fd1753c32b088ade038eab8ab1cd672629dacbc11a'
VERSION = 'subing_candidate60_jm15_continuous_v1'
OUTPUT = c.OUTPUT.parent.parent / 'subing-adaptive-60/history'
ARMS = ('Q', 'rank59')


def check(ok, key):
    if not ok:
        raise ValueError('HISTORY60_' + key)


def protocol():
    raw = (w.f.ROOT / 'docs/research/subing-adaptive-history60.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')
    controls = acc.protocol()
    old = d.read(acc.OUTPUT, PARENT)
    check(old['protocol'] == acc.PLAN and old['parent'] == d.report.SUMMARY, 'PARENT')
    parents = {}
    for result in old['results']:
        cost = result['cost']
        check(result['parent'] == controls[cost]['account'], 'CONTROL')
        parents['Q', cost] = (c.OUTPUT, result['parent'])
        parents['rank59', cost] = (acc.OUTPUT, result['account'])
    check(len(parents) == 6, 'MATRIX')
    return parents


def append_bars(bars, rows):
    def fact(row):
        return {k:v for k,v in row.items() if k not in ('phase', 'fold_phase')}
    check(len(rows) > len(bars) and all(fact(a) == fact(b) for a,b in zip(bars, rows)), 'PREFIX')
    suffix = rows[len(bars):]
    check(not bars or all(r['phase'] == 'OWNED' for r in suffix), 'GAP')
    check(all(r['factor_ready'] and r['quality'] == 'VERIFIED' for r in suffix if r['phase'] == 'OWNED'),
          'QUALITY')
    bars.extend(suffix)


class Joined(base.management.PhysicalEvidence):
    def __init__(self, parts):
        check(all((p.product, p.contract) == ('jm','JM2405') and not p.missing for p in parts), 'PHYSICAL')
        item = dict(product='jm', physical_contract='JM2405', source_identities=[p.identity for p in parts],
                    owned_since=parts[0].item['owned_since'], owned_through=parts[-1].item['owned_through'],
                    frequencies={}, crossings={})
        coverage = {}
        for freq in parts[0].item['frequencies']:
            bars, crossings = [], []
            for p in parts:
                append_bars(bars, p.item['frequencies'][freq]['bars'])
                crossings.extend(p.item['crossings'][freq])
            ends = [c.AT(x['bar_end']) for x in crossings]
            check(ends == sorted(set(ends)), 'CROSSINGS')
            item['frequencies'][freq] = dict(bars=bars)
            item['crossings'][freq] = crossings
            coverage[freq] = dict(owned_status='VERIFIED')
        self._index(item, sha256(base.entry.universe._bytes(item)).hexdigest(), coverage)


def merge(parts):
    pins = [base.YEAR, base.TERMS, w.payload_hash(list(w.TERMS.values()))]
    check([p.sources['snapshot'] for p in parts] == pins, 'SNAPSHOT')
    def concat(key):
        return tuple(chain.from_iterable(getattr(p, key) for p in parts))
    def mapping(key):
        return c.disjoint(getattr(p, key) for p in parts)
    days = mapping('rank1_by_day')
    check([(str(min(p.rank1_by_day)), str(max(p.rank1_by_day)), len(p.rank1_by_day)) for p in parts] ==
          [('2023-01-03','2023-12-29',242), ('2024-01-02','2024-03-29',58), ('2024-04-01','2026-03-31',483)],
          'DAYS')
    for left, right in zip(parts, parts[1:]):
        check(left.minutes[-1].execution.bar.bar_end < right.minutes[0].execution.bar.bar_end and
              left.rank1_by_day[max(left.rank1_by_day)] == right.rank1_by_day[min(right.rank1_by_day)] == 'JM2405',
              'SEAM')
    return base.inputs.JMExecutionInput(
        concat('minutes'), concat('calendar'), mapping('settlement'), mapping('turnover'), concat('turnover_packets'),
        dict(snapshot=w.payload_hash(pins), clock='HISTORICAL_COMPLETION_PROXY'),
        mapping('physical_settlement'), mapping('physical_turnover'), days, concat('turnover_gaps'))


def prepare(*, market_only=False):
    parts, tapes = [], defaultdict(list)
    for window in ('2023','2024q1'):
        terms, archives = base.ARCHIVES[window]
        parts.append(base.inputs.read_jm(terms, window=window))
        for key, pin in archives.items():
            t = base.management.PhysicalEvidence(base.entry.universe.OUTPUT / window / 'jm' / key / 'receipt.json')
            check(t.identity == pin, 'SOURCE')
            tapes[t.contract].append(t)
    if market_only:
        # No training verdicts or historical account decisions before an Original seal.
        executions, markets = [], defaultdict(list)
        for number in c.FOLDS:
            execution, group = w.prepare(number)
            executions.append(execution)
            for key, tape in group.items():
                markets[key].append(tape)
        late = c.merge_execution(executions)
        physical = {k: c.join_contract(v) for k, v in markets.items()}
    else:
        late, physical, _, _ = c.prepare()
    for name, t in physical.items():
        tapes[name].append(t)
    check({k:len(v) for k,v in tapes.items() if len(v)>1} == {'JM2405':3}, 'SEAMS')
    combined = {k:Joined(v) if len(v)>1 else v[0] for k,v in tapes.items()}
    return merge([*parts, late]), combined, late.minutes[0].execution.bar.bar_end


class Replay(base.Replay):
    _inputs = c.Replay._inputs
    _physical = c.Replay._physical

    def __init__(self, prepared, arm, cost, parent):
        check(arm in ARMS and cost in w.f.PROFILES, 'GROUP')
        ex, self.physical, seam = prepared
        self.source = ex.sources['snapshot']
        super().__init__(dict(window='2023_2026Q1_JM15'), ex, cost, 'timed', require_p9_handover=True)
        check(list(self.rows) == sorted(self.rows), 'ORDER')
        models = {k:rank.RankTape(t.rows['15m'], contract=k, frequency='15m')
                  for k,(t,_) in self.segments.items()}
        scales = {}
        for at, row in self.rows.items():
            key = row['contract']
            median, quartile = models[key].compare(self.crosses[at])
            scale = median if arm == 'rank59' else quartile
            scales[key, '15m', at] = scale
            self.rows[at] = w.f.apply_rules(row, self.crosses[at], scale=scale)
        late = [row for at,row in self.rows.items() if at >= seam]
        check(len(late) == 806 and c.short._wire(late) == parent['signal_decisions'], 'LATE_SIGNALS')
        self.signal_hash = w.payload_hash(list(self.rows.values()))
        self.scale_hash = w.payload_hash([scales[k] for k in sorted(scales)])
        self.arm, self.mode, self.withheld = arm, 'short', []
        self.managers = {k:c.short.ManagementReplay('jm', k, m.sessions, require_p9_handover=True)
                         for k,m in self.managers.items()}
        self.policy = ':'.join((VERSION, PLAN, arm, rank.PLAN if arm=='rank59' else rank.q75.PLAN, c.short.PLAN))
        b = self.book
        identity = w.payload_hash((b.run_id, self.policy, self.signal_hash, self.scale_hash))
        self.book = type(b)(identity, b.policy, calendar=b.calendar)


def accounts():
    parents, prepared = protocol(), prepare()
    ids = {}
    for cost in w.f.PROFILES:
        for arm in ARMS:
            root, pin = parents[arm,cost]
            parent = d.read(root/'accounts', pin)
            run = Replay(prepared, arm, cost, parent)
            body = c.audited_report(run.drive())
            body.update(protocol=PLAN, parent=pin)
            digest = base.entry.store(OUTPUT/'accounts', body).stem
            ids[arm,cost] = digest
            print(arm, cost, digest, body['settled_net'], flush=True)
    return ids


def bridge(r, parent, seam):
    before, after = c.rounds(parent), c.rounds(r)
    later = {k:legs for k,legs in after.items() if c.AT(k[2]) >= seam}
    changes = [dict(key=k, old=before.get(k), new=later.get(k)) for k in sorted(before.keys() | later.keys())
               if before.get(k) != later.get(k)]
    cut = r['daily'][299]
    check(cut['day'] == '2024-03-29' and [x['day'] for x in r['daily'][300:]] ==
          [x['day'] for x in parent['daily']], 'BRIDGE')
    early = D(cut['equity']) - 1_000_000
    late = D(r['settled_net']) - early
    shifts = [D(y['equity']) - D(x['equity']) - early
              for x,y in zip(parent['daily'], r['daily'][300:], strict=True)]
    check(late - D(parent['settled_net']) == shifts[-1], 'BRIDGE_EQUITY')
    carry = [k for k,legs in after.items() if c.AT(k[2]) < seam and any(c.AT(l[8]) >= seam for l in legs)]
    return dict(early=early, late=late, boundary_quantity=cut['open_quantity'], carried=carry, changes=changes,
                differing_days=sum(x!=0 for x in shifts), delta=shifts[-1])


def evaluate(ids):
    parents = protocol()
    ex, physical, seam = prepare()
    check(ids.keys() == parents.keys() and len(set(ids.values())) == 6, 'ACCOUNTS')
    minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    ends, fingerprints = {}, {}
    for day in sorted(ex.rank1_by_day):
        ends[day.year,(day.month-1)//3] = str(day)
    check(len(ends) == 13 and len(minutes) == len(ex.minutes), 'CLOCK')
    groups, pairs = [], []
    for cost in w.f.PROFILES:
        accounts = []
        for arm in ARMS:
            folder, parent_id = parents[arm,cost]
            parent = d.read(folder/'accounts', parent_id)
            digest = ids[arm,cost]
            r = d.read(OUTPUT/'accounts', digest)
            rows = r['signal_decisions']
            identity = (r['signals'],r['scale'])
            check((r['arm'],r['costs'],r['mode'],r['terms'],r['parent'],r['protocol']) ==
                  (arm,cost,'short',ex.sources['snapshot'],parent_id,PLAN) and
                  r['factors'] == {k:t.identity for k,t in physical.items()} and
                  w.payload_hash(rows) == r['signals'] and fingerprints.setdefault(arm,identity) == identity and
                  [x for x in rows if c.AT(x['at']) >= seam] == parent['signal_decisions'] and
                  [x['at'] for x in rows if x['action'].startswith('OPEN_')] == [x['at'] for x in r['attempts']],
                  'PARITY')
            stats = w.inspect(r,end)
            d.cost52.trace(r,minutes,end,ex.settlement[end.execution.bar.trading_day])
            values = sorted(D(x['net']) for x in r['closed'])
            quarters = c.quarterly(r,list(ends.values()))
            split = bridge(r,parent,seam)
            check(sum(q['net'] for q in quarters[:5]) == split['early'], 'EARLY')
            groups.append(dict(arm=arm, cost=cost, account=digest, parent=parent_id, bridge=split,
                               actions=Counter(x['action'] for x in rows), best=values[-1],
                               without_best=sum(values[:-1]), quarters=quarters, relative_dd=c.equity_path(r,ex),
                               **stats))
            accounts.append(r)
        a,b = groups[-2:]
        changes = [y['net']-x['net'] for x,y in zip(a['quarters'],b['quarters'],strict=True)]
        attribution = acc.attribute(*accounts)
        check(sum(changes) == attribution['delta'], 'DELTA')
        pairs.append(dict(cost=cost, early=sum(changes[:5]), late=sum(changes[5:]), quarters=changes, **attribution))
    return base.entry.store(OUTPUT,dict(version=VERSION, protocol=PLAN, parent=PARENT, terms=ex.sources['snapshot'],
                            turnover_gaps=ex.turnover_gaps, groups=groups, pairs=pairs, independent_score=None))


SUMMARY = '6def20e0a40288954aeb481c4ad207e72255eb27b80e507a64fd0cd1ae52953a'
GRID = 'e8ee7b445ba779a18801d11369c6cd7396cb75a332a6b35fed009c7ac97d047a'
ADDITION = '70bbe23fdd73ee539210d3dd60944cd2d02d4b70039f95ca74961855e1797ea3'


def stress():
    from dataclasses import replace
    from scripts.research import subing_adaptive_friction60 as grid

    raw = (w.f.ROOT / 'docs/research/subing-adaptive-history60.md').read_bytes()
    check(sha256(raw.split('\n### 追加结果\n'.encode(), 1)[0]).hexdigest() == ADDITION, 'ADDENDUM')
    root, pin = protocol()['rank59','base']
    full = d.read(OUTPUT, SUMMARY)
    ref, = (g for g in full['groups'] if (g['arm'],g['cost']) == ('rank59','base'))
    control = d.read(OUTPUT/'accounts',ref['account'])
    cells = d.read(grid.OUTPUT, GRID)['cells']
    parent = d.read(grid.OUTPUT/'accounts', cells['fee1_tick2']['account'])
    prepared = prepare()
    ex, _, seam = prepared
    run = Replay(prepared, 'rank59', 'base', d.read(root/'accounts',pin))
    check(run.book.run_id == control['run_id'] and cells['base']['account'] == pin and
          (cells['fee1_tick2']['ticks'],D(cells['fee1_tick2']['fee_factor'])) == (2,1), 'BASE')
    book = run.book
    run.profile = 'fee1_tick2'
    run.policy += ':' + ADDITION
    identity = w.payload_hash((book.run_id, run.policy, GRID, SUMMARY, run.profile))
    run.book = type(book)(identity, replace(book.policy,slippage_ticks=2), calendar=book.calendar)
    body = c.audited_report(run.drive())
    body.update(protocol=ADDITION, parent=ref['account'], fee_factor=D(1), slippage_ticks=2)
    digest = base.entry.store(OUTPUT/'accounts',body).stem
    print(digest,flush=True)
    r = d.read(OUTPUT/'accounts',digest)
    check(all(r[k]==control[k] for k in ('signal_decisions','scale','terms','factors','minute_count')), 'PAIR')
    market = grid.retry.Market(ex)
    baseline = grid.audit_rounds(control,market,D(1),1)
    after = grid.audit_rounds(r,market,D(1),2)
    best = max((k for k,v in baseline.items() if v.path.closed), key=lambda k:baseline[k].realized)
    check(baseline[best].realized == D(ref['best']), 'WINNER')
    if best in after:
        proof = dict(filled=True, net=after[best].settled, legs=after[best].legs)
    else:
        reason, quote = grid.no_attempt_reason(best,grid.snapshot(r),market,1,2)
        proof = dict(filled=False, reason=reason, quote=quote)
    return base.entry.store(OUTPUT,dict(protocol=ADDITION, source=SUMMARY, grid=GRID, account=digest,
                            best=best, proof=proof, bridge=bridge(r,parent,seam), relative_dd=c.equity_path(r,ex),
                            **w.inspect(r,market.end)))


if __name__ == '__main__':
    print(evaluate(accounts()))
    print(stress())
