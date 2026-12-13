"""Recheck the already answered JM 15m cases against a market-only rule."""

from collections import Counter
from dataclasses import asdict, replace
from decimal import Decimal as D
from pathlib import Path
import json

from app.market_data.research_inputs import payload_hash
from guiyi_quant.subing_original_entry34 import POLICY, evaluate_entry
from scripts.research import subing_original_entry28 as entry28
from scripts.research import subing_original_entry33 as entry33
from scripts.research import subing_original_owner28 as owner28


entry24, entry29, entry30, entry31, entry32 = (entry33.entry24, entry33.entry29, entry33.entry30,
                                              entry33.entry31, entry33.entry32)
DT, cmp = entry33.DT, entry33.cmp
OUTPUT = Path('output/subing-original-evidence-34/entry/report.json')
CALIBRATION = 'output/subing-original-evidence-27/entry/report-v2.json'


def _add_volume_proof(facts, archive):
    if archive is None:
        return facts, {}, {}
    market = facts.market
    actual = archive['cells']['actual']
    previous, current = actual['buckets']
    quantities = actual['strict']
    if ((DT(previous['end']), DT(current['end'])) != (market.previous_end, market.bar_end)
            or (D(quantities['previous_volume']), D(quantities['evaluated_volume'])) != (
                market.previous_volume, market.volume)):
        raise ValueError('ENTRY34_CALIBRATION_VOLUME_IDENTITY')
    duration = previous['minutes'], current['minutes'], actual['same_session']
    actions = {}
    for level, cell in archive['cells'].items():
        lane = 'actual' if level == 'actual' else D(cell['strict']['evaluated_volume'])
        label = archive['owner_actions'][level]
        actions[lane] = 'OPEN_LONG' if label == 'OPEN' else label
    return replace(facts, market=replace(market, duration_pair=duration)), actions, archive['session_sources']


def _grade(value, answer, abstention):
    if value == abstention:
        return 'ABSTAIN'
    return 'MATCH' if value == answer else 'DIFFERENCE'


def replay():
    from scripts.research import subing_original_combined31 as combined, subing_original_prefix32 as prefix32

    previous = entry32.replay()
    work = combined.risk.OpeningRangeReplay()
    signals = tuple(combined._inputs(work))
    trained = {item[0].market.bar_end: item for item in entry33._training_inputs(work, signals)}
    all_crosses = entry31.market_cross_history()
    cohort = [(block['contract'], frozenset(block['days']), tuple(point for point in all_crosses
               if point.market.contract == block['contract'] and str(point.market.trading_day) in block['days']))
              for block in entry31.tape.load()['segments']]
    rows = prefix32.study._checked(prefix32.OUTPUT / (prefix32.SHA + '.json'), prefix32.SHA)
    recovered = entry33._join_recovered(work, signals, rows, prefix32.SHA)
    chart, source = entry24._j_charts()['J3']
    march = tuple(entry33._crosses(chart['context'], 'JM2605', source['15m.json']))
    volume_audits = json.loads(cmp.checked(CALIBRATION, entry28.BASE27_SHA))['a19']['charts']
    correction = cmp.checked(f'output/subing-original-owner-review/{owner28.RULE_SHA}.txt', owner28.RULE_SHA).decode()
    a23, = (line.removeprefix('[A23] ') for line in correction.splitlines() if line.startswith('[A23] '))
    cases, counts = {}, Counter()
    for key, row in previous['cases'].items():
        facts = entry29._restore(row)
        prefix = entry33._case_prefix(facts, row, cohort, trained, recovered, march)
        facts, old_actions, sessions = _add_volume_proof(facts, volume_audits.get(key))
        market = facts.market
        if market.trading_day > DT(entry24.OPENED_J['J3'][1]).date():
            raise ValueError('ENTRY34_SCOPE_OUTSIDE_OPENED_CHARTS')
        upper = entry30._adjacent(row['adjacent'])
        evaluations = {}
        for lane, prior in row['evaluations'].items():
            qty = None if lane == 'actual' else market.previous_volume if lane == 'equal' else D(lane)
            geometry, volume, finding = evaluate_entry(facts, prefix, as_of=market.confirmed_at,
                                                        adjacent=upper, hypothetical_volume=qty)
            if finding.intent is not None or finding.counterfactual != (lane != 'actual'):
                raise ValueError('ENTRY34_RESEARCH_INTENT')
            if lane == 'actual' and (answer := row['human_geometry']):
                grade = _grade(geometry.geometry, answer, 'UNPROVEN')
                sign = 'positive' if market.height > 0 else 'negative' if market.height < 0 else 'zero'
                counts[f'geometry:{facts.side}:{sign}:{grade}'] += 1
            original = old_actions.get('actual' if qty is None else qty)
            grade = _grade(finding.action, original, 'WAIT_EVIDENCE') if original else None
            if grade:
                counts[f'old_action:{volume.relation}:{grade}'] += 1
            evaluations[lane] = dict(geometry=asdict(geometry), volume=asdict(volume), decision=asdict(finding),
                                     original_action=original, original_action_grade=grade,
                                     batch32_geometry=prior['relative_geometry']['geometry'])
        if len({row['decision']['action'] for row in evaluations.values()}) != 1:
            raise ValueError('ENTRY34_VOLUME_SCENARIO_CHANGED_A23_ACTION')
        cases[key] = dict(human_geometry=row['human_geometry'], market=asdict(market), side=facts.side,
                          market_source=row['source'], prefix_sha256=prefix.source_sha256 if prefix else None,
                          volume_session_sources=sessions, evaluations=evaluations)
    return json.loads(cmp.encoded(dict(policy=POLICY, input_sha256=payload_hash(previous), a23=a23,
                                       a23_source_sha256=owner28.RULE_SHA, cases=cases, counts=counts,
                                       independent_score=None, intent=None)))


if __name__ == '__main__':
    result = replay()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(json.dumps(result['counts'], ensure_ascii=False, sort_keys=True))
