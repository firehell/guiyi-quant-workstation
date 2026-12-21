"""Audit exits on the frozen, opened JM2605 multi-direction training tape."""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.account import SubmitExit
from scripts.research import subing_joint36 as joint
from scripts.research import subing_original_center33 as center


SHA36 = '8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd'
ROOT = Path(__file__).resolve().parents[2]
SAVED = ROOT / 'output/subing-original-evidence-36/joint' / (SHA36 + '.json')
OUTPUT = ROOT / 'output/subing-original-evidence-37/exit'
CONTRACT, TICK = joint.CONTRACT, joint.TICK
LOCAL = timezone(timedelta(hours=8))
SIDE = {'LONG': D(1), 'SHORT': D(-1)}
P9 = 'P9_MANAGEMENT_CLOSE_REACHED_INITIAL_PROTECTION'
B19 = 'B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21'
P14 = 'P14_CURRENT_15M_OR_30M_LOSS_AT_1450'
T6 = 'T6_SIX_FULL_60M_AFTER_HANDOVER_CURRENT_REMAINING_LOSS'
EMA_GROUP = 'MANAGING_EMA21'
TECHNICAL = {
    'JM_15M_FIRST_PREVIOUS_LOW': 'FIRST_PREVIOUS_LOW',
    'O3_SECOND_PREVIOUS_LOW': 'SECOND_PREVIOUS_LOW',
    'S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH': 'FIRST_PREVIOUS_HIGH',
    'S1_SECOND_PREVIOUS_HIGH_KEEP_ONE': 'SECOND_PREVIOUS_HIGH',
}


def _clock(value):
    return datetime.fromisoformat(value)


def _category(reasons):
    for reason, label in ((P9, 'INITIAL_PROTECTION'), (B19, EMA_GROUP), (P14, '1450_REMAINING_LOSS'),
                          (T6, 'SIX_HOURS_REMAINING_LOSS'), *TECHNICAL.items()):
        if reason in reasons:
            return label
    if any(reason.startswith('A20') for reason in reasons):
        return 'ADVERSE_MACD'
    raise ValueError(f'EXIT37_UNCLASSIFIED_EXIT:{reasons}')


def _cross(previous, current):
    old, new = (values['dif']-values['dea'] for values in (previous, current))
    return 'GOLDEN' if old <= 0 < new else 'DEATH' if old >= 0 > new else 'NONE'


def _recalculate_indicators(warm, rows, minutes):
    if not warm:
        raise ValueError('EXIT37_FACTOR_WARMUP_MISSING')
    fast = slow = ema21 = warm[0].close
    dea = D(0)

    def update(close, fast, slow, ema21, dea):
        fast += (close-fast)*2/13
        slow += (close-slow)*2/27
        ema21 += (close-ema21)/11
        dif = fast-slow
        dea += (dif-dea)/5
        return fast, slow, ema21, dea, dif

    for bar in warm[1:]:
        fast, slow, ema21, dea, _ = update(bar.close, fast, slow, ema21, dea)
    checks, worst = {}, {'ema': D(0), 'dif': D(0), 'dea': D(0)}
    for at, source in rows.items():
        close = D(minutes[at][5])
        fast, slow, ema21, dea, dif = update(close, fast, slow, ema21, dea)
        observed = {'ema': ema21, 'dif': dif, 'dea': dea}
        for name, value in observed.items():
            retained = D(str(source[name]))
            difference = abs(value-retained)
            if difference > D('0.0000005'):
                raise ValueError(f'EXIT37_FACTOR_DRIFT:{name}:{at}')
            worst[name] = max(worst[name], difference)
        checks[at] = observed
    return checks, dict(warm_bars=len(warm), verified_15m_bars=len(rows), max_absolute_error=worst)


