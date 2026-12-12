"""Review every completed cross on the sealed two-day physical shared clock."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
import json

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.entry import DailyBackground, EntryObservation
from guiyi_quant.subing_original_feature_review_v2 import ChartScope
from guiyi_quant.subing_original_portfolio_signals import CrossEvent, evaluate_same_clock
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_training_chain as c


ROOT = c.archive.ROOT
OUTPUT = ROOT / 'output/subing-original-shared-12/signals'
POLICY = 'subing_original_shared_clock_signals_v1'
START = date(2026, 2, 4)
END = date(2026, 2, 5)
FREQUENCIES = clock.FREQUENCIES
PRODUCTS = tuple(TRADING_PRODUCTS)
DT = datetime.fromisoformat


def _decimal(value):
    return Decimal(str(value)) if value is not None else None


def _iso(value):
    return value.astimezone(UTC).isoformat()


def _physical(product, contract):
    return (isinstance(contract, str) and contract.startswith(product.upper())
            and contract[len(product):].isascii() and contract[len(product):].isdigit()
            and len(contract) - len(product) in (3, 4) and 1 <= int(contract[-2:]) <= 12)


def _proofs(data):
    if set(data['rows']) != set(PRODUCTS) or set(data['days']) != set(PRODUCTS):
        raise ValueError('SHARED_SIGNALS_UNIVERSE')
    result = {}
    for product in PRODUCTS:
        seen = {}
        for item in data['days'][product]:
            day = date.fromisoformat(str(item['day']))
            if day in seen or not START <= day <= END or item['product'] != product:
                raise ValueError('SHARED_SIGNALS_DAY_SCOPE')
            if item['status'] == 'VERIFIED':
                if not _physical(product, item['contract']) or item['rank1'] is not True:
                    raise ValueError('SHARED_SIGNALS_RANK1_PHYSICAL_SCOPE')
                earlier = date.fromisoformat(str(item['prior_trading_day'])) if item['prior_trading_day'] else None
                sessions = tuple(c.SessionWindow(DT(str(p['start'])), DT(str(p['end']))) for p in item['sessions'])
                if (earlier is None or earlier >= day or day == END and earlier != START
                        or not sessions or not item['source_sha256']):
                    raise ValueError('SHARED_SIGNALS_SESSION_OR_PRIOR_DAY')
                expected = c.expected_intraday_ends(sessions, '1m')
                if len(expected) != item['count']:
                    raise ValueError('SHARED_SIGNALS_SESSION_MINUTES')
                seen[day] = (item, sessions)
            else:
                seen[day] = (item, ())
        result[product] = seen
    return result


def _minutes(data, proofs, until):
    observed = defaultdict(dict)
    timeline = []
    for command in data['minutes']:
        if command['kind'] != 'MinuteBatch':
            raise ValueError('SHARED_SIGNALS_ONLY_PHYSICAL_MINUTE_BATCHES')
        rows = c.journal._command(command).rows
        moments = {m.received_at for m in rows}
        if len(moments) != 1 or len({m.execution.bar.trading_day for m in rows}) != 1:
            raise ValueError('SHARED_SIGNALS_MIXED_MINUTE_CLOCK')
        at, = moments
        if (until is not None and at > until) or (timeline and at <= timeline[-1]):
            raise ValueError('SHARED_SIGNALS_MINUTE_ORDER')
        timeline.append(at)
        for minute in rows:
            bar = minute.execution.bar
            item, sessions = proofs.get(bar.product, {}).get(bar.trading_day, (None, ()))
            if (not sessions or not minute.active_rank1 or item['contract'] != bar.physical_contract
                    or bar.bar_end != at or bar.confirmed_at != at or minute.facts_known_at > at
                    or not any(window.start == bar.session_open_at < at <= window.end for window in sessions)
                    or at in observed[bar.product]):
                raise ValueError('SHARED_SIGNALS_MINUTE_PHYSICAL_IDENTITY')
            observed[bar.product][at] = minute
    for product, days in proofs.items():
        expected = {at for _, sessions in days.values() for at in c.expected_intraday_ends(sessions, '1m')
                    if until is None or at <= until}
        if set(observed[product]) != expected:
            raise ValueError(f'SHARED_SIGNALS_MINUTE_COVERAGE {product}')
    return observed, tuple(timeline)


def _expected(day_proofs, period, contract, until):
    keys = {}
    for day, (proof, sessions) in day_proofs.items():
        if sessions and proof['contract'] == contract:
            bounds = (sessions[-1].end,) if period == '1d' else c.expected_intraday_ends(sessions, period)
            keys.update({at: day for at in bounds if until is None or at <= until})
    return keys


def _rows(product, rows, day_proofs, gaps, until):
    goods = tuple(sorted({item['contract'] for item, sessions in day_proofs.values() if sessions}))
    if set(rows) - set(FREQUENCIES) or set(gaps) - {*FREQUENCIES, '1m'}:
        raise ValueError('SHARED_SIGNALS_PERIOD_SCOPE')
    inputs, evidence = {}, {}
    for period in FREQUENCIES:
        if period in gaps:
            gap = gaps[period]
            if gap['status'] != 'DATA_INSUFFICIENT' or not gap['reason']:
                raise ValueError('SHARED_SIGNALS_UNDOCUMENTED_GAP')
            evidence[period] = gap
            continue
        if (not goods or period not in rows or set(day_proofs) != {START, END}
                or not all(sessions for _, sessions in day_proofs.values())):
            raise ValueError(f'SHARED_SIGNALS_UNDOCUMENTED_DAY_OR_PERIOD_GAP {product}:{period}')
        pairs = defaultdict(list)
        for row in rows[period]:
            contract, day, at = row['contract'], date.fromisoformat(str(row['trading_day'])), c.end(row)
            if (contract not in goods or at.utcoffset() is None or day > END
                    or until is not None and at > until
                    or (pairs[contract] and c.end(pairs[contract][-1]) >= at)
                    or any(not _decimal(row[name]).is_finite() for name in ('open', 'high', 'low', 'close', 'volume'))):
                raise ValueError('SHARED_SIGNALS_PHYSICAL_SERIES_SCOPE')
            pairs[contract].append(row)
        size = warmup_count = 0
        for contract in goods:
            tape = pairs[contract]
            expected = _expected(day_proofs, period, contract, until)
            own_days = tuple(day for day, (item, windows) in day_proofs.items()
                             if windows and item['contract'] == contract)
            opens = tuple(day_proofs[day][1][0].start for day in own_days)
            warm = [row for row in tape if c.end(row) <= min(opens)]
            actual = [row for row in tape if c.end(row) > min(opens)]
            if any(date.fromisoformat(str(row['trading_day'])) >= min(own_days) for row in warm):
                raise ValueError('SHARED_SIGNALS_WARMUP_OVERLAP')
            if {c.end(row): date.fromisoformat(str(row['trading_day'])) for row in actual} != expected:
                raise ValueError(f'SHARED_SIGNALS_COMPLETED_PERIOD_COVERAGE {product}:{contract}:{period}')
            size += len(actual)
            warmup_count += len(warm)
            inputs[contract, period] = (warm, actual)
        evidence[period] = {'status': 'VERIFIED', 'completed_bars': size, 'warmup_bars': warmup_count}
    return inputs, evidence


def _cross(previous, current):
    lines = tuple(_decimal(row[k]) for row in (previous, current) for k in ('dif', 'dea'))
    if any(value is None for value in lines):
        return None
    a, b, dif, dea = lines
    point = cross_point((a, b), dif, dea)
    if point.cross not in ('GOLDEN', 'DEATH'):
        return None
    return point.cross, Decimal(str(point.height))


def _ref(product, contract, period, row):
    return f'{product}:{contract}:{period}:{_iso(c.end(row))}'


def _background(product, contract, row):
    return DailyBackground(
        contract, date.fromisoformat(str(row['trading_day'])), c.end(row), c.end(row),
        _decimal(row['close']), _decimal(row['ema']), _ref(product, contract, '1d', row),
    )


def _market_event(product, contract, period, day, current, previous, point, daily, prior_day):
    cross, height = point
    at = c.end(current)
    identity = _ref(product, contract, period, current)
    prior, actual = _decimal(previous['volume']), _decimal(current['volume'])
    ratio = actual / prior if prior is not None and prior > 0 else None
    side = 'LONG' if cross == 'GOLDEN' else 'SHORT'
    obs = EntryObservation(
        product, contract, period, day, at, at, identity, cross=cross,
        dif=_decimal(current['dif']), dea=_decimal(current['dea']), volume=actual, previous_volume=prior,
        previous_bar_end=c.end(previous), previous_confirmed_at=c.end(previous),
        previous_source_identity=_ref(product, contract, period, previous),
        prior_trading_day=prior_day,
        daily=_background(product, contract, daily) if daily is not None else None,
        close=_decimal(current['close']), ema21=_decimal(current['ema']),
        previous_dif=_decimal(previous['dif']), previous_dea=_decimal(previous['dea']),
    )
    gaps = []
    if ratio is None:
        gaps.append('PREVIOUS_VOLUME_UNPROVEN_OR_ZERO')
    if obs.ema21 is None:
        gaps.append('LOCAL_EMA_UNPROVEN')
    if period != '1d' and (daily is None or daily['ema'] is None):
        gaps.append('PRIOR_DAILY_BACKGROUND_UNPROVEN')
    return CrossEvent(identity, ChartScope(product, period, side), contract, day, at, obs, height, ratio, tuple(gaps))


def _row(event, prediction, *, cross, strict=None, extra_gaps=(), daily_end=None):
    signal = event.observation
    if prediction.intent is not None or prediction.counterfactual or strict is not None and strict.intent is not None:
        raise ValueError('SHARED_SIGNALS_PREDICTION_ONLY')
    return {
        'event_id': event.event_id, 'product': event.scope.product, 'contract': event.contract,
        'frequency': event.scope.frequency, 'side': event.scope.side,
        'bar_end': _iso(signal.bar_end), 'confirmed_at': _iso(signal.confirmed_at), 'trading_day': event.trading_day,
        'status': prediction.status, 'reasons': prediction.reasons, 'learned': asdict(prediction),
        'strict_short': asdict(strict) if strict else None,
        'cross': asdict(cross) if cross else None, 'input_gaps': (*event.input_gaps, *extra_gaps),
        'daily_context_last_end': _iso(daily_end) if daily_end else None,
    }


def _forecast_15m(model, event, series, upper, daily, at):
    scope = event.scope
    if scope == ChartScope('jm', '15m', 'LONG') and len(series.bars) == 28 and len(daily) == 3:
        facts = c._to_market(
            dict(context=list(series.bars), daily_context=daily, cutoff=series.bars[-1]['bar_end']),
            {'15m.json': series.source, '1d.json': upper.source},
        )
        if (facts.cross.height_points, facts.cross.scope, facts.cross.bar_end) != (event.archived_height, scope, at):
            raise ValueError('SHARED_SIGNALS_JM_COMPLETE_PREFIX_DRIFT')
        gaps = ()
    else:
        facts = c.entry.market_entry_factors(event.observation, as_of=at)
        gaps = ('COMPLETE_JM_15M_AND_DAILY_SHAPE_PREFIX_UNPROVEN',) if scope == ChartScope('jm', '15m', 'LONG') else ()
    prediction = c.entry.evaluate_learned_entry(model, facts, as_of=at)
    return _row(event, prediction, cross=facts.cross if facts else None, extra_gaps=gaps,
                daily_end=c.end(daily[-1]) if daily else None)


def _market(data, until):
    proofs = _proofs(data)
    minutes, timeline = _minutes(data, proofs, until)
    grouped, coverage, reboot = defaultdict(list), {}, {}
    for product in PRODUCTS:
        raw, coverage[product] = _rows(product, data['rows'][product], proofs[product], data['gaps'].get(product, {}), until)
        pending = defaultdict(list)
        for (contract, period), (warm, actual) in raw.items():
            state = clock.Series(period)
            if (product, contract) != ('jm', 'JM2605'):
                # The shared clock only needs the identical indicator update outside JM.
                state.structure = None
            for row in warm:
                state.step(clock._raw(row))
            reboot[product, contract, period] = state
            pending[period].extend(actual)
        for period, actual in pending.items():
            for row in actual:
                if c.end(row) not in minutes[product]:
                    raise ValueError('SHARED_SIGNALS_PERIOD_CLOCK_MISSING_MINUTE')
                grouped[c.end(row)].append((product, period, row))
    return proofs, timeline, grouped, coverage, reboot


def _check_until(until):
    if until is not None and (not isinstance(until, datetime) or until.utcoffset() is None):
        raise ValueError('SHARED_SIGNALS_AWARE_PREFIX_CUTOFF')


def prefix(data, until):
    """Create a physically truncated input, retaining the full session declarations."""
    _check_until(until)
    if until is None:
        raise ValueError('SHARED_SIGNALS_PREFIX_CUTOFF_REQUIRED')
    return dict(
        data,
        rows={p: {f: [row for row in tape if c.end(row) <= until] for f, tape in periods.items()}
              for p, periods in data['rows'].items()},
        minutes=[command for command in data['minutes']
                 if DT(str(command['value']['rows'][0]['received_at'])) <= until],
    )


def replay(data, *, until=None):
    """Classify verified observations or an explicitly truncated, inclusive prefix."""
    _check_until(until)
    model = c.entry.load_entry_model(json.loads(c.MODEL.read_bytes()), expected_sha256=c.MODEL_SHA)
    proofs, timeline, grouped, coverage, states = _market(data, until)
    batches, diagnostics = [], defaultdict(Counter)
    for at in timeline:
        current = grouped.pop(at, ())
        if not current:
            continue
        products = {p for p, _, _ in current}
        daily_snapshots = {
            (p, row['contract']): tuple(series.bars) if (series := states.get((p, row['contract'], '1d'))) else ()
            for p, _, row in current
        }
        broad, short_clock, batch_days = [], [], set()
        for product, period, row in sorted(current, key=lambda item: (item[0], FREQUENCIES.index(item[1]))):
            d, contract = date.fromisoformat(str(row['trading_day'])), row['contract']
            state = states[product, contract, period]
            state.step(clock._raw(row))
            if len(state.bars) < 2:
                diagnostics[product, period]['ADJACENT_INDICATOR_WARMUP_UNPROVEN'] += 1
                continue
            previous, local = tuple(state.bars)[-2:]
            if any(bar[k] is None for bar in (previous, local) for k in ('dif', 'dea')):
                diagnostics[product, period]['ADJACENT_INDICATOR_WARMUP_UNPROVEN'] += 1
                continue
            point = _cross(previous, local)
            diagnostics[product, period]['READY_BARS'] += 1
            if point is None:
                continue
            prior_day = date.fromisoformat(str(proofs[product][d][0]['prior_trading_day']))
            prior_daily = [row for row in daily_snapshots[product, contract]
                           if c.end(row) < at and str(row['trading_day']) < str(d)]
            if period == '1d' or not prior_daily or str(prior_daily[-1]['trading_day']) != str(prior_day):
                prior_daily = []
            daily = prior_daily[-1] if prior_daily else None
            event = _market_event(product, contract, period, d, local, previous, point, daily, prior_day)
            batch_days.add(d)
            if period == '15m':
                short_clock.append(_forecast_15m(model, event, state, states.get((product, contract, '1d')), prior_daily, at))
            else:
                broad.append(event)
        if not batch_days:
            continue
        if len(batch_days) != 1 or not products <= set(PRODUCTS):
            raise ValueError('SHARED_SIGNALS_MIXED_TRADING_DAY')
        by_id = {event.event_id: event for event in broad}
        if broad:
            result = evaluate_same_clock(model, tuple(broad))
            short_clock.extend(_row(by_id[r.event_id], r.learned, cross=r.cross, strict=r.strict_short,
                                    daily_end=(by_id[r.event_id].observation.daily.bar_end
                                               if by_id[r.event_id].observation.daily else None))
                               for r in result.events)
        ordered = sorted(short_clock, key=lambda r: (r['product'], FREQUENCIES.index(r['frequency']), r['side']))
        batches.append({'at': _iso(at), 'trading_day': next(iter(batch_days)), 'events': ordered})
    if grouped:
        raise ValueError('SHARED_SIGNALS_UNOBSERVED_PERIOD_ENDPOINTS')
    classified = [row for batch in batches for row in batch['events']]
    for product, periods in coverage.items():
        for period, row in periods.items():
            if row['status'] == 'VERIFIED':
                row['scan'] = dict(diagnostics[product, period])
    return c._wire({
        'policy': POLICY, 'scope': 'SHARED_TWO_DAY_RESEARCH_ONLY', 'since': START, 'through': END,
        'through_inclusive': _iso(until) if until is not None else None,
        'clock': 'HISTORICAL_COMPLETED_ENDPOINT_PROXY', 'model_sha256': model.model_sha256,
        'executable': False,
        'market_payload_sha256': clock.DIGEST(data), 'input_coverage': coverage, 'batches': batches,
        'summary': {
            'products': len(PRODUCTS), 'physical_minute_clocks': len(timeline), 'cross_clocks': len(batches),
            'crosses': len(classified), 'by_market': Counter(
                f"{r['product']}:{r['frequency']}:{r['side']}" for r in classified
            ),
            'statuses': Counter(r['status'] for r in classified),
            'reason_counts': Counter(reason for r in classified for reason in r['reasons']),
            'strict_short_statuses': Counter(r['strict_short']['status'] for r in classified if r['strict_short']),
            'autonomous_entry_intents': 0, 'orders': 0, 'fills': 0,
        },
    })


def main():
    from scripts.research.subing_original_shared_inputs import load

    report = replay(load())
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (OUTPUT / 'report.json').open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n')


if __name__ == '__main__':
    main()
