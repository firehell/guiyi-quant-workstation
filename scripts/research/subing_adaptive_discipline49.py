"""Causal JM15m opening discipline, ported to the opened Adaptive research tapes."""
import base64
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk22 as recovery, subing_original_risk23 as p7
from guiyi_quant import subing_original_risk31 as p17, subing_original_risk32 as p18
from scripts.research import subing_adaptive_entry47 as entry, subing_adaptive_roll47 as roll
from scripts.research import subing_original_risk32 as legacy

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-adaptive-49/discipline'
PLAN = 'c446e7841867e4f8ed955f14ab5030175ce675c979c138669ef730a725616ddd'
POLICY = 'subing_adaptive49_jm15_opening_vwap_recheck_v1'
D = Decimal
TICK = timedelta(microseconds=1)
MINUTE = timedelta(minutes=1)
SNAPSHOTS = {
    '2023': 'b4143310470e49d0fbc57254cce9b38d318e9b61210604753f90be7f649f206c',
    '2024q1': 'f77d3730c8b38ec06d0cf719760f7da254bc938120b91099ea5b01e29c361155',
}
SEGMENTS = {
    '2023': {
        'JM2305': 'b5a0e1616db7a0511d29b55a64e66406deaff01501b227cef6fe95c3c2b6395d',
        'JM2309': 'f40f9fdae74d14d88bffb4838188736717487bcf4825e917f0a2bb4bb181a59b',
        'JM2401': 'bcda4446f2fde9bfda00614fe7864a4e28a60d5eee642c4c891f37ea42da9ee4',
        'JM2405': 'da6156752705fed157a7b58df63c29b73109b407a3689e957098d21e317f8a71',
    },
    '2024q1': {'JM2405': 'd1b82ca6ed84d618454d4e9d59fd5eb984f515e80c5d4a9048f65c496663c850'},
}


@dataclass(frozen=True)
class Day:
    opening: p17.OpeningRange
    closes: tuple[p17.RangeClose, ...]
    vwap: tuple[p18.VWAPClose, ...]
    gaps: tuple[datetime, ...]


def check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-discipline49.md').read_bytes()
    plan, marker, _ = raw.partition('\n## 结果\n'.encode())
    if not marker or sha256(plan).hexdigest() != PLAN:
        raise ValueError('DISCIPLINE49_PLAN')


def _review(opening, closes, values, *, side, at, known):
    """Use Original P17 unchanged and carry the research-only P18 test to the actual contract."""
    if at.utcoffset() is None or known != at + TICK or side not in ('LONG', 'SHORT'):
        raise ValueError('DISCIPLINE49_CLOCK')
    if any(row.ended_at > at or row.known_at > known for row in closes):
        return p18.OpeningDecision('WAIT_SIGNAL_PREFIX_CONTAINS_LATER_CLOSE'), 'P17_COMPLETED_15M_PREFIX_UNPROVEN'
    original = p17.review_opening_range(opening, closes, (), side=side, signal_frequency='15m',
                                        as_of=known, calibration_at=known)
    count = original.completed_inside
    if original.reason != 'P18_UNPROVEN' or side != 'LONG':
        return p18.OpeningDecision(original.reason, original.first_exit_at, count), original.reason
    if opening is None or opening.product != 'jm' or not re.fullmatch(r'JM[0-9]{4}', opening.contract):
        return p18.OpeningDecision('OPENING_STRENGTH_SCOPE_UNPROVEN', completed_inside=count), original.reason
    if len(closes) < 2 or closes[-1].ended_at != at:
        return p18.OpeningDecision('WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL', completed_inside=count), original.reason
    previous, current = closes[-2:]
    checked = previous.ended_at, current.ended_at
    pair = values[-2:]
    if len(pair) != 2 or any(
        (point.contract, point.trading_day, point.ended_at) != (bar.contract, bar.trading_day, bar.ended_at)
        or not bar.ended_at <= point.known_at <= known or not point.source or point.value is None
        or not point.value.is_finite() or point.value <= 0
        for point, bar in zip(pair, (previous, current), strict=True)
    ):
        return p18.OpeningDecision('WAIT_VERIFIED_VWAP', completed_inside=count, checked=checked), original.reason
    older, latest = pair
    if older.width != p18.MINUTES_15 or latest.width != p18.MINUTES_15:
        return p18.OpeningDecision('WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL',
                                    completed_inside=count, checked=checked), original.reason
    delta, drift = current.close - previous.close, latest.value - older.value
    strong = previous.close > older.value and current.close > latest.value and delta > 0 and drift > 0
    reason = 'VWAP_STRENGTH_RECHECK' if strong else 'STILL_IN_RANGE_WITHOUT_STRENGTH'
    return p18.OpeningDecision(reason, completed_inside=count, checked=checked,
                                price_delta=delta, vwap_delta=drift), original.reason