def _quote(witness, row, terms, *, side, opening, tick):
    buy = (side == 'LONG') == opening
    price = D(row[5]) + (tick if buy else -tick)
    high, low = D(row[3]), D(row[4])
    upper, lower = D(terms['upper']), D(terms['lower'])
    if not row[6]:
        return price, 'ZERO_VOLUME'
    if buy and low == upper or not buy and high == lower:
        return price, 'LOCKED_LIMIT'
    if not lower <= price <= upper:
        return price, 'EXCHANGE_LIMIT'
    if not low <= price <= high:
        return price, 'SLIPPAGE_OUTSIDE_BAR'
    if witness.minimum_order is None or witness.maximum_order is None:
        return price, 'ORDER_BOUNDS_UNPROVEN'
    return price, None


class _Market:
    def __init__(self, data, verified):
        tape, self.clocks, warmth, frame, identity = data
        if identity != verified['source'] or len(tape) != 14715 or len(self.clocks) != 43:
            raise ValueError('EXIT37_DATA_SCOPE')
        self.rows = verified['minutes']
        self.terms = verified['days']
        self.index = {bar.received_at: bar for bar in tape}
        self.times = tuple(sorted(self.index))
        self.position = {at: index for index, at in enumerate(self.times)}
        self.tick = D(verified['tick'])
        self.multiplier = D(verified['multiplier'])
        self.candles = frame['15m']
        self.previous = dict(zip(tuple(self.candles)[1:], tuple(self.candles)[:-1], strict=True))
        self.indicators, self.factor_check = _recalculate_indicators(warmth['15m'], self.candles, self.rows)

    def economics(self, fill, opening):
        at = _clock(fill['fill_at'])
        witness = self.index[at]
        market = self.rows[at]
        terms = self.terms[market[1]]
        side, size = fill['side'], fill['quantity']
        price, blocked = _quote(witness, market, terms, side=side, opening=opening is None, tick=self.tick)
        if opening is None:
            offset, gross = 'open', D(0)
        else:
            offset = 'close_today' if fill['trading_day'] == opening['trading_day'] else 'close'
            gross = SIDE[side] * (price - D(opening['price'])) * size * self.multiplier
        rate = terms['terms'][{'open': 'open_commission', 'close': 'close_commission',
                               'close_today': 'close_commission_today'}[offset]]
        fee = price * self.multiplier * size * D(rate)
        bar = witness.execution.bar
        facts = witness.execution.facts
        if (blocked or fill['contract'] != CONTRACT or fill['bar_source'] != bar.source_identity
                or fill['execution_source'] != facts.source_id or fill['fee_source'] != facts.fees.source_id
                or _clock(fill['bar_end']) != at or fill['trading_day'] != market[1] or size > market[6]
                or not witness.minimum_order <= size <= witness.maximum_order or offset != fill['fee_kind']
                or (price, fee, gross) != tuple(D(fill[k]) for k in ('price', 'fee', 'gross'))):
            raise ValueError(f"EXIT37_FILL_ECONOMICS:{fill['fill_id']}")
        return price, fee, gross

    def snapshot(self, at, side):
        current, previous_at = self.candles[at], self.previous[at]
        prior = self.candles[previous_at]
        close = D(self.rows[at][5])
        if D(current['close']) != close or D(prior['close']) != D(self.rows[previous_at][5]):
            raise ValueError('EXIT37_MANAGER_CLOSE_PRICE')
        adverse = 'DEATH' if side == 'LONG' else 'GOLDEN'
        prior_macd = {name: D(str(prior[name])) for name in ('dif', 'dea')}
        current_macd = {name: D(str(current[name])) for name in ('dif', 'dea')}
        cross = _cross(prior_macd, current_macd)
        if cross != _cross(self.indicators[previous_at], self.indicators[at]):
            raise ValueError('EXIT37_MANAGING_MACD_ROUNDING_DIVERGENCE')
        threshold = D(prior['low'] if side == 'LONG' else prior['high'])
        ema = D(str(current['ema']))
        through_ema = (close-ema)*SIDE[side] < 0
        if through_ema != ((close-self.indicators[at]['ema'])*SIDE[side] < 0):
            raise ValueError('EXIT37_MANAGING_EMA_ROUNDING_DIVERGENCE')
        return dict(at=at, confirmed_at=at+TICK, frequency='15m', close=close, ema21=ema,
                    previous_at=previous_at, previous_threshold=threshold,
                    previous_break=(close-threshold)*SIDE[side] < 0, strict_ema=through_ema,
                    cross=cross, adverse_cross=cross == adverse)

    def first_exit_minute(self, obligation, filled_at, side, events):
        source = obligation.confirmed_at
        attempts = []
        first = bisect_right(self.times, source)
        last = self.position[filled_at]
        for at in self.times[first:last+1]:
            row, witness = self.rows[at], self.index[at]
            if at <= witness.facts_known_at:
                continue
            _, why = _quote(witness, row, self.terms[row[1]], side=side, opening=False, tick=self.tick)
            if why is None and not witness.minimum_order <= obligation.quantity <= witness.maximum_order:
                why = 'ORDER_VOLUME_OUT_OF_BOUNDS'
            if at < filled_at:
                if why is None or not any(event['status'] == 'UNFILLED' and _clock(event['at']) == at
                                          and event['reason'] == why for event in events):
                    raise ValueError('EXIT37_EARLIER_EXECUTABLE_OR_UNEXPLAINED_WAIT')
                attempts.append(dict(at=at, reason=why))
            elif why is not None:
                raise ValueError('EXIT37_BLOCKED_RECEIPT')
        if filled_at <= source or len([event for event in events if event['status'] == 'FILLED']) != 1:
            raise ValueError('EXIT37_EXIT_NOT_AT_FIRST_LEGAL_MINUTE')
        return attempts


