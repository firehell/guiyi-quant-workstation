"""Frozen relative-swing hypothesis on the already opened JM physical archives."""

from collections import Counter, deque
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
import json

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry32 import POLICY, CrossPrefix, evaluate_relative_prefix
from scripts.research import subing_original_entry24 as entry24
from scripts.research import subing_original_entry29 as entry29
from scripts.research import subing_original_entry30 as entry30
from scripts.research import subing_original_entry31 as entry31


DT, cmp, tape = entry30.DT, entry30.cmp, entry31.tape


def training_prefixes(work, signals=None):
    """Index all joined training signals by their physical signal end."""
    from scripts.research import subing_original_combined31

    rows = tuple(subing_original_combined31._inputs(work) if signals is None else signals)
    _, clocks, warm, frames, sources = work.data
    ends = tuple(t for day in sorted(clocks) for t in clocks[day]['15m'].management_ends)
    if tuple(sorted(frames['15m'])) != ends:
        raise ValueError('ENTRY32_TRAINING_SESSION_ADJACENCY')
    predecessors = dict(zip(ends, (warm['15m'][-1].bar_end, *ends[:-1]), strict=True))
    expected = []
    prior_macd = warm['15m'][-1].dif, warm['15m'][-1].dea
    for at in ends:
        frame = frames['15m'][at]
        cross = cross_point(prior_macd, frame['dif'], frame['dea'])
        prior_macd = frame['dif'], frame['dea']
        if cross.cross in ('GOLDEN', 'DEATH'):
            expected.append((at, 'LONG' if cross.cross == 'GOLDEN' else 'SHORT', D(str(cross.height))))
    if [(facts.market.bar_end, facts.side, facts.market.height) for facts, _ in rows] != expected:
        raise ValueError('ENTRY32_TRAINING_CROSS_COVERAGE')
    # Start at the first opened training endpoint. No unverified warm-up
    # crossing can stand in for a missing earlier reference pair.
    latest = deque(maxlen=2)
    result = {}
    for facts, _ in rows:
        market = facts.market
        receipt = work.index[market.bar_end]
        raw = receipt.execution.bar
        prev = predecessors[market.bar_end]
        prev_known = (work.index[prev].received_at + subing_original_combined31.risk.TICK
                      if prev in frames['15m'] else warm['15m'][-1].confirmed_at)
        if ((market.product, market.contract, market.frequency) != ('jm', 'JM2605', '15m')
                or (prev, prev_known) != (market.previous_end, market.previous_confirmed_at) or market.bar_end in result
                or market.volume != D(frames['15m'][market.bar_end]['volume'])
                or (raw.close, raw.trading_day, receipt.received_at + subing_original_combined31.risk.TICK)
                != (market.close, market.trading_day, market.confirmed_at)):
            raise ValueError('ENTRY32_TRAINING_CROSS_IDENTITY')
        prefix = CrossPrefix('jm', 'JM2605', '15m', market.previous_end, sources['15m.json'], tuple(latest))
        result[market.bar_end] = prefix
        latest.append(MarketCross(market, facts.side))
    return result


def _cross_market(contract, before, bar, cross, source):
    prior_at, at = DT(before['bar_end']), DT(bar['bar_end'])
    return ShortFacts('jm', contract, '15m', date.fromisoformat(bar['trading_day']), at, at, prior_at, prior_at,
                      f'{source}:{at.isoformat()}', f'{source}:{prior_at.isoformat()}', D(str(cross.height)),
                      D(bar['close']), None, None, 'UNPROVEN', D(bar['volume']), D(before['volume']))


def _clockwise(rows, contract, source, targets):
    """Yield a target's prefix before consuming its own cross."""
    result, latest = {}, deque(maxlen=2)
    for before, bar in zip(rows, rows[1:]):
        at, prior_at = DT(bar['bar_end']), DT(before['bar_end'])
        if prior_at >= at:
            raise ValueError('ENTRY32_NON_MONOTONE_MARKET_TAPE')
        if None in (before['dif'], before['dea'], bar['dif'], bar['dea']):
            continue
        cross = cross_point((before['dif'], before['dea']), bar['dif'], bar['dea'])
        if cross.cross not in ('GOLDEN', 'DEATH'):
            continue
        side = 'LONG' if cross.cross == 'GOLDEN' else 'SHORT'
        candidate = _cross_market(contract, before, bar, cross, source)
        for key, target in targets.get((contract, at), ()):
            market = target.market
            if ((market.previous_end, market.close, market.height, market.trading_day, target.side)
                    == (prior_at, candidate.close, candidate.height, candidate.trading_day, side)):
                result[key] = CrossPrefix('jm', contract, '15m', prior_at, source, tuple(latest))
        latest.append(MarketCross(candidate, side))
    return result


