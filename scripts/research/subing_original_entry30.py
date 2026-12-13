"""Replay review 14 alongside the immutable pre-answer Original decisions."""

from collections import Counter
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
from fractions import Fraction
import json

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor, PriorAverage
from guiyi_quant.subing_original_entry29 import AdjacentAverage
from guiyi_quant.subing_original_entry30 import MODES, POLICY, ReviewedGeometry, evaluate_entry
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_original_entry29 as old
from scripts.research import subing_original_examples29 as examples
from scripts.research import subing_original_holding17 as jm2605
from scripts.research import subing_original_owner29 as owner29


DT, cmp, batch27 = old.DT, old.cmp, old.batch27
ANSWERS = {'A28': '算近零', 'A29': '偏远', 'A30': '近零，开空', 'A31': '近零，开空'}


def _upper(market, freq, before, latest, source):
    older_at, at = DT(before['bar_end']), DT(latest['bar_end'])
    if not older_at < at < market.bar_end:
        raise ValueError('ENTRY30_UPPER_CLOCK')
    bar = PeriodFact(market.product, market.contract, freq, at, at, f'{source}:{freq}:{at.isoformat()}', None, 'EMA_SIDE')
    return PriorAverage(bar, D(str(latest['ema'])) - D(str(before['ema'])),
                        D(latest['close']) - D(str(latest['ema'])))


def _local(contract, at, earlier, latest, source, height):
    prior_at = DT(earlier['bar_end'])
    if DT(latest['bar_end']) != at or not prior_at < at:
        raise ValueError('ENTRY30_LOCAL_CLOCK')
    return ShortFacts('jm', contract, '15m', date.fromisoformat(latest['trading_day']), at, at, prior_at, prior_at,
                      f'{source}:15m:{at.isoformat()}', f'{source}:15m:{prior_at.isoformat()}', D(str(height)),
                      D(latest['close']), D(str(latest['ema'])), D(str(earlier['ema'])), 'UNPROVEN',
                      D(latest['volume']), D(earlier['volume']))


def _long_upper(market, hourly_tape, calendar):
    hourly = batch27.hourly
    rank, _, blocks = hourly_tape
    days, sessions = calendar
    segment, owned = next((s, owned) for s, contract, owned in hourly.prior._segments(rank)
                          if contract == market.contract and market.trading_day in owned)
    points = []
    for freq in ('30m', '60m'):
        source = blocks[market.contract, freq]
        rows = tuple(bar for bar, _ in hourly.prior._frames(source, owned, segment, hourly.MARKET_SHA, market.bar_end)
                     if bar.known < market.bar_end)
        expected = tuple(end for day in sorted(sessions) if day <= str(market.trading_day) and days[day] == market.contract
                         for end in expected_intraday_ends(sessions[day], freq) if end < market.bar_end)
        if tuple(bar.end for bar in rows[-2:]) != expected[-2:] or len(rows) < 2:
            raise ValueError(f'ENTRY30_POSITIVE_UPPER_PROOF:{market.bar_end}:{freq}')
        p, q = rows[-2:]
        points.append(_upper(market, freq, dict(bar_end=p.end.isoformat(), close=p.close, ema=p.average),
                             dict(bar_end=q.end.isoformat(), close=q.close, ema=q.average), source['proof_sha256']))
    return tuple(points)


