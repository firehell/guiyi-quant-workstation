"""Audit the already-answered March JM2605 path and compare an independent episode."""
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_casebook as casebook
from scripts.research import subing_original_review01_replay as tape01

ROOT = casebook.ROOT
OUTPUT = ROOT/'output/subing-original-82/march'
CASE = tape01.CASE
blind = tape01.blind
ARCHIVE = blind.OUTPUT/'holding'/CASE
REVIEW = ARCHIVE/'chart-review-through-1500'
PLAN = '55e32a438f14f405d6de17900ab29c8d56ffae689284a3966da8c254815f0d96'
TICK = blind.TIME_TICK
NIGHT = ('next-30m','next-30m-0002','next-30m-0003')


def at(stamp):
    return datetime.fromisoformat(stamp).astimezone(UTC)


SIGNAL = at('2026-03-02T11:30:00+08:00')


def require(ok, why):
    if not ok:
        raise ValueError('MARCH82_' + why)


def replay_owner(case, frozen, identity, anchor, minutes, receipt):
    """Apply exactly the original owner opening and closing authority to the old study."""
    study = blind.Study(case, frozen, identity)
    study.open_requests(anchor)
    require(not study.owner.fills and not study.model.pending_opens, 'OPEN_PENDING')
    clear = receipt['result']['order']
    expected = receipt['result']['opening_and_closing_fills']
    close_clock = at(clear['confirmed_at'])
    receipts = []
    previous = None
    for minute in minutes:
        candle = minute.execution.bar
        if previous and previous < close_clock < candle.bar_end:
            require(study.owner.positions[blind.CONTRACT].quantity == clear['remaining'] and
                    not study.owner.pending_exits, 'CUT_QUANTITY')
            intent = ExitObligation(**dict(clear, confirmed_at=close_clock, reasons=tuple(clear['reasons']),
                                           evidence_ids=tuple(clear['evidence_ids'])))
            study.owner.apply(SubmitExit(intent))
            require(study.owner.pending_exits[blind.CONTRACT].quantity == clear['quantity'] and
                    study.owner.positions[blind.CONTRACT].quantity == clear['remaining'], 'EXIT_PENDING')
        before = len(study.owner.fills)
        study.owner.apply(MinuteBatch((minute,)))
        for fill in study.owner.fills[before:]:
            receipts.append(asdict(fill))
        previous = candle.bar_end

    result = receipt['result']
    require(len(receipts)==len(expected)==2 and
            all(blind._wire(f) == {key:r[key] for key in f} for f,r in zip(receipts,expected,strict=True)), 'FILL_REPLAY')
    require(not study.owner.positions and not study.owner.pending_exits and not study.model.fills
            and study.owner.equity() == D(result['equity']) == D(result['cash'])
            and study.owner.equity() - study.policy.initial_cash == D(result['net_realized_pnl']), 'ACCOUNT_TOTALS')
    return receipts, [asdict(x) for x in study.owner.order_events]


def check_legs(fills, orders, bound_minutes, close_order):
    opened, closed = fills
    require(at(opened['fill_at']) > SIGNAL and at(closed['fill_at']) > at(close_order['confirmed_at'])
            and (opened['action'],closed['action']) == ('OPEN','CLEAR')
            and opened['quantity'] == closed['quantity'] == close_order['quantity']==4
            and closed['decision_id'] == close_order['intent_id']
            and closed['trading_day'] != opened['trading_day'] and closed['fee_kind'] == 'close', 'LEG_IDENTITY')
    for leg in fills:
        minute = bound_minutes[at(leg['fill_at'])]
        candle, terms = minute.execution.bar, minute.execution.facts
        sign = 1 if leg['action']=='OPEN' else -1
        require(candle.physical_contract == leg['contract'] == blind.CONTRACT and
                candle.source_identity == leg['bar_source'] and terms.source_id == leg['execution_source']
                and minute.received_at == candle.bar_end == at(leg['bar_end'])
                and candle.low <= D(leg['price']) <= candle.high
                and D(leg['price']) == candle.close + sign*terms.tick_size
                and D(leg['fee']) == terms.fees.amount(leg['fee_kind'], D(leg['price']), terms.multiplier)*leg['quantity'],
                'MINUTE_AND_COST')
        events = [x for x in orders if x['decision_id']==leg['decision_id']]
        require([x['status'] for x in events] == ['PENDING','FILLED']
                and events[0]['at'] < events[1]['at'] == at(leg['fill_at']), 'ORDER_EVENT')


