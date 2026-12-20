"""Strict pre-signal geometry with a longer physical-contract background."""

from collections import Counter, deque
from dataclasses import asdict, replace
from decimal import Decimal as D
import json

from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry33 import LOOKBACK_CROSSES, POLICY, evaluate_background_prefix
from scripts.research import subing_original_entry24 as entry24
from scripts.research import subing_original_entry29 as entry29
from scripts.research import subing_original_entry30 as entry30
from scripts.research import subing_original_entry31 as entry31
from scripts.research import subing_original_entry32 as entry32


DT, cmp = entry30.DT, entry30.cmp


def _training_inputs(work, signals):
    verified = entry32.training_prefixes(work, signals)
    references = deque(maxlen=LOOKBACK_CROSSES)
    for facts, adjacent in signals:
        m = facts.market
        before = verified[m.bar_end]
        yield facts, adjacent, replace(before, crosses=tuple(references)), before
        references.append(MarketCross(m, facts.side))


def _evaluate_training(inputs):
    output = []
    for facts, adjacent, prefix, before in inputs:
        m = facts.market
        evidence, finding = evaluate_background_prefix(facts, prefix, as_of=m.confirmed_at, adjacent=adjacent)
        _, relative = entry32.evaluate_relative_prefix(facts, before, as_of=m.confirmed_at, adjacent=adjacent)
        if finding.intent is not None or finding.counterfactual:
            raise ValueError('ENTRY33_ONLY_ACTUAL_VOLUME_RESEARCH')
        output.append(dict(at=m.bar_end, side=facts.side, action=finding.action,
                           batch32_action=relative.action, geometry=asdict(evidence), fact=asdict(finding)))
    return tuple(output)


def training_signals(work, signals):
    """Evaluate the supplied 71 audited intersections once, without any account side effects."""
    return _evaluate_training(_training_inputs(work, tuple(signals)))


def _crosses(rows, contract, source):
    for before, current in zip(rows, rows[1:]):
        if None in (before['dif'], before['dea'], current['dif'], current['dea']):
            continue
        point = cross_point((before['dif'], before['dea']), current['dif'], current['dea'])
        if point.cross in ('GOLDEN', 'DEATH'):
            yield MarketCross(entry32._cross_market(contract, before, current, point, source),
                              'LONG' if point.cross == 'GOLDEN' else 'SHORT')


def _restore_references(row):
    return tuple(MarketCross(entry29._restore({'facts': {'market': point['market'], 'side': point['side'],
                                                        'basis': 'EMA21', 'prior': []}}).market, point['side'])
                 for point in row['evaluations']['actual']['relative_geometry']['references'])


def _case_prefix(local, row, cohort, trained, recovered, march):
    from guiyi_quant.subing_original_entry32 import CrossPrefix

    market, source = local.market, row['source']
    if source is None:
        return None
    if source == 'OPENED_JM2605_43_DAY_COMPLETED_PREFIX':
        trained_local, _, prefix, _ = trained[market.bar_end]
        tm = trained_local.market
        if (tm.contract, tm.bar_end, tm.previous_end, tm.height, trained_local.side) != (
                market.contract, market.bar_end, market.previous_end, market.height, local.side):
            raise ValueError('ENTRY33_TRAINING_CASE_DRIFT')
        return prefix
    prefix_sha = row['prefix_sha256']
    if source == 'FIVE21_OPENED_PHYSICAL_COHORT':
        matches = [rows for owner, days, rows in cohort if market.contract == owner and str(market.trading_day) in days]
        history, = matches
    elif source == 'VERIFIED_ORIGINAL_15M_PREFIX':
        history, archive_join_sha = recovered
        prefix_sha = payload_hash((prefix_sha, archive_join_sha))
    elif source == 'OPENED_J3_VISIBLE_MARCH_CONTEXT':
        history = march
    else:
        # The already proved pair can be reused for comparison. It does not
        # attest the twenty-cross history required by this hypothesis.
        history = _restore_references(row)
    crosses = tuple(point for point in history if point.market.bar_end <= market.previous_end)
    old_references = _restore_references(row)

    def identity(point):
        bar = point.market
        return bar.contract, bar.bar_end, bar.height, bar.close, point.side

    if tuple(map(identity, crosses[-2:])) != tuple(map(identity, old_references)):
        raise ValueError('ENTRY33_BACKGROUND_PREDECESSOR_DRIFT')
    return CrossPrefix(market.product, market.contract, market.frequency, market.previous_end,
                       prefix_sha, crosses[-LOOKBACK_CROSSES:])