def _management_views(run):
    reports = defaultdict(dict)
    for side, rows in run['management'].items():
        for row in rows:
            if row['at'] in reports[side]:
                raise ValueError('EXIT37_DUPLICATE_MANAGER_VIEW')
            reports[side][row['at']] = row
    return reports


def _reduce_proof(group, trigger, quantity, order, first):
    if group in ('FIRST_PREVIOUS_HIGH', 'FIRST_PREVIOUS_LOW'):
        return trigger['previous_break'] and first is None and order.action == 'REDUCE' and order.quantity == 1 and quantity > 1
    if group == 'SECOND_PREVIOUS_LOW':
        return (trigger['previous_break'] and first is not None and first < trigger['confirmed_at']
                and order.action == 'CLEAR' and order.quantity == quantity)
    if group == 'SECOND_PREVIOUS_HIGH':
        return (trigger['previous_break'] and first is not None and first < trigger['confirmed_at']
                and order.action == 'REDUCE' and order.quantity == quantity-1)
    return None


def _round(round_, fills, market, plans, obligations, events, commands, manager_reports):
    legs = [fills[identity] for identity in round_['fill_ids']]
    opened, *closing = legs
    side = opened['side']
    position_id = round_['round_id']
    opening_at, last_at = _clock(opened['fill_at']), _clock(closing[-1]['fill_at'])
    if (opened['decision_id'] != position_id or opened['action'] != 'OPEN' or side != round_['side']
            or _clock(round_['closed_at']) != last_at or closing[-1]['action'] != 'CLEAR'
            or any(fill['side'] != side or fill['action'] == 'OPEN' for fill in closing)):
        raise ValueError('EXIT37_ROUND_OWNERSHIP')
    _, open_fee, _ = market.economics(opened, None)
    ordered = events[position_id]
    opening_pending, = (event for event in ordered if event['status'] == 'PENDING')
    basis, plan = plans[position_id]
    signal = _clock(basis['bar_end'])
    if (_clock(opening_pending['at']) != signal+TICK or opening_at <= signal+TICK or basis['side'] != side
            or basis['frequency'] != '15m' or basis['contract'] != CONTRACT
            or D(plan['formula_price']) <= 0 or plan['target_lots'] != opened['quantity']):
        raise ValueError('EXIT37_ENTRY_ORDER_OR_PLAN')
    stop = D(plan['formula_price'])
    quantity = opened['quantity']
    recorded, timings, economics = {}, [], []
    first = None
    for fill in closing:
        price, fee, gross = market.economics(fill, opened)
        fill_at = _clock(fill['fill_at'])
        order = obligations[fill['decision_id']]
        order_events = events[order.intent_id]
        pending, = (event for event in order_events if event['status'] == 'PENDING')
        group = _category(order.reasons)
        trigger_at = order.confirmed_at - TICK
        if (order.position_id != position_id or order.contract != CONTRACT
                or order.action != fill['action'] or order.quantity != fill['quantity']
                or order.remaining != order.quantity or _clock(pending['at']) != order.confirmed_at
                or fill_at <= trigger_at or trigger_at <= opening_at or order.intent_id in recorded):
            raise ValueError('EXIT37_EXIT_ORDER_OR_QUANTITY')
        delayed = market.first_exit_minute(order, fill_at, side, order_events)
        if group == '1450_REMAINING_LOSS':
            row = market.rows[trigger_at]
            floating = (D(row[5])-D(opened['price']))*SIDE[side]*quantity*market.multiplier
            session = market.clocks[market.index[trigger_at].execution.bar.trading_day]['15m'].sessions[-1]
            if (trigger_at.astimezone(LOCAL).time() != time(14, 50) or not session[0] < trigger_at <= session[1]
                    or floating >= 0 or order.action != 'CLEAR' or order.quantity != quantity):
                raise ValueError('EXIT37_TAIL_TRIGGER')
            trigger = dict(at=trigger_at, confirmed_at=order.confirmed_at, frequency='1m', managerial_frequency='15m',
                           close=D(row[5]), residual_gross=floating)
        else:
            trigger = market.snapshot(trigger_at, side)
            command = commands.get((position_id, trigger_at))
            if not command or D(command['close']) != trigger['close'] or command['frequency'] != '15m':
                raise ValueError('EXIT37_MISSING_ACTIVE_MANAGEMENT_CLOSE')
            through_stop = (trigger['close']-stop)*SIDE[side] <= 0
            trigger['initial_protection'] = stop
            if group in ('INITIAL_PROTECTION', EMA_GROUP):
                required = 'INITIAL_PROTECTION' if through_stop else EMA_GROUP if trigger['strict_ema'] else None
                proven = group == required and order.action == 'CLEAR' and order.quantity == quantity
            elif group == 'ADVERSE_MACD':
                proven = trigger['adverse_cross'] and order.action == 'REDUCE' and order.quantity == 1 and quantity > 1
            else:
                proven = _reduce_proof(group, trigger, quantity, order, first)
            if not proven or group not in ('INITIAL_PROTECTION', EMA_GROUP) and (
                    through_stop or trigger['strict_ema']):
                raise ValueError(f'EXIT37_MARKET_OR_PRIORITY_DIVERGENCE:{position_id}:{trigger_at}')
        if group in ('FIRST_PREVIOUS_HIGH', 'FIRST_PREVIOUS_LOW'):
            first = fill_at
        quantity -= fill['quantity']
        if (order.action == 'CLEAR') != (quantity == 0):
            raise ValueError('EXIT37_FLAT_RECEIPT_IDENTITY')
        allocated_open_fee = open_fee * fill['quantity'] / opened['quantity']
        economics.append((gross, fee, allocated_open_fee))
        title = dict(at=fill_at, quantity=fill['quantity'], remaining=quantity, price=price, gross=gross,
                     close_fee=fee, allocated_open_fee=allocated_open_fee, net=gross-fee-allocated_open_fee,
                     offset=fill['fee_kind'])
        timings.append(dict(group=group, obligation=asdict(order), trigger=trigger, fill=title, attempts=delayed))
        recorded[order.intent_id] = order
    gross = sum(item[0] for item in economics)
    all_fees = open_fee + sum(item[1] for item in economics)
    if quantity or (gross, all_fees) != (D(round_['gross']), D(round_['fees'])):
        raise ValueError('EXIT37_ROUND_NET')
    if set(recorded) != {ident for ident, order in obligations.items() if order.position_id == position_id}:
        raise ValueError('EXIT37_EXIT_OBLIGATION_MISSING_OR_ORPHANED')
    evidence = _holding_prefix(position_id, opened, last_at, market, stop, timings, commands, manager_reports)
    entry = dict(at=opening_at, signal_at=signal, known_at=signal+TICK, quantity=opened['quantity'],
                 price=D(opened['price']), signal_close=D(market.rows[signal][5]), fee=open_fee,
                 initial_protection=stop, first_eligible_at=market.times[bisect_right(market.times, signal+TICK)])
    if entry['first_eligible_at'] != opening_at:
        raise ValueError('EXIT37_LATE_OPEN_RECEIPT')
    return dict(round_id=position_id, side=side, opening=entry, exits=timings, terminal_group=timings[-1]['group'],
                gross=gross, fees=all_fees, net=gross-all_fees,
                market_minutes=market.position[last_at]-market.position[opening_at],
                wall_minutes=(last_at-opening_at).total_seconds()/60, **evidence)


