"""Strict entry evidence over the sealed two-day Original shared market."""

from collections import Counter
from dataclasses import asdict
from datetime import date
from hashlib import sha256
import json

from guiyi_quant.subing_original_entry22 import UpperSlope22, screen_jm_long
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_short_entry import evaluate_short_entry
from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_signals as old


POLICY = 'subing_original_signals25_completed_evidence_v1'
FROZEN_REPORT_SHA = 'f8ee2d303d92629fc276522a2862000236143ffd59b3ae1248340698d40f7967'
FROZEN_REPORT_PAYLOAD = '2154b3b08f029662db82ce673f8b446ce751177e78fce5c246bdce9f957d16e9'
FROZEN_MARKET_PAYLOAD = '8e0732d13e403f8d5ff16f45465b98e63e0c8ac4b7525cf94484fbe345e68a3c'
ALLOCATION_SHA = 'c2e568509617cb46a40a12515baf74c3424444df85ed63e95974c6beb93d71a0'
SHORT_SCOPES = frozenset({('jm', '30m', 'SHORT'), ('jm', '60m', 'SHORT'), ('sa', '30m', 'SHORT')})
JM_LONG = ('jm', '15m', 'LONG')
UPPER = ('30m', '60m')


def _read(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f'SIGNALS25_FROZEN_SOURCE_DRIFT:{path.name}')
    return json.loads(raw)


def _frozen(until):
    report = _read(old.OUTPUT / 'report.json', FROZEN_REPORT_SHA)
    allocation = _read(old.ROOT / 'output/subing-original-allocation-13/report.json', ALLOCATION_SHA)
    if (old.clock.DIGEST(report) != FROZEN_REPORT_PAYLOAD or allocation['signals'] != FROZEN_REPORT_PAYLOAD
            or allocation['market'] != inputs.MARKET_SHA or allocation['model'] != old.c.MODEL_SHA
            or report['market_payload_sha256'] != FROZEN_MARKET_PAYLOAD or report['model_sha256'] != old.c.MODEL_SHA):
        raise ValueError('SIGNALS25_SHARED_DECISION_SOURCE_MISMATCH')
    expected = {r['event_id']: r for batch in report['batches'] for r in batch['events']}
    admitted = {r['event_id']: r for r in allocation['decisions']}
    if (len(expected) != len(admitted) or expected.keys() != admitted.keys()
            or any(any(row[key] != admitted[eid][key] for key in ('contract', 'bar_end', 'frequency', 'side', 'status', 'reasons'))
                   for eid, row in expected.items())):
        raise ValueError('SIGNALS25_ALLOCATION_FROZEN_DECISION_MISMATCH')
    return {eid: row for eid, row in expected.items() if until is None or old.DT(row['confirmed_at']) <= until}


def _input(data, until):
    old._check_until(until)
    if data is None:
        data = inputs.load(expected_sha256=inputs.MARKET_SHA)
    if old.clock.DIGEST(data) == FROZEN_MARKET_PAYLOAD:
        return old.prefix(data, until) if until is not None else data
    if until is not None:
        expected = old.prefix(inputs.load(expected_sha256=inputs.MARKET_SHA), until)
        if old.clock.DIGEST(data) == old.clock.DIGEST(expected):
            return data
    raise ValueError('SIGNALS25_MARKET_OR_EXACT_PREFIX_REQUIRED')


def _upper(states, product, contract):
    result = []
    for freq in UPPER:
        series = states[product, contract, freq]
        if len(series.bars) < 2:
            continue
        previous, current = tuple(series.bars)[-2:]
        a, b = map(old.c.end, (previous, current))
        ema, prior_ema = (old._decimal(row['ema']) for row in (current, previous))
        if ema is None or prior_ema is None:
            continue
        price = old._decimal(current['close'])
        tag = old._ref(product, contract, freq, current)
        fact = PeriodFact(product, contract, freq, b, b, tag,
                          'LONG' if price > ema else 'SHORT' if price < ema else None, 'EMA_SIDE')
        result.append((UpperSlope22(fact, a, a, old._ref(product, contract, freq, previous), ema, prior_ema), series.source))
    return tuple(result)


