"""Replay review 06/07 entry screens on already opened JM2605 material."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant import subing_original_entry22 as rules
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from scripts.research.subing_original_batch6 import publish
from scripts.research import subing_original_blind_score18 as score04
from scripts.research import subing_original_calibration18 as review07
from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_entry22_inputs as first04_inputs
from scripts.research import subing_original_entry_study as study
from scripts.research import subing_original_owner18 as owner


PRODUCT, CONTRACT, SEGMENT = 'jm', 'JM2605', 'JM2605_OPENED_REVIEW_22'
PERIODS = ('15m', '30m', '60m', '1d')


def _archive():
    approved = {key: (value, receipt) for key, (value, receipt) in owner._archive().items()
                if key in ('A16', 'A17', 'A18') or key.startswith('J')}
    if not {'A16', 'A17', 'A18'} <= approved.keys() or any(receipt.digest != rules.ANSWER_SHA256 for _, receipt in approved.values()):
        raise ValueError('ENTRY22_OWNER_RECEIPT_UNVERIFIED')
    return {key: value for key, (value, _) in approved.items()}, max(receipt.recorded_at for _, receipt in approved.values())


def _clarification():
    path = review07.frozen.ROOT / 'output/subing-original-owner-review' / f'{rules.CLARIFICATION_SHA256}.txt'
    raw = review07.frozen.read(path, rules.CLARIFICATION_SHA256).decode()
    line = next((line for line in raw.splitlines() if line.startswith('4. ')), '')
    if line != '4. 均线斜率相反，我当时判断有问题，按最新的来':
        raise ValueError('ENTRY22_A16_CLARIFICATION_MISMATCH')
    return {'sha256': rules.CLARIFICATION_SHA256, 'answer': line[3:]}


def _first04():
    page = owner.first
    check, window = page.check, page.window
    receipt = json.loads(score04._pinned(page.PUBLIC / '01.json', score04.RECEIPT04))
    at = datetime.fromisoformat(receipt['cutoff'])
    local = at.astimezone(window.blind.TZ)
    if local.strftime('%Y-%m-%d %H:%M') != '2026-04-14 09:15' or receipt['seal_sha256'] != check.BLIND_FIRST:
        raise ValueError('ENTRY22_04_FIRST_POINT_BOUNDARY')
    record = json.loads(score04._pinned(window.OUTPUT / 'blind' / f'{local.date()}.json', check.BLIND_FIRST))
    case = record['input']
    if (record['sealed_at'] != receipt['sealed_at'] or case['status'] != window.seal.HAS_CASE
            or case['cutoff'] != receipt['cutoff'] or case['context'][-1]['bar_end'] != case['cutoff']
            or case['day_scan'][-1] != case['cutoff'] or case['frequency'] != '15m'
            or case['contract'] != CONTRACT or record['input_sha256'] != window.seal.digest(window.seal.encoded(case))
            or any(datetime.fromisoformat(row['bar_end']) > at for row in case['context'])
            or any(datetime.fromisoformat(row['bar_end']) >= at for row in case['daily_context'])):
        raise ValueError('ENTRY22_04_FIRST_POINT_INPUT')
    source = case['provenance']
    facts = study._to_market(case, {'15m.json': source['m15_prefix_source_sha256'],
                                    '1d.json': source['daily_prefix_source_sha256']})
    upper, proof = first04_inputs.load()
    if proof['rank1_sha256'] != source['rank1_hash'] or proof['exclusive_upper_bound'] != at:
        raise ValueError('ENTRY22_04_UPPER_LANE_IDENTITY')
    decisions = _checks(facts, upper, {'actual': facts.actual_volume, '100': facts.previous_volume})
    return {'sealed_market_sha256': check.BLIND_FIRST, 'market_cutoff': at, 'facts': asdict(facts),
            'market_only': decisions,
            'upper_input_status': 'SEPARATE_READ_ONLY_MDS_DIAGNOSTIC_AFTER_ANSWER', 'upper_market_proof': proof,
            'a16_opposed_slopes': 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_OPPOSE' in decisions['actual']['reasons'],
            'affects_original_score': False}


def _fact(stream, day, at, role, side):
    return SequenceFact(PeriodFact(PRODUCT, CONTRACT, stream.frequency, at, at,
                                   f'{stream.source}:{stream.frequency}:{at.isoformat()}', side, role), day)


def _ema(stream, row):
    close, ema = D(row['close']), D(str(row['ema']))
    return _fact(stream, date.fromisoformat(row['trading_day']), clock.c.end(row), 'EMA_SIDE',
                 'LONG' if close > ema else 'SHORT' if close < ema else None)


def _ema_detail(stream):
    pre, row = tuple(stream.bars)[-2:]
    ema = D(str(row['ema']))
    return {'fact': asdict(_ema(stream, row).fact), 'close': D(row['close']), 'ema21': ema,
            'ema21_change': ema - D(str(pre['ema']))}


def _upper_slope(stream, source):
    pre, row = tuple(stream.bars)[-2:]
    previous_at = clock.c.end(pre)
    identity = f'{source}:{stream.frequency}:{previous_at.isoformat()}'
    return rules.UpperSlope22(_ema(stream, row).fact, previous_at, previous_at, identity,
                              D(str(row['ema'])), D(str(pre['ema'])))


def _cross(stream, old, row, day, at):
    cross = cross_point((old['dif'], old['dea']), row['dif'], row['dea'])
    if cross.cross in ('GOLDEN', 'DEATH'):
        return _fact(stream, day, at, 'MACD_CROSS', 'LONG' if cross.cross == 'GOLDEN' else 'SHORT')
    return None


def _period_replay(at, day, current, crosses, sample_sha, state=None, long_background=None):
    batch = current + crosses
    inventory = tuple(map(observation, batch))
    receipt = EndpointFinalization(PRODUCT, CONTRACT, SEGMENT, at, day, at,
                                   sha256(review07.frozen.encoded((sample_sha, tuple(map(asdict, inventory))))).hexdigest(),
                                   inventory)
    state = DecisionState(PRODUCT, CONTRACT) if state is None else state
    decision = rules.review_period22(PriorityCursor(PRODUCT, CONTRACT, SEGMENT), state, incoming=batch, background=(),
                                     segment=SEGMENT, expected_frequency=frozenset(f.fact.frequency for f in current),
                                     endpoint=at, as_of=at, trading_day=day, prior_trading_day=None, finalization=receipt,
                                     long_background=long_background)
    return dict(status=decision.status, reasons=decision.reasons, quantity=decision.quantity,
                managing_frequency=decision.managing_frequency, raw_relation=decision.raw_relation,
                independently_qualified=decision.independent_relation, intent=decision.intent)


def _sample(sample, cutoffs):
    _, rows, since, _, hashes, tape, days = clock.data(sample)
    warm, events = clock.frames(rows, since, tape, days)
    streams = {period: clock.Series(period) for period in PERIODS}
    for freq, stream in streams.items():
        for row in warm[freq]:
            stream.step(row)
    found, counts, overlap, reverse = {}, Counter(), [], []
    for stamp, day_raw, _, released in events:
        if not released:
            continue
        at, day = datetime.fromisoformat(stamp), date.fromisoformat(day_raw)
        previous = {freq: stream.bars[-1] for freq, stream in streams.items()}
        if at in cutoffs:
            uppers = tuple(_upper_slope(streams[freq], hashes[f'{freq}.json']) for freq in ('30m', '60m'))
            prior_details = {freq: _ema_detail(streams[freq]) for freq in ('30m', '60m')}
            daily = tuple(streams['1d'].bars)
        current, crosses = [], []
        for freq, row in released.items():
            stream = streams[freq]
            stream.step(row)
            item = stream.bars[-1]
            current.append(_ema(stream, item))
            cross = _cross(stream, previous[freq], item, day, at)
            if cross is not None:
                crosses.append(cross)
        current, crosses = tuple(current), tuple(crosses)
        if at in cutoffs:
            local = tuple(streams['15m'].bars)
            if clock.c.end(local[-1]) != at or not clock.c.golden(*local[-2:]):
                raise ValueError('ENTRY22_LOCAL_SELECTION_DRIFT')
            chart = {'context': list(local), 'daily_context': list(daily), 'cutoff': local[-1]['bar_end']}
            facts = clock.c._to_market(chart, {'15m.json': streams['15m'].source, '1d.json': streams['1d'].source})
            upper_detail = {'strict_prior': prior_details, 'co_completed_excluded': {
                freq: _ema_detail(streams[freq]) for freq in ('30m', '60m') if freq in released}}
            found[at] = (facts, uppers, sha256(review07.frozen.encoded(chart)).hexdigest(), upper_detail)
        counts['completed_endpoints'] += 1
        frequencies = {item.fact.frequency for item in current}
        counts['four_completed_periods'] += int(set(PERIODS) == frequencies)
        if len(crosses) > 1:
            outcome = _period_replay(at, day, current, crosses, hashes)
            counts[outcome['raw_relation']] += 1
            counts['four_same_side_raw_crosses'] += int(len(crosses) == 4 and outcome['raw_relation'] == 'SAME_SIDE')
            overlap.append({'at': at, 'trading_day': day, 'crosses': tuple(asdict(item.fact) for item in crosses),
                            'result_flat_without_independent_qualification': outcome})
        if any(item.fact.frequency == '1d' and item.fact.side == 'SHORT' for item in crosses):
            before = clock.c.end(previous['1d'])
            position = DecisionState(PRODUCT, CONTRACT, as_of=before, quantity=4,
                                     period=HoldingPeriod('1d', '1d', before),
                                     exit_state=ExitState('ENTRY22_GIVEN_POSITION', PRODUCT, CONTRACT, 'LONG', '1d', before))
            direction = PeriodFact(PRODUCT, CONTRACT, '1d', before, before, 'ENTRY22_GIVEN_LONG_DIRECTION',
                                   'LONG', 'REVIEWED_DIRECTION')
            reverse.append({'at': at, 'input': 'ACTUAL_COMPLETED_CROSS_WITH_CONDITIONAL_STATE',
                            'flat_without_direction_premise': _period_replay(at, day, current, crosses, hashes),
                            'flat_with_given_long_direction': _period_replay(at, day, current, crosses, hashes,
                                                                              long_background=direction),
                            'given_four_lot_daily_long': _period_replay(at, day, current, crosses, hashes, position)})
    return found, {'market_sha256': hashes, 'counts': counts, 'raw_overlap': overlap, 'daily_reverse_replay': reverse}


def _checks(facts, upper, quantities):
    expected = tuple((point.bar.frequency, point.bar.bar_end) for point in upper)
    return {level: asdict(rules.screen_jm_long(facts, as_of=facts.cross.confirmed_at, upper=upper, expected_prior=expected,
                                              hypothetical_volume=None if level == 'actual' else D(qty)))
            for level, qty in quantities.items()}


def replay():
    notes, received_at = _archive()
    clarified = _clarification()
    probe = review07._load()
    _, questions = review07._questions(probe)
    labels = review07._compare({name: value for name, value in notes.items() if name.startswith('J')})
    j = {key: item for key, _, item in review07._rows(probe)}
    legacy = probe['cases']
    required = {review07._dt(record['facts']['cross']['bar_end']) for record in j.values()}
    required.add(review07._dt(legacy['A9']['factors']['cross']['bar_end']))
    cutoffs = required | {review07._dt(item['factors']['cross']['bar_end']) for item in legacy.values()}
    resolved, periods = {}, {}
    for name in ('training', 'development'):
        found, periods[name] = _sample(name, cutoffs)
        if found.keys() & resolved.keys():
            raise ValueError('ENTRY22_TRAINING_DEVELOPMENT_OVERLAP')
        resolved.update(found)
    if not required <= resolved.keys():
        raise ValueError('ENTRY22_MISSING_OPENED_CHART')
    rows = {}
    for name, item in j.items():
        at = review07._dt(item['facts']['cross']['bar_end'])
        facts, upper, digest, upper_detail = resolved[at]
        review07._same(asdict(facts), item['facts'])
        if digest != item['prefix_sha256']:
            raise ValueError('ENTRY22_QUESTION_PREFIX_CHANGED')
        cells = {level: name_ for name_, (level, record) in questions.items() if record is item and level != 'note'}
        # The authenticated labels remain an output column. The market screens never receive them.
        rows[name] = {'facts': asdict(facts), 'upper': upper_detail, 'prefix_sha256': digest,
                      'market_only': _checks(facts, upper, review07._lots(item['facts'])),
                      'owner_review': {level: labels['comparisons'][key]['owner'] for level, key in cells.items()
                                       if key in labels['comparisons']},
                      'owner_note': labels['notes'].get(f'{name}-备注')}
    opened_cases = study.training_cases()
    conflicts = []
    for name, old in legacy.items():
        at = review07._dt(old['factors']['cross']['bar_end'])
        case = opened_cases[name]
        facts, upper, digest, upper_detail = resolved.get(at, (case.factors, (), None, None))
        review07._same(asdict(case.factors), old['factors'])
        if (facts.cross.contract, facts.cross.bar_end, facts.cross.height_points, facts.actual_volume,
                facts.previous_volume, facts.local_ema21_change) != (
                case.factors.cross.contract, case.factors.cross.bar_end, case.factors.cross.height_points,
                case.factors.actual_volume, case.factors.previous_volume, case.factors.local_ema21_change):
            raise ValueError(f'ENTRY22_MISMATCH_BETWEEN_OPENED_PREFIXES:{name}')
        quantities = review07._lots(old['factors'])
        for action in case.actions:
            quantity = review07._quantity(action.evaluated_volume)
            key = next((level for level, amount in quantities.items() if level != 'actual' and amount == quantity),
                       f'chart_counterfactual_{quantity}') if action.counterfactual else 'actual'
            quantities[key] = quantity
        results = _checks(facts, upper, quantities)
        for action in case.actions:
            match = next(value for value in results.values() if (value['evaluated_volume'], value['counterfactual'])
                         == (action.evaluated_volume, action.counterfactual))
            if match['status'] == 'DO_NOT_OPEN' and action.action == 'OPEN':
                conflicts.append({'chart': name, 'quantity': action.evaluated_volume, 'counterfactual': action.counterfactual,
                                  'historical_owner': action.action, 'new_screen': match['status'], 'reasons': match['reasons']})
        rows[name] = {'facts': asdict(facts), 'upper': upper_detail, 'prefix_sha256': digest,
                      'historical_review_source': case.review_identity,
                      'market_only': results, 'historical_owner_actions': old['actions'],
                      'historical_near_zero': old['near_zero']}
    return json.loads(review07.frozen.encoded({
        'mode': 'POST_ANSWER_OPENED_CALIBRATION_REPLAY', 'policy': rules.POLICY, 'answer_sha256': rules.ANSWER_SHA256,
        'answer_at': received_at, 'rules': {k: notes[k] for k in ('A16', 'A17', 'A18')}, 'clarification': clarified,
        'review07_prior_predictions': labels, 'charts': rows, 'period_scope': periods,
        'historical_open_conflicts': conflicts, 'first04_post_answer_diagnostic': _first04(),
        'code_sha256': {str(path.relative_to(review07.frozen.ROOT)): sha256(path.read_bytes()).hexdigest()
                        for path in (Path(__file__).resolve(), Path(rules.__file__).resolve(),
                                     Path(first04_inputs.__file__).resolve())},
        'score': None, 'intent': None,
    }))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--seal', action='store_true')
    args = parser.parse_args()
    raw = (json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode()
    if args.seal:
        path = first04_inputs.OUTPUT / 'report.json'
        if not path.exists():
            publish(path, raw)
        if path.read_bytes() != raw:
            raise ValueError('ENTRY22_REPORT_ARCHIVE_DRIFT')
        print(sha256(raw).hexdigest())
    else:
        print(raw.decode(), end='')