def _holding_prefix(identity, opened, last_at, market, stop, timings, commands, manager_reports):
    side = opened['side']
    entry_at, entry_price = _clock(opened['fill_at']), D(opened['price'])
    starts = {item['trigger']['at']: item for item in timings}
    filled = {item['fill']['at']: item['fill']['quantity'] for item in timings}
    earliest_gap = None
    max_favorable = max_adverse = D(0)
    remaining = opened['quantity']
    checkpoints, tail = [], []
    first = clear_pending = previous_close = None
    structural_breaks = intervening = 0
    pulled_back = False
    for at in market.times[market.position[entry_at]+1:market.position[last_at]]:
        row = market.rows[at]
        remaining -= filled.get(at, 0)
        close = D(row[5])
        floating = SIDE[side]*(close-entry_price)
        max_favorable, max_adverse = max(max_favorable, floating), min(max_adverse, floating)
        given = starts.get(at)
        if at in market.candles and clear_pending is None:
            command = commands.get((identity, at))
            bar = market.snapshot(at, side)
            if (command is None or _clock(command['confirmed_at']) != at+TICK
                    or command['frequency'] != '15m' or D(command['close']) != close):
                raise ValueError('EXIT37_UNEXPLAINED_MANAGEMENT_CLOCK')
            p9_crossed = (close-stop)*SIDE[side] <= 0
            expected = 'INITIAL_PROTECTION' if p9_crossed else EMA_GROUP if bar['strict_ema'] else None
            view = manager_reports[side].get(at.isoformat())
            if expected is not None and (given is None or given['group'] != expected):
                raise ValueError('EXIT37_MISSING_STRONG_EXIT')
            if view and view['status'] == 'WAIT_EVIDENCE' and earliest_gap is None:
                earliest_gap = dict(at=at, reasons=view['reasons'], price=close, ema21=bar['ema21'],
                                    previous_threshold=bar['previous_threshold'], remaining=remaining)
            if bar['previous_break']:
                structural_breaks += 1
            elif first is not None:
                intervening += 1
                pulled_back = pulled_back or (side == 'SHORT' and previous_close is not None and close < previous_close)
            if given and given['group'] in ('FIRST_PREVIOUS_HIGH', 'FIRST_PREVIOUS_LOW'):
                first = given['fill']['at']
                if structural_breaks != 1:
                    raise ValueError('EXIT37_PREVIOUS_EXTREME_WRONG_CHRONOLOGY')
            # The first receipt has to precede a later protection. Closing above/below the
            # previous extreme in the opposite direction once is insufficient to force an exit.
            if given and given['group'] in ('SECOND_PREVIOUS_HIGH', 'SECOND_PREVIOUS_LOW'):
                if (first is None or first >= bar['confirmed_at'] or structural_breaks != 2
                        or side == 'LONG' and (intervening not in (0, 3) or close <= bar['ema21'])
                        or side == 'SHORT' and not pulled_back):
                    raise ValueError('EXIT37_SECOND_BREAK_WITHOUT_EVIDENCE')
            previous_close = close
            checkpoints.append(dict(**bar, quantity=remaining, observed_previous_breaks=structural_breaks,
                                    nonbreak_closes_since_first=intervening, short_pulled_back=pulled_back,
                                    actual_group=given['group'] if given else None,
                                    recorded_status=view['status'] if view else 'LONG_B19_TRACE_RECOVERED',
                                    recorded_reasons=view['reasons'] if view else ()))
        if at.astimezone(LOCAL).time() == time(14, 50):
            if clear_pending is None and floating < 0 and (given is None or given['group'] != '1450_REMAINING_LOSS'):
                raise ValueError(f'EXIT37_P14_LOSS_WITHOUT_EXIT:{identity}:{at}')
            tail.append(dict(at=at, quantity=remaining, residual_gross=floating*remaining*market.multiplier,
                             action=given['group'] if given else 'CHECK_ONLY'))
        if given and given['obligation']['action'] == 'CLEAR':
            clear_pending = given
    return dict(holding_prefix=checkpoints, tail_checks=tail, first_unproven=earliest_gap,
                maximum_favorable_close_points=max_favorable, maximum_adverse_close_points=max_adverse)