def _positive_prefix(data, calendar, contract, at):
    tape = examples.tape
    days, sessions = calendar
    block, source_series = examples._series(data, contract, '15m', at)
    kernel = tape.old.SubingThs15mKernel(frequency='15m')
    state, visible = kernel.initial_state(), []
    for raw in source_series['rows']:
        if DT(raw[0]) > at:
            break
        row = dict(zip(tape.inputs.FIELDS, raw, strict=True))
        state, point = kernel.step(state, float(row['close']), bar_end=row['bar_end'])
        if row['trading_day'] in block['days'] and point.ready and point.valid:
            visible.append(dict(row, ema21=point.ema21, dif=point.dif, dea=point.dea,
                                histogram=2 * (D(str(point.dif)) - D(str(point.dea)))))
    a, b = visible[-2:]
    point = cross_point((a['dif'], a['dea']), b['dif'], b['dea'])
    expected = tuple(end for day in sorted(sessions) if day <= b['trading_day'] and days[day] == contract
                     for end in expected_intraday_ends(sessions[day], '15m') if end <= at)
    if (point.cross != 'GOLDEN' or point.height <= 0 or tuple(DT(row['bar_end']) for row in (a, b)) != expected[-2:]
            or days[b['trading_day']] != contract):
        raise ValueError('ENTRY30_POSITIVE_CARD_PREFIX')
    market = _local(contract, at, dict(a, ema=a['ema21']), dict(b, ema=b['ema21']), tape.MARKET_SHA, point.height)
    return market, payload_hash(visible)


def _positive(cards):
    data = examples.tape.load()
    calendar = batch27._jm_clock()
    hourly = batch27.hourly._inputs()
    for card in cards:
        market, digest = _positive_prefix(data, calendar, 'JM2509', card['at'])
        if (market.height, digest) != (D(str(card['height'])), card['prefix_sha256']):
            raise ValueError('ENTRY30_OPENED_POSITIVE_CARD_DRIFT')
        yield card['code'], EntryFacts(market, 'LONG', 'EMA21', _long_upper(market, hourly, calendar)), None, digest

    market, digest = _positive_prefix(data, calendar, 'JM2501', DT('2024-10-08T09:30:00+08:00'))
    yield 'EARLIER-POSITIVE-FAR-PROBE', EntryFacts(market, 'LONG', 'EMA21', _long_upper(market, hourly, calendar)), None, digest


def _first_positive_far(anchor):
    """Select by geometry only on the previously opened physical tape."""
    tape = examples.tape
    data = tape.load()
    rank, sessions = batch27._jm_clock()
    limit_points = Fraction(anchor.height)
    limit_relative = limit_points / Fraction(anchor.close)
    cut = str(anchor.trading_day)
    counts = Counter()
    for block in data['segments']:
        if block['through'] <= cut:
            continue
        source, = (series for series in block['series'] if series['frequency'] == '15m')
        if source['status'] != 'VERIFIED':
            counts['unavailable_segments'] += 1
            continue
        kernel = tape.old.SubingThs15mKernel(frequency='15m')
        state, previous = kernel.initial_state(), None
        owned = set(block['days'])
        for raw in source['rows']:
            current = dict(zip(tape.inputs.FIELDS, raw, strict=True))
            day = current['trading_day']
            state, point = kernel.step(state, float(current['close']), bar_end=current['bar_end'])
            if day > cut and day in owned and previous is not None and point.ready and point.valid and previous[1].ready:
                counts['completed_local_pairs'] += 1
                before, older = previous
                cross = cross_point((older.dif, older.dea), point.dif, point.dea)
                if cross.cross == 'GOLDEN' and cross.height > 0:
                    counts['positive_golden_crosses'] += 1
                    height = Fraction(str(cross.height))
                    relative = height / Fraction(current['close'])
                    counts['beyond_absolute_distance'] += int(height > limit_points)
                    counts['beyond_relative_distance'] += int(relative > limit_relative)
                    if height > limit_points and relative > limit_relative:
                        at = DT(current['bar_end'])
                        expected = tuple(end for td in sorted(sessions) if td <= day and rank[td] == block['contract']
                                         for end in expected_intraday_ends(sessions[td], '15m') if end <= at)
                        if (DT(before['bar_end']), at) != expected[-2:] or rank[day] != block['contract']:
                            raise ValueError('ENTRY30_FAR_TARGET_LOCAL_CLOCK')
                        market = _local(block['contract'], at, dict(before, ema=older.ema21),
                                        dict(current, ema=point.ema21), tape.MARKET_SHA, cross.height)
                        try:
                            upper = _long_upper(market, batch27.hourly._inputs(), (rank, sessions))
                        except (KeyError, StopIteration, ValueError) as error:
                            if isinstance(error, ValueError) and not str(error).startswith('ENTRY30_POSITIVE_UPPER_PROOF:'):
                                raise
                            upper = ()
                        counts['first_beyond_both_distances'] = 1
                        return EntryFacts(market, 'LONG', 'EMA21', upper), dict(counts), source['rows_sha256']
            previous = current, point
    return None, dict(counts), tape.MARKET_SHA


