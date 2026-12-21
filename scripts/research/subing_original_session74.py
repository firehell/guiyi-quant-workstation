"""A32 physical-session audit. No labels as input to decisions, no trading account."""
from bisect import bisect_left
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
import json

from scripts.research import subing_original_entry31 as entry
from scripts.research.subing_adaptive_entry47 import store

tape = entry.tape
ROOT = tape.inputs.ROOT
OUTPUT = ROOT / 'output/subing-original-74/session'
PLAN = 'db9a7bbe31e8943d3c9ddd95279d7d20a0f36cfb6071da79a91a34abef732f7b'
VERSION = 'subing_original_jm5_a32_session_clock74_v1'
ORIGINAL_REPORT = '3e7da2afc8fdc2529a81a83c465c8669533380c7ed876055a1aa83dd7d679529'
TZ = entry.page.examples.charts.TZ
EXAMPLES = {tape.DT(stamp): key for key, stamp in (
    ('K1', '2023-12-25T09:05:00+08:00'), *entry.page.examples.SHORT,
    ('A32-1', '2025-03-07T21:25:00+08:00'), ('A32-2', '2025-03-26T09:15:00+08:00'))}


def check(ok, why):
    if not ok:
        raise ValueError('SESSION74_' + why)


def direct(slow, cutoff=None):
    """Independent completed-line prefix, retaining the preceding SMA for diagnosis."""
    kernel = tape.old.SubingThs15mKernel(frequency='15m')
    state = kernel.initial_state()
    result, closes = {}, []
    for row in slow['rows']:
        at = tape.DT(row[0])
        if cutoff is not None and at >= cutoff:
            break
        closes.append(D(row[5]))
        state, point = kernel.step(state, float(closes[-1]), bar_end=row[0])
        if point.valid and point.ready and len(closes) >= 21:
            result[at] = (closes[-1], D(str(point.ema21)), sum(closes[-21:])/21)
    return result


def assess(history, bar, previous, height, direct_rows):
    market = entry._market(previous, bar, height, history.fast['rows_sha256'])
    facts = entry.EntryFacts(market, 'SHORT', 'SMA21')
    at = market.bar_end
    missing = bisect_left(history.expected, at) < 2
    if missing:
        upper, info = None, None
    else:
        upper, info = history.prior(market)
    before = entry.entry30.evaluate_entry(facts, (), as_of=market.confirmed_at)
    after = entry.evaluate_entry(facts, (), as_of=market.confirmed_at, five_minute_upper=upper)
    check(not before.intent and not after.intent, 'INTENT')
    item = dict(at=at, contract=market.contract, trading_day=market.trading_day,
                cross=market.height, source=market.source, slope=market.slope,
                gate=entry.review_five_minute_upper(facts, upper), before=before.action,
                after=after.action, reason=after.reason, evidence=info, example=EXAMPLES.get(at))
    if upper:
        end = upper.witness.expected_end
        close, ema, sma = direct_rows[end]
        check((close, ema) == (info['close'], info['ema21']) and end < at, 'REFERENCE')
        item.update(upper=end, sma=sma, sma_veto_diff=(close > sma) != (close > ema),
                    same_end_diff=None)
        if at in direct_rows:
            current, same, _ = direct_rows[at]
            item['same_end_diff'] = (current > same) != (close > ema)
    return item


