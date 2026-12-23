"""Read the answered CROSS cards against native receipts. No dispatch, price simulation or return ranking."""
from decimal import Decimal as D
import json
import re

from app.backtest_center.codec import digest
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from scripts.research import subing_evolve_report as audit
from scripts.research.subing_course_market import AT, check
from scripts.research.subing_direction import direction


def _product(item):
    m = re.fullmatch(r'([A-Z]+)[0-9]{4}', item['card']['contract'])
    check(m, 'CARD_CONTRACT')
    return m[1].lower()


def _state(body, rounds, c):
    """Account state at the application, including receipts already recorded at that clock."""
    at, key = AT(c['at']), c['contract']
    past = [f for f in body['native_fills'] if AT(f['native_fill_at']) <= at]
    times = [AT(f['native_fill_at']) for f in past]
    check(times == sorted(times), 'CARD_RECEIPT_ORDER')
    positions = past[-1]['positions_after'] if past else {}
    state = dict(position='FLAT', held_qty=0, held_entry=None, same_clock_fill=at in times)
    if not positions:
        return state
    check(set(positions) == {key} and positions[key], 'CARD_HOLD_CONTRACT')
    first = next((f for f in reversed(past) if not f['positions_before']), None)
    side = 'LONG' if positions[key] > 0 else 'SHORT'
    check(first and first['contract'] == key and first['direction'] == side
          and first['position_effect'] == 'OPEN', 'CARD_HOLD_SOURCE')
    origins = [r for r in rounds if r['entry_id'] == first['native_trade_id']]
    check(len(origins) == 1 and origins[0]['contract'] == key and origins[0]['side'] == side
          and AT(origins[0]['signal_at']) == AT(first['signal_bar_end']) < at, 'CARD_HOLD_ENTRY')
    state.update(position='SAME' if side == c['side'] else 'OPPOSITE', held_qty=abs(positions[key]),
                 held_entry=dict(side=side, frequency=origins[0]['frequency'], signal_at=first['signal_bar_end'],
                                 fill_at=first['native_fill_at'], quantity=first['quantity'], price=first['price'],
                                 trade_id=first['native_trade_id']))
    return state


def _opening(body, rounds, e, app, uid):
    """Only the initial order tied to this selected source may claim a fill."""
    at, key = AT(e['at']), e['contract']
    attempts = [a for a in body['attempts'] if a['role'] == 'OPEN' and not a.get('add_to')
                and a['contract'] == key and AT(a['signal_bar_end']) == at]
    actual = [r for r in rounds if r['contract'] == key and AT(r['signal_at']) == at
              and r['frequency'] == e['frequency'] and r['side'] == e['side']]
    result = dict(ordered=False, order_id=None, order_at=None, filled=False, trade_id=None, fill_at=None,
                  modeled_fill_at=None, quantity=0, price=None, unfilled=None)
    if not app or app['status'] != 'QUEUED':
        check(not actual and (not app or not attempts), 'CARD_UNQUEUED')
        result['unfilled'] = app['status'] if app else ('NOT_SELECTED' if e['action'] == 'OPEN' else e['reason'])
        return result
    check(len(attempts) == 1, 'CARD_ATTEMPT')
    a = attempts[0]
    proof = digest([{k: v for k, v in app.items() if k != 'status'}, e['source']])
    basis = a['confirmed_basis']
    check(a['decision'] == uid + ':' + proof and AT(a['origin']) == at and len(a['orders']) <= 1
          and basis['source'] == e['source'] and D(basis['ema']) == D(e['facts']['ema'])
          and at <= AT(basis['known_at']) <= AT(a['signal_available_at']) == at + INTRADAY_AVAILABILITY
          and D(a['order_reference_price']) == D(e['facts']['close']), 'CARD_BASIS')
    child = a['orders'][0] if a['orders'] else {}
    if child:
        check(child['direction'] == e['side'] and child['position_effect'] == 'OPEN'
              and AT(a['signal_available_at']) < AT(child['candidate_open_at'])
              and (not e['light'] or child['quantity'] == 1), 'CARD_ORDER')
        result.update(ordered=bool(child.get('native_order_id')), order_id=child.get('native_order_id'),
                      order_at=child.get('native_order_at'))
    fills = [f for f in body['native_fills'] if f['native_order_id'] == result['order_id']]
    if not child.get('filled'):
        check(not actual and not fills, 'CARD_UNFILLED')
        result['unfilled'] = child.get('candidate_guard') or a.get('reason') or child.get('status') or 'NO_RECEIPT'
        return result
    check(len(fills) == len(actual) == 1 and fills[0]['native_trade_id'] == actual[0]['entry_id'], 'CARD_ROUND')
    fill = fills[0]
    audit.old.direction._receipt(a, child, fill, e['side'], {})
    check(direction(e['side'], fill['price'], basis['ema']) == 'ALIGNED', 'CARD_FILL_DIRECTION')
    result.update(filled=True, trade_id=fill['native_trade_id'], fill_at=fill['native_fill_at'],
                  modeled_fill_at=fill['modeled_fill_at'], quantity=fill['quantity'], price=fill['price'])
    return result