def _condition(assessment, upper, frozen, gaps):
    reasons = assessment.reasons
    blocked = assessment.status == 'DO_NOT_OPEN'
    missing = (*gaps, *(reason for reason in reasons if reason in (
        'LOCAL_EMA21_SLOPE_UNPROVEN', 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_UNPROVEN',
        'A16_BOTH_FALLING_ACTION_UNCONFIRMED', 'A16_FLAT_UPPER_SLOPE_ACTION_UNCONFIRMED', 'VOLUME_COMPARISON_UNPROVEN',
    )))
    status = 'BLOCKED' if blocked else 'WAIT_EVIDENCE' if missing else 'PASS_KNOWN_NECESSARY'
    return dict(status=status, blockers=reasons if blocked else (), missing=missing, slope=assessment.slope,
                upper_slopes=assessment.upper_slopes,
                upper=tuple(dict(asdict(point), prefix_sha256=digest) for point, digest in upper),
                shrinkage_can_observe=assessment.shrinkage_can_observe,
                frozen_open_conditionally_supported=frozen['status'] == 'OPEN' and status == 'PASS_KNOWN_NECESSARY')


def _classify(model, saved, event, series, daily, daily_source, upper):
    at, o = event.confirmed_at, event.observation
    if ((saved['contract'], saved['side'], saved['frequency'], saved['product'], old.DT(saved['confirmed_at']),
         old.DT(saved['bar_end']), saved['trading_day']) != (event.contract, event.scope.side, event.scope.frequency,
         event.scope.product, at, at, str(event.trading_day)) or saved['learned']['intent'] is not None
            or saved['learned']['counterfactual'] or saved['learned']['status'] != saved['status']):
        raise ValueError('SIGNALS25_COMPLETED_FROZEN_EVENT_IDENTITY')
    cross = saved['cross']
    if (cross is None or old._decimal(cross['height_points']) != event.archived_height
            or old._decimal(cross['volume_ratio']) != event.archived_volume_ratio
            or old._decimal(cross['close']) != o.close or old._decimal(cross['close_minus_ema21']) != o.close - o.ema21):
        raise ValueError('SIGNALS25_FROZEN_FACTOR_DRIFT')
    scope = (saved['product'], saved['frequency'], saved['side'])
    frozen = dict(saved['learned'])
    frozen_basis = 'SEALED_COMPARISON_ONLY'
    condition = dict(status='OUTSIDE_SCOPE', blockers=(), missing=(), frozen_open_conditionally_supported=False)
    strict = dict(status='WAIT_EVIDENCE', reasons=('STRICT_ORIGINAL_SCOPE_UNSUPPORTED',), intent=None)
    if scope == JM_LONG:
        facts = old.c._to_market(dict(context=list(series.bars), daily_context=list(daily), cutoff=series.bars[-1]['bar_end']),
                                 {'15m.json': series.source, '1d.json': daily_source})
        if old.c._wire(asdict(facts.cross)) != cross:
            raise ValueError('SIGNALS25_JM_FROZEN_MARKET_FACTOR_DRIFT')
        recomputed = old.c.entry.evaluate_learned_entry(model, facts, as_of=at)
        if recomputed.intent is not None or recomputed.counterfactual or old.c._wire(asdict(recomputed)) != frozen:
            raise ValueError('SIGNALS25_JM_FROZEN_MODEL_REPLAY_DRIFT')
        frozen = asdict(recomputed)
        frozen_basis = 'RECOMPUTED_AND_VERIFIED_AGAINST_SEAL'
        points = tuple(point for point, _ in upper)
        assessment = screen_jm_long(facts, as_of=at, upper=points,
                                    expected_prior=tuple((point.bar.frequency, point.bar.bar_end) for point in points))
        strict = asdict(assessment)
        condition = _condition(assessment, upper, frozen, saved['input_gaps'])
    elif scope in SHORT_SCOPES:
        outcome = evaluate_short_entry(o, as_of=at)
        strict = dict(asdict(outcome), intent=None)
        if (outcome.mode != 'ORIGINAL_EVIDENCE' or outcome.intent is not None
                or old.c._wire(asdict(outcome)) != saved['strict_short']):
            raise ValueError('SIGNALS25_FROZEN_STRICT_SHORT_DRIFT')
    evidence = dict(value=o.ema21, product=saved['product'], contract=saved['contract'], frequency=saved['frequency'],
                    bar_end=saved['bar_end'], confirmed_at=saved['confirmed_at'], source_identity=series.source,
                    prefix_sha256=series.source, bar_source_identity=event.event_id)
    return dict(event_id=event.event_id, product=saved['product'], contract=saved['contract'], frequency=saved['frequency'],
                side=saved['side'], bar_end=saved['bar_end'], confirmed_at=saved['confirmed_at'],
                trading_day=saved['trading_day'], actual_volume=o.volume, previous_volume=o.previous_volume,
                close=o.close, cross=cross, input_gaps=saved['input_gaps'],
                current_strict=strict, frozen=frozen, frozen_basis=frozen_basis,
                condition_support=condition, ema21=evidence, intent=None)