def segment(block, calendar, eligible):
    history = entry.A32History(block, calendar)
    refs = direct(history.slow)
    ref_ends = tuple(refs)
    totals, first, examples = Counter(), None, []
    for at, day in history.owned.items():
        totals['targets'] += 1
        civil = str(at.astimezone(TZ).date())
        miss = not block['since'] <= civil <= block['through']
        totals['old_missing'] += miss
        totals['night'] += civil != day
        if bisect_left(history.expected, at) < 2:
            check(block['since'] == '2023-01-03' and day == block['since'], 'SESSION_EDGE')
            totals['missing_calendar'] += 1
            continue
        upper, info = history.for_end(at, day)
        idx = bisect_left(ref_ends, at)
        check(idx >= 2, 'PREHEAT')
        prior, end = ref_ends[idx-2:idx]
        close, ema, _ = refs[end]
        check(upper.witness.expected_end == end < at and
              upper.witness.average.bar.contract == block['contract'] and
              (info['close'], info['ema21']) == (close, ema) and
              upper.witness.average.slope == ema - refs[prior][1], 'STRICT_PAIR')
        totals['verified'] += 1
        totals['uses_warmup'] += prior not in history.owned
        if first is None:
            first = dict(at=at, day=day, upper=end, **info)

    frames = tape._frames(block, history.fast)
    for bar, previous, height in tape._deaths(frames):
        if (bar.contract, bar.end) not in eligible:
            check(bar.contract == 'JM2405' and bar.trading_day == tape.old.COURSE_HOLDOUT, 'EXCLUSION')
            totals['excluded'] += 1
            continue
        row = assess(history, bar, previous, height, refs)
        row['old_missing'] = str(bar.end.astimezone(TZ).date()) < block['since']
        examples.append(row)
    samples = {first['at'], *(x['at'] for x in (examples[0], examples[len(examples)//2], examples[-1]))}
    samples.update(x['at'] for x in examples if x['old_missing'] or x['example'])
    for at in sorted(samples):
        proof, info = history.for_end(at, history.owned[at])
        restricted = direct(history.slow, cutoff=at)
        prev, end = tuple(restricted)[-2:]
        check(end == proof.witness.expected_end and restricted[end][:2] == (info['close'], info['ema21'])
              and restricted[end][1] - restricted[prev][1] == proof.witness.average.slope, 'CROP')
    totals['prefix_checks'] = len(samples)
    return dict(contract=history.contract, since=block['since'], first_verified=first,
                counts=totals, samples=sorted(samples), events=examples)


def study():
    raw = (ROOT/'docs/research/subing-original-session74.md').read_bytes()
    plan, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(plan).hexdigest() == PLAN, 'PROTOCOL')
    data = tape.load()
    calendar = entry.batch27._jm_clock()
    frozen = tape.old.pinned(tape.REPORT, ORIGINAL_REPORT)
    reference = json.loads(frozen)
    eligible = {(r['contract'], tape.DT(r['end'])) for r in reference['events']}
    segments = [segment(b, calendar, eligible) for b in data['segments']]
    counts = Counter()
    for seg in segments:
        counts.update(seg['counts'])
    rows = [e for s in segments for e in s['events']]
    charts = [e for e in rows if e['example']]
    check(counts['targets'] == counts['verified'] + counts['missing_calendar'] == 49707 and
          len(rows) == len({r['at'] for r in rows}) == len(reference['events']) and
          len(rows) + counts['excluded'] == reference['total']['5m_death'] == 1973 and
          counts['excluded'] == 1, 'COVERAGE')
    for r, old in zip(rows, reference['events'], strict=True):
        upper = old['market']['upper']
        check((r['contract'], r['at'], str(r['trading_day']), r['cross']) ==
              (old['contract'], tape.DT(old['end']), old['trading_day'], D(old['action']['height'])),
              'SIGNAL')
        check((r['contract'], r['upper'], r['evidence']['close'], r['sma']) ==
              (upper['contract'], tape.DT(upper['end']), D(upper['close']), D(upper['average'])),
              'UPPER')
    check(len(charts) == len(EXAMPLES) == 8 and set(EXAMPLES) == {r['at'] for r in charts} and
          all(r['gate'] == ('A32_PRIOR_15M_CLOSE_ABOVE_EMA21' if r['example'].startswith('A32')
                            else 'A32_PRIOR_15M_CLOSE_BELOW_EMA21') for r in charts), 'CHARTS')
    for sample in entry.page.five_comparison():
        row, = (x for x in charts if x['at'] == sample['end'])
        check((row['upper'], row['evidence']['close'], row['evidence']['ema21'], row['sma']) ==
              (sample['previous'], sample['close'], sample['ema'], sample['sma']), 'ANSWERED_UPPER')
    groups = {}
    for name, group in [('all', rows), ('old_missing', [x for x in rows if x['old_missing']])]:
        groups[name] = dict(count=len(group), gates=Counter(r['gate'] for r in group),
                            changes=Counter(r['before']+'_'+r['after'] for r in group),
                            reasons=Counter(r['reason'] for r in group),
                            sma_compared=sum('sma' in r for r in group),
                            sma_veto_diff=sum(bool(r.get('sma_veto_diff')) for r in group),
                            same_end=sum(r.get('same_end_diff') is not None for r in group),
                            same_end_diff=sum(bool(r.get('same_end_diff')) for r in group))
    return dict(plan=PLAN, version=VERSION, policy=entry.POLICY, source=tape.MARKET_SHA, original=ORIGINAL_REPORT,
                counts=counts, groups=groups, segments=segments)


PRIMARY = '299b7659960f8cce71ca94fdd8eb24ef7a9d432df172eeb9d3f2a90ed1b39801'
SUPPLEMENT = '1818a832e93d0518396c82eae245a0cc77af68618f2731ee43a3ab5f3215dcd1'


def _opportunities(data, eligible):
    calendar = entry.batch27._jm_clock()
    result = {}
    for block in data['segments']:
        history = entry.A32History(block, calendar)
        for bar, prev, height in tape._deaths(tape._frames(block, history.fast)):
            if bar.end not in eligible:
                continue
            market = entry._market(prev, bar, height, history.fast['rows_sha256'])
            row = eligible[bar.end]
            check((row['contract'], row['source'], row['cross'], row['slope']) ==
                  (market.contract, market.source, height, market.slope), 'CROSS_PAIR')
            result[bar.end] = entry.EntryFacts(market, 'SHORT', 'SMA21'), history.prior(market)[0]
    check(result.keys() == eligible.keys(), 'ELIGIBLE')
    return result


def calibration(result):
    from scripts.research import subing_original_owner28 as answers

    raw = (ROOT/'docs/research/subing-original-session74.md').read_bytes()
    check(sha256(raw.partition('\n### 核对结果'.encode())[0]).hexdigest() == SUPPLEMENT, 'ADDITION')
    check(store(OUTPUT, result).stem == PRIMARY, 'PRIMARY')
    eligible = {r['at']: r for seg in result['segments'] for r in seg['events']}
    inputs = _opportunities(tape.load(), eligible)
    source = answers.SHORT_SHA
    lines = tape.old.pinned(ROOT/'output/subing-original-owner-review'/(source+'.txt'), source).decode().splitlines()
    stamp = entry.owner29.RECORDED
    anchors = {}
    for at, key in EXAMPLES.items():
        if not key.startswith('K'):
            continue
        market = inputs[at][0].market
        label = f"[{key}  {market.contract}  5m  {at.astimezone(TZ):%Y-%m-%d %H:%M}] 近零｜开空｜"
        check(lines.count(label) == 1 and market.height < 0, 'K_SOURCE')
        anchor = entry.GeometryAnchor(key, market, 'SHORT', 'NEAR')
        anchors[key] = entry.ReviewedGeometry(anchor, stamp, source)
    check(set(anchors) == {'K1','K2','K3'}, 'DONORS')
    details, counts = [], {}
    for at, (facts, upper) in inputs.items():
        m = facts.market
        lanes = {'as_of': tuple(anchors.values()), 'earlier': tuple(anchors.values()),
                 'other_contract': tuple(a for a in anchors.values() if a.anchor.market.contract != m.contract)}
        lanes.update({'omit_'+k: tuple(a for key, a in anchors.items() if key != k) for k in anchors})
        line = {}
        for lane, donors in lanes.items():
            opts = {} if lane == 'as_of' else dict(mode='CURRENT_RULE_EARLIER_MARKET_DAYS', calibration_as_of=stamp)
            action = entry.evaluate_entry(facts, donors, five_minute_upper=upper, as_of=m.confirmed_at, **opts)
            expected = set()
            for donor in donors:
                other = donor.anchor.market
                if (lane != 'as_of' and other.trading_day < m.trading_day and other.confirmed_at < at
                        and m.height < 0 and abs(m.height) <= abs(other.height)
                        and abs(Fraction(m.height))*Fraction(other.close) <=
                            abs(Fraction(other.height))*Fraction(m.close)):
                    expected.add(donor.anchor.identity)
            check(set(action.near_donors) == expected and not action.far_donors and not action.intent,
                  'GEOMETRY')
            base = eligible[at]['after']
            predicted = 'OPEN_SHORT' if expected and base == 'WAIT_EVIDENCE' else base
            check(predicted == action.action, 'ADMISSION')
            line[lane] = dict(action=action.action, near=sorted(expected))
            summary = counts.setdefault(lane, Counter())
            summary[action.action] += 1
            summary['near'] += bool(expected)
        if line['earlier']['near'] or at in EXAMPLES:
            details.append(dict(at=at, contract=m.contract, example=EXAMPLES.get(at), lanes=line))
    return dict(protocol=SUPPLEMENT, primary=PRIMARY, source=source, calibration_by=stamp, actions=counts, rows=details)


if __name__ == '__main__':
    result = study()
    supplement = calibration(result)
    print(PRIMARY, store(OUTPUT/'calibration', supplement).stem, supplement['actions'])
