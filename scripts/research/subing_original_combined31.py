"""Offline joined decisions. Keep blind receipts, human calibration and unlabeled probes separate."""
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict, replace
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original_entry31 import evaluate_prefix
from guiyi_quant.subing_original_risk31 import qualify_entry
from scripts.research import subing_original_entry30 as facts
from scripts.research import subing_original_entry31 as entry
from scripts.research import subing_original_owner31 as owner
from scripts.research import subing_original_risk31 as risk


def _schedule(clocks, frames, frequency):
    expected = tuple(t for day in sorted(clocks) for t in clocks[day][frequency].management_ends)
    if tuple(sorted(frames[frequency])) != expected:
        raise ValueError('COMBINED31_SESSION_ENDPOINTS')
    return expected


def _inputs(work):
    """Use session endpoints for selection and the archived confirmation clock for visibility."""
    _, raw, since, _, hashes, _, _ = facts.jm2605.data('training')
    yield from _market_inputs(work, raw, since, hashes)


def _market_inputs(work, raw, since, hashes):
    _, clocks, warm, frames, sources = work.data
    if hashes != sources:
        raise ValueError('COMBINED31_TAPE_IDENTITY')
    ends, rows, known = {}, {}, {}
    for freq in ('15m', '30m', '60m'):
        calendar = _schedule(clocks, frames, freq)
        prior = [r for r in raw[freq] if r['trading_day'] < str(since)][-2:]
        before = tuple(facts.DT(r['bar_end']) for r in prior)
        bars = warm[freq][-2:]
        if (len(before) != 2 or not before[0] < before[1] < calendar[0]
                or before != tuple(b.bar_end for b in bars)
                or any(not b.completed or not b.coverage_ok or b.contract != 'JM2605'
                       or b.frequency != freq or b.confirmed_at < b.bar_end for b in bars)):
            raise ValueError('COMBINED31_WARM_UP')
        ends[freq] = before + calendar
        rows[freq] = dict(zip(before, prior, strict=True)) | frames[freq]
        known[freq] = {b.bar_end: b.confirmed_at for b in bars} | {
            at: work.index[at].received_at + risk.TICK for at in calendar}
        if any(not at <= known[freq][at] < nxt for at, nxt in zip(ends[freq], ends[freq][1:])):
            raise ValueError('COMBINED31_CONFIRMATION')
    last = (warm['15m'][-1].dif, warm['15m'][-1].dea)
    for i, at in enumerate(ends['15m'][2:], start=2):
        current = rows['15m'][at]
        point = facts.cross_point(last, current['dif'], current['dea'])
        last = (current['dif'], current['dea'])
        if point.cross not in ('GOLDEN', 'DEATH'):
            continue
        prev = ends['15m'][i - 1]
        market = facts._local('JM2605', at, rows['15m'][prev], current, sources['15m.json'], point.height)
        market = replace(market, confirmed_at=known['15m'][at], previous_confirmed_at=known['15m'][prev])
        bar = work.index[at].execution.bar
        if (bar.close, bar.trading_day) != (market.close, market.trading_day) or market.confirmed_at < at:
            raise ValueError('COMBINED31_PHYSICAL_MARK')
        periods = []
        for freq in ('30m', '60m'):
            j = bisect_left(ends[freq], at)
            older, expected = ends[freq][j-2:j]
            upper = facts._upper(market, freq, rows[freq][older], rows[freq][expected], sources[freq + '.json'])
            if upper.bar.bar_end != expected or known[freq][expected] >= at:
                raise ValueError('COMBINED31_UPPER_CLOCK')
            upper = replace(upper, bar=replace(upper.bar, confirmed_at=known[freq][expected]))
            periods.append(upper)
            if freq == '30m':
                adjacent = facts.AdjacentAverage(expected, upper)
        side = 'LONG' if point.cross == 'GOLDEN' else 'SHORT'
        yield facts.EntryFacts(market, side, 'EMA21', tuple(periods)), adjacent


