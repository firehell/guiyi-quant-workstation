"""Review 15 entry replay and the separate market-only D3 benchmark."""

from bisect import bisect_left
from collections import Counter
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal as D
import json

from app.market_data.aggregation import expected_intraday_ends
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor, PriorAverage
from guiyi_quant.subing_original_entry29 import AdjacentAverage
from guiyi_quant.subing_original_entry30 import MODES, ReviewedGeometry
from guiyi_quant.subing_original_entry31 import (
    compare_reviewed_context,
    POLICY, PREFIX_POLICY, FiveMinuteUpper, MarketCross, evaluate_entry, evaluate_prefix, review_five_minute_upper,
)
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_original_entry29 as entry29
from scripts.research import subing_original_entry30 as entry30
from scripts.research import subing_original_owner29 as owner29
from scripts.research import subing_original_owner30 as owner30
from scripts.research import subing_original_review15 as page


DT, cmp, batch27 = entry30.DT, entry30.cmp, entry30.batch27
tape, jm2605 = page.tape, entry30.jm2605
SOURCE_2025_THROUGH = tape.inputs.THROUGH
GEOMETRY = {'A33': 'NEAR', 'A34': 'NEAR'}


def _market(prior, current, height, source):
    return ShortFacts(current.product, current.contract, current.frequency, current.trading_day, current.end, current.known,
                      prior.end, prior.known, f'{source}:{current.end.isoformat()}', f'{source}:{prior.end.isoformat()}',
                      D(str(height)), current.close, current.average, prior.average, 'UNPROVEN',
                      current.volume, prior.volume)


def market_cross_history():
    """Same physical 15m completions from already opened historical archives."""
    data = tape.load()
    history = []
    for block in data['segments']:
        series, = (row for row in block['series'] if row['frequency'] == '15m')
        if series['status'] != 'VERIFIED':
            raise ValueError('ENTRY31_15M_HISTORY_NOT_COMPLETE')
        prior = None
        for bar, owned in tape._frames(block, series):
            if owned and prior is not None and None not in (prior.dif, prior.dea, bar.dif, bar.dea):
                cross = cross_point((prior.dif, prior.dea), bar.dif, bar.dea)
                if cross.cross in ('GOLDEN', 'DEATH'):
                    geometry = replace(_market(prior, bar, cross.height, series['rows_sha256']),
                                       local_ema=None, previous_local_ema=None)
                    history.append(MarketCross(geometry, 'LONG' if cross.cross == 'GOLDEN' else 'SHORT'))
            prior = bar
    _, clocks, _, factors, sources = jm2605._archive()
    previous = None
    for at, bar in sorted(factors['15m'].items()):
        day = date.fromisoformat(bar['trading_day'])
        if day > SOURCE_2025_THROUGH and previous is not None:
            prev_at, prev = previous
            if at not in clocks[day]['15m'].management_ends or prev_at != DT(prev['bar_end']):
                raise ValueError('ENTRY31_JM2605_HISTORY_ENDPOINT')
            cross = cross_point((prev['dif'], prev['dea']), bar['dif'], bar['dea'])
            if cross.cross in ('GOLDEN', 'DEATH'):
                market = entry30._local('JM2605', at, prev, bar, sources['15m.json'], cross.height)
                history.append(MarketCross(replace(market, local_ema=None, previous_local_ema=None),
                                           'LONG' if cross.cross == 'GOLDEN' else 'SHORT'))
        previous = at, bar
    return tuple(history)


class A32History:
    """One verified physical prefix, indexed by the archive's trading sessions."""

    def __init__(self, block, calendar):
        rank, sessions = calendar
        self.contract = block['contract']
        self.fast, self.slow = block['series']
        if (self.fast['frequency'], self.slow['frequency']) != ('5m', '15m') or any(
                x['status'] != 'VERIFIED' for x in block['series']):
            raise ValueError('ENTRY31_PHYSICAL_SERIES')
        if any(rank.get(day) != self.contract or day not in sessions for day in block['days']):
            raise ValueError('ENTRY31_RANK1')
        self.owned = {at: day for day in block['days'] for at in expected_intraday_ends(sessions[day], '5m')}
        if tuple(self.owned.items()) != tuple((DT(row[0]), row[1]) for row in self.fast['rows']
                                              if row[1] >= block['since']):
            raise ValueError('ENTRY31_5M_OWNER_CLOCK')
        # Calendar determines the expected clocks, never the contract to use for warm-up.
        self.days = {end: day for day in sorted(sessions) if day <= block['through']
                     for end in expected_intraday_ends(sessions[day], '15m')}
        self.expected = tuple(self.days)
        self.ends = tuple(DT(row[0]) for row in self.slow['rows'])
        self.kernel = tape.old.SubingThs15mKernel(frequency='15m')
        self.state = self.kernel.initial_state()
        self.points = []

    def prior(self, local):
        if (local.product, local.contract, local.frequency) != ('jm', self.contract, '5m'):
            raise ValueError('ENTRY31_5M_IDENTITY')
        return self.for_end(local.bar_end, local.trading_day)

    def for_end(self, at, trading_day):
        if self.owned.get(at) != str(trading_day):
            raise ValueError('ENTRY31_5M_IDENTITY')
        n = bisect_left(self.expected, at)
        count = bisect_left(self.ends, at)
        if (n < 2 or count < 2 or self.ends[count-2:count] != self.expected[n-2:n]
                or any(self.slow['rows'][i][1] != self.days[self.ends[i]] for i in (count-2, count-1))):
            raise ValueError(f'ENTRY31_15M_EMA_ADJACENCY:{at}')
        while len(self.points) < count:
            raw = self.slow['rows'][len(self.points)]
            self.state, point = self.kernel.step(self.state, float(raw[5]), bar_end=raw[0])
            self.points.append(D(str(point.ema21)) if point.ready and point.valid else None)
        previous, ema = self.points[count-2:count]
        if previous is None or ema is None:
            raise ValueError('ENTRY31_15M_EMA_NOT_READY')
        end = self.ends[count-1]
        close = D(self.slow['rows'][count-1][5])
        source = self.slow['rows_sha256']
        bar = PeriodFact('jm', self.contract, '15m', end, end,
                         f'{source}:{end.isoformat()}', None, 'EMA_SIDE')
        witness = AdjacentAverage(self.expected[n-1], PriorAverage(bar, ema-previous, close-ema))
        return FiveMinuteUpper(witness), dict(source_sha256=source, close=close, ema21=ema)