def minute_basis(minute):
    bar, terms = minute.execution.bar, minute.execution.facts
    return dict(at=bar.bar_end, received=minute.received_at, contract=bar.physical_contract,
                day=bar.trading_day, open=bar.open, high=bar.high, low=bar.low, close=bar.close, volume=bar.volume,
                interest=bar.open_interest, tick=terms.tick_size, multiplier=terms.multiplier,
                session_open=bar.session_open_at, day_close=bar.session_close_at, terms=terms.source_id,
                source=bar.source_identity)


def action_row(clock, phase, action, *, frequency, model, market=None, proof=None, answer_clock=None,
               before=4, after=4, quantity=0, new_frequency=None):
    return dict(at=clock, known=clock+TICK, phase=phase, action=action, frequency=frequency,
                model=model, market=market, proof=proof, answer_clock=answer_clock,
                quantity_before=before, quantity_after=after, intent_qty=quantity,
                new_frequency=new_frequency, pending=quantity if action in ('OPEN_LONG','CLEAR') else 0)


def owner_path():
    archive = casebook.Archive(ROOT)
    public = casebook.march(archive)
    case, frozen, anchor, tape, pairs, ids = tape01._read_tape(blind.OUTPUT)
    files, human, models = public['input'], public['human'], public['models']
    receipt, receipt_sha = blind.read_json(REVIEW/'closeout/receipt.json')
    handover, handover_sha = blind.read_json(REVIEW/'owner-handover.json')
    receipt_totals = receipt['result']
    require(receipt_sha == ids['closeout_receipt_sha256'] and
            models['given_owner_simulated_closeout'] == dict(receipt_totals,receipt_sha256=receipt_sha)
            and handover==human['handover'], 'RAW_RECEIPT')
    identities = {key:ids[key] for key in ('case_sha256','entry_owner_sha256','entry_model_sha256','protocol_sha256')}
    legs, orders = replay_owner(case, frozen, identities, anchor, tape, receipt)
    fills = receipt_totals['opening_and_closing_fills']
    raw_minutes = {m.execution.bar.bar_end:m for m in tape}
    require(len(raw_minutes)==files['execution_minutes_verified']==181, 'MINUTE_COVERAGE')
    check_legs(fills, orders, raw_minutes, receipt_totals['order'])

    entry = human['entry']
    require(at(case['cutoff'])==SIGNAL and entry['actual_volume']==entry['equal_volume']=='OPEN_LONG'
            and opening_model_is_flat(models), 'ENTRY_ORIGINAL')
    rows = [dict(action_row(SIGNAL,'BLIND_ENTRY','OPEN_LONG',frequency='15m',
                            model=models['frozen_entry'],market=files['entry'],proof=ids['entry_owner_sha256'],
                            answer_clock=at(entry['recorded_at']),before=0,after=0,quantity=4),
                 known=SIGNAL)]
    opened, closed = fills
    rows.append(dict(action_row(at(opened['fill_at']), 'RESEARCH_RECEIPT', 'OPEN_FILLED',
                                frequency='15m', model=None, proof=ids['opening_sha256'], before=0, after=4),
                     known=at(opened['fill_at'])))
    opening, _ = blind.read_json(ARCHIVE/'open.json')
    owner, independent = opening['projection'][f'{CASE}-holding-owner'], opening['projection'][f'{CASE}-holding-independent']
    require(owner['fills'][0] == {k:opened[k] for k in owner['fills'][0]} and independent['fills']==[]
            and independent['position']['quantity']==0, 'ORIGINAL_OPEN_PROJECTION')
    day_blind = files['steps'][:2]
    day_model = [files['preanswer_reference_only'][0]['model']['given_owner_position'],
                 *(x['decision'] for x in models['given_owner_15m_forecasts'])]
    for i,(previous,current) in enumerate(pairs['15m']):
        clock = at(current['bar_end'])
        if i<2:
            step, answer = day_blind[i], day_blind[i]['human']
            require(step['market']==current and answer['action']=='HOLD' and
                    at(step['locked_at']) < at(answer['recorded_at']), 'BLIND_15M_SEAL')
            model = conditional(step)
            row = action_row(clock,'BLIND_MANAGEMENT','HOLD',frequency='15m',model=model,
                             market=current,proof=ids[f'15m_step_{i+1}_sha256'],answer_clock=at(answer['recorded_at']))
            path = str((ARCHIVE/f'answer-{i+1:04d}.json').relative_to(ROOT))
            row.update(owner_seal=archive.sources[path]['sha256'], model_lock_clock=at(step['locked_at']))
        else:
            review = human['day_review']['actions'][i-2]
            require(at(review['bar_end'])==clock and review['action']=='HOLD' and
                    D(review['close'])==D(current['close']) and D(review['previous_low'])==D(previous['low']),
                    'ANNOTATION_CHAIN')
            row = action_row(clock,'CONTINUOUS_CHART_REVIEW','HANDOVER' if i==5 else 'HOLD',
                             frequency='15m',model=day_model[i-2],market=current,
                             proof=handover_sha if i==5 else handover['owner_annotation_sha256'],
                             new_frequency='30m' if i==5 else None)
            row['model_seal'] = ids['15m_step_3_sha256' if i==2 else '15m_review_model_sha256']
            if i==5:
                require(at(handover['effective_at'])==clock and handover['remaining_quantity']==4, 'HANDOVER')
                row['owner_review_before_handover'] = 'HOLD'
        require(D(current['close'])>=D(previous['low']), 'DAY_LOW_WITNESS')
        rows.append(dict(row, previous_low=D(previous['low']), ema21=D(str(current['ema21']))))
    for i,(directory, step, (previous,current)) in enumerate(zip(NIGHT,files['steps'][2:],pairs['30m'],strict=True)):
        question, model, interim, public_sha, model_sha = tape01.previous_review.read_question(REVIEW/directory)
        answer = step['human']
        require(question['context'][-1]==current==step['market']
                and (public_sha,model_sha)==(answer['public_sha256'],answer['model_lock_sha256'])
                and interim['owner_answer_assumed'] is False, 'NIGHT_SEAL')
        require(model['forecast']['owner_position']['quantity']==4 and
                model['forecast']['owner_position']['pending'] is None, 'NIGHT_PRESTATE')
        clock_sha = model['intermediate_15m_lock_sha256']
        rows.append(action_row(at(interim['cutoff']),'CLOCK_ONLY',None,frequency='30m',
                               model=interim['decision'],proof=clock_sha))
        intent = answer.get('quantity',0)
        require(answer['remaining_quantity']==4-intent and answer['action']==('CLEAR' if i==2 else 'HOLD'), 'NIGHT_ACTION')
        answer_path = str((REVIEW/directory/'owner-answer.json').relative_to(ROOT))
        rows.append(dict(action_row(at(step['cutoff']),'HANDED_30M_QUESTION',answer['action'],frequency='30m',
                                    model=conditional(step),market=current,proof=public_sha,quantity=intent),
                         previous_low=D(previous['low']), ema21=D(str(current['ema21'])),
                         owner_seal=archive.sources[answer_path]['sha256'], model_seal=model_sha,
                         model_lock_clock=at(model['locked_at'])))
    rows.append(dict(action_row(at(closed['fill_at']), 'RESEARCH_RECEIPT', 'CLEAR_FILLED',
                                frequency='30m',model=None,proof=receipt_sha,before=4,after=0),
                     known=at(closed['fill_at'])))
    checks = [dict(kind=kind, at=clock, close=raw_minutes[clock].execution.bar.close,
                   source=raw_minutes[clock].execution.bar.source_identity,
                   gross=(raw_minutes[clock].execution.bar.close-D(opened['price']))*
                         raw_minutes[clock].execution.facts.multiplier*opened['quantity'])
              for kind,clock in [('14:50_TIME_PROTECTION_FACT',at('2026-03-02T14:50:00+08:00')),
                                 ('FIRST_NIGHT_MINUTE',at('2026-03-02T21:01:00+08:00'))]]
    require(rows==sorted(rows,key=lambda r:r['at']) and [(r['action'],r['quantity_after']) for r in rows[-2:]]
            == [('CLEAR',4),('CLEAR_FILLED',0)], 'PENDING_UNTIL_EXECUTION')
    return dict(entry=rows[0], rows=rows, fills=fills, orders=orders, minute_checks=checks,
                net=D(receipt_totals['net_realized_pnl']), cash=D(receipt_totals['cash']), fees=D(receipt_totals['total_fees']),
                handover=handover, independent_frozen_position=independent['position'],
                receipt=receipt_sha, replayed_minutes=len(tape), replayed_fill_ids=[x['fill_id'] for x in legs],
                minutes=[minute_basis(m) for m in (anchor,*tape)], source=archive.sources|ids)


