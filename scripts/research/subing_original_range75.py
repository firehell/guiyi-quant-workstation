"""Diagnose causal reachability of the existing S2 box protection for JM30 shorts."""

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict
from datetime import datetime, time
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_short_structure as structure
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_box61 as scope
from scripts.research import subing_adaptive_history60 as history
from scripts.research import subing_adaptive_rank59 as rank

ROOT = Path(__file__).resolve().parents[2]
PLAN = 'ec175989822260a940acc63cd7d35e1af2f1e2021ea7910c81dfe7329f28c5f7'
FREQ = '30m'
LOCAL = history.base.management.timing.LOCAL
AT = datetime.fromisoformat
AT_S6 = AT('2025-12-10T15:00:00+08:00')
BOX_S6 = AT('2025-12-09T22:30:00+08:00')
P17 = 'P17_RANGE_EXIT_CONFIRMED'
D3 = 'A24_SIGNED_GEOMETRY_UNPROVEN'
ENTRY = history.base.entry


def require(ok, key):
    if not ok:
        raise ValueError('RANGE75_' + key)


def make_bars(contract, rows):
    """Keep usable listing bars and never join on the far side of a quality break."""
    result, previous, epoch = [], None, None
    for row in rows:
        end, known = map(AT, (row['bar_end'], row['confirmed_at']))
        require(row['completed'] is True and row['source'] and end.utcoffset() is not None and end <= known
                and (previous is None or previous.bar_end < end and previous.confirmed_at < known), 'BAR_CLOCK')
        start = row['epoch'] != epoch or previous is None
        inputs = tuple(D(row[key]) if row[key] is not None else None for key in ('high', 'low', 'close', 'dif', 'dea'))
        valid = row['quality'] == 'VERIFIED' and row['epoch'] is not None
        bar = structure.chart.ReviewBar('jm', contract, FREQ, f'range75:{contract}:epoch:{row["epoch"]}',
                                       end, known, None if start else previous.bar_end, *inputs,
                                       coverage_ok=valid)
        result.append(bar)
        previous, epoch = bar, row['epoch']
    return result


def scan(bars, state=None):
    points = []
    for bar in bars:
        identity = bar.product, bar.contract, bar.frequency, bar.segment_id
        if state is None or state.market.identity != identity:
            require(bar.previous_bar_end is None, 'EPOCH_PREDECESSOR')
            state = structure.initial_state(*identity)
        state, point = structure.step(state, bar)
        points.append(point)
    return state, points


def align_crosses(physical, tape, estimator):
    owned = {AT(row['bar_end']) for row in tape.rows[FREQ] if row['phase'] == 'OWNED'}
    frozen = {AT(cross['bar_end']):cross for cross in physical.item['crossings'][FREQ]}
    require(len(frozen) == len(physical.item['crossings'][FREQ])
            and frozen.keys() == estimator.targets.keys() & owned, 'CROSS_SET')
    for at, raw in frozen.items():
        original = estimator.targets[at][1]
        require((original['source'], original['direction'], original['known_at']) ==
                (raw['source'], raw['direction'], AT(raw['confirmed_at']))
                and original['height'].quantize(D('0.000001')) == D(raw['height']).quantize(D('0.000001')), 'CROSS_VALUE')
    return frozen


def opening(tape, cross, expected):
    rows = [r for r in tape.days[cross['trading_day']] if AT(r['bar_end']) <= AT(cross['bar_end'])]
    require([AT(r['bar_end']) for r in rows] == [at for at in expected if at <= AT(cross['bar_end'])], 'P17_SESSION_PREFIX')
    return asdict(tape.opening(cross))