def _row_order(cell):
    return cell[0], old.FREQUENCIES.index(cell[1])


class SignalStream:
    """Consume a verified market clock in order, including minutes with no completed period.

    Start an unbounded instance and replay the market prefix to resume the
    same sealed window in a fresh process. ``until`` limits prefix-only runs.
    """

    def __init__(self, source, *, until=None):
        view = _input(source, until)
        proofs, self._timeline, grouped, self._coverage, self._states = old._market(view, until)
        self._expected_rows = {at: tuple(sorted(((p, f, dict(row)) for p, f, row in rows), key=_row_order))
                               for at, rows in grouped.items()}
        self._prior_days = {(product, day): date.fromisoformat(proof['prior_trading_day'])
                            for product, days in proofs.items() for day, (proof, sessions) in days.items() if sessions}
        self._pending = _frozen(until)
        self._cross_counts = Counter(old.DT(row['confirmed_at']) for row in self._pending.values())
        self._model = old.c.entry.load_entry_model(json.loads(old.c.MODEL.read_bytes()), expected_sha256=old.c.MODEL_SHA)
        self._input_sha256 = old.clock.DIGEST(view)
        self._until = until
        self._index = 0
        self._batches = []
        self._failed = False

    @property
    def timeline(self):
        return self._timeline

    def step(self, at, rows):
        """Return this minute's serialized signal events after checking its raw period rows."""
        if self._failed:
            raise ValueError('SIGNALS25_STREAM_FAILED')
        old._check_until(at)
        if self._index >= len(self.timeline) or at != self.timeline[self._index]:
            raise ValueError('SIGNALS25_STREAM_CLOCK_MISMATCH')
        expected = self._expected_rows.get(at, ())
        incoming = tuple(rows)
        if (len(incoming) != len(expected) or any(
            not isinstance(cell, (tuple, list)) or len(cell) != 3 or cell[1] not in old.FREQUENCIES
            or not isinstance(cell[0], str) or not isinstance(cell[2], dict) for cell in incoming
        ) or tuple(sorted((tuple(cell) for cell in incoming), key=_row_order)) != expected):
            raise ValueError('SIGNALS25_STREAM_COMPLETED_ROWS_MISMATCH')

        # A bad caller batch can be corrected before any indicators advance.
        # A failed calculation instead requires rebuilding from the market prefix.
        self._failed = True
        events = self._classify_clock(at, expected) if expected else []
        if len(events) != self._cross_counts[at]:
            raise ValueError('SIGNALS25_MISSING_COMPLETED_ENDPOINT_OR_CROSS')
        if events:
            days = {event['trading_day'] for event in events}
            if len(days) != 1:
                raise ValueError('SIGNALS25_MIXED_TRADING_DAY')
            self._batches.append(dict(at=old._iso(at), trading_day=days.pop(), events=events))
        self._expected_rows.pop(at, None)
        self._index += 1
        self._failed = False
        return tuple(old.c._wire(events))

    def _classify_clock(self, at, current):
        states = self._states
        owners = {(product, row['contract']) for product, _, row in current}
        daily = {(p, k): (tuple(states[p, k, '1d'].bars), states[p, k, '1d'].source) for p, k in owners}
        upper = _upper(states, 'jm', 'JM2605') if ('jm', 'JM2605') in owners else ()
        events = []
        for product, freq, raw in current:
            contract, day = raw['contract'], date.fromisoformat(raw['trading_day'])
            series = states[product, contract, freq]
            series.step(old.clock._raw(raw))
            if len(series.bars) < 2:
                continue
            previous, local = tuple(series.bars)[-2:]
            point = old._cross(previous, local)
            if point is None:
                continue
            ident = old._ref(product, contract, freq, local)
            saved = self._pending.pop(ident, None)
            if saved is None:
                raise ValueError('SIGNALS25_UNREGISTERED_COMPLETED_CROSS')
            prior_day = self._prior_days[product, day]
            prior, digest = daily[product, contract]
            prior = tuple(row for row in prior if old.c.end(row) < at and row['trading_day'] < str(day))
            if freq == '1d' or not prior or prior[-1]['trading_day'] != str(prior_day):
                prior = ()
            event = old._market_event(product, contract, freq, day, local, previous, point, prior[-1] if prior else None, prior_day)
            events.append(_classify(self._model, saved, event, series, prior, digest, upper))
        return events

    def finish(self):
        if self._failed or self._index != len(self.timeline) or self._pending or self._expected_rows:
            raise ValueError('SIGNALS25_MISSING_COMPLETED_ENDPOINT_OR_CROSS')
        rows = tuple(row for batch in self._batches for row in batch['events'])
        summary = dict(products=len(old.PRODUCTS), minutes=len(self.timeline), cross_clocks=len(self._batches), crosses=len(rows),
                       current_strict_statuses=Counter(r['current_strict']['status'] for r in rows),
                       frozen_statuses=Counter(r['frozen']['status'] for r in rows),
                       condition_support=Counter(r['condition_support']['status'] for r in rows),
                       unsupported_scopes=Counter(f"{r['product']}:{r['frequency']}:{r['side']}" for r in rows
                                                  if r['current_strict']['reasons'] == ('STRICT_ORIGINAL_SCOPE_UNSUPPORTED',)),
                       conditionally_supported_frozen_open=sum(r['condition_support']['frozen_open_conditionally_supported'] for r in rows))
        return old.c._wire(dict(policy=POLICY, source=dict(market_sha256=inputs.MARKET_SHA, model_sha256=old.c.MODEL_SHA,
                                                          frozen_signals_sha256=FROZEN_REPORT_PAYLOAD, allocation_sha256=ALLOCATION_SHA),
                                market_prefix_payload_sha256=self._input_sha256, clock='HISTORICAL_COMPLETED_ENDPOINT_PROXY',
                                through_inclusive=old._iso(self._until) if self._until is not None else None,
                                batches=self._batches, coverage=self._coverage, summary=summary, executable=False, independent_score=None))


def replay(data=None, *, until=None):
    """Replay a full verified view or its exact, physically truncated inclusive prefix."""
    stream = SignalStream(data, until=until)
    for at in stream.timeline:
        stream.step(at, stream._expected_rows.get(at, ()))
    return stream.finish()


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
