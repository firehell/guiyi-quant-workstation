"""Recompute Original review 12 decisions from already opened physical chart prefixes."""

from collections import Counter
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
import json
import re

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor, POLICY, PriorAverage, evaluate_entry
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_original_entry27 as batch27
from scripts.research import subing_original_review08 as review08
from scripts.research import subing_original_transfer22 as long_archive

DT = batch27.DT
cmp = batch27.previous.comparison
PROTECTION = review08.audit
PUBLIC08_SHA = '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19'
BASE27_SHA = '651c3fd72fb1554ec5be48e7f186475dd77e8dd2454247ff31c1aa0b9c504d35'


def _daily(market, current, previous):
    if ((market.product, market.contract, '1d') != (current.product, current.contract, current.frequency)
            or current.previous_end != previous.end or not previous.known < current.known < market.bar_end):
        raise ValueError('ENTRY28_PRIOR_DAILY_CLOCK')
    source = f'{current.source}:{current.end.isoformat()}'
    fact = PeriodFact(current.product, current.contract, '1d', current.end, current.known, source, None, 'EMA_SIDE')
    return PriorAverage(fact, current.average - previous.average, current.close - current.average)


def _pivot(prefix):
    for left, peak, right in reversed(tuple(zip(prefix, prefix[1:], prefix[2:]))):
        if peak.high > max(left.high, right.high):
            if peak.high > max(item.high for item in prefix if item.end > peak.end):
                return dict(price=peak.high, pivot_at=peak.end, confirmed_at=right.known, source=peak.source)
            return None
    return None


def _public_short_cards(answers):
    page = cmp.checked(str(review08.PAGE.relative_to(batch27.ROOT)), PUBLIC08_SHA).decode()
    cards = re.findall(r'<article data-id="K([1-8])  (JM\d{4})  (5m|30m)  ([^"]+)">', page)
    if tuple(key for key, *_ in cards) != tuple('12345678'):
        raise ValueError('ENTRY28_PUBLIC08_IDENTITY')
    fast_report, slow_report = PROTECTION._reports()
    reports = {(row['contract'], DT(row['end']), '5m'): (row['market'], row['action'], PROTECTION.FIVE_REPORT)
               for row in fast_report['events'] if row['action']['research'] == 'OPEN_SHORT'}
    reports.update({(row['identity'][0], DT(row['identity'][1]), '30m'):
                   (row['market'], row['verdict'], PROTECTION.THIRTY_REPORT)
                   for row in slow_report['death_events'] if not row['exclusion'] and row['verdict']['research'] == 'OPEN_SHORT'})
    fast, slow = PROTECTION.five, PROTECTION.thirty
    fast_input, slow_input = fast.load(), slow.capture.load()
    sessions = (*batch27._jm_clock(), {})
    for n, contract, frequency, timestamp in cards:
        key, at = 'K' + n, DT(timestamp).replace(tzinfo=review08.TZ)
        old_market, old_decision, report_sha = reports[contract, at, frequency]
        day = date.fromisoformat(old_market['current']['trading_day'])
        if frequency == '5m':
            block, = (block for block in fast_input['segments'] if block['contract'] == contract and str(day) in block['days'])
            series, = (series for series in block['series'] if series['frequency'] == frequency)
            tape = tuple(fast._frames(block, series, through=at))
            upper_at = DT(old_market['upper']['end'])
            above, = (series for series in block['series'] if series['frequency'] == '15m')
            upper = tuple(fast._frames(block, above, through=upper_at))
        else:
            data, digest = slow_input
            (_, tape, upper), = slow.cohorts(data, digest, cutoff=at, only=old_market['current']['segment'])
            upper = tuple((bar, owned) for bar, owned in upper if bar.known < at)
        (a, _), (b, owned) = tape[-2:]
        (prior, _), (daily, _) = upper[-2:]
        point = cross_point((a.dif, a.dea), b.dif, b.dea)
        expected = old_market['previous'], old_market['current'], old_market['upper_previous'], old_market['upper']
        if (not owned or tuple(PROTECTION.wire(asdict(row)) for row in (a, b, prior, daily)) != expected
                or point.cross != 'DEATH' or D(str(point.height)) != D(old_decision['height'])):
            raise ValueError(f'ENTRY28_PUBLIC08_PREFIX:{key}')
        spans = batch27._duration(sessions, product='jm', contract=contract, frequency=frequency,
                                  previous=(a.trading_day, a.end), current=(b.trading_day, b.end))
        current_source, previous_source = (f'{bar.source}:{bar.end.isoformat()}' for bar in (b, a))
        market = ShortFacts('jm', contract, frequency, day, b.end, b.known, a.end, a.known, current_source,
                            previous_source, D(str(point.height)), b.close, b.average, a.average,
                            batch27._direction(daily.close, daily.average, prior.average) if frequency == '30m' else 'UNPROVEN',
                            b.volume, a.volume, spans)
        facts = EntryFacts(market, 'SHORT', 'SMA21' if frequency == '5m' else 'EMA21',
                           (_daily(market, daily, prior),) if frequency == '30m' else ())
        proof = _pivot(tuple(row for row, _ in tape[:-1] if row.trading_day == day))
        if proof is None:
            # The first bar of the trading day may start after the prior pivot.
            proof = _pivot(tuple(row for row, _ in tape[:-1]))
        if (proof is None or proof['price'] != D(old_decision['prior_high'])
                or proof['confirmed_at'] != DT(old_decision['prior_high_known']) or b.high >= proof['price']):
            raise ValueError(f'ENTRY28_PUBLIC08_PRIOR_HIGH:{key}')
        if answers[key] != '近零｜开空｜':
            raise ValueError(f'ENTRY28_PUBLIC08_OWNER:{key}')
        yield key, facts, 'NEAR', {'actual': 'OPEN_SHORT'}, dict(source=report_sha, prior_high=proof, raw=answers[key])