def _opened_cohort(targets):
    result = {}
    data = tape.load()
    for block in data['segments']:
        contract = block['contract']
        if not any(c == contract for c, _ in targets):
            continue
        series, = (series for series in block['series'] if series['frequency'] == '15m')
        if series['status'] != 'VERIFIED':
            continue
        rows = tuple(dict(bar_end=bar.end.isoformat(), trading_day=str(bar.trading_day), dif=bar.dif, dea=bar.dea,
                          close=bar.close, volume=bar.volume)
                     for bar, owned in tape._frames(block, series) if owned)
        source = series['rows_sha256']
        by_case = _clockwise(rows, contract, source, targets)
        for key, prefix in by_case.items():
            facts = next(case for options in targets.values() for name, case in options if name == key)
            clipped = tuple(bar for bar in rows if DT(bar['bar_end']) <= facts.market.bar_end)
            if _clockwise(clipped, contract, source, targets).get(key) != prefix:
                raise ValueError('ENTRY32_ARCHIVE_PREFIX_PARITY')
        if set(result) & by_case.keys():
            raise ValueError('ENTRY32_MULTIPLE_OWNED_PHYSICAL_PREFIXES')
        result.update(by_case)
    return result


def _opened_march(targets):
    public = entry24._j_charts()
    j2_days = tuple(f'2026-03-{day:02d}' for day in (4, 5, 6, 9, 10))
    j3_rows = tuple(public['J3'][0]['context'])
    j3_days = tuple(dict.fromkeys(row['trading_day'] for row in j3_rows))
    path, digest = entry24.clock.inputs.PATH, entry24.clock.SOURCE
    entry24._digest(path, digest)
    selected = entry24._jq(path, '''inputs | select(length==2) as $e
      | if ($e[0][0]=="days" and $e[0][2]=="day" and ($days | index($e[1]))!=null) then $e[0][0:2]
        elif ($e[0][0]=="series" and $e[0][1]=="15m" and $e[0][3]=="bar_end"
          and $e[1]>$start and $e[1]<=$stop) then $e[0][0:3]
        else empty end''', compressed=True, days=(*j2_days, *j3_days),
        start='2026-03-03T13:00:00+00:00', stop=entry24.OPENED_J['J2'][1])
    chosen = {'/'.join(map(str, parts)): True for parts in selected}
    data, = entry24._jq(path, '''reduce (inputs | select(length==2 and (.[0][0]=="days" or .[0][0]=="series"))
        | select((.[0] | .[0:(if .[0]=="days" then 2 else 3 end)] | map(tostring) | join("/")) as $key
          | $chosen[$key]==true)) as $e
        ({}; setpath($e[0]|map(tostring);$e[1]))''', compressed=True, chosen=chosen)
    days = {row['day']: dict(row, sessions=[value for _, value in sorted(row['sessions'].items(),
                                                                         key=lambda item: int(item[0]))])
            for row in data['days'].values()}
    if days.keys() != set((*j2_days, *j3_days)):
        raise ValueError('ENTRY32_MARCH_CALENDAR_COVERAGE')
    windows = entry24._session_maps(days)
    j2_rows = tuple(sorted((row for row in data['series']['15m'].values() if row['trading_day'] in j2_days),
                           key=lambda row: row['bar_end']))
    results = {}
    for key, prefix, covered_days in (('J2', j2_rows, j2_days), ('J3', j3_rows, j3_days)):
        at = DT(entry24.OPENED_J[key][1])
        first = DT(prefix[0]['bar_end']) if key == 'J3' else windows[covered_days[0]][0].start
        endpoints = tuple(mark for day in covered_days for mark in expected_intraday_ends(windows[day], '15m') if first <= mark <= at)
        if endpoints != tuple(DT(row['bar_end']) for row in prefix):
            raise ValueError(f'ENTRY32_MARCH_PHYSICAL_PREFIX:{key}')
        identity = payload_hash((digest, tuple(days[day]['source_sha256'] for day in covered_days), prefix))
        selected = _clockwise(prefix, 'JM2605', identity, targets)
        if key in selected:
            results[key] = selected[key]
    return results