def _short_market(clocks, factors, sources, at, card=None):
    rows = [row for end, row in factors['15m'].items() if end <= at][-32:]
    a, b = rows[-2:]
    point = cross_point((a['dif'], a['dea']), b['dif'], b['dea'])
    day = date.fromisoformat(b['trading_day'])
    expected_prior = sorted(end for daily in clocks.values() for end in daily['30m'].management_ends if end < at)
    p, q = (factors['30m'][end] for end in expected_prior[-2:])
    known = sorted(end for daily in clocks.values() for end in daily['15m'].management_ends if end < at)
    if (point.cross != 'DEATH' or at not in clocks[day]['15m'].management_ends or DT(a['bar_end']) != known[-1]):
        raise ValueError('ENTRY30_SHORT_LOCAL_PREFIX')
    prefix_sha = payload_hash(rows)
    if card is not None and (card['prefix_sha256'], card['height'], card['upper_end'], card['source'], card['upper_source']) != (
            prefix_sha, point.height, expected_prior[-1], sources['15m.json'], sources['30m.json']):
        raise ValueError('ENTRY30_SHORT_CARD_PREFIX')
    market = _local('JM2605', at, a, b, sources['15m.json'], point.height)
    witness = AdjacentAverage(expected_prior[-1], _upper(market, '30m', p, q, sources['30m.json']))
    return EntryFacts(market, 'SHORT', 'EMA21'), witness, prefix_sha


def _adjacent(wire):
    if wire is None:
        return None
    field = wire['average']
    point = field['bar']
    bar = PeriodFact(**(point | {key: DT(point[key]) for key in ('bar_end', 'confirmed_at')}))
    delta = None if field['close_minus_average'] is None else D(field['close_minus_average'])
    return AdjacentAverage(DT(wire['expected_end']), PriorAverage(bar, D(field['slope']), delta))


def _batch29(earlier):
    cases = {}
    for key, row in earlier['charts'].items():
        cases[key] = dict(facts=old._restore(row), adjacent=_adjacent(row['adjacent_witness']),
                          geometry=row['prior_geometry'], actions=row['original_actions'],
                          previous=row['evaluations'], correction=row['review12_corrections'],
                          source=row['facts']['market']['source'])
    return cases


def _rows(baseline):
    cases = _batch29(baseline)
    long_cards = examples.positive_cards()
    short_cards = examples.short_cards()
    a, b, c, d = (card['code'] for card in (*long_cards, *short_cards))
    if (a, b, c, d) != tuple(ANSWERS):
        raise ValueError('ENTRY30_OPENED_CARD_SCOPE')
    _, clocks, _, factors, sources = jm2605._archive()
    for probe in baseline['periods']['opened_jm15_short_probes']:
        at = DT(probe['at'])
        facts, witness, digest = _short_market(clocks, factors, sources, at)
        if (facts.market.height, witness.expected_end, facts.market.slope) != (
                D(probe['height']), DT(probe['adjacent']['expected_end']), D(probe['slope'])):
            raise ValueError('ENTRY30_OLD_SHORT_PROBE_DRIFT')
        cases[f'OLD15-{at.astimezone(examples.charts.TZ):%m%d-%H%M}'] = dict(
            facts=facts, adjacent=witness, geometry=None, actions={}, source=digest,
            previous={'actual': {'earlier_market_days': {'batch29': probe['verdict']}}})
    fresh = list(_positive(long_cards))
    fresh += [(card['code'], *_short_market(clocks, factors, sources, card['at'], card)) for card in short_cards]
    for key, facts, witness, digest in fresh:
        if key not in ANSWERS:
            cases[key] = dict(facts=facts, adjacent=witness, geometry=None, actions={}, source=digest, previous={})
            continue
        cases[key] = dict(facts=facts, adjacent=witness, geometry='FAR' if key == 'A29' else 'NEAR',
                          actions={'actual': 'OPEN_SHORT'} if key in ('A30', 'A31') else {},
                          original_answer=ANSWERS[key], source=digest, previous={})
    farther, coverage, source = _first_positive_far(cases['A29']['facts'].market)
    if farther is not None:
        cases['A29-INDEPENDENT-FAR-TARGET'] = dict(facts=farther, adjacent=None, geometry=None, actions={}, source=source, previous={})
    return cases, dict(selection='FIRST_LATER_TRADING_DAY_SAME_SIDE_GOLDEN_CROSS_STRICTLY_BEYOND_BOTH_DISTANCES',
                       counts=coverage, target='A29-INDEPENDENT-FAR-TARGET' if farther else None, source=source,
                       upper_clock_proven=bool(farther.prior) if farther is not None else None)