def _upper15(data, calendar, local):
    block, = (b for b in data['segments'] if b['contract'] == local.contract
              and str(local.trading_day) in b['days'])
    return A32History(block, calendar).prior(local)


def _five_rows(data, calendar, charts):
    rows = {key: entry29._restore(chart) for key, chart in charts.items()
            if chart['facts']['side'] == 'SHORT' and chart['facts']['market']['frequency'] == '5m'}
    examples = page.examples.short_examples()['rows']
    for key in ('FLAT_A', 'FLAT_B', 'RISING'):
        rows[key] = entry29._restore({'facts': {'market': examples[key]['market'], 'side': 'SHORT',
                                               'basis': 'SMA21', 'prior': []}})
    diagnostics = {}
    for index, sample in enumerate(page.five_comparison(), 1):
        at = sample['end']
        block, = (b for b in data['segments'] if b['contract'] == 'JM2505'
                  and any(at in expected_intraday_ends(calendar[1][day], '5m') for day in b['days']))
        series = block['series'][0]
        (a, _), (b, in_scope) = tuple(tape._frames(block, series, through=at))[-2:]
        cross = cross_point((a.dif, a.dea), b.dif, b.dea)
        if not in_scope or cross.cross != 'DEATH' or cross.height != sample['cross'] or b.end != at:
            raise ValueError('ENTRY31_A32_OPENED_DIAGNOSTIC')
        key = f'A32-{index}'
        rows[key] = EntryFacts(_market(a, b, cross.height, series['rows_sha256']), 'SHORT', 'SMA21')
        diagnostics[key] = sample
    result = {}
    for key, facts in rows.items():
        proof, source = _upper15(data, calendar, facts.market)
        if key in diagnostics:
            sample = diagnostics[key]
            if (proof.witness.expected_end, source['close'], source['ema21']) != (sample['previous'], sample['close'], sample['ema']):
                raise ValueError('ENTRY31_A32_PUBLISHED_UPPER')
        result[key] = facts, proof, source, diagnostics.get(key), examples.get(key)
    return result


def _boundaries(data, calendar):
    points = {}
    hourly = batch27.hourly._inputs()
    for card in page.boundary_cards():
        market, digest = entry30._positive_prefix(data, calendar, card['contract'], card['at'])
        if (market.height, market.close, str(market.trading_day), digest) != (
                D(str(card['height'])), card['close'], card['day'], card['prefix_sha256']):
            raise ValueError('ENTRY31_HUMAN_BOUNDARY_IDENTITY')
        try:
            prior = entry30._long_upper(market, hourly, calendar)
        except ValueError as error:
            if not str(error).startswith('ENTRY30_POSITIVE_UPPER_PROOF:'):
                raise
            prior = ()
        points[card['code']] = (EntryFacts(market, 'LONG', 'EMA21', prior), digest)
    return points


