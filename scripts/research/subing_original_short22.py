"""Apply only the predeclared JM 60m historical probe. No access to the live strategy."""
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_short_entry import ANCHORS
from scripts.research import subing_original_full_blind_holding as physical
from scripts.research import subing_original_owner18 as inbox
from scripts.research import subing_original_short_comparison as comparison
from scripts.research import subing_original_short_inputs as fold
from scripts.research import subing_original_thirty21 as prior
from scripts.research.subing_original_chain_check import ROOT, read

mds = prior.capture
PLAN = '44267a48f3053cd9256ad9323770ad0abaa8848b3766802ea6598bfb9f819038'
OWNER = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
OUT = ROOT / 'output/subing-original-evidence-22'
MARKET = OUT / 'jm60.json.gz'
REPORT = OUT / 'short-negative.json'


def _plan():
    read(ROOT / 'docs/research/subing-original-short22-protocol.md', PLAN)
    snapshot, _ = mds.load()
    rank, days = prior._calendar(snapshot)
    return snapshot, rank, days, prior._blocks(snapshot, rank)


def capture():
    snapshot, rank, _, _ = _plan()
    if MARKET.exists():
        raise ValueError('SHORT22_ALREADY_CAPTURED')
    latest = {contract: day for day, contract in rank}
    with physical.readonly_source(physical.ARCHIVE) as source:
        calendar, rank1 = mds.calendar(source.market)
        if rank1 != list(rank) or mds.digest(calendar) != mds.digest(snapshot['calendar']):
            raise ValueError('SHORT22_OWNERSHIP_CHANGE')
        blocks = [mds._block(source.market, contract, '60m', through) for contract, through in sorted(latest.items())]
    if any(b['status'] != 'COMPLETE' for b in blocks):
        raise ValueError('SHORT22_INCOMPLETE_SOURCE')
    mds.sealed_write(MARKET, mds.encode(dict(plan=PLAN, parent=mds.MARKET_SHA, blocks=blocks)), compressed=True)


MARKET_SHA = '6a994e05c0948068c20d732adf2c5ed41faa8856a20fa05f55325b8a6a851729'


def _inputs():
    _, rank, days, blocks = _plan()
    raw = gzip.decompress(MARKET.read_bytes())
    if sha256(raw).hexdigest() != MARKET_SHA:
        raise ValueError('SHORT22_MARKET_CHANGED')
    record = json.loads(raw)
    latest = {contract: day for day, contract in rank}
    if (record['plan'] != PLAN or record['parent'] != mds.MARKET_SHA
            or [b['contract'] for b in record['blocks']] != sorted(latest)):
        raise ValueError('SHORT22_MARKET_SCOPE')
    for b in record['blocks']:
        rows = b['rows']
        if (b['frequency'] != '60m' or b['status'] != 'COMPLETE' or b['missing'] or not b['proof_sha256']
                or date.fromisoformat(b['through']) != latest[b['contract']] or len(rows) != b['expected_rows']
                or mds.digest(rows) != b['rows_sha256'] or mds.digest([r[:2] for r in rows]) != b['endpoints_sha256']):
            raise ValueError('SHORT22_MARKET_PROOF')
        blocks[b['contract'], '60m'] = b
    return rank, days, blocks


def _examples():
    receipt = inbox.report()
    seal, _, questions = comparison.verify()
    if (seal != inbox.SHORT or set(receipt['answer_sources'].values()) != {OWNER}
            or receipt['short']['disposition'] != 'COMPLETE'):
        raise ValueError('SHORT22_REVIEW')
    examples = {}
    for n, e in enumerate(questions, 1):
        key = f'K{n:02d}'
        fields = receipt['short']['items'][key]
        examples[key] = dict(contract=e['contract'], frequency=e['frequency'], at=e['observed_at'],
                             height=D(e['facts']['height_points']), close=D(e['facts']['close']),
                             ratio=D(e['facts']['volume_ratio']), comparisons=fields)
    for key, decision in [('K01', 'OBSERVE'), ('K02', 'OPEN_SHORT')]:
        row = examples[key]
        if (row['frequency'] != '60m' or not row['contract'].startswith('JM') or row['height'] >= 0
                or [row['comparisons'][k]['human'] for k in ('near', 'actual', 'equal')] != ['NEAR', decision, 'OPEN_SHORT']):
            raise ValueError('SHORT22_EXAMPLE')
    events = fold.load(expected_sha256=comparison.ARCHIVE)['events']
    _, excluded = comparison.original_anchors(events)
    excluded.update((q['product'], q['trading_day']) for q in questions)
    held = {date.fromisoformat(day) for product, day in excluded if product == 'jm'}
    held.add(prior.old.COURSE_HOLDOUT)
    index = {(e['contract'], prior.DT(e['observed_at'])): e for e in events.values() if e['frequency'] == '60m'}
    pair, = [p for scope, p in ANCHORS if scope.product == 'jm' and scope.frequency == '60m']
    anchors = {'C4': (pair.near_points, pair.near_close)}
    anchors.update({key: (examples[key]['height'], examples[key]['close']) for key in ('K01', 'K02')})
    return examples, index, held, anchors