def _prior_from_row(market, bar, previous, frequency):
    if (bar['frequency'] != frequency or bar['contract'] != market.contract
            or previous['contract'] != market.contract or previous['frequency'] != frequency):
        raise ValueError('ENTRY28_UPPER_SOURCE')
    fact = PeriodFact(market.product, market.contract, frequency, DT(bar['bar_end']), DT(bar['confirmed_at']),
                      bar['source_identity'], None, 'EMA_SIDE')
    slope = D(bar['ema21']) - D(previous['ema21'])
    return PriorAverage(fact, slope, D(bar['close']) - D(bar['ema21']))


def _old_short_cards(baseline, rules):
    old = batch27.previous
    event_data = old.archive.load(expected_sha256=old.comparison.ARCHIVE)['events']
    answered = (*batch27._old_answers(event_data), *batch27._paper10(event_data, rules))
    sa_sessions = cmp.checked(str(batch27.SA_PROOF.relative_to(batch27.ROOT)), batch27.SA_SHA)
    u01_sessions = cmp.checked(str(batch27.U01_PROOF.relative_to(batch27.ROOT)), batch27.U01_SHA)
    exact = batch27._parse_sessions(json.loads(sa_sessions),
                                  batch27._session_targets(answered, product='sa'), product='sa')
    exact.update(batch27._parse_u01(json.loads(u01_sessions),
                                   batch27._session_targets(answered, product='jm', code='U01')))
    sessions = (*batch27._jm_clock(), exact)
    for key, event, label, actions, given in answered:
        market, digest = batch27._common(event, sessions)
        if digest != baseline[key]['market']:
            raise ValueError(f'ENTRY28_BASE27_SHORT_DRIFT:{key}')
        daily = event['higher']['1d']
        prior = (_prior_from_row(market, daily[-1], daily[-2], '1d'),) if len(daily) >= 2 and (
            daily[-1].get('ema21') is not None and daily[-2].get('ema21') is not None) else ()
        yield key, EntryFacts(market, 'SHORT', 'EMA21', prior), label, actions, dict(source=digest, given_actions=given)

    hourly = batch27.hourly
    rank, days, blocks = hourly._inputs()
    cohorts = tuple(hourly.prior._segments(rank))
    for anchor, provenance in batch27._hourly(sessions, rules):
        market = anchor.facts
        segment, owned = next((s, d) for s, c, d in cohorts if c == market.contract and market.trading_day in d)
        upper = hourly.prior._frames(blocks[market.contract, '1d'], owned, segment, hourly.MARKET_SHA, market.bar_end)
        known = {row.trading_day: row for row, _ in upper if row.known < market.bar_end}
        day = days[market.trading_day]
        prior = (_daily(market, known[day], known[days[day]]),)
        if provenance['market'] != baseline[anchor.identity]['market']:
            raise ValueError(f'ENTRY28_BASE27_HOURLY_DRIFT:{anchor.identity}')
        yield anchor.identity, EntryFacts(market, 'SHORT', 'EMA21', prior), anchor.geometry, {'actual': anchor.actual}, provenance


def _prior_long(data):
    for frequency, row in (data or {}).get('strict_prior', {}).items():
        field = row['fact']
        fact = PeriodFact(field['product'], field['contract'], frequency, DT(field['bar_end']), DT(field['confirmed_at']),
                          field['source_identity'], field['side'], field['role'], field['completed'])
        yield PriorAverage(fact, D(row['ema21_change']), D(row['close']) - D(row['ema21']))


