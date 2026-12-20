"""Offline transfer diagnostics and JM15 entry on the authenticated physical tape."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_entry31 as entry, subing_original_risk31 as opening
from guiyi_quant.subing_original_entry28 import PriorAverage
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_adaptive_universe47 as universe

PLAN = 'de21590255b8f7b1c22e3979949b7115eb7ac2541c8171576e3c95281d393466'
POLICY = 'subing_adaptive47_jm15_physical_half_p17_v1'
OUTPUT = universe.OUTPUT.parent / 'entry'
AT, DAY = datetime.fromisoformat, date.fromisoformat


def check_plan():
    raw = (universe.ROOT / 'docs/research/subing-adaptive-entry47.md').read_bytes()
    if sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() != PLAN:
        raise ValueError('ENTRY47_PROTOCOL')


def store(folder, value):
    raw = json.dumps(_wire(value), sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    path = folder / (sha256(raw).hexdigest() + '.json')
    folder.mkdir(exist_ok=True, parents=True)
    if not path.exists():
        tmp = path.with_suffix('.tmp')
        tmp.write_bytes(raw)
        tmp.replace(path)
    if path.read_bytes() != raw:
        raise ValueError('ENTRY47_EVIDENCE_DRIFT')
    return path


class Tape:
    def __init__(self, segment):
        self.product, self.contract = segment['product'], segment['physical_contract']
        self.rows = {f: item['bars'] for f, item in segment['frequencies'].items()}
        self.ends = {f: [AT(b['bar_end']) for b in rows] for f, rows in self.rows.items()}
        self.days = defaultdict(list)
        for freq, ends in self.ends.items():
            if ends != sorted(set(ends)):
                raise ValueError('ENTRY47_ENDPOINT_ORDER')
        for b in self.rows['15m']:
            if b['phase'] == 'OWNED':
                self.days[b['trading_day']].append(b)

    def pair(self, freq, at, *, earlier=False):
        ends = self.ends[freq]
        k = bisect_left(ends, at) - int(earlier)
        if k < 1 or k >= len(ends) or not earlier and ends[k] != at:
            return None
        a, b = self.rows[freq][k-1:k+1]
        if (a['epoch'] != b['epoch'] or any(row['quality'] != 'VERIFIED' or row['ema'] is None
                or not row['completed'] or not row['source'] for row in (a, b))):
            return None
        if not (ends[k-1] <= AT(a['confirmed_at']) < ends[k] <= AT(b['confirmed_at'])):
            raise ValueError('ENTRY47_PAIR_CLOCK')
        if earlier and AT(b['confirmed_at']) >= at:
            return None
        return a, b

    def opening(self, cross):
        day, end, known = DAY(cross['trading_day']), AT(cross['bar_end']), AT(cross['confirmed_at'])
        rows = [b for b in self.days[cross['trading_day']] if AT(b['bar_end']) <= end]
        if (not rows or any(b['quality'] != 'VERIFIED' or not b['source'] or not b['completed']
                            or not AT(b['bar_end']) <= AT(b['confirmed_at']) <= known for b in rows)):
            return opening.RangeDecision('P17_COMPLETED_15M_PREFIX_UNPROVEN')
        first = rows[0]
        closes = tuple(opening.RangeClose(self.contract, day, '15m', AT(row['bar_end']),
                         AT(row['confirmed_at']), D(row['close']), row['source']) for row in rows[1:])
        anchor = opening.OpeningRange(self.product, self.contract, day, D(first['low']), D(first['high']),
                                       AT(first['confirmed_at']), first['source'], tuple(x.ended_at for x in closes))
        return opening.review_opening_range(anchor, closes, (), side=cross['direction'],
                    signal_frequency=cross['frequency'], as_of=known, calibration_at=known)

    def judge(self, cross, *, relative=False):
        at, known = AT(cross['bar_end']), AT(cross['confirmed_at'])
        freq, side = cross['frequency'], cross['direction']
        pair = self.pair(freq, at)
        if (not pair or side not in ('LONG', 'SHORT') or
                (cross['product'], cross['physical_contract']) != (self.product, self.contract) or
                any(cross[k] != pair[1][k] for k in ('source', 'trading_day', 'confirmed_at', 'volume',
                                                     'ema', 'ema_slope', 'close')) or pair[1]['phase'] != 'OWNED'):
            raise ValueError('ENTRY47_CROSS_SOURCE')
        prev, row = pair
        if D(row['ema']) - D(prev['ema']) != D(row['ema_slope']):
            raise ValueError('ENTRY47_LOCAL_SLOPE')
        half = cross['half_median']
        if (half.get('last_reference') and AT(half['last_reference']) >= at or
                half['verdict'] != 'UNPROVEN' and (not half.get('last_reference') or half['count'] != 20)):
            raise ValueError('ENTRY47_BACKGROUND')
        aligned = D(row['ema_slope']) * (1 if side == 'LONG' else -1) > 0
        report = dict(at=at, confirmed_at=known, product=self.product, contract=self.contract, frequency=freq,
                      side=side, source=row['source'], evidence=payload_hash(cross),
                      aligned=aligned, geometry=half['verdict'], relative04=cross['relative04']['verdict'],
                      volume_ratio=row['volume_ratio'], action='DIAGNOSTIC_ONLY', reason='OUTSIDE_JM15')
        if (self.product, freq) != ('jm', '15m'):
            return report
        market = entry.ShortFacts(self.product, self.contract, freq, DAY(row['trading_day']), at, known,
                    AT(prev['bar_end']), AT(prev['confirmed_at']), row['source'], prev['source'], D(cross['height']),
                    D(row['close']), D(row['ema']), D(prev['ema']), 'UNKNOWN', D(row['volume']), D(prev['volume']))
        priors, adjacent = [], None
        for upper in ('30m', '60m'):
            earlier = self.pair(upper, at, earlier=True)
            if not earlier:
                continue
            a, b = earlier
            fact = PeriodFact(self.product, self.contract, upper, AT(b['bar_end']), AT(b['confirmed_at']),
                              b['source'], None, 'EMA_SIDE')
            prior = PriorAverage(fact, D(b['ema']) - D(a['ema']), D(b['close']) - D(b['ema']))
            priors.append(prior)
            if upper == '30m':
                adjacent = entry.AdjacentAverage(fact.bar_end, prior)
        core = entry.evaluate_entry(entry.EntryFacts(market, side, 'EMA21', tuple(priors)), (),
                                    as_of=known, adjacent=adjacent)
        action, reason = core.action, core.reason
        if reason == 'A24_SIGNED_GEOMETRY_UNPROVEN':
            if relative:
                geometry = cross['relative04']
                if any(w.get('last_reference') and AT(w['last_reference']) >= at
                       for w in geometry['evidence'].values()):
                    raise ValueError('ENTRY47_RELATIVE_CLOCK')
                half = dict(verdict=geometry['verdict'], reason='RELATIVE04_' + geometry['verdict'])
            action = {'NEAR': 'OPEN_' + side, 'FAR': 'DO_NOT_OPEN', 'UNPROVEN': 'WAIT_EVIDENCE'}[half['verdict']]
            reason = half['reason']
        discipline = self.opening(cross)
        report.update(reason=reason, before_range=action, range_reason=discipline.reason,
                      range_exit=discipline.first_exit_at, action=opening.qualify_entry(action, discipline),
                      higher=[(p.bar.frequency, p.bar.bar_end, p.slope, p.close_minus_average) for p in priors])
        return report


def decisions(segment, *, relative=False):
    tape = Tape(segment)
    results = [tape.judge(c, relative=relative) for f, group in segment['crossings'].items() for c in group if c['frequency'] == f]
    keys = {(r['frequency'], r['at']) for r in results}
    if len(keys) != len(results) or len(keys) != sum(map(len, segment['crossings'].values())):
        raise ValueError('ENTRY47_DUPLICATE_OR_MISROUTED_SIGNAL')
    return tuple(sorted(results, key=lambda r: (r['at'], r['frequency'])))


def study():
    check_plan()
    summary, seen = [], set()
    for segment in universe.iter_segments():
        key = tuple(segment[k] for k in ('window', 'product', 'physical_contract', 'owned_since', 'owned_through'))
        if key in seen:
            raise ValueError('ENTRY47_DUPLICATE_OWNER')
        seen.add(key)
        rows = decisions(segment)
        digest = store(OUTPUT / 'decisions', dict(key=key, policy=POLICY, protocol=PLAN,
                       segment_sha256=sha256(universe._bytes(segment)).hexdigest(), decisions=rows)).stem
        for f, data in segment['frequencies'].items():
            freq_rows = [r for r in rows if r['frequency'] == f]
            summary.append(dict(segment=key, frequency=f, status=data['status'], count=len(freq_rows),
                                half=Counter(r['geometry'] for r in freq_rows),
                                relative04=Counter(r['relative04'] for r in freq_rows),
                                action=Counter(r['action'] for r in freq_rows), decisions=digest))
    expected = set()
    for window in universe.coverage.WINDOWS:
        archive, *_ = universe.coverage._source(universe.ROOT, window)
        for item in archive['products']:
            for owner in item['frequencies']['30m']:
                expected.add((window, item['product'], owner['contract'],
                              owner['selected_since'], owner['selected_through']))
    if expected != seen:
        raise ValueError('ENTRY47_INCOMPLETE_ARCHIVE')
    return store(OUTPUT, dict(policy=POLICY, protocol=PLAN, summary=summary))


if __name__ == '__main__':
    print(study())