def _bundle():
    raw = SAVED.read_bytes()
    if sha256(raw).hexdigest() != SHA36:
        raise ValueError('EXIT37_FROZEN_JOINT_HASH')
    report = json.loads(raw)
    if report['policy'] != joint.POLICY or set(report['accounts']) != {'base', 'candidate', 'aligned'}:
        raise ValueError('EXIT37_FROZEN_JOINT_SCOPE')
    return report


def _summaries(rounds):
    terminal, legs = {}, {}
    for row in rounds:
        group = terminal.setdefault(row['terminal_group'], dict(rounds=0, losses=0, net=D(0), fees=D(0)))
        group['rounds'] += 1
        group['losses'] += row['net'] < 0
        group['net'] += row['net']
        group['fees'] += row['fees']
        for part in row['exits']:
            leg = legs.setdefault(part['group'], dict(fills=0, quantity=0, net=D(0)))
            leg['fills'] += 1
            leg['quantity'] += part['fill']['quantity']
            leg['net'] += part['fill']['net']
    if sum(g['net'] for g in terminal.values()) != sum(g['net'] for g in legs.values()):
        raise ValueError('EXIT37_ATTRIBUTION_SUM')
    return dict(rounds=len(rounds), losses=sum(r['net'] < 0 for r in rounds),
                market_minutes_le_60=sum(r['market_minutes'] <= 60 for r in rounds),
                maximum_favorable_close_le_zero=sum(r['maximum_favorable_close_points'] <= 0 for r in rounds),
                initial_fee=sum(r['opening']['fee'] for r in rounds),
                exit_attempts_blocked=sum(len(part['attempts']) for r in rounds for part in r['exits']),
                ema_priority_over_previous_break=sum(part['group'] == EMA_GROUP and part['trigger']['previous_break']
                                                     for r in rounds for part in r['exits']),
                ema_priority_over_adverse_cross=sum(part['group'] == EMA_GROUP and part['trigger']['adverse_cross']
                                                    for r in rounds for part in r['exits']),
                by_terminal_reason=terminal, by_exit_leg_reason=legs)