def _join_recovered(work, signals, rows, source):
    _, clocks, _, frames, sources = work.data
    final_day = max(clocks)
    expected = tuple(clocks[final_day]['15m'].management_ends)
    overlap = tuple((DT(bar['bar_end']), bar) for bar in rows if DT(bar['bar_end']) in frames['15m'])
    factors = ('open', 'high', 'low', 'close', 'volume', 'dif', 'dea')
    if (not expected or tuple(at for at, _ in overlap) != expected or any(
            str(row['trading_day']) != str(final_day)
            or any(D(str(row[key])) != D(str(frames['15m'][at][key])) for key in factors)
            for at, row in overlap)):
        raise ValueError('ENTRY33_RECOVERED_ARCHIVE_SEAM_DRIFT')
    last = expected[-1]
    combined = tuple(MarketCross(facts.market, facts.side) for facts, _ in signals)
    combined += tuple(point for point in _crosses(rows, 'JM2605', source) if point.market.bar_end > last)
    digest = payload_hash((sources['15m.json'], source, tuple((at, bar) for at, bar in overlap)))
    return combined, digest


def replay(*, work=None, signals=None, prior_report=None):
    from scripts.research import subing_original_combined31 as combined, subing_original_prefix32 as prefix32

    previous = entry32.replay() if prior_report is None else prior_report
    if work is None:
        work = combined.risk.OpeningRangeReplay()
    signals = tuple(combined._inputs(work) if signals is None else signals)
    training = tuple(_training_inputs(work, signals))
    by_time = {datum[0].market.bar_end: datum for datum in training}
    training_rows = _evaluate_training(training)
    all_crosses = entry31.market_cross_history()
    cohort = [(block['contract'], frozenset(block['days']), tuple(point for point in all_crosses
               if point.market.contract == block['contract'] and str(point.market.trading_day) in block['days']))
              for block in entry31.tape.load()['segments']]
    recovered_rows = prefix32.study._checked(prefix32.OUTPUT / (prefix32.SHA + '.json'), prefix32.SHA)
    recovered = _join_recovered(work, signals, recovered_rows, prefix32.SHA)
    chart, source = entry24._j_charts()['J3']
    march = tuple(_crosses(chart['context'], 'JM2605', source['15m.json']))
    cases, counts = {}, Counter()
    for key, row in previous['cases'].items():
        local = entry29._restore(row)
        market = local.market
        prefix = _case_prefix(local, row, cohort, by_time, recovered, march)
        witness = entry30._adjacent(row['adjacent'])
        evaluations = {}
        for lane, older in row['evaluations'].items():
            volume = None if lane == 'actual' else market.previous_volume if lane == 'equal' else D(lane)
            evidence, result = evaluate_background_prefix(local, prefix, as_of=market.confirmed_at, adjacent=witness,
                                                          hypothetical_volume=volume)
            if result.intent is not None or (lane == 'actual' and result.counterfactual):
                raise ValueError('ENTRY33_OFFLINE_ACTION')
            if lane == 'actual' and (answer := row['human_geometry']) is not None:
                previous_geometry = older['relative_geometry']['geometry']
                grade = 'ABSTAIN' if evidence.geometry == 'UNPROVEN' else 'MATCH' if answer == evidence.geometry else 'DIFFERENCE'
                counts[f'{local.side}:{grade}'] += 1
                counts[f'geometry_transition:{previous_geometry}:{evidence.geometry}'] += 1
            evaluations[lane] = dict(background_geometry=asdict(evidence), result=asdict(result),
                                     batch32=older, actual_volume=lane == 'actual')
        cases[key] = dict(human_geometry=row['human_geometry'], market_source=row['source'],
                          prefix_sha256=prefix.source_sha256 if prefix else None, evaluations=evaluations)
    return json.loads(cmp.encoded(dict(policy=POLICY, prior_policy=previous['policy'],
                                       prior_report_sha256=payload_hash(previous), training_count=len(training_rows),
                                       training_counts=Counter(row['action'] for row in training_rows),
                                       training_signals=training_rows, counts=counts, cases=cases,
                                       independent_score=None, intent=None)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
