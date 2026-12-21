"""Run the label-free causal natural-break audit on previously answered charts."""

from collections import Counter
from dataclasses import asdict, replace
from decimal import Decimal as D
from pathlib import Path
import json

from app.market_data.aggregation import expected_intraday_ends
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, PriorAverage
from guiyi_quant.subing_original_entry29 import AdjacentAverage
from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry36 import Geometry, finding
from guiyi_quant.subing_original_entry37 import POLICY, Finding, evaluate
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_original_entry28 as witnesses
from scripts.research import subing_original_entry32 as old
from scripts.research import subing_original_entry36 as listing
from scripts.research import subing_original_short_comparison as fold
from scripts.research import subing_original_short_inputs as archive
from scripts.research import subing_original_short22 as hourly


DT, cmp = old.DT, old.cmp
OUTPUT = Path('output/subing-original-evidence-37/entry/report.json')
SCORED_VOLATILITY = 'output/subing-original-evidence-36/entry/report.json'
ENTRY36_SHA = 'f04594f9a2ef794bb107ebda8b6da1d667178d0af632f0e7294b8e3d1706aefe'


def _grade(answer, value):
    if answer is None:
        return None
    return 'ABSTAIN' if value in ('UNPROVEN', 'WAIT_EVIDENCE') else 'MATCH' if value == answer else 'DIFFERENCE'


def _physical_turn(previous, current, height):
    source = f'{current.source}:{current.end.isoformat()}'
    old_source = f'{previous.source}:{previous.end.isoformat()}'
    return ShortFacts(current.product, current.contract, current.frequency, current.trading_day,
                      current.end, current.known, previous.end, previous.known, source, old_source, D(str(height)),
                      current.close, current.average, previous.average, 'UNPROVEN', current.volume, previous.volume)


def _same_target(expected, observed):
    fields = ('product', 'contract', 'frequency', 'trading_day', 'bar_end', 'previous_end', 'height', 'close',
              'volume', 'previous_volume')
    return all(getattr(expected, key) == getattr(observed, key) for key in fields)


def _jm_transfer(market, blocks, ranks, rank_by_day, calendar):
    block = blocks.get((market.contract, market.frequency))
    if block is None or block['status'] != 'COMPLETE':
        return None, (), None, None
    segment, owned = next((s, d) for s, contract, d in hourly.prior._segments(ranks)
                          if contract == market.contract and market.trading_day in d)
    rows = tuple(bar for bar, _ in hourly.prior._frames(block, owned, segment, block['rows_sha256'], market.bar_end))
    turns = []
    for previous, current in zip(rows, rows[1:]):
        if None in (previous.dif, previous.dea, current.dif, current.dea):
            continue
        cross = cross_point((previous.dif, previous.dea), current.dif, current.dea)
        if cross.cross == 'DEATH':
            turns.append(MarketCross(_physical_turn(previous, current, cross.height), 'SHORT'))
    target = turns[-1].market if turns and turns[-1].market.bar_end == market.bar_end else None
    upper_frequency = '60m' if market.frequency == '30m' else '1d'
    upper_block = blocks[market.contract, upper_frequency]
    upper = [row for row, _ in hourly.prior._frames(upper_block, owned, segment, upper_block['rows_sha256'], market.bar_end)
             if row.known < market.bar_end]
    day = market.trading_day
    expected = []
    for trade_day in sorted(d for d in calendar if d <= str(day) and d in rank_by_day):
        if rank_by_day[trade_day] == market.contract:
            ends = (calendar[trade_day][-1].end,) if upper_frequency == '1d' else (
                expected_intraday_ends(calendar[trade_day], upper_frequency))
            expected.extend(end for end in ends if end < market.bar_end)
    adjacent = None
    if len(upper) >= 2 and len(expected) >= 2:
        previous, current = upper[-2:]
        if (tuple(row.end for row in upper[-2:]) == tuple(expected[-2:]) and current.previous_end == previous.end
                and previous.average is not None and current.average is not None):
            bar = PeriodFact('jm', market.contract, upper_frequency, current.end, current.known,
                             f'{current.source}:{current.end.isoformat()}', None, 'EMA_SIDE')
            adjacent = AdjacentAverage(current.end, PriorAverage(bar, current.average - previous.average,
                                                                 current.close - current.average))
    return target, tuple(turns), adjacent, block['rows_sha256']