def replay():
    from scripts.research import subing_original_owner31

    approval = subing_original_owner31.report()
    accepted = approval['answers']
    digest = approval['sources']['15']
    reviewed_at = DT(approval['recorded_at'])
    if (digest != subing_original_owner31.RULE_SHA or accepted['A32'] != '看 15 分钟 EMA21，两次都拦'
            or not accepted['A33'].startswith('算近零') or accepted['A34'] != '算近零'):
        raise ValueError('ENTRY31_OWNER_ANSWERS')
    baseline = entry30.replay()
    charts = baseline['charts']
    data, calendar = tape.load(), batch27._jm_clock()
    five = _five_rows(data, calendar, charts)
    boundaries = _boundaries(data, calendar)
    history = market_cross_history()
    targets = {key: entry29._restore(row) for key, row in charts.items()}
    targets.update({key: value[0] for key, value in (*five.items(), *boundaries.items())})
    reviews = []
    for key, facts in targets.items():
        row = charts.get(key, {})
        label = GEOMETRY.get(key, row.get('geometry'))
        if label in ('NEAR', 'FAR'):
            known_by = reviewed_at if key in boundaries else owner30.RECORDED if key in entry30.ANSWERS else owner29.RECORDED
            source = digest if key in boundaries else f'{baseline["source_sha256"]}:{key}'
            reviews.append(ReviewedGeometry(GeometryAnchor(key, facts.market, facts.side, label), known_by, source))
    reviews = tuple(reviews)
    report, counts, profiles = {}, Counter(), {}
    for key, facts in targets.items():
        row = charts.get(key, {})
        market = facts.market
        adjacent = entry30._adjacent(row.get('adjacent'))
        _, witness, upper, diagnostic, old_five = five[key] if key in five else (None, None, None, None, None)
        label = GEOMETRY.get(key, row.get('geometry'))
        cells = {}
        for lane in ('actual', *(name for name in row.get('evaluations', {}) if name != 'actual')):
            qty = None if lane == 'actual' else market.previous_volume if lane == 'equal' else D(lane)
            decisions = {}
            for mode in MODES:
                result = evaluate_entry(facts, reviews, as_of=market.confirmed_at, adjacent=adjacent,
                                        five_minute_upper=witness, mode=mode, hypothetical_volume=qty,
                                        calibration_as_of=None if mode == 'POINT_IN_TIME' else reviewed_at)
                decisions[mode] = asdict(result)
            if market.frequency == '15m':
                inferred, result = evaluate_prefix(facts, history, as_of=market.confirmed_at,
                                                   adjacent=adjacent, hypothetical_volume=qty)
                trimmed = tuple(point for point in history if point.market.confirmed_at < market.bar_end)
                if (inferred, result) != evaluate_prefix(facts, trimmed, as_of=market.confirmed_at, adjacent=adjacent,
                                                          hypothetical_volume=qty):
                    raise ValueError('ENTRY31_HISTORICAL_PREFIX_PARITY')
                decisions['MARKET_ONLY_PREFIX'] = dict(geometry=asdict(inferred), decision=asdict(result))
                if lane == 'actual':
                    profiles[key] = inferred
                if lane == 'actual' and label:
                    grade = ('ABSTAIN' if inferred.geometry == 'UNPROVEN' else
                             'MATCH' if inferred.geometry == label else 'DIFFERENCE')
                    sign = 'positive' if market.height > 0 else 'negative' if market.height < 0 else 'zero'
                    counts[f'{facts.side}:{sign}:geometry:{grade}'] += 1
            cells[lane] = decisions
        report[key] = dict(facts=asdict(facts), answer_geometry=label,
                           new_answer=accepted.get(key) if key in boundaries else None, previous=row.get('evaluations'),
                           witnesses=dict(five=asdict(witness) if witness else None, upper_quote=upper,
                                          boundary_prefix=boundaries[key][1] if key in boundaries else None),
                           five_gate=review_five_minute_upper(facts, witness) if key in five else None,
                           a32_question=diagnostic, old_five_case=old_five, results=cells)
    references = tuple(r for r in reviews if r.anchor.identity in profiles)
    context_counts = Counter()
    for key in profiles:
        row = report[key]
        if compare_reviewed_context(targets[key], references, history, known_at=targets[key].market.confirmed_at)[1:] != ((), ()):
            raise ValueError('ENTRY31_LATE_CONTEXT')
        verdict, near, far = compare_reviewed_context(targets[key], references, history, known_at=reviewed_at)
        row['context_comparison'] = dict(geometry=verdict, near=near, far=far, actual_review_clock=True)
        if row['answer_geometry'] and targets[key].side == 'LONG':
            grade = ('ABSTAIN' if verdict in ('UNPROVEN', 'CONFLICT') else
                     'MATCH' if verdict == row['answer_geometry'] else 'DIFFERENCE')
            context_counts[grade] += 1
    if any(report[key]['results']['actual']['POINT_IN_TIME']['action'] != 'DO_NOT_OPEN'
           or report[key]['five_gate'] != 'A32_PRIOR_15M_CLOSE_ABOVE_EMA21' for key in ('A32-1', 'A32-2')):
        raise ValueError('ENTRY31_A32_OWNER_REPLAY')
    return json.loads(cmp.encoded(dict(policy=POLICY, prefix_policy=PREFIX_POLICY, source_sha256=digest,
                                       answers={key: accepted[key] for key in ('A32', 'A33', 'A34')},
                                       history_count=len(history), history_through=max(point.market.bar_end for point in history),
                                       history_sha256=cmp.digest(cmp.encoded(tuple(map(asdict, history)))),
                                       label_comparison_counts=counts, context_long_counts=context_counts,
                                       cases=report, independent_score=None, intent=None)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
