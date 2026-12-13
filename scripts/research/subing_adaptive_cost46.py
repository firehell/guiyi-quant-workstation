"""Reapply fixed costs to the native JM2605 account before order processing."""
from collections import Counter
from copy import copy
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_entry40 as evidence
from scripts.research import subing_adaptive_evaluation as evaluation
from scripts.research import subing_adaptive_learning41 as learning
from scripts.research import subing_candidate38 as timed


ROOT = learning.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-46/cost'
LEARNING = 'a04c8867f8c0366af21f4bce128debd79ad8511c82e615620b1c716bc171050c'
PLAN = 'c00e4ea5549d8b64f351ba4d464b6e70f852058dfb2f02e6a8bfd36ef348d37f'
D = Decimal
PROFILES = {'base': (D('1'), 1), 'medium': (D('1.5'), 2), 'high': (D('2'), 3)}
MODES = {'timed': 'action', 'relative04': 'relative04', 'trend05': 'trend05'}
FEE_FIELDS = ('open_commission', 'close_commission', 'close_commission_today')


def _require(condition, tag):
    if not condition:
        raise ValueError(f'COST46_{tag}')


def _check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-cost46.md').read_bytes()
    protocol, separator, _ = raw.partition('\n## 结果\n'.encode())
    _require(separator and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


def _scaled_schedule(fees, factor):
    _require(not any((fees.open_per_contract, fees.close_per_contract, fees.close_today_per_contract)),
             'UNSUPPORTED_NON_RATE_FEE')
    if factor == 1:
        return fees
    return replace(fees, open_rate=fees.open_rate*factor, close_rate=fees.close_rate*factor,
                   close_today_rate=fees.close_today_rate*factor,
                   source_id=f'{fees.source_id}:research-cost46-fee-{factor}')


def _costed_tape(minutes, factor):
    native = {}
    derived = {}
    tape = []
    for minute in minutes:
        facts = minute.execution.facts
        day = facts.trading_day
        if day in native:
            _require(native[day] == facts, 'DATED_TERMS_DRIFT')
        else:
            native[day] = facts
            derived[day] = replace(facts, fees=_scaled_schedule(facts.fees, factor))
        tape.append(replace(minute, execution=replace(minute.execution, facts=derived[day])))
    return tuple(tape)


def _input_identity(minutes):
    return payload_hash([asdict(row) for row in minutes])


def _verification_market(market, data, factor, ticks):
    # Authenticate market/witness before adding the hypothetical fee and quote controls.
    witness = timed.audit._physical_witnesses(market, data)
    days = {}
    for day, record in market['days'].items():
        terms = record['terms']
        _require(terms['commission_type'] == 'by_money', 'UNSUPPORTED_QUOTE_FEE')
        days[day] = dict(record, terms={**terms, **{key: str(D(terms[key])*factor) for key in FEE_FIELDS}})
    # AUDIT36's "tick" parameter is exclusively its per-leg price shift/slippage
    # amount. It is not used for the physical price lattice, P6 or the account.
    return dict(market, days=days, tick=D(market['tick'])*ticks), witness


def _profile_identity(factor, ticks):
    return f'subing_adaptive46_fee_x{factor}_adverse_{ticks}_physical_ticks_v1'


def _run(prepared, gate, data, actions, reference, mode, profile, factor, ticks):
    source = _profile_identity(factor, ticks)
    key = f'{mode}_{profile}'
    engine = timed._Timed.__new__(timed._Timed)
    engine._initialize(prepared, data, actions, key, timed.joint.longs._physical_crosses(prepared),
                       gate, timed.POLICY, long_factory=timed.timing.TimedLongReplay)
    base = engine.account
    _require(not base.tape and base.policy.fee_factor == 1 and base.policy.slippage_ticks == 1,
             'UNINITIALIZED_ACCOUNT_POLICY')
    account = type(base)(base.run_id, replace(base.policy, slippage_ticks=ticks), calendar=base.calendar)
    engine.account = engine.long.account = engine.short.engine.account = account
    engine.drive()
    run = timed.joint._account_report(engine, policy=timed.POLICY, scope=reference['scope'],
                                     input_hash=reference['input_signal_sha256'], applied_hash=engine.digest,
                                     entry_policy=reference['source_policies']['entry'],
                                     long_policy=timed.timing.POLICY)
    run.update(long_b19=_wire(engine.long.b19), long_timing=_wire(engine.long.timing),
               long_checks=_wire(engine.long.timing_checks), listing_archive_sha256=reference['listing_archive_sha256'],
               cost_policy=dict(id=source, fee_factor=str(factor), slippage_ticks=ticks))
    run['source_policies']['cost'] = source
    _require(run['action_sha256'] == reference['action_sha256'], 'ACTION_TAPE_DRIFT')
    return run


def _plans(run, market, tick, offset):
    """Recalculate P6 rounding, quoted protection, planned loss and margin from the archived close."""
    checks = []
    for request, (basis, plan) in run['account']['opening_plans'].items():
        at = datetime.fromisoformat(basis['bar_end'])
        minute = market['minutes'][at]
        terms = market['days'][minute[1]]['terms']
        direction = 1 if basis['side'] == 'LONG' else -1
        quote = D(minute[5]) + direction*offset
        reference = D(plan['execution_protection'])
        formula = D(plan['formula_price'])
        stop = reference - direction*offset
        multiplier = D(market['multiplier'])
        targets = plan['target_lots']
        fee_open = quote*multiplier*D(terms['open_commission'])
        fee_close = stop*multiplier*max(D(terms['close_commission']), D(terms['close_commission_today']))
        risk = direction*(quote-stop)*multiplier + fee_open + fee_close
        margin_mark = max(quote, D(market['days'][minute[1]]['prev']))
        margin = margin_mark*multiplier*D(terms[basis['side'].lower() + '_margin_ratio'])*targets
        _require(D(0) <= direction*(formula-reference) < tick and reference % tick == 0 and
                 stop == D(plan['exit_with_slippage']) and risk == D(plan['loss_per_lot']) and
                 targets*risk == D(plan['target_loss']) and margin == D(plan['required_margin']), 'P6_RECALCULATION')
        checks.append(dict(request_id=request, at=basis['bar_end'], pricing_day=minute[1], entry_quote=quote,
                           exit_quote=stop, native_tick=tick, fee_open=fee_open, fee_close=fee_close, risk_per_lot=risk))
    return checks


def _rejections(run, proof, market, offset):
    candidates = {row['request_id']: row for row in run['candidates'] if row.get('request_id')}
    record = run['account']['account']['order_events']
    rejected = [(x['decision_id'], datetime.fromisoformat(x['at']), x['reason'])
                for x in record if x['status'] == 'REJECTED' and x['decision_id'] in candidates]
    seen = set()
    rows = []
    for item in proof['rejected_orders']:
        key = item['decision_id'], datetime.fromisoformat(item['at']), item['reason']
        candidate = candidates[key[0]]
        at, reason = key[1:]
        direction = 1 if candidate['side'] == 'LONG' else -1
        minute = market['minutes'][at]
        high, low, close, volume = map(D, minute[3:7])
        quote = close + direction*offset
        day = market['days'][minute[1]]
        lower, upper = D(day['lower']), D(day['upper'])
        _, plan = run['account']['opening_plans'][key[0]]
        verified = {
            'SLIPPAGE_OUTSIDE_BAR': volume > 0 and lower <= quote <= upper and not low <= quote <= high,
            'LOCKED_LIMIT': (direction == 1 and low == upper or direction == -1 and high == lower) and volume > 0,
            'EXCHANGE_LIMIT': not lower <= quote <= upper and volume > 0,
            'ZERO_VOLUME': volume == 0,
            'INSUFFICIENT_VOLUME_FOR_OPEN': 0 < volume < plan['target_lots'],
            'P6_STOP_ALREADY_REACHED': (close-D(plan['formula_price']))*direction <= 0,
        }.get(reason)
        _require(verified is True and at > datetime.fromisoformat(candidate['confirmed_at']) and key not in seen,
                 'UNSUPPORTED_REJECTION_' + reason)
        seen.add(key)
        rows.append(dict(item, observed_close=close, adverse_quote=quote, low=low, high=high,
                         first_known_at=item['at'], quote_check='VERIFIED'))
    _require(seen == set(rejected) and len(seen) == len(rejected), 'REJECTION_COVERAGE')
    return rows


def _replace_run_id(value, run_id):
    if isinstance(value, str):
        return value.replace(run_id, 'RUN')
    if isinstance(value, list):
        return [_replace_run_id(item, run_id) for item in value]
    if isinstance(value, dict):
        return {_replace_run_id(key, run_id): _replace_run_id(item, run_id) for key, item in value.items()}
    return value


def _check_reference(reference, run):
    keys = ('summary', 'candidates', 'fills', 'rounds', 'pauses', 'recoveries', 'account',
            'action_sha256', 'market_sha256', 'day_loss_triggers', 'transfers', 'time_exits', 'long_b19', 'long_timing')
    for key in keys:
        _require(_replace_run_id(reference[key], reference['run_id']) ==
                 _replace_run_id(run[key], run['run_id']), 'REFERENCE_PARITY_' + key)


def _comparison(base, stressed):
    first, second = base['metrics'], stressed['metrics']
    run, other = base['run'], stressed['run']
    keys = ('scope', 'crossings', 'calendar_sha256', 'execution_version', 'market_sha256')
    _require(all(first[key] == second[key] for key in keys) and run['action_sha256'] == other['action_sha256'] and
             tuple(first['settlement']['daily']) == tuple(second['settlement']['daily']), 'COST_PAIR_IDENTITY')
    difference = {day: D(second['settlement']['daily'][day]) - D(value)
                  for day, value in first['settlement']['daily'].items()}
    return dict(net_change=D(second['net'])-D(first['net']), settlement_difference=difference,
                requests_change=other['summary']['requests']-run['summary']['requests'],
                opens_change=other['summary']['autonomous_entries']-run['summary']['autonomous_entries'],
                rejected_change=len(stressed['rejections'])-len(base['rejections']),
                fee_change=D(other['summary']['fees'])-D(run['summary']['fees']),
                minutely_drawdown_change=D(other['summary']['max_drawdown'])-D(run['summary']['max_drawdown']))


def _window(batch, archive):
    prepared, gate, market, *_ = learning._window(batch)
    _require(len(prepared[2]) == len(gate.data[0]) and prepared[2] == gate.data[0], 'PHYSICAL_TAPE')
    original_hash = _input_identity(gate.data[0])
    original_tick = D(market['tick'])
    tapes = {}
    for mode, column in MODES.items():
        actions = learning._actions(archive['decisions'], column)
        tapes[mode] = tuple(dict(row, at=datetime.fromisoformat(row['at']),
                                 last_reference=datetime.fromisoformat(row['last_reference'])) for row in actions)
    output = {}
    for profile, (factor, ticks) in PROFILES.items():
        tape = _costed_tape(gate.data[0], factor)
        derived_hash = _input_identity(tape)
        _require((derived_hash == original_hash) == (factor == 1), 'DERIVED_TAPE_IDENTITY')
        data = (tape, *gate.data[1:])
        active = prepared[:2] + (tape,) + prepared[3:]
        active_gate = copy(gate)
        active_gate.data = data
        active_gate.work = copy(gate.work)
        active_gate.work._load_market(data)
        audit_market, witness = _verification_market(market, data, factor, ticks)
        scenarios = {}
        for mode, actions in tapes.items():
            reference = archive['accounts'][mode]['run']
            run = _run(active, active_gate, data, actions, reference, mode, profile, factor, ticks)
            if profile == 'base':
                _check_reference(reference, run)
            proof = timed.audit._reconcile(run, audit_market, *witness)
            metrics = evaluation.evaluate(run, proof)
            plans = _plans(run, audit_market, original_tick, original_tick*ticks)
            rejections = _rejections(run, proof, market, original_tick*ticks)
            scenarios[mode] = dict(run=run, proof=proof, metrics=metrics, rejected_reasons=dict(
                Counter(x['reason'] for x in rejections)), plan_cost_checks=plans, rejections=rejections,
                identical_to_archived_base=profile == 'base')
        output[profile] = dict(original_minute_sha256=original_hash, derived_minute_sha256=derived_hash,
                               native_tick=original_tick, profile_id=_profile_identity(factor, ticks),
                               estimated_rates_sha256=payload_hash({key: row['terms']
                                                                   for key, row in audit_market['days'].items()}),
                               policies=scenarios)
        if profile != 'base':
            output[profile]['paired'] = {mode: _comparison(output['base']['policies'][mode], item)
                                         for mode, item in scenarios.items()}
    return output


def report(batches=(36, 37, 40)):
    _check_plan()
    _require(len(set(batches)) == len(batches) and set(batches) <= {36, 37, 40} and bool(batches), 'BATCH_SCOPE')
    archived = evidence._checked(ROOT, f'output/subing-adaptive-41/learning/{LEARNING}.json', LEARNING)
    _require(archived['plan'] == learning.PLAN, 'LEARNING_PLAN')
    return _wire(dict(plan=PLAN, development_only=True, learning_sha256=LEARNING,
                      windows={str(batch): _window(batch, archived['windows'][str(batch)]) for batch in batches}))


def store(result):
    raw = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    path = OUTPUT / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as file:
            file.write(raw)
    _require(path.read_bytes() == raw, 'REPORT_DIGEST')
    return path


if __name__ == '__main__':
    result = report()
    print(store(result))
    for batch, profiles in result['windows'].items():
        for name, profile in profiles.items():
            print(batch, name, {mode: (item['run']['summary']['autonomous_entries'],
                                      item['run']['summary']['final_equity_change'], item['rejected_reasons'])
                                for mode, item in profile['policies'].items()}, flush=True)