def _day(contract, day, sessions, minutes, bars15, packet):
    expected = expected_intraday_ends(sessions, '15m')
    if (not bars15 or tuple(entry.AT(row['bar_end']) for row in bars15) != expected
            or tuple(row.execution.bar.bar_end for row in minutes) != expected_intraday_ends(sessions, '1m')):
        raise ValueError('DISCIPLINE49_PHYSICAL_ENDPOINTS')
    first = bars15[0]
    anchor = p17.OpeningRange('jm', contract, day, D(first['low']), D(first['high']),
                             entry.AT(first['confirmed_at']), first['source'], expected[1:])
    rows = iter(legacy._verified_turnover(anchor, minutes, packet))
    closes, values, gaps = [], [], []
    cumulative = legacy.turnover.Turnover()
    previous = None
    for candidate, at in zip(bars15, expected, strict=True):
        if (candidate['quality'] != 'VERIFIED' or candidate['completed'] is not True
                or not candidate['source'] or candidate['trading_day'] != str(day)
                or entry.AT(candidate['confirmed_at']) != at + TICK):
            raise ValueError('DISCIPLINE49_COMPLETED_IDENTITY')
        session = next(item for item in sessions if item.start < at <= item.end)
        start = max(session.start, previous) if previous is not None else session.start
        previous = at
        width = int((at - start) / MINUTE)
        group = [next(rows) for _ in range(width)]
        if not group or group[-1][0].execution.bar.bar_end != at:
            raise ValueError('DISCIPLINE49_BUCKET_CLOCK')
        source_bars = [item.execution.bar for item, _ in group]
        rolled = (source_bars[0].open, max(b.high for b in source_bars), min(b.low for b in source_bars),
                  source_bars[-1].close, sum(b.volume for b in source_bars))
        if rolled != tuple(D(candidate[key]) for key in ('open', 'high', 'low', 'close', 'volume')):
            raise ValueError('DISCIPLINE49_BUCKET_OHLCV')
        for minute, amount in group:
            bar, terms = minute.execution.bar, minute.execution.facts
            if minute.received_at > at or minute.facts_known_at > at:
                raise ValueError('DISCIPLINE49_PHYSICAL_MINUTE_KNOWLEDGE')
            cumulative, accepted = cumulative.observe(low=bar.low, high=bar.high, amount=amount, volume=bar.volume,
                                                      multiplier=terms.multiplier)
            if not accepted:
                gaps.append(bar.bar_end)
        if at != expected[0]:
            closes.append(p17.RangeClose(contract, day, '15m', at, at + TICK, rolled[3], candidate['source']))
            source = payload_hash((packet['physical'], group[-1][0].execution.bar.source_identity, asdict(cumulative)))
            values.append(p18.VWAPClose(contract, day, at, at + TICK, cumulative.verified_average, source, at - start))
    if next(rows, None) is not None or expected[0] != sessions[0].start + 15 * MINUTE:
        raise ValueError('DISCIPLINE49_OPENING_WINDOW')
    return Day(anchor, tuple(closes), tuple(values), tuple(gaps))