def qualify(tape, estimator, cross, expected):
    at, known = AT(cross['bar_end']), AT(cross['confirmed_at'])
    require(cross['frequency'] == FREQ and cross['physical_contract'] == tape.contract
            and cross['direction'] == 'SHORT', 'TARGET')
    previous, current = tape.pair(FREQ, at)
    point = cross_point((float(previous['dif']),float(previous['dea'])),float(current['dif']),float(current['dea']))
    require(point.cross == 'DEATH' and current['source'] == cross['source'] and previous['epoch'] == current['epoch'], 'DEATH')
    market = ENTRY.entry.ShortFacts('jm', tape.contract, FREQ, ENTRY.DAY(current['trading_day']), at, known,
                  AT(previous['bar_end']), AT(previous['confirmed_at']), current['source'], previous['source'],
                  D(str(point.height)), D(current['close']), D(current['ema']), D(previous['ema']),
                  'UNKNOWN', D(current['volume']), D(previous['volume']))
    upper = tape.pair('60m', at, earlier=True)
    adjacent = None
    witness = None
    if upper is not None:
        a, b = upper
        bar = ENTRY.PeriodFact('jm', tape.contract, '60m', AT(b['bar_end']), AT(b['confirmed_at']),
                               b['source'], None, 'EMA_SIDE')
        prior = ENTRY.PriorAverage(bar, D(b['ema'])-D(a['ema']), D(b['close'])-D(b['ema']))
        index = bisect_left(tape.ends['60m'], at) - 1
        require(tape.ends['60m'][index] == bar.bar_end <= bar.confirmed_at < at, 'STRICT_ADJACENT')
        adjacent = ENTRY.entry.AdjacentAverage(bar.bar_end, prior)
        witness = asdict(prior)
    actual = ENTRY.entry.evaluate_entry(ENTRY.entry.EntryFacts(market, 'SHORT', 'EMA21', ()), (),
                                        as_of=known, adjacent=adjacent)
    geometry = estimator.evaluate(cross, as_of=known)
    prefix = tape.rows[FREQ][:bisect_right(tape.ends[FREQ], at)]
    require(geometry == rank.RankTape(prefix, contract=tape.contract, frequency=FREQ).evaluate(cross, as_of=known),
            'RANK_STRICT_PREFIX')
    discipline = opening(tape, cross, expected)
    require(actual.intent is None and not actual.action.startswith('OPEN')
            and (geometry['last_reference'] is None or geometry['last_reference'] < at), 'ORIGINAL_OR_RANK_CLOCK')
    stage = actual.reason if actual.reason != D3 else (
        discipline['reason'] if discipline['reason'] != P17 else geometry['reason'])
    return dict(original=asdict(actual), p17=discipline, rank59=geometry, upper_60=witness,
                current_source=current['source'], previous_source=previous['source'],
                local_slope=market.slope, height=market.height, stage=stage,
                p17_reached=actual.reason == D3 and discipline['reason'] == P17,
                rank_technical=actual.reason == D3 and discipline['reason'] == P17 and geometry['verdict'] == 'NEAR')


def return_path(physical, bars, points, cursor, minute_times, p14):
    """Observe the frozen box's market path with no assumed holding or execution."""
    rows = physical.data[FREQ]
    broken = points[cursor].box_break
    lower, upper = broken.box.lower_proof.lower, broken.box.upper
    first_minute = bisect_right(minute_times, broken.known_at)
    earliest = minute_times[first_minute] if first_minute < len(minute_times) else None
    streak, first = 0, None
    threshold, observed_until = None, broken.known_at
    prior_flags, trace = {}, []
    for i in range(cursor+1, len(bars)):
        before, current = bars[i-1:i+1]
        row = rows[i]
        if row['phase'] != 'OWNED' or not current.coverage_ok or before.segment_id != current.segment_id:
            break
        observed_until = current.confirmed_at
        if earliest is None or not earliest < current.bar_end:
            continue
        close = current.close
        evidence = dict(end=current.bar_end, known_at=observed_until, close=close, source=row['source'])
        if close > upper:
            prior_flags.setdefault('strict_close_above_original_box_top', dict(evidence, upper=upper))
        if close > D(row['ema']):
            prior_flags.setdefault('strict_close_above_ema21', dict(evidence, ema21=D(row['ema'])))
        if close > before.high:
            prior_flags.setdefault('strict_close_above_preceding_high', dict(evidence, previous_high=before.high,
                                                                            previous_end=before.bar_end))
        cross = cross_point((before.dif, before.dea), current.dif, current.dea)
        if cross.cross == 'GOLDEN':
            prior_flags.setdefault('opposite_golden_cross', dict(evidence, height=D(str(cross.height)),
                                                                previous_end=before.bar_end))
        if lower < close < upper:
            if first is None:
                first = observed_until
            streak += 1
        else:
            streak = 0
        trace.append(dict(evidence, streak=streak))
        if streak == 3:
            threshold = observed_until
            break
        if close > upper:
            # After a re-entry S2 applies a stronger top-edge branch; before it the tracked break retires.
            break
    tails = [value for value in p14 if broken.known_at < value['at'] < observed_until]
    return dict(first_inside=first, third_inside=threshold, earlier_or_same_market_flags=prior_flags,
                earlier_p14_marks=tails, first_later_rank1_minute=earliest, observed_until=observed_until,
                status='MARKET_ONLY_NO_30M_EXECUTION_RECEIPT', trace=trace)