class TransferInputs:
    def __init__(self):
        self.ranks, _, self.blocks = hourly._inputs()
        self.rank_by_day, self.calendar = witnesses.batch27._jm_clock()
        doc = archive.load(expected_sha256=fold.ARCHIVE)
        if doc['shortfalls'] or doc['training_sha256'] != fold.TRAIN:
            raise ValueError('ENTRY37_TRANSFER_FOLD_IDENTITY')
        self.sa = tuple(row for row in doc['events'].values()
                        if (row['product'], row['frequency'], row['side']) == ('sa', '30m', 'SHORT'))

    def jm(self, market):
        # Calendar lookup is by day string, rank ownership by date in the
        # archive itself. Keep both exact identities in the transfer path.
        block = self.blocks.get((market.contract, market.frequency))
        if block is None:
            return None, (), None, None
        return _jm_transfer(market, self.blocks, self.ranks, self.rank_by_day, self.calendar)

    def soda(self, market):
        local = tuple(row for row in self.sa if row['contract'] == market.contract
                      and DT(row['observed_at']) <= market.bar_end)
        event = next((row for row in local if DT(row['observed_at']) == market.bar_end), None)
        if event is None:
            return None, (), None, None
        turns = []
        for row in local:
            if row['segment_id'] != event['segment_id']:
                continue
            obs = fold.observation(row)
            prev = row['context'][-2]
            turn = ShortFacts('sa', market.contract, '30m', obs.trading_day, obs.bar_end, obs.confirmed_at,
                              obs.previous_bar_end, obs.previous_confirmed_at, obs.source_identity,
                              prev['source_identity'], D(row['facts']['height_points']), obs.close, obs.ema21,
                              fold.numeric(prev, 'ema21'), 'UNPROVEN', obs.volume, obs.previous_volume)
            turns.append(MarketCross(turn, 'SHORT'))
        target, = (row.market for row in turns if row.market.bar_end == market.bar_end)
        upper = event['higher']['60m']
        adjacent = None
        if len(upper) >= 2 and all(row['ema21'] is not None for row in upper[-2:]):
            point = witnesses._prior_from_row(target, upper[-1], upper[-2], '60m')
            adjacent = AdjacentAverage(point.bar.bar_end, point)
        return target, tuple(turns), adjacent, fold.ARCHIVE


def _transfer():
    saved = json.loads(cmp.checked('output/subing-original-evidence-27/entry/report-v2.json', witnesses.BASE27_SHA))
    sources = TransferInputs()
    results, counts = {}, Counter()
    for key, row in saved['shorts']['charts'].items():
        base = row['facts']
        day = base['trading_day']
        scope = base['product'], base['frequency']
        # Evaluate only already answered 2023 development cases. Exclude
        # April targets and previously tested 2024–2025 windows entirely.
        if (scope not in (('jm', '30m'), ('jm', '60m'), ('sa', '30m')) or not day.startswith('2023-')
                or day.startswith('2023-04-') or row['owner_geometry'] not in ('NEAR', 'FAR')):
            continue
        local = old.entry29._restore({'facts': {'market': base, 'side': 'SHORT', 'basis': 'EMA21', 'prior': ()}})
        market = local.market
        target, crosses, adjacent, source = sources.jm(market) if market.product == 'jm' else sources.soda(market)
        evidence = Finding(reason='ARCHIVED_TRANSFER_TARGET_NOT_RECONCILED')
        if target is not None and _same_target(market, target):
            evidence = evaluate(MarketCross(market, 'SHORT'), crosses, as_of=market.confirmed_at)
        action = finding(local, Geometry(evidence.geometry, evidence.reason), as_of=market.confirmed_at, adjacent=adjacent)
        label, owner_action = row['owner_geometry'], row['owner_actual']
        grade = _grade(label, evidence.geometry)
        counts[f'{market.product}:{market.frequency}:{grade}'] += 1
        results[key] = dict(market=asdict(market), evidence=asdict(evidence), original_geometry=label,
                            original_actual=owner_action, actual_action=asdict(action), source_sha256=source)
    return dict(cases=results, counts=counts, score_scope='ALREADY_ANSWERED_RETROSPECTIVE_TRANSFER_ONLY')