def joined_signals():
    """Compare hypotheses on actual volumes. Never submit a decision or simulate a fill here."""
    work = risk.OpeningRangeReplay()
    history = entry.market_cross_history()
    signals = []
    for local, adjacent in _inputs(work):
        m = local.market
        at = m.bar_end
        now = work.index[at].received_at + risk.TICK
        prior = tuple(x for x in history if x.market.trading_day < m.trading_day and x.market.confirmed_at < at)
        shape, finding = evaluate_prefix(local, prior, as_of=now, adjacent=adjacent)
        if ((shape, finding) != evaluate_prefix(local, history, as_of=now, adjacent=adjacent)
                or shape.through is not None and shape.through >= at
                or any(p.bar.confirmed_at >= at for p in local.prior)
                or finding.intent is not None or finding.counterfactual):
            raise ValueError('COMBINED31_PREFIX')
        ranged = work.review(at, side=local.side, frequency=m.frequency)
        current = work.review(at, side=local.side, frequency=m.frequency, historical=False)
        if ranged.witnesses or any(a.trading_day == m.trading_day and a.identity in current.witnesses
                                   for a in work.anchors):
            raise ValueError('COMBINED31_REVIEW_LEAK')
        signals.append(dict(at=at, day=m.trading_day, side=local.side, height=m.height,
                            upper={p.bar.frequency: p.bar.bar_end for p in local.prior},
                            prefix=asdict(shape), signal=asdict(finding), range_at_time=asdict(ranged),
                            point_in_time=qualify_entry(finding.action, ranged), other_days=asdict(current),
                            calibrated_comparison=qualify_entry(finding.action, current)))
    if len(signals) != 71 or len({r['at'] for r in signals}) != len(signals):
        raise ValueError('COMBINED31_CROSS_COVERAGE')
    return _wire(dict(physical='JM2605', days=len(work.openings), crosses=len(signals),
                      sides=Counter(r['side'] for r in signals),
                      base=Counter(r['signal']['action'] for r in signals),
                      at_time=Counter(r['point_in_time'] for r in signals),
                      compared=Counter(r['calibrated_comparison'] for r in signals),
                      input_sha256=payload_hash(work.data[-1]), signals=signals, prefix_policy=entry.PREFIX_POLICY,
                      history_sha256=entry.cmp.digest(entry.cmp.encoded(tuple(map(asdict, history)))),
                      study_only=True, independent_score=None, intent=None))


def replay():
    from scripts.research import subing_original_holding31 as holding

    intake = owner.report()
    blind = owner.reviewed_path()
    if owner.page.build() != owner.page.PAGE.read_bytes() or intake['pending']:
        raise ValueError('COMBINED31_ROUTINE_INTAKE')
    a, b, c = entry.replay(), holding.replay(), risk.replay()
    if ({a['source_sha256'], b['owner_sha256'], c['answer_sha256']} != {owner.RULE_SHA}
            or any(group['independent_score'] is not None for group in (a, b, c))
            or a['intent'] is not None or b['autonomous_entries'] or not c['research_only']):
        raise ValueError('COMBINED31_AUTHORITY')
    joint = joined_signals()
    if (joint['input_sha256'] != payload_hash(c['sources']) or joint['history_sha256'] != a['history_sha256']
            or joint['prefix_policy'] != a['prefix_policy']):
        raise ValueError('COMBINED31_MARKET')
    by_time = {item['at']: item for item in c['observations'] if item['frequency'] == '15m'}
    if (len(by_time) != joint['crosses'] or any(
            (row['side'], row['range_at_time'], row['other_days']) !=
            (by_time[row['at']]['side'], by_time[row['at']]['historical'], by_time[row['at']]['current'])
            for row in joint['signals'])):
        raise ValueError('COMBINED31_SIGNAL_CLOCK')
    first = b['first_answered_position']
    if (first['historical']['independent_chain'] or not first['counterfactual']['given_opening']
            or first['counterfactual']['terminal_quantity'] or first['counterfactual']['fills'][-1]['quantity'] != 3):
        raise ValueError('COMBINED31_B19')
    return dict(answers=list(intake['answers']), blind=blind, scope='OFFLINE_ORIGINAL_REVIEW15',
                calibration_charts=len(a['cases']), history=a['history_count'],
                market_only=a['label_comparison_counts'], reviewed_context=a['context_long_counts'],
                opening_observations=len(c['observations']), days=c['audited_days'],
                p18=[x['fitted_only']['reason'] for x in c['examples']],
                first_case_clear=first['counterfactual']['fills'][-1]['fill_at'],
                combined={k: v for k, v in joint.items() if k != 'signals'}, intent=None)


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