def _decision(day, cross, baseline):
    at, known = entry.AT(cross['bar_end']), entry.AT(cross['confirmed_at'])
    end = tuple(row.ended_at for row in day.closes)
    n = bisect_right(end, at)
    prefix, values = day.closes[:n], day.vwap[:n]
    new, old = _review(day.opening, prefix, values, side=cross['direction'], at=at, known=known)
    if old != baseline['range_reason'] or baseline['at'] != at or baseline['contract'] != day.opening.contract:
        raise ValueError('DISCIPLINE49_P17_DRIFT')
    allow = new.reason in p18.RECHECK
    raw = baseline['before_range']
    action = raw if raw not in p17.OPEN_ACTIONS or allow else 'WAIT_OPENING_RANGE'
    vwap_evidence = [(point.source, point.ended_at, point.known_at, point.value, point.width // MINUTE)
                     for point in values] if cross['direction'] == 'LONG' else []
    identity = payload_hash((POLICY, cross['source'], day.opening.source, [asdict(x) for x in prefix],
                             vwap_evidence, asdict(new)))
    return dict(reason=new.reason, allow=allow, source=identity, at=at, known_at=known,
                trading_day=day.opening.trading_day, contract=day.opening.contract, side=cross['direction'],
                p17_reason=old, p17_action=baseline['action'], before_range=raw, action=action,
                checked=new.checked, first_exit_at=new.first_exit_at, completed_inside=new.completed_inside,
                price_delta=new.price_delta, vwap_delta=new.vwap_delta, turnover_gaps=[x for x in day.gaps if x <= at])


def decisions(window, execution):
    """Return one independently attributable opening opinion per owned JM15m crossover."""
    check_plan()
    if window not in SNAPSHOTS or execution.sources['snapshot'] != SNAPSHOTS[window]:
        raise ValueError('DISCIPLINE49_EXECUTION_SCOPE')
    segments = entry.universe.iter_segments(window=window, product='jm')
    return checked_opinions(execution, segments, SEGMENTS[window])


def checked_opinions(execution, segments, identities):
    """Join verified per-day minutes to authenticated owned 15m tapes."""
    rank1 = execution.rank1_by_day
    calendar = {(item.contract, item.sessions[0].trading_day): item.sessions for item in execution.calendar}
    packets = {date.fromisoformat(item['day']): item for item in execution.turnover_packets}
    grouped = defaultdict(list)
    for minute in execution.minutes:
        if minute.active_rank1:
            bar = minute.execution.bar
            if bar.physical_contract != rank1[bar.trading_day] or bar.product != 'jm':
                raise ValueError('DISCIPLINE49_RANK1')
            grouped[bar.trading_day].append(minute)
    if not set(grouped) == set(packets) == set(rank1) or len(packets) != len(execution.turnover_packets):
        raise ValueError('DISCIPLINE49_DAYS')
    days, rows, seen = {}, {}, set()
    for segment in segments:
        contract = segment['physical_contract']
        if (contract in seen or sha256(entry.universe._bytes(segment)).hexdigest() != identities.get(contract)):
            raise ValueError('DISCIPLINE49_SIGNAL_TAPE_IDENTITY')
        seen.add(contract)
        tape = entry.Tape(segment)
        for day, owner in rank1.items():
            if owner == contract:
                days[day] = _day(contract, day, calendar[contract, day], grouped[day], tape.days[str(day)], packets[day])
        for cross in segment['crossings']['15m']:
            at = entry.AT(cross['bar_end'])
            if at in rows or cross['physical_contract'] != contract:
                raise ValueError('DISCIPLINE49_DUPLICATE_SIGNAL')
            rows[at] = _decision(days[entry.DAY(cross['trading_day'])], cross, tape.judge(cross))
    expected_gaps = [(contract, day, at) for contract, day, at in execution.turnover_gaps if rank1.get(day) == contract]
    actual_gaps = [(rank1[day], day, at) for day, result in sorted(days.items()) for at in result.gaps]
    if set(days) != set(rank1) or seen != set(identities) or actual_gaps != expected_gaps:
        raise ValueError('DISCIPLINE49_PHYSICAL_INPUT_SCOPE')
    return dict(sorted(rows.items()))


def p7_review(account, decision, *, entry_eligible, entry_source):
    """Independently predict the Original P7 review command, with no account mutation."""
    if (entry_eligible is not True or decision['allow'] is not True or decision['reason'] not in p18.RECHECK
            or not decision['source'] or not entry_source):
        return None
    key, at, known = decision['contract'], decision['at'], decision['known_at']
    mark = account.marks.get(key)
    if mark is None:
        return None
    bar = mark.execution.bar
    day = bar.trading_day
    halted = dict(account.risk.halted_products).get('jm')
    if (decision['trading_day'] != day or account.day != day or known != at + TICK or not mark.active_rank1
            or (bar.product, bar.physical_contract, bar.bar_end) != ('jm', key, at)
            or account.rank1.get('jm') != key or account.last_at != at or account.last_received_at != at
            or (account.last_command_at is not None and known < account.last_command_at)
            or halted is None or halted >= day or account._gate('jm') != p7.STREAK
            or account.positions or account.pending_opens or account.pending_exits):
        return None
    session = account._active_session(bar)
    if session is None or not session.start < at < known <= session.end:
        return None
    finished = recovery.Completion(key, '15m', at, known, session)
    return p7.ReviewOpportunity(recovery.Opportunity(key, day, at, known, entry_source, True, finished))


def old_owner_comparison():
    """Read the two authenticated historical P18 figures and keep them apart from the new inputs."""
    from scripts.research import subing_original_risk30 as original

    owner_hash = '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612'
    raw = (ROOT / 'output/subing-original-owner-review' / (owner_hash + '.txt')).read_bytes()
    text = raw.decode()
    if (sha256(raw).hexdigest() != owner_hash or '[P17] 15 分钟' not in text
            or '[P18] 图一开多，图二等' not in text):
        raise ValueError('DISCIPLINE49_OWNER_ANSWERS')
    page = (ROOT / 'output/subing-original-evidence-30/public/review-15.html').read_text()
    article = re.search(r'<article data-id="P18".*?</article>', page, re.S)[0]
    figures = [sha256(base64.b64decode(raw, validate=True)).hexdigest()
               for raw in re.findall(r'src="data:image/[^;]+;base64,([^"]+)"', article)]
    if figures != ['7d535393015f640b5aa82a67294fe2f2565b0a90407d766ea8d4d3b5356d9b08',
                   '4c6dfcb67e65c4c17d664931851db478bb44ad54d824a95d4b6aa28c0ac3d948']:
        raise ValueError('DISCIPLINE49_OWNER_FIGURES')
    old = legacy.OpeningDisciplineReplay()
    if old.work.answer_sha != owner_hash:
        raise ValueError('DISCIPLINE49_OWNER_CALIBRATION_SCOPE')
    results = []
    for at, answer, image in zip(original.P18_CLOCKS, ('OPEN_LONG', 'WAIT'), figures, strict=True):
        anchor, closes, now = old.work._prefix(at)
        points = old.vwap[anchor.trading_day][:len(closes)]
        historical = old.work.review(at, side='LONG', frequency='15m')
        in_sample = old.work.review(at, side='LONG', frequency='15m', historical=False, in_sample=True)
        hold_day = old.work.review(at, side='LONG', frequency='15m', historical=False)
        previous = old.review(at, side='LONG', frequency='15m')
        transferred, p17_reason = _review(anchor, closes, points, side='LONG', at=at, known=now)
        if previous != transferred:
            raise ValueError('DISCIPLINE49_LEGACY_P18_PARITY')
        results.append(dict(at=at, contract=anchor.contract, figure_sha256=image, answer=answer,
                            p17_reason=p17_reason, historical=asdict(historical), hold_day=asdict(hold_day),
                            in_sample=asdict(in_sample), rule32=asdict(previous), rule49=asdict(transferred)))
    return dict(owner_calibration_sha256=owner_hash, figures=results, used_as_training=False)


def report():
    windows = {}
    for name, digest in SNAPSHOTS.items():
        execution = roll.read_jm(digest, window=name)
        rows = decisions(name, execution)
        changed = [row for row in rows.values() if row['action'] != row['p17_action']]
        windows[name] = dict(execution=digest, segments=SEGMENTS[name], crosses=len(rows),
                             directions={side: dict(Counter(row['reason'] for row in rows.values() if row['side'] == side))
                                         for side in ('LONG', 'SHORT')}, changed=changed,
                             turnover_gaps=execution.turnover_gaps, decisions={at.isoformat(): row for at, row in rows.items()})
    return _wire(dict(policy=POLICY, protocol=PLAN, windows=windows, calibration=old_owner_comparison(),
                      r5='PARTIAL_NO_SCORE_CHANGE', independent_score=None))


if __name__ == '__main__':
    result = report()
    print(entry.store(OUTPUT, result))
    for key, record in result['windows'].items():
        print(key, record['crosses'], record['directions'], len(record['changed']))