def replay():
    previous = old.replay()['cases']
    volumes = json.loads(cmp.checked(listing.EARLIER_VOLUME, listing.VOLUME_SHA))
    prior_audit = json.loads(cmp.checked(SCORED_VOLATILITY, ENTRY36_SHA))
    facts = {key: old.entry29._restore(row) for key, row in previous.items()}
    tapes, training_overlap = listing._store_tapes(facts)
    streams = {contract: tuple(point.cross for point in listing._measure(rows, contract, source))
               for contract, (rows, source, _) in tapes.items()}
    computed = {}
    for key, local in facts.items():
        m = local.market
        if m.bar_end > DT(listing.LAST):
            raise ValueError('ENTRY37_SCOPE')
        rows, source, _ = tapes.get(m.contract, ((), None, None))
        stream = streams.get(m.contract, ())
        cropped = listing._measure(rows, m.contract, source, stop=m.bar_end)
        if not cropped or not listing._match(local, cropped[-1]):
            computed[key] = Finding(reason='ARCHIVED_TARGET_NOT_RECONCILED')
            continue
        target = MarketCross(m, local.side)
        checked = evaluate(target, tuple(item.cross for item in cropped), as_of=m.confirmed_at)
        if checked != evaluate(target, stream, as_of=m.confirmed_at):
            raise ValueError('ENTRY37_PREFIX_PARITY')
        computed[key] = checked

    # Labels enter only after all market classifications are computed.
    earlier_answers = old.entry30.replay()['charts']
    cases, counts, volume_counts, actual_counts = {}, Counter(), Counter(), Counter()
    for key, result in computed.items():
        local = facts[key]
        m = local.market
        sign = 'positive' if m.height > 0 else 'negative' if m.height < 0 else 'zero'
        group = f'{local.side}:{sign}'
        label = previous[key]['human_geometry']
        adjacent = old.entry30._adjacent(previous[key]['adjacent'])
        original = earlier_answers.get(key, {}).get('actions', {})
        lanes = {}
        for mode, geom in (('full20', result.full), ('stable', result.geometry)):
            if (grade := _grade(label, geom)) is not None:
                counts[f'{group}:{mode}:{grade}'] += 1
            for name, old_volume in volumes['cases'][key]['evaluations'].items():
                qty = None if name == 'actual' else m.previous_volume if name == 'equal' else D(name)
                action = finding(local, Geometry(geom, result.reason), as_of=m.confirmed_at,
                                 adjacent=adjacent, hypothetical_volume=qty)
                if action.intent is not None or action.counterfactual != (name != 'actual'):
                    raise ValueError('ENTRY37_NO_INTENT')
                old_answer = old_volume['original_action']
                original_action = original.get(name) or old_answer
                if mode == 'stable' and old_answer:
                    volume_counts[f'{old_volume["volume"]["relation"]}:{_grade(old_answer, action.action)}'] += 1
                if name == 'actual' and original_action:
                    actual_counts[f'{mode}:{_grade(original_action, action.action)}'] += 1
                lane = lanes.setdefault(name, dict(volume=old_volume['volume'], old_volume_action=old_answer,
                                                   original_action=original_action))
                lane[mode] = asdict(action)
        cases[key] = dict(market=asdict(m), group=group, original_geometry=label, geometry=asdict(result),
                          actions=lanes, batch36=prior_audit['cases'][key]['geometry']['status'])
    return json.loads(cmp.encoded(dict(policy=POLICY, cases=cases, counts=counts, volume_counts=volume_counts,
                                       actual_counts=actual_counts, checked_training_bars=training_overlap,
                                       transfer=_transfer(), a23=volumes['a23'], independent_score=None, intent=None)))


if __name__ == '__main__':
    result = replay()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    if not OUTPUT.exists():
        with OUTPUT.open('xb') as stream:
            stream.write(raw)
    if OUTPUT.read_bytes() != raw:
        raise ValueError('ENTRY37_OUTPUT_DRIFT')
    print(json.dumps({key: result[key] for key in ('counts', 'volume_counts', 'actual_counts')},
                     ensure_ascii=False, sort_keys=True))