def study(prepared=None):
    protocol = (ROOT/'docs/research/subing-original-range75.md').read_bytes().split('\n## 结果\n'.encode(), 1)[0]
    require(sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')
    if prepared is None:
        prepared = history.prepare(market_only=True)
    expected = scope._coverage(prepared)
    execution, physical, _ = prepared
    require(payload_hash({k:t.identity for k,t in physical.items()}) == scope.PHYSICAL, 'ARCHIVES')
    days = {(contract, day.isoformat()):[] for day, contract in execution.rank1_by_day.items()}
    for contract in physical:
        for end, day in expected[contract,'15m']:
            days[contract,day].append(end)
    minutes, tails = {c:[] for c in physical}, {c:[] for c in physical}
    for minute in execution.minutes:
        bar = minute.execution.bar
        if minute.active_rank1:
            minutes[bar.physical_contract].append(bar.bar_end)
            if bar.bar_end.astimezone(LOCAL).time() == time(14, 50):
                tails[bar.physical_contract].append(dict(at=bar.bar_end,close=bar.close,source=bar.source_identity))
    all_rows, segments, s6_market = [], {}, None
    for contract, archive in sorted(physical.items()):
        scope._rows(archive, contract, expected)
        tape = ENTRY.Tape(archive.item)
        bars = make_bars(contract, tape.rows[FREQ])
        final, points = scan(bars)
        estimator = rank.RankTape(tape.rows[FREQ], contract=contract, frequency=FREQ)
        crosses = align_crosses(archive, tape, estimator)
        if contract == 'JM2605':
            index = bisect_left(tape.ends[FREQ], AT_S6)
            require(tape.ends[FREQ][index] == AT_S6, 'S6_TARGET')
            prefix_state, prefix = scan(bars[:index])
            require(prefix == points[:index], 'S6_STRICT_PREFIX')
            clipped, point = scan(bars[index:index+1], prefix_state)
            require(point == points[index:index+1], 'S6_CONFIRMATION_PREFIX')
            prior_box = prefix_state.market.range_candidate
            prior_broken = prefix_state.broken_box
            s6_market = dict(before_box=asdict(prior_box) if prior_box else None,
                             before_tracked_break=asdict(prior_broken) if prior_broken else None,
                             point=asdict(point[0]), market_state_sha256=payload_hash(asdict(clipped)),
                             prior_close=bars[index-1].close, same_clock_cross=crosses.get(AT_S6))
        owned = [i for i,row in enumerate(tape.rows[FREQ]) if row['phase'] == 'OWNED']
        candidates = [i for i in owned if points[i].box_break]
        stations = sorted({owned[0], *candidates, len(bars)-1})
        state, start = None, 0
        for index in stations:
            state, replayed = scan(bars[start:index+1], state)
            require(replayed == points[start:index+1], 'CONTINUATION_PREFIX')
            start = index+1
        require(state == final, 'CONTINUATION_STATE')
        segments[contract] = dict(archive=archive.identity, owned_bars=len(owned), prehistory_bars=owned[0],
                                  verified_epochs=len({b.segment_id for b in bars if b.coverage_ok}),
                                  owned_crosses=len(crosses), death_crosses=sum(c['direction']=='SHORT' for c in crosses.values()),
                                  first_own=bars[owned[0]].bar_end, first_prefix=bars[0].bar_end,
                                  breaks=len(candidates), prefix_checkpoints=len(stations))
        for index in candidates:
            row, event = tape.rows[FREQ][index], points[index].box_break
            at = event.bar_end
            proof = event.box.lower_proof
            require(index > 0 and event.market_identity[:3] == ('jm', contract, FREQ)
                    and proof.confirmed_bar_end <= proof.confirmed_at < at <= event.known_at
                    and points[index-1].confirmed_at < at and proof.lower <= bars[index-1].close <= event.box.upper
                    and event.close < proof.lower, 'FIRST_BREAK_CAUSAL_BINDING')
            cross = crosses.get(at)
            is_short = cross is not None and cross['direction'] == 'SHORT'
            evidence = qualify(tape, estimator, cross, days[contract,row['trading_day']]) if is_short else None
            path = (return_path(archive, bars, points, index, minutes[contract], tails[contract])
                    if is_short or (contract, at) == ('JM2605', AT_S6) else None)
            all_rows.append(dict(contract=contract, at=at, source=row['source'], breakdown=asdict(event),
                                 cross=cross['direction'] if cross else 'NONE', entry=evidence, path=path))
    s6 = next((r for r in all_rows if (r['contract'],r['at']) == ('JM2605', AT_S6)), None)
    matched = False
    if s6 is not None:
        witness = s6['breakdown']['box']
        matched = (witness['lower_proof']['confirmed_bar_end'], witness['lower_proof']['lower'], witness['upper']) == (
                   BOX_S6, D(1074), D('1099.5'))
    return _wire(dict(protocol=PLAN, policy=structure.POLICY, rank=rank.POLICY, archived_inputs=scope.PHYSICAL,
                      days=len(execution.rank1_by_day), segments=segments, S6=s6, S6_matches_74_geometry=matched,
                      S6_prefix=s6_market, totals=Counter(stage(r) for r in all_rows), simulated_open_receipts=0,
                      rows=sorted(all_rows, key=lambda row:row['at'])))


def stage(row):
    if row['entry'] is None:
        return 'NO_DEATH_CROSS' if row['cross'] == 'NONE' else 'OPPOSITE_CROSS'
    return row['entry']['stage']


if __name__ == '__main__':
    result = study()
    print(json.dumps(dict(sha256=payload_hash(result), report=result), ensure_ascii=False, sort_keys=True))