def _judge(h, current, previous, upper, earlier, anchors, cap):
    if h >= 0:
        return 'OUT_OF_SCOPE', 'NOT_NEGATIVE', []
    if current.average is None or previous.average is None or current.volume <= 0 or previous.volume <= 0:
        return 'WAIT_EVIDENCE', 'INPUT', []
    if current.close >= current.average or current.average >= previous.average:
        return 'NO_OPEN_SHORT', 'LOCAL_NOT_DOWN', []
    covered = [name for name, (height, price) in anchors.items()
               if height <= h < 0 and abs(h) * price <= abs(height) * current.close]
    if len(covered) < 2:
        return 'WAIT_EVIDENCE', 'GEOMETRY', covered
    if upper is None or earlier is None or upper.average is None or earlier.average is None:
        return 'WAIT_EVIDENCE', 'DAILY', covered
    if upper.close >= upper.average or upper.average >= earlier.average:
        return 'OBSERVE', 'DAILY_NOT_DOWN', covered
    if current.volume < previous.volume:
        return 'OBSERVE', 'VOLUME_BELOW_PREVIOUS', covered
    if current.volume / previous.volume > cap:
        return 'WAIT_EVIDENCE', 'ABOVE_EXAMPLE', covered
    return 'OPEN_SHORT', 'CONDITIONAL_K01_K02', covered


def _scan(fast, daily, days, held, anchors, cap):
    slow = {b.trading_day: b for b, _ in daily}
    high = None
    for (p, _), (b, owned) in zip(fast, fast[1:]):
        high = max(high, b.high) if high is not None and p.trading_day == b.trading_day else b.high
        if not owned or None in (p.dif, p.dea, b.dif, b.dea):
            continue
        cross = cross_point((p.dif, p.dea), b.dif, b.dea)
        if cross.cross != 'DEATH':
            continue
        h = D(str(cross.height))
        day = days[b.trading_day]
        upper, earlier = slow.get(day), slow.get(days[day])
        if (p.end != b.previous_end or p.known >= b.end or b.known != b.end
                or p.contract != b.contract or p.frequency != '60m' or b.frequency != '60m'
                or any(u.contract != b.contract or u.frequency != '1d' or u.end > u.known or u.known >= b.end
                       for u in (upper, earlier) if u is not None)
                or upper and earlier and upper.previous_end != earlier.end):
            raise ValueError('SHORT22_PREFIX_IDENTITY')
        if b.trading_day in held:
            verdict, reason, support = 'EXCLUDED', 'SOURCE_DAY', []
        else:
            verdict, reason, support = _judge(h, b, p, upper, earlier, anchors, cap)
        yield dict(contract=b.contract, end=b.end, day=b.trading_day, cross=h,
                   close=b.close, ema=b.average, volume=b.volume, previous_volume=p.volume,
                   prior_high=p.high, day_high=high, prior_end=p.end, verdict=verdict,
                   reason=reason, supports=support, gap_over_hour=b.end - p.end > timedelta(hours=1),
                   daily_at=upper.end if upper else None, daily_close=upper.close if upper else None,
                   daily_ema=upper.average if upper else None)


def _verify_fold(row, event):
    obs = comparison.observation(event)
    d = obs.daily
    if (row['cross'] != D(event['facts']['height_points']) or row['volume'] != obs.volume
            or row['previous_volume'] != obs.previous_volume or row['close'] != obs.close
            or row['ema'] != obs.ema21 or row['prior_end'] != obs.previous_bar_end
            or row['prior_high'] != D(event['context'][-2]['high'])
            or d is None or (row['daily_at'], row['daily_close'], row['daily_ema']) != (d.bar_end, d.close, d.ema21)):
        raise ValueError('SHORT22_FOLD_DRIFT')


def replay():
    rank, days, blocks = _inputs()
    examples, index, held, anchors = _examples()
    records, seen = [], set()
    for segment, contract, owned in prior._segments(rank):
        def scan(end):
            fast, daily = (prior._frames(blocks[contract, freq], owned, segment, MARKET_SHA, end)
                           for freq in ('60m', '1d'))
            return list(_scan(fast, daily, days, held, anchors, examples['K02']['ratio']))

        rows = scan(None)
        for i, row in enumerate(rows):
            identity = contract, row['end']
            if identity in index:
                _verify_fold(row, index[identity])
                seen.add(identity)
            if row['verdict'] == 'OPEN_SHORT' and scan(row['end']) != rows[:i+1]:
                raise ValueError('SHORT22_PREFIX_DRIFT')
        records.extend(rows)
    if seen != set(index) or len(seen) != 58:
        raise ValueError('SHORT22_FOLD_COVERAGE')
    return dict(plan=PLAN, market=MARKET_SHA, answers=OWNER, owner_examples=examples,
                prior_hourly_matches=len(seen), excluded_days=sorted(held), records=records,
                counts=dict(Counter(r['verdict'] for r in records)), orders=[], independent_score=None,
                mode='AFTER_ANSWER_CONDITIONAL_REPLAY')


if __name__ == '__main__':
    result = replay()
    mds.sealed_write(REPORT, mds.encode(result))
    print(result['counts'])