def opening_model_is_flat(models):
    return all(x['decision']['status']=='WAIT_CONFIRMATION' and x['decision']['intent'] is None
               for x in models['frozen_entry'].values())


def conditional(step):
    forecast = step['model']
    require(forecast['autonomous_model_position']['quantity']==0 and
            forecast['autonomous_model_decision'] is None, 'FROZEN_MODEL_WITH_OWNER_POSITION')
    return forecast['given_owner_position']


def commands(book, kind):
    return [r['command']['value'] for r in book['ledger_commands'] if r['command']['kind']==kind]


def technical(row, obligations):
    if row is None:
        return None, None, 0
    clock, status = at(row['at']), row['status']
    if status=='EXIT_INTENT':
        order = obligations[clock+TICK]
        return order['action'], None, order['quantity']
    if status=='HANDOVER':
        return status, row['handover']['active_frequency'], 0
    require(status in ('HOLD','WAIT_EVIDENCE'), 'NEW_MANAGEMENT_ACTION')
    return status, None, 0


def compare(book, owner=None, *, prepared=None):
    """Join an independently produced March episode to the old conditional path."""
    owner = owner_path() if owner is None else owner
    signal, = book['signal_decisions']
    attempt, = book['attempts']
    require(at(book['episode_at'])==at(signal['at'])==at(attempt['at'])==SIGNAL
            and signal['contract']==attempt['contract']==blind.CONTRACT and signal['side']==attempt['side']=='LONG'
            and at(signal['confirmed_at'])==at(attempt['known_at'])==SIGNAL+TICK, 'EPISODE_SIGNAL')
    old_min = {m['at']:m for m in owner['minutes']}
    if prepared is None:
        from scripts.research import subing_adaptive_history60

        prepared = subing_adaptive_history60.prepare(market_only=True)
    execution, physical, _ = prepared
    require(book['terms']==execution.sources['snapshot'] and book['factors']=={k:m.identity for k,m in physical.items()},
            'EPISODE_MARKET_IDENTITY')
    native, fee_schedule = {}, {}
    for minute in execution.minutes:
        clock = minute.execution.bar.bar_end
        if clock not in old_min or not minute.active_rank1:
            continue
        current = minute_basis(minute)
        require(clock not in native and all(v==old_min[clock][k] for k,v in current.items() if k!='source'),
                'PHYSICAL_EPISODE_MINUTE')
        native[clock] = current
        fee_schedule[clock] = minute.execution.facts.fees
    require(native.keys()==old_min.keys(), 'EPISODE_MINUTE_COVERAGE')
    management = {at(x['at']):x for x in book['management']}
    observed = {at(x['bar_end']):x for x in commands(book,'ManagementClose')}
    obligations = {at(x['confirmed_at']):x for r in commands(book,'SubmitExit') if (x:=r['obligation'])}
    require(len(management)==len(book['management']) and observed.keys()==management.keys(), 'EPISODE_MANAGEMENT_TAPE')
    transfers = commands(book,'ManagementHandover')
    for move in transfers:
        target, approval = move['target'], move['approval']
        require(at(target['bar_end']) <= at(target['confirmed_at']) < at(approval['known_at'])-TICK
                and target['supports_holding'] is True
                and target['frequency']==approval['to_frequency'] and target['contract']==blind.CONTRACT,
                'STRICT_BEFORE_HANDOVER')
    manage = []
    for human in owner['rows']:
        if human['phase'] in ('BLIND_ENTRY','RESEARCH_RECEIPT'):
            continue
        clock = human['at']
        seen, candle = management.pop(clock,None), observed.get(clock)
        if candle:
            require(at(candle['confirmed_at'])==human['known'] and candle['contract']==blind.CONTRACT
                    and human['market'] is not None and native[clock]['close']==D(candle['close'])==D(human['market']['close']),
                    'SAME_MANAGEMENT_CANDLE')
        actual, next_period, qty = technical(seen, obligations)
        manage.append(dict(at=clock, phase=human['phase'], owner=human['action'], research=actual,
                           owner_frequency=human['frequency'], research_frequency=seen['frequency'] if seen else None,
                           owner_qty=human['quantity_before'], research_qty=seen['quantity'] if seen else None,
                           owner_intent=human['intent_qty'], research_intent=qty, candle=candle, change_to=next_period,
                           reasons=seen['reasons'] if seen else (),
                           agrees=(actual,next_period,qty)==(human['action'],human['new_frequency'],human['intent_qty'])
                           and (not seen or (seen['frequency'],seen['quantity'])==
                                (human['frequency'],human['quantity_before']))))
    executions = []
    ticks = book['slippage_ticks']
    entry_price = D(book['fills'][0]['price'])
    for left,right in zip(owner['fills'],book['fills'],strict=True):
        clock = at(right['fill_at'])
        quote = native[clock]
        before = [x for x in book['order_events'] if x['decision_id']==right['decision_id']]
        require((right['bar_source'],right['execution_source'],right['fee_source']) ==
                (quote['source'],quote['terms'],quote['terms'])
                and [x['status'] for x in before]==['PENDING','FILLED']
                and at(before[0]['at']) < at(before[1]['at']) == clock
                and right['action'] in ('OPEN','CLEAR'), 'EPISODE_LEG_BINDING')
        price = D(right['price'])
        slip = quote['tick']*ticks*(1 if right['action']=='OPEN' else -1)
        require(quote['low'] <= price <= quote['high'] and price==quote['close']+slip, 'EPISODE_EXECUTION_QUOTE')
        fee = fee_schedule[clock].amount(right['fee_kind'],price,quote['multiplier'])*right['quantity']*D(book['fee_factor'])
        gross = (price-entry_price)*quote['multiplier']*right['quantity'] if right['action']=='CLEAR' else D(0)
        require((fee,gross)==(D(right['fee']),D(right['gross'])), 'EPISODE_FEE_AND_GROSS')
        executions.append(dict(at=clock, action=right['action'], quantity=right['quantity'], price=price,
                               fee=fee, gross=gross, source=right['bar_source'],
                               owner_source=left['bar_source'], pending_at=at(before[0]['at']),
                               price_delta=price-D(left['price']), fee_delta=D(right['fee'])-D(left['fee']),
                               same_legs=all(right[k]==left[k] for k in ('action','fill_at','quantity','trading_day'))))
    net = sum((leg['gross']-leg['fee'] for leg in executions),D(0))
    round_trip, = book['closed']
    require(net==D(book['settled_net'])==D(round_trip['net']) and
            not book['pending'] and not book['positions'] and book['ending_lots']==0
            and D(book['daily'][-1]['cash'])==D(1_000_000)+net, 'EPISODE_NET')
    entry, exit = executions
    protective = min(p['low'] for p in native.values() if entry['at'] < p['at'] < exit['at'])
    return dict(ticks=ticks, run=book['run_id'], signal=signal, attempt=attempt, protection=commands(book,'SubmitOpenings'),
                matched_minutes=len(native), opening_clock_delta_us=(at(attempt['known_at'])-owner['entry']['known'])//TICK,
                decision_rows=manage, management_extras=list(management.values()), tracks_match=all(r['agrees'] for r in manage)
                and not management and all(x['same_legs'] for x in executions), handovers=transfers,
                obligations=list(obligations.values()), executions=executions, net=net, delta=net-owner['net'],
                minimum_completed_minute_low_while_held=protective,
                daily=book['daily'])


def study():
    from scripts.research import subing_adaptive_episodes82 as episode
    from scripts.research import subing_adaptive_history60

    head = (ROOT/'docs/research/subing-original-march82.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(head).hexdigest()==PLAN, 'PROTOCOL')
    owner = owner_path()
    prepared = subing_adaptive_history60.prepare(market_only=True)
    reports = {str(tick):dict(compare(episode.episode(tick),owner,prepared=prepared), episode_pin=episode.FOCUS[tick])
               for tick in episode.TICKS}
    return dict(protocol=PLAN, owner=owner, independent=reports, history_scope='ANSWERED_DEVELOPMENT_CASE')


if __name__=='__main__':
    from scripts.research import subing_adaptive_entry47

    print(subing_adaptive_entry47.store(OUTPUT,study()))