def _contrast(accounts, original):
    anchors = {key: {(r['side'], r['opening']['signal_at']): r for r in run['rounds']}
               for key, run in accounts.items()}
    for key, account in accounts.items():
        for row in account['rounds']:
            anchor = row['side'], row['opening']['signal_at']
            contrast = {}
            for other, target in anchors.items():
                if other == key:
                    continue
                counterpart = target.get(anchor)
                if counterpart is None:
                    signal, = (r for r in original[other]['candidates']
                               if r['side'] == anchor[0] and _clock(r['at']) == anchor[1])
                    contrast[other] = dict(at=anchor[1], action=signal['action'], status=signal['result'])
                    continue
                left, right = row['exits'], counterpart['exits']
                shape = lambda item: (item['group'], item['trigger']['at'], item['fill']['at'],
                                      item['fill']['quantity'], item['fill']['price'])
                if (row['opening']['at'], row['opening']['price']) != (
                        counterpart['opening']['at'], counterpart['opening']['price']):
                    contrast[other] = dict(at=min(row['opening']['at'], counterpart['opening']['at']),
                                           status='OPENING_RECEIPT_DIFFERS')
                else:
                    prefix = next((i for i, (a, b) in enumerate(zip(left, right)) if shape(a) != shape(b)),
                                  min(len(left), len(right)))
                    at = [t[prefix]['trigger']['at'] for t in (left, right) if prefix < len(t)]
                    contrast[other] = (dict(at=min(at), status='EXIT_PREFIX_DIFFERS') if at
                                       else dict(status='SAME_EXIT_PATH'))
            row['first_cross_account_difference'] = contrast


