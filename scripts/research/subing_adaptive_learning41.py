"""Label-free 04/05 entry hypotheses on the three frozen, opened JM2605 windows."""
from collections import Counter, defaultdict, deque
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry37 import natural_breaks
from guiyi_quant.subing_original_risk32 import qualify_entry
from scripts.research import subing_adaptive_entry40 as entry40


ROOT = entry40.ROOT
PLAN = 'f1ed24b846522e94acf300b84fadc8f65d628bc7d8a91c2c51abda0cd0915132'
OUTPUT = ROOT / 'output/subing-adaptive-41/learning'
INPUT40 = 'a70fe015aaf68c1d6c712d860042afd7f4c95e06813aa7192479dcf64859db57'
PLUS40 = '283a1888ccd4937480aa995728f036a61b8a0f444ef76a0c0ff48b0d1464688c'
SCALES = ('price', 'atr20', 'dif_peak20')
LOOKBACKS = ('20', '60', '12m')
POLICIES = {'relative04': 'subing_adaptive41_signed_natural_break_price_atr20_20_60_v1',
            'trend05': 'subing_adaptive41_a27_prior_ema_current_price_negative_slope_v1'}
GEOMETRY_REASONS = {'BACKGROUND_AT_MOST_HALF_MEDIAN', 'BACKGROUND_INSIDE_MEDIAN_BAND',
                    'BACKGROUND_AT_LEAST_TWICE_MEDIAN'}
A27 = 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
ACTION_KEYS = ('at', 'side', 'action', 'range_reason', 'source', 'last_reference')
D = Decimal


def _require(condition, code):
    if not condition:
        raise ValueError(f'LEARNING41_{code}')