def replay():
    from scripts.research import subing_original_owner30

    approval = subing_original_owner30.report()
    answers = approval['answers']
    rule_sha = approval['sources']['14']
    known = DT(approval['recorded_at'])
    if rule_sha != subing_original_owner30.RULE_SHA or {key: answers.get(key) for key in ANSWERS} != ANSWERS:
        raise ValueError('ENTRY30_OWNER_REVIEW_SOURCE')
    baseline = old.replay()
    cases, far_probe = _rows(baseline)
    reviews = []
    for key, row in cases.items():
        if row['geometry'] in ('NEAR', 'FAR'):
            facts = row['facts']
            # A prior policy review is a conservative latest known-by checkpoint
            # for the old geometry set. It supplies no historical answer timestamp.
            timestamp = known if key in ANSWERS else owner29.RECORDED
            source = rule_sha if key in ANSWERS else f'{baseline["batch28_sha256"]}:{key}'
            reviews.append(ReviewedGeometry(GeometryAnchor(key, facts.market, facts.side, row['geometry']), timestamp, source))
    reviews = tuple(reviews)
    counts, charts = Counter(), {}
    for key, row in cases.items():
        facts, witness = row['facts'], row['adjacent']
        market = facts.market
        scenarios = {}
        for lane in ('actual', *(name for name in row['previous'] if name != 'actual')):
            qty = None if lane == 'actual' else market.previous_volume if lane == 'equal' else D(lane)
            results = {}
            for mode in MODES:
                finding = evaluate_entry(facts, reviews, as_of=market.confirmed_at, adjacent=witness,
                                         hypothetical_volume=qty, mode=mode,
                                         calibration_as_of=None if mode == 'POINT_IN_TIME' else known)
                if key in {*finding.near_donors, *finding.far_donors}:
                    raise ValueError('ENTRY30_SELF_CERTIFICATION')
                results[mode] = asdict(finding)
                if lane == 'actual' and row['geometry'] is not None:
                    geometry_grade = ('ABSTAIN' if finding.geometry in ('UNPROVEN', 'CONFLICT') else
                                      'MATCH' if finding.geometry == row['geometry'] else 'DIFFERENCE')
                    counts[f'{facts.side}:{market.frequency}:{mode}:geometry:{geometry_grade}'] += 1
                if (answer := row['actions'].get(lane)) is not None:
                    action_grade = 'ABSTAIN' if finding.action == 'WAIT_EVIDENCE' else 'MATCH' if finding.action == answer else 'DIFFERENCE'
                    counts[f'{facts.side}:{market.frequency}:{mode}:{"actual" if lane == "actual" else "hypothetical"}:{action_grade}'] += 1
            scenarios[lane] = results
        charts[key] = {**row, 'facts': asdict(facts), 'adjacent': asdict(witness) if witness else None, 'evaluations': scenarios}
    return json.loads(cmp.encoded(dict(policy=POLICY, source_sha256=rule_sha, calibrated_at=known, answers=ANSWERS,
                                       batch29_sha256=cmp.digest(cmp.encoded(baseline)), counts=counts, charts=charts,
                                       positive_far_transfer=far_probe,
                                       independent_score=None, intent=None)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