def audit():
    frozen = _bundle()['accounts']
    options = joint.inputs.signals()
    prepared = joint.ledger.longs._prepared()
    data = joint.shorts.archive.old.previous.archive._archive()
    market = _Market(data, center.checked_market())
    result = {}
    for key, account in frozen.items():
        replay = joint._Joint(prepared, data, joint._choices(options, key), key).drive()
        if joint._report(replay) != account:
            raise ValueError(f'EXIT37_REPLAY_DRIFT:{key}')
        if account['account']['management_handovers'] or account['day_loss_triggers']:
            raise ValueError('EXIT37_NON15M_OR_DAILY_CLEAR_OUTSIDE_SNAPSHOT')
        submits = [command.obligation for command in replay.account.tape if isinstance(command, SubmitExit)]
        native = [exit_ for _, _, exit_ in replay.account.management_closes.values() if exit_ is not None]
        obligations = {order.intent_id: order for order in (*submits, *native)}
        if len(obligations) != len(submits)+len(native):
            raise ValueError('EXIT37_DUPLICATE_INTENT')
        fills = {item['fill_id']: item for item in account['fills']}
        events = defaultdict(list)
        for item in account['account']['account']['order_events']:
            events[item['decision_id']].append(item)
        commands = {(item['command']['position_id'], _clock(item['command']['bar_end'])): item['command']
                    for item in account['account']['management_closes']}
        rounds = [
            _round(item, fills, market, account['account']['opening_plans'], obligations,
                   events, commands, _management_views(account))
            for item in account['rounds']
        ]
        used_fills = {f for row in account['rounds'] for f in row['fill_ids']}
        if (used_fills != set(fills) or len(set(obligations)) != sum(len(row['exits']) for row in rounds)
                or sum(row['net'] for row in rounds) != D(account['summary']['final_equity_change'])):
            raise ValueError('EXIT37_UNUSED_FILL_INTENT_OR_EQUITY')
        result[key] = dict(journal_sha256=account['journal_sha256'], rounds=rounds,
                           long_b19=replay.long.b19, totals=_summaries(rounds))
    _contrast(result, frozen)
    return _wire(dict(input_sha256=SHA36, source_run=center.REFERENCE, market_sha256=center.REFERENCE_SHA,
                      native_sha256=center.NATIVE_SHA, factor_check=market.factor_check, accounts=result))


def store(report):
    raw = json.dumps(report, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    target = OUTPUT / (sha256(raw).hexdigest() + '.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with target.open('xb') as f:
            f.write(raw)
    if target.read_bytes() != raw:
        raise ValueError('EXIT37_EVIDENCE_DRIFT')
    return target


if __name__ == '__main__':
    result = audit()
    print(store(result), json.dumps({key: value['totals'] for key, value in result['accounts'].items()},
                                   ensure_ascii=False))