def check_plan():
    text = (ROOT / 'docs/research/subing-adaptive-learning41.md').read_bytes()
    protocol, marker, _ = text.partition('\n## 结果\n'.encode())
    _require(marker and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


def _at(value):
    result = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    _require(result.utcoffset() is not None, 'CLOCK')
    return result


def _day(value):
    return value if isinstance(value, date) else date.fromisoformat(value)


def _year_prior(day):
    return day.replace(year=day.year-1, day=28 if (day.month, day.day) == (2, 29) else day.day)


def market_crosses(physical_rows, *, contract, frequency, source):
    """Emit features at a confirmed cross; scaling denominators exclude the cross bar."""
    wave, tr = deque(maxlen=20), deque(maxlen=20)
    previous = None
    for row in physical_rows:
        at = _at(row['bar_end'])
        known = _at(row.get('confirmed_at', at))
        day = _day(row['trading_day'])
        if previous is not None:
            _require(previous['at'] < at and previous['known_at'] < at, 'MARKET_PREFIX')
        close, high, low = (D(row[key]) for key in ('close', 'high', 'low'))
        dif, dea = (D(str(row[key])) if row[key] is not None else None for key in ('dif', 'dea'))
        _require(at <= known and 0 < low <= close <= high and
                 row.get('contract', contract) == contract and row.get('frequency', frequency) == frequency,
                 'PHYSICAL_FEATURE_IDENTITY')
        if previous is not None and None not in (dif, dea, previous['dif'], previous['dea']):
            # The existing archived MACD producer detects intersections on its native float series.
            crossing = cross_point((float(previous['dif']), float(previous['dea'])), float(dif), float(dea))
            if crossing.cross in ('GOLDEN', 'DEATH'):
                height = D(str(crossing.height))
                atr = sum(tr, D(0))/20 if len(tr) == 20 else None
                peak = max(wave) if len(wave) == 20 else None
                denominators = (close, atr, peak)
                distances = {scale: Fraction(abs(height))/Fraction(denominator) if denominator and denominator > 0 else None
                             for scale, denominator in zip(SCALES, denominators, strict=True)}
                yield dict(at=at, known_at=known, trading_day=day, contract=contract, frequency=frequency,
                           source=f'{source}:{at.isoformat()}', side='LONG' if crossing.cross == 'GOLDEN' else 'SHORT',
                           height=height, close=close, atr20=atr, dif_peak20=peak, values=distances)
        if previous is not None:
            tr.append(max(high-low, abs(high-previous['close']), abs(low-previous['close'])))
        if dif is None:
            wave.clear()
        else:
            wave.append(abs(dif))
        previous = dict(at=at, known_at=known, close=close, dif=dif, dea=dea)


@lru_cache(maxsize=1024)
def _thresholds(values):
    return natural_breaks(values)


def _classify(target, references, scale, required):
    values = tuple(row['values'][scale] for row in references)
    value = target['values'][scale]
    if len(values) < required:
        return dict(verdict='UNPROVEN', reason='INSUFFICIENT_CROSSES', thresholds=[], count=len(values))
    if value is None or any(item is None for item in values):
        return dict(verdict='UNPROVEN', reason='SCALE_UNPROVEN', thresholds=[], count=len(values))
    fit = _thresholds(values)
    verdict = fit.classify(value)
    return dict(verdict=verdict, reason='NATURAL_BREAK' if verdict != 'UNPROVEN' else 'BREAK_TIED_OR_ABSENT',
                thresholds=list(map(str, fit.thresholds)), count=len(values))


def _learn(target, history):
    available = [row for row in history if row['known_at'] < target['at']]
    cohorts = {'20': available[-20:], '60': available[-60:],
               '12m': [row for row in available if _year_prior(target['trading_day']) <= row['trading_day']]}
    evidence = {}
    for horizon, prior in cohorts.items():
        evidence[horizon] = dict(
            first=prior[0]['at'] if prior else None, last=prior[-1]['at'] if prior else None,
            known_through=max(row['known_at'] for row in prior) if prior else None,
            source_hash=payload_hash([row['source'] for row in prior]),
            scales={scale: _classify(target, prior, scale, 60 if horizon == '60' else 20) for scale in SCALES},
        )
    votes = {evidence[horizon]['scales'][scale]['verdict'] for horizon in ('20', '60') for scale in ('price', 'atr20')}
    geometry, = votes if votes in ({'NEAR'}, {'FAR'}) and target['height'] else {'UNPROVEN'}
    return geometry, evidence


def _relative(row, geometry, opening):
    if row['base_reason'] not in GEOMETRY_REASONS:
        return row['action'], row['base_reason']
    if geometry == 'NEAR':
        return qualify_entry('OPEN_' + row['side'], opening), 'PRICE_ATR20_RECENT_BREAK_NEAR'
    if geometry == 'FAR':
        return 'DO_NOT_OPEN', 'PRICE_ATR20_RECENT_BREAK_FAR'
    return 'WAIT_EVIDENCE', 'PRICE_ATR20_RECENT_BREAK_UNPROVEN'


def _trend(row, target, adjacent, upper_rows, opening):
    if row['side'] != 'SHORT':
        return row['action'], row['base_reason'], None
    if adjacent is None:
        return (('WAIT_EVIDENCE', 'UPPER_PAIR_UNPROVEN', None) if row['base_reason'] == A27
                else (row['action'], row['base_reason'], None))
    point = adjacent.average
    bar = point.bar
    at = bar.bar_end
    observed = upper_rows.get(at)
    _require(bar.product == 'jm' and bar.contract == target['contract'] and bar.frequency == '30m' and
             bar.completed is True and bar.source_identity and at == adjacent.expected_end <= bar.confirmed_at < target['at'],
             'ADJACENT_CLOCK')
    if observed is None:
        return (('WAIT_EVIDENCE', 'UPPER_PAIR_UNPROVEN', None) if row['base_reason'] == A27
                else (row['action'], row['base_reason'], None))
    ema, close = D(str(observed['ema'])), D(observed['close'])
    prior_delta, current_delta = close-ema, target['close']-ema
    _require(prior_delta == point.close_minus_average, 'ADJACENT_PRICE')
    evidence = dict(at=at, known_at=bar.confirmed_at, source=bar.source_identity, upper_ema=ema,
                    upper_close=close, current_close=target['close'], prior_delta=prior_delta,
                    current_delta=current_delta, slope=point.slope)
    if row['base_reason'] != A27:
        return row['action'], row['base_reason'], evidence
    _require(row['action'] == 'DO_NOT_OPEN' and prior_delta > 0, 'A27_IDENTITY')
    supports = int(current_delta < 0) + int(point.slope < 0)
    if supports == 2:
        ratio = Fraction(row['ratio'])
        if ratio <= Fraction(1, 2):
            return qualify_entry('OPEN_SHORT', opening), 'CURRENT_CLOSE_AND_UPPER_SLOPE_CONFIRM', evidence
        if ratio >= 2:
            return 'DO_NOT_OPEN', 'BACKGROUND_AT_LEAST_TWICE_MEDIAN', evidence
        return 'WAIT_EVIDENCE', 'BACKGROUND_INSIDE_MEDIAN_BAND', evidence
    if supports == 1:
        return 'WAIT_EVIDENCE', 'CURRENT_CLOSE_AND_UPPER_SLOPE_DISAGREE', evidence
    return 'DO_NOT_OPEN', 'CURRENT_CLOSE_AND_UPPER_SLOPE_OPPOSE', evidence


def decision_tape(physical_rows, causal_signals, *, source, facts_by_at, upper_rows, opening):
    """Evaluate both rules over completed physical bars using signals, causal witnesses and no outcomes."""
    signals = {_at(row['at']): row for row in causal_signals}
    _require(len(signals) == len(causal_signals), 'DUPLICATE_SIGNAL')
    history = defaultdict(list)
    decisions = []
    for cross in market_crosses(physical_rows, contract='JM2605', frequency='15m', source=source):
        at, side = cross['at'], cross['side']
        sign = (cross['height'] > 0) - (cross['height'] < 0)
        group = cross['contract'], cross['frequency'], side, sign
        prior = history[group]
        if at in signals:
            row = signals.pop(at)
            facts, adjacent = facts_by_at[at]
            market = facts.market
            _require(at == market.bar_end and cross['known_at'] <= market.confirmed_at and
                     (row['source'], row['side'], D(str(row['crossing']))) == (market.source, facts.side, market.height) and
                     (side, cross['height'], cross['close'], cross['trading_day']) ==
                     (facts.side, market.height, market.close, market.trading_day) and
                     _at(row['last_reference']) < at, 'SIGNAL_ALIGNMENT')
            cross['known_at'] = market.confirmed_at
            ranged = opening(at, side=side, frequency='15m')
            _require(ranged.reason == row['range_reason'], 'RANGE_DRIFT')
            verdict, learned = _learn(cross, prior)
            action04, reason04 = _relative(row, verdict, ranged)
            action05, reason05, upper = _trend(row, cross, adjacent, upper_rows, ranged)
            decisions.append(dict(row, known_at=market.confirmed_at, trading_day=market.trading_day,
                                  relative04=action04, relative04_reason=reason04, trend05=action05,
                                  trend05_reason=reason05, geometry=verdict, history=learned, upper=upper,
                                  market_features=dict(close=cross['close'], atr20=cross['atr20'],
                                                       dif_peak20=cross['dif_peak20'],
                                                       distances={key: str(value) if value is not None else None
                                                                  for key, value in cross['values'].items()})))
        prior.append(cross)
    _require(not signals, 'MISSING_PHYSICAL_CROSS')
    return decisions


def _actions(rows, key):
    return tuple(dict({name: row[name] for name in ACTION_KEYS}, action=row[key]) for row in rows)


def _window(batch):
    from scripts.research import subing_adaptive_evaluation as evaluation
    from scripts.research import subing_candidate38 as timed

    if batch == 40:
        from scripts.research import subing_adaptive_window40 as third

        frozen = third.load('inputs', INPUT40)
        native = third.load('plus', PLUS40)
        prepared, gate, causal = third.prepare(frozen, INPUT40)
        certified = third.market(gate.data, native)
        same = evaluation.third_window()
        control, proof = same['run'], same['proof']
        raw, first = frozen['frames'], third.START
        source = gate.data[-1]['15m.json']
        run_actions = third.run_actions
    else:
        from scripts.research import subing_joint37 as followup

        prepared, gate, frozen_actions, old, certified = timed._window(batch)
        newer = timed.checked(38, 'joint', evaluation.ARCHIVES[batch][2])
        control, proof = newer['accounts']['timed'], newer['audits']['timed']
        if batch == 36:
            from scripts.research import subing_original_prefix35 as archive

            _, raw, first, _, _, _, _ = followup.entries.facts.jm2605.data('training')
            physical = archive.prior.study._checked(archive.OUTPUT / (archive.ARCHIVE + '.json'), archive.ARCHIVE)
            source = archive.ARCHIVE
            raw = dict(raw, history15=[row for row in physical['bars'] if row['trading_day'] <= '2026-02-05'])
            tape = entry40._checked(ROOT, f'output/subing-original-evidence-35/prefix/{entry40.EARLY_SIGNALS}.json',
                                    entry40.EARLY_SIGNALS)
            causal = [dict(row, action=row['base']) for row in tape['decisions']]
        else:
            frozen = followup._load()
            raw, first = frozen['frames'], followup.window.START
            source = gate.data[-1]['15m.json']
            causal = [dict(row, action=row['base']) for row in followup.decisions(frozen, gate)]
        _require(tuple((_at(row['at']), row['side'], row['source'], row['action']) for row in causal) ==
                 tuple((row['at'], row['side'], row['source'], row['action']) for row in frozen_actions), 'SIGNAL_TAPE')
        causal = [dict({k: row[k] for k in ('base_reason', 'ratio', 'crossing')}, **action)
                  for row, action in zip(causal, frozen_actions, strict=True)]
        _require(payload_hash(frozen_actions) == old['base']['action_sha256'], 'ACTION_TAPE')

        def run_actions(prepared, gate, actions, *, key, signal_hash, market, entry_policy):
            engine = timed._Timed(prepared, gate, actions, key).drive()
            run = timed.joint._account_report(engine, policy=timed.POLICY, scope=control['scope'],
                                             input_hash=signal_hash, applied_hash=engine.digest,
                                             entry_policy=entry_policy, long_policy=timed.timing.POLICY)
            run.update(long_b19=_wire(engine.long.b19), long_timing=_wire(engine.long.timing),
                       long_checks=_wire(engine.long.timing_checks))
            return run, timed.audit._reconcile(run, market, *timed.audit._physical_witnesses(market, gate.data))

    frames = raw.get('history15', raw['15m'])
    facts = {m.market.bar_end: (m, a) for m, a in timed.followup.entries._market_inputs(
        gate.work, raw, first, gate.data[-1])}
    upper = {_at(row['bar_end']): row for row in raw['30m']}
    return prepared, gate, certified, control, proof, run_actions, frames, causal, source, facts, upper


def _compare_window(batch):
    from scripts.research import subing_adaptive_evaluation as evaluation

    prepared, gate, market, control, proof, run_actions, frames, causal, source, facts, upper = _window(batch)
    tape = decision_tape(frames, causal, source=source, facts_by_at=facts, upper_rows=upper, opening=gate.review)
    digest = payload_hash(tape)
    _require(payload_hash(_actions(tape, 'action')) == control['action_sha256'], 'TIMED_CONTROL_IDENTITY')
    check_points = (tape[0], tape[len(tape)//2], tape[-1])
    for target in check_points:
        prefix_at = _at(target['at'])
        frame_prefix = [row for row in frames if _at(row['bar_end']) <= prefix_at]
        causal_prefix = [row for row in causal if _at(row['at']) <= prefix_at]
        rebuilt = decision_tape(frame_prefix, causal_prefix, source=source, facts_by_at=facts, upper_rows=upper,
                                opening=gate.review)
        _require(rebuilt == tape[:len(rebuilt)], 'PREFIX_PARITY')
    metrics = {'timed': evaluation.evaluate(control, proof)}
    accounts = {'timed': {'run': control, 'proof': proof}}
    comparisons = {}
    for key, policy in POLICIES.items():
        run, checked_proof = run_actions(prepared, gate, _actions(tape, key), key=key, signal_hash=digest,
                                        market=market, entry_policy=policy)
        metrics[key] = evaluation.evaluate(run, checked_proof)
        accounts[key] = {'run': run, 'proof': checked_proof}
        comparisons[key] = evaluation.paired(metrics['timed'], metrics[key])
    return dict(batch=batch, signal_sha256=digest, crosses=len(tape), market_prefix=source,
                prefix_checks=[row['at'] for row in check_points], decisions=tape, accounts=accounts,
                metrics=metrics, comparisons=comparisons,
                directions={key: {side: dict(Counter(row[key] for row in tape if row['side'] == side))
                                  for side in ('LONG', 'SHORT')} for key in ('action', *POLICIES)})


def report(batches=(36, 37, 40)):
    check_plan()
    _require(len(batches) == len(set(batches)) and set(batches) <= {36, 37, 40}, 'WINDOW_SELECTION')
    windows = {str(batch): _compare_window(batch) for batch in batches}
    unique = {(row['at'], row['side']) for item in windows.values() for row in item['decisions']}
    _require(len(unique) == sum(window['crosses'] for window in windows.values()), 'DUPLICATE_CROSS_WINDOW')
    return _wire(dict(policy='subing_adaptive_learning41_v1', plan=PLAN, unique_crosses=len(unique), windows=windows,
                      independent_score=None))


def store(report):
    digest = payload_hash(report)
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = OUTPUT / f'{digest}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as file:
            file.write(raw)
    _require(path.read_bytes() == raw, 'REPORT_DIGEST')
    return path


if __name__ == '__main__':
    result = report()
    print(store(result))
    for batch, window in result['windows'].items():
        print(batch, window['crosses'], window['directions'], {k: v['net'] for k, v in window['metrics'].items()})
