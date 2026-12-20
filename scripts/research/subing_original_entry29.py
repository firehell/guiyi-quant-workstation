"""Recompute review 13 entry decisions on the same opened charts as batch 28."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal as D
import json

from app.market_data.aggregation import expected_intraday_ends
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor, PriorAverage
from guiyi_quant.subing_original_entry29 import POLICY, AdjacentAverage, evaluate_entry, review_adjacent_short, review_period29
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from scripts.research import subing_original_entry28 as previous


DT, cmp, batch27 = previous.DT, previous.cmp, previous.batch27
RULE_SHA = '3f53064864941dcd7dc88d809b499c65aa7eae281413d36ff09e58a19513f4ad'
ANSWER26 = '30 分钟管理 ｜默认按照大周期来'
ANSWER27 = '看相邻上级，请备注周期 ｜15分钟可以看30分钟，30看60，60看日线'


def _restore(chart):
    fields = chart['facts']
    market = fields['market']
    numerics = ('height', 'close', 'local_ema', 'previous_local_ema', 'volume', 'previous_volume')
    dates = ('bar_end', 'confirmed_at', 'previous_end', 'previous_confirmed_at')
    local = ShortFacts(**(market | {key: DT(market[key]) for key in dates}
                          | {key: None if market[key] is None else D(market[key]) for key in numerics}
                          | {'trading_day': date.fromisoformat(market['trading_day']),
                             'duration_pair': None if market['duration_pair'] is None else tuple(market['duration_pair'])}))
    points = tuple(PriorAverage(PeriodFact(**(row['bar'] | {key: DT(row['bar'][key])
                              for key in ('bar_end', 'confirmed_at')})), D(row['slope']),
                              None if row['close_minus_average'] is None else D(row['close_minus_average']))
                   for row in fields['prior'])
    return EntryFacts(local, fields['side'], fields['basis'], points)


def _archive30(facts, charts):
    old = batch27.previous
    events = old.archive.load(expected_sha256=old.comparison.ARCHIVE)['events']
    approved = previous._old_answers()
    selected = (*batch27._old_answers(events), *batch27._paper10(events, approved))
    for key, event, *_ in selected:
        market = facts[key].market
        if market.frequency != '30m':
            continue
        source = charts[key]['provenance']['source']
        prefix_sha = cmp.digest(cmp.encoded(event))
        upper = event['higher']['60m']
        if (prefix_sha != source or market.source != event['event_id']
                or market.bar_end != DT(event['context'][-1]['bar_end'])):
            raise ValueError(f'ENTRY29_OLD30_PREFIX:{key}')
        if len(upper) < 2 or any(row['ema21'] is None for row in upper[-2:]):
            continue
        point = previous._prior_from_row(market, upper[-1], upper[-2], '60m')
        yield key, AdjacentAverage(DT(upper[-1]['bar_end']), point), dict(
            kind='OPENED_SAME_CONTRACT_COMPLETED_EVENT_PREFIX', source_sha256=prefix_sha,
            archive_sha256=old.comparison.ARCHIVE, close=upper[-1]['close'], ema21=upper[-1]['ema21'])


def _archive_public30(facts):
    hourly = batch27.hourly
    rank, _, blocks = hourly._inputs()
    cohorts = tuple(hourly.prior._segments(rank))
    rank_days, sessions = batch27._jm_clock()
    for n in range(4, 9):
        key = f'K{n}'
        market = facts[key].market
        if (market.product, market.frequency) != ('jm', '30m'):
            raise ValueError(f'ENTRY29_PUBLIC30_IDENTITY:{key}')
        segment, owned = next((s, d) for s, contract, d in cohorts
                              if contract == market.contract and market.trading_day in d)
        block = blocks[market.contract, '60m']
        expected = tuple(end for day in sorted(sessions)
                         if day <= str(market.trading_day) and rank_days[day] == market.contract
                         for end in expected_intraday_ends(sessions[day], '60m') if end < market.bar_end)
        rows = tuple(bar for bar, _ in hourly.prior._frames(block, owned, segment, hourly.MARKET_SHA, market.bar_end)
                     if bar.known < market.bar_end)
        if len(rows) < 2 or len(expected) < 2 or tuple(row.end for row in rows[-2:]) != expected[-2:]:
            raise ValueError(f'ENTRY29_PUBLIC30_UPPER_ADJACENCY:{key}')
        older, current = rows[-2:]
        if current.previous_end != older.end:
            raise ValueError(f'ENTRY29_PUBLIC30_FACTOR_PREFIX:{key}')
        period = PeriodFact(market.product, market.contract, '60m', current.end, current.known,
                            f'{current.source}:{current.end.isoformat()}', None, 'EMA_SIDE')
        upper = PriorAverage(period, current.average - older.average, current.close - current.average)
        yield key, AdjacentAverage(expected[-1], upper), dict(
            kind='OPENED_COMPLETED_JM60_TAPE_AND_AUTHORITY_CALENDAR', source_sha256=hourly.MARKET_SHA,
            bar_coverage_sha256=block['proof_sha256'], close=current.close, ema21=current.average)


def _adjacent_cases(facts, charts):
    records = {key: (evidence, source) for key, evidence, source in (*_archive30(facts, charts), *_archive_public30(facts))}
    for key, case in facts.items():
        if (case.market.frequency, case.side) != ('60m', 'SHORT'):
            continue
        daily = tuple(point for point in case.prior if point.bar.frequency == '1d')
        if daily:
            point, = daily
            source = charts[key]['provenance']
            records[key] = AdjacentAverage(point.bar.bar_end, point), dict(
                kind='OPENED_STRICT_PRIOR_DAILY_RECOMPUTATION_BATCH28', source_sha256=source.get('source', source.get('market')))
    return records


def _period_examples():
    segment, rows, _, _ = next(batch27.history._jm2605())
    cases, short15 = [], []
    for at, slots in sorted(rows.items()):
        ema = tuple(item[0] for item in slots.values())
        crosses = tuple(item[1] for item in slots.values() if item[1] is not None)
        if len(crosses) < 2:
            continue
        base = ema[0]
        cursor = PriorityCursor(base.fact.product, base.fact.contract, segment)
        state = DecisionState(base.fact.product, base.fact.contract)
        known = max(item.fact.confirmed_at for item in ema)
        options = dict(segment=segment, background=(), endpoint=at, as_of=known,
                       trading_day=base.trading_day, expected_frequency=frozenset(slots), prior_trading_day=None)

        def read(incoming, cursor):
            receipt = EndpointFinalization(base.fact.product, base.fact.contract, segment, at, base.trading_day, known,
                                           f'{segment}:{at.isoformat()}', tuple(map(observation, incoming)))
            return review_period29(cursor, state, incoming=incoming, finalization=receipt, **options)

        evaluated, raw = read((*ema, *crosses), cursor)
        _, duplicate = read((*ema, *crosses), evaluated.finalized.cursor)
        premise = tuple(SequenceFact(replace(item.fact, role='INDEPENDENT_ENTRY',
                                             source_identity=f'GIVEN_QUALIFICATION:{item.fact.source_identity}'),
                                    item.trading_day) for item in crosses)
        _, given = read((*ema, *crosses, *premise), cursor)
        if raw.openings or duplicate.action != 'REPLAY_NO_CHANGE' or duplicate.openings:
            raise ValueError('ENTRY29_RAW_OR_DUPLICATE_PROMOTION')
        cases.append(dict(at=at, crosses=[asdict(item.fact) for item in crosses], raw=asdict(raw),
                          raw_duplicate=asdict(duplicate), given_qualification=asdict(given)))
        if len(crosses) == 2 and {item.fact.side for item in crosses} == {'SHORT'} and {'15m', '30m'} <= slots.keys():
            local, signal, geometry = slots['15m']
            earlier, _, earlier_shape = rows[DT(geometry['previous_end'])]['15m']
            candidates = [data['30m'] for edge, data in sorted(rows.items()) if edge < at and '30m' in data
                          and data['30m'][0].fact.confirmed_at < at]
            (before, _, older_shape), (upper, _, upper_shape) = candidates[-2:]
            if (DT(upper_shape['previous_end']) != before.fact.bar_end
                    or signal.fact.side != 'SHORT' or earlier.fact.confirmed_at >= at):
                raise ValueError('ENTRY29_OPENED15_PREFIX')
            basis = D(str(geometry['ema21']))
            market = ShortFacts(local.fact.product, local.fact.contract, '15m', local.trading_day, at,
                                signal.fact.confirmed_at, earlier.fact.bar_end, earlier.fact.confirmed_at,
                                local.fact.source_identity, earlier.fact.source_identity, D(str(geometry['height'])),
                                geometry['close'], basis, D(str(earlier_shape['ema21'])), 'UNPROVEN',
                                geometry['actual_volume'], geometry['previous_volume'])
            context = PriorAverage(upper.fact, D(str(upper_shape['ema21'])) - D(str(older_shape['ema21'])),
                                   upper_shape['close'] - D(str(upper_shape['ema21'])))
            witness = AdjacentAverage(upper.fact.bar_end, context)
            facts = EntryFacts(market, 'SHORT', 'EMA21')
            verdict = evaluate_entry(facts, (), as_of=market.confirmed_at, adjacent=witness)
            if verdict.action == 'OPEN_SHORT':
                raise ValueError('ENTRY29_OPENED15_GEOMETRY_NOT_INDEPENDENTLY_QUALIFIED')
            short15.append(dict(at=at, slope=market.slope, height=market.height, adjacent=asdict(witness),
                                gate=asdict(review_adjacent_short(facts, witness)), verdict=asdict(verdict)))
    return dict(real_completed_crosses=cases, autonomous_entries=0,
                given_qualification_examples=sum(row['given_qualification']['openings'] for row in cases),
                opened_jm15_short_probes=short15)


def replay():
    from scripts.research import subing_original_owner29

    intake = subing_original_owner29.report()
    if (intake['sources']['13'], intake['answers']['A26'], intake['answers']['A27']) != (RULE_SHA, ANSWER26, ANSWER27):
        raise ValueError('ENTRY29_REVIEW13_SOURCE')
    baseline = previous.replay()
    old_charts = baseline['charts']
    facts = {key: _restore(chart) for key, chart in old_charts.items()}
    anchors = tuple(GeometryAnchor(key, facts[key].market, facts[key].side, row['original_geometry'])
                    for key, row in old_charts.items() if row['original_geometry'] in ('NEAR', 'FAR'))
    adjacent = _adjacent_cases(facts, old_charts)
    counts, charts, differences = Counter(), {}, []
    for key, case in facts.items():
        old = old_charts[key]
        witness, source = adjacent.get(key, (None, None))
        gate = review_adjacent_short(case, witness)
        if case.side == 'SHORT':
            counts[f'short_adjacent:{case.market.frequency}:{gate.status}'] += 1
        evaluations = {}
        for lane, scenarios in old['evaluations'].items():
            qty = None if lane == 'actual' else case.market.previous_volume if lane == 'equal' else D(lane)
            comparison = {}
            for mode, old_finding in scenarios.items():
                finding = evaluate_entry(case, anchors, as_of=case.market.confirmed_at, adjacent=witness,
                                         hypothetical_volume=qty, before_target_day=mode == 'earlier_market_days')
                comparison[mode] = dict(batch28=old_finding, batch29=asdict(finding))
                if finding.action != old_finding['action']:
                    differences.append(dict(case=key, lane=lane, mode=mode, previous=old_finding['action'],
                                            current=finding.action, reason=finding.reason))
                if (answer := old['original_actions'].get(lane)) is not None:
                    grade = 'ABSTAIN' if finding.action == 'WAIT_EVIDENCE' else 'MATCH' if finding.action == answer else 'DIFFERENCE'
                    counts[f'{case.side}:{mode}:{"actual" if lane == "actual" else "hypothetical"}:{grade}'] += 1
            evaluations[lane] = comparison
        charts[key] = dict(facts=old['facts'], prior_geometry=old['original_geometry'], original_actions=old['original_actions'],
                           review12_corrections=old['review12_corrections'], adjacent_gate=asdict(gate),
                           adjacent_witness=asdict(witness) if witness else None, adjacent_source=source,
                           evaluations=evaluations)
    return json.loads(cmp.encoded(dict(policy=POLICY, source_sha256=RULE_SHA, answers={'A26': ANSWER26, 'A27': ANSWER27},
                                       batch28_policy=baseline['policy'], batch28_sha256=cmp.digest(cmp.encoded(baseline)),
                                       counts=counts, charts=charts, differences=differences, periods=_period_examples(),
                                       independent_score=None, intent=None)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