def _old_long_cards(baseline):
    history = json.loads(long_archive.study.read(long_archive.study.OUT / 'entry/report.json', long_archive.ENTRY_SHA))['charts']
    verified = batch27.longs.replay()['charts']
    comparisons = long_archive._examples(history)
    for key, row in history.items():
        factors = row['facts']
        cross = factors['cross']
        bar_end, known = DT(cross['bar_end']), DT(cross['confirmed_at'])
        previous_end = DT(cross['previous_source'].partition(':')[2])
        close = D(cross['close'])
        local = close - D(cross['close_minus_ema21'])
        volume, prior_volume = (D(factors[name]) for name in ('actual_volume', 'previous_volume'))
        market = ShortFacts('jm', cross['contract'], '15m', date.fromisoformat(factors['trading_day']), bar_end, known,
                            previous_end, previous_end, cross['signal_source'], cross['previous_source'],
                            D(cross['height_points']), close, local, local - D(factors['local_ema21_change']),
                            factors['daily_background'], volume, prior_volume)
        actions = {}
        for action in comparisons[key]['actions']:
            qty = D(action['evaluated_volume'])
            name = 'actual' if qty == volume and not action.get('counterfactual', False) else str(qty)
            actions[name] = 'OPEN_LONG' if action['action'] == 'OPEN' else action['action']
        if key in verified:
            fresh = verified[key]
            core = fresh['facts']['cross']
            if (DT(core['bar_end']), D(core['height_points']), D(core['close'])) != (bar_end, market.height, close):
                raise ValueError(f'ENTRY28_BASE27_LONG_DRIFT:{key}')
            if fresh != baseline[key]:
                raise ValueError(f'ENTRY28_BASE27_LONG_RECEIPT:{key}')
            actions = {('actual' if lane == 'actual' else fresh['cells'][lane]['strict']['evaluated_volume']):
                       'OPEN_LONG' if action == 'OPEN' else action for lane, action in fresh['owner_actions'].items()}
        yield key, EntryFacts(market, 'LONG', 'EMA21', tuple(_prior_long(row['upper']))), comparisons[key]['near_zero'], actions, dict(
            source=row['prefix_sha256'] or row['historical_review_source'])


def replay(intake=None):
    if intake is None:
        from scripts.research import subing_original_owner28
        intake = subing_original_owner28.report()
    base = json.loads(cmp.checked('output/subing-original-evidence-27/entry/report-v2.json', BASE27_SHA))
    rules = _old_answers()
    old_short = tuple(_old_short_cards(base['shorts']['charts'], rules))
    new_short = tuple(_public_short_cards(intake['answers']))
    old_long = tuple(_old_long_cards(base['a19']['charts']))
    rows = (*old_short, *new_short, *old_long)
    anchors = tuple(GeometryAnchor(key, facts.market, facts.side, label)
                    for key, facts, label, _, _ in rows if label in ('NEAR', 'FAR'))
    charts, counts = {}, Counter()
    corrections = {'A4': {'47713': ('A23', 'OPEN_LONG')}, 'U01': {'actual': ('A25', 'DO_NOT_OPEN')}}
    for key, facts, label, actions, provenance in rows:
        evaluations = {}
        market = facts.market
        for lane in ('actual', *(name for name in actions if name != 'actual')):
            quantity = None if lane == 'actual' else market.previous_volume if lane == 'equal' else D(lane)
            trial = {}
            for mode, history in (('holdout_day', False), ('earlier_market_days', True)):
                finding = evaluate_entry(facts, anchors, as_of=market.confirmed_at, hypothetical_volume=quantity,
                                         before_target_day=history)
                trial[mode] = asdict(finding)
                group = f'{facts.side}:{mode}'
                if (answer := actions.get(lane)) is not None:
                    grade = 'ABSTAIN' if finding.action == 'WAIT_EVIDENCE' else 'MATCH' if finding.action == answer else 'DIFFERENCE'
                    counts[f'{group}:{"actual" if lane == "actual" else "hypothetical"}:{grade}'] += 1
                if lane == 'actual' and label:
                    grade = 'ABSTAIN' if finding.geometry in ('UNPROVEN', 'CONFLICT') else 'MATCH' if finding.geometry == label else 'DIFFERENCE'
                    counts[f'{group}:geometry:{grade}'] += 1
            evaluations[lane] = trial
        charts[key] = dict(facts=asdict(facts), original_geometry=label, original_actions=actions,
                           review12_corrections=corrections.get(key, {}),
                           provenance=provenance, evaluations=evaluations)
    return json.loads(cmp.encoded(dict(policy=POLICY, prior_short_independent=base['original_independent_u'],
                                       calibration={key: value for key, value in intake['answers'].items()
                                                    if key in {*(f'A{i}' for i in range(21, 26)), *(f'K{i}' for i in range(1, 9))}},
                                       sources={**intake.get('sources', {}), 'batch27': BASE27_SHA, 'public08': PUBLIC08_SHA,
                                                'long22': long_archive.ENTRY_SHA},
                                       counts=counts, charts=charts, independent_score=None, intent=None)))


def _old_answers():
    from scripts.research import subing_original_owner27
    return subing_original_owner27.report()['answers']


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