def _prefix_choices(cases):
    from scripts.research import subing_original_combined31, subing_original_prefix32, subing_original_risk31

    work = subing_original_risk31.OpeningRangeReplay()
    signals = tuple(subing_original_combined31._inputs(work))
    training = training_prefixes(work, signals)
    trained_facts = {facts.market.bar_end: (facts, adjacent) for facts, adjacent in signals}
    keyed = {}
    for key, facts in cases.items():
        market = facts.market
        keyed.setdefault((market.contract, market.bar_end), []).append((key, facts))
    opened = _opened_cohort(keyed)
    march = _opened_march(keyed)
    earlier = subing_original_prefix32.earlier(keyed)
    choices = {key: (value, 'FIVE21_OPENED_PHYSICAL_COHORT') for key, value in opened.items()}
    choices.update({key: (value, 'OPENED_DEVELOPMENT_03_04_TO_03_10' if key == 'J2' else 'OPENED_J3_VISIBLE_MARCH_CONTEXT')
                    for key, value in march.items()})
    choices.update({key: (value, 'VERIFIED_ORIGINAL_15M_PREFIX') for key, value in earlier.items()})
    upper = {}
    for key, facts in cases.items():
        market = facts.market
        covered, adjacent = trained_facts.get(market.bar_end, (None, None))
        if covered is not None and ((market.contract, market.previous_end, market.height, market.close, facts.side)
                                    == (covered.market.contract, covered.market.previous_end, covered.market.height,
                                        covered.market.close, covered.side)):
            choices[key] = training[market.bar_end], 'OPENED_JM2605_43_DAY_COMPLETED_PREFIX'
            if facts.side == 'SHORT':
                upper[key] = adjacent
    return choices, upper, len(training)


def replay():
    prior = entry31.replay()
    rows = {key: row for key, row in prior['cases'].items()
            if (row['facts']['market']['product'], row['facts']['market']['frequency']) == ('jm', '15m')}
    facts = {key: entry29._restore(row) for key, row in rows.items()}
    choices, upper, training_count = _prefix_choices(facts)
    report, counts = {}, Counter()
    for key, local in facts.items():
        row = rows[key]
        market = local.market
        adjacent = upper.get(key)
        prefix, source = choices.get(key, (None, None))
        decisions = {}
        for lane in row['results']:
            qty = None if lane == 'actual' else market.previous_volume if lane == 'equal' else D(lane)
            geometry, result = evaluate_relative_prefix(local, prefix, as_of=market.confirmed_at, adjacent=adjacent,
                                                        hypothetical_volume=qty)
            if result.intent is not None or (lane == 'actual' and result.counterfactual):
                raise ValueError('ENTRY32_OFFLINE_ACTION')
            if (lane == 'actual' and (answer := row['answer_geometry']) is not None):
                status = ('ABSTAIN' if geometry.geometry == 'UNPROVEN' else
                          'MATCH' if answer == geometry.geometry else 'DIFFERENCE')
                side = 'positive' if market.height > 0 else 'negative' if market.height < 0 else 'zero'
                counts[f'{local.side}:{side}:{status}'] += 1
            previous = row['results'][lane].get('MARKET_ONLY_PREFIX')
            decisions[lane] = dict(relative_geometry=asdict(geometry), result=asdict(result), prior_market_only=previous)
        report[key] = dict(facts=row['facts'], human_geometry=row['answer_geometry'],
                           source=source, prefix_sha256=prefix.source_sha256 if prefix else None,
                           adjacent=asdict(adjacent) if adjacent else None, evaluations=decisions)
    return json.loads(cmp.encoded(dict(policy=POLICY, archive31_sha256=cmp.digest(cmp.encoded(prior)),
                                       training_crosses=training_count, counts=counts, cases=report,
                                       independent_score=None, intent=None)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