def match(cases, arm, tick, record, stats):
    snap, body = record['snapshot'], record['result']['report']
    rows = [item for item in cases if _product(item) == snap['product']]
    if not rows or snap['window'] != 'forward':
        return []
    uid = record['run_id']
    selected = [{k: v for k, v in a.items() if k != 'status'} for a in body['applications']]
    check(snap['arm'] == arm and snap['ticks'] == tick in audit.TICKS and uid == stats['run_id'] == digest(snap)
          and snap['filters'] == digest(body['filters']) and snap['selected'] == digest(selected), 'CARD_RUN')
    found = []
    for item in rows:
        c, owner, model = (item[k] for k in ('card', 'owner', 'model'))
        last = c['candles'][-1]
        clock = {k: c[k] for k in ('contract', 'frequency', 'at')}
        events = [e for e in body['filters'] if all(e[k] == v for k, v in clock.items())]
        check(len(events) == 1, 'CARD_EVENT')
        e = events[0]
        f = e['facts']
        check(c['case'] == owner['case'] == model['case'] and digest(c) == model['card_sha256']
              and e['source'] and e['source'] == model['source'] == e['structure']['source']
              and e['side'] == c['side'] and e['trading_day'] == c['trading_day'] and e['kind'] == 'CROSS'
              and e['cross_at'] == c['at'] == last['bar_end'] and D(f['close']) == D(last['close'])
              and D(f['ema']) == D(last['ema']) and direction(e['side'], f['close'], f['ema']) == f['local'],
              'CARD_CROSS')
        apps = [a for a in body['applications'] if all(a[k] == v for k, v in clock.items())]
        check(len(apps) <= 1, 'CARD_APPLICATIONS')
        app = apps[0] if apps else None
        if app:
            check(e['action'] == 'OPEN' and f['local'] == 'ALIGNED'
                  and all(app[k] == e[k] for k in ('source', 'side', 'kind', 'cross_at', 'light'))
                  and app['day'] == c['trading_day'] and D(app['ema']) == D(f['ema'])
                  and app['counter'] == f['upper']['1d']['against'], 'CARD_APPLICATION')
        position = _state(body, stats['rounds'], c)
        entry = _opening(body, stats['rounds'], e, app, uid)
        check(not entry['filled'] or position['position'] == 'FLAT' and not position['same_clock_fill'],
              'CARD_DUPLICATE_OPEN')
        found.append(dict(case=c['case'], arm=arm, tick=tick, run_id=uid, product=snap['product'], **clock,
                          source=e['source'], side=e['side'], close=f['close'], ema=f['ema'], direction=f['local'],
                          target=owner['action'], expected=owner['geometry'], prediction=e['action'], near=e['near'],
                          path=e.get('path'), reason=e['reason'], light=e['light'], selected=bool(app),
                          status=app['status'] if app else None, counter=app['counter'] if app else None,
                          **position, **entry))
    return found


def controls(prior, cases):
    check(digest(prior) == audit.dev.PRIOR, 'CARD_PARENT')
    rows = []
    for arm, spec in (('rules', audit.study), ('discretion', audit.hour.joint)):
        for product in sorted({_product(item) for item in cases}):
            folder = spec.ROOT / 'forward' / product
            _, proof = audit.unique_proof(folder, window='forward', product=product, pins=spec.pins(),
                                          study_protocol=spec.protocol(), audit=audit.study.old.audit_pins())
            check(len(proof['runs']) == 2 * len(spec.ARMS), 'CARD_GROUP')
            for tick in audit.TICKS:
                record, stats = audit.read(folder, proof['runs'][2 * spec.ARMS.index(arm) + tick - 1])
                snap = record['snapshot']
                table = prior['tables']['forward'][str(tick)][arm]
                check(snap['product'] == product and snap['window'] == 'forward'
                      and snap['input_sha256'] == table['checks'][product]['inputs']
                      and audit.old.summarize(stats) == table['accounts'][product], 'CARD_CONTROL')
                rows.extend(match(cases, arm, tick, record, stats))
    check(len({(r['case'], r['arm'], r['tick']) for r in rows}) == len(rows) == 4 * len(cases), 'CARD_MATRIX')
    return rows


def main():
    prior = audit.prior_study()
    score, groups = audit.old.answers.collect(audit.old.answers.ANSWERS.read_bytes())
    check(score == prior['original'] and len(groups['blind']) == 12, 'CARD_SHEET')
    for row in controls(prior, groups['blind']):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == '__main__':
    main()
