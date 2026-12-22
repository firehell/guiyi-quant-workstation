"""Join management decisions to their actual native fill chain, without simulating orders."""
from datetime import datetime
from decimal import Decimal as D

from scripts.research.subing_course_market import check

AT = datetime.fromisoformat


def chains(report, rounds):
    parents = {o['native_order_id']: a for a in report['attempts'] for o in a['orders'] if o['filled']}
    first = {row['entry_id']: row for row in rounds}
    check(len(first) == len(rounds), 'DUPLICATE_ROUND')
    timeline = [(AT(f['native_fill_at']), 0, f) for f in report['native_fills']]
    timeline.extend((AT(m['at']), 1, m) for m in report['management'])
    current = freq = primary = None
    size = 0
    logged = []
    for at, managed, row in sorted(timeline, key=lambda item: item[:2]):
        if managed:
            check(current and row['contract'] == current['contract'] and row['side'] == current['side']
                  and size == row['quantity'] and row['frequency'] == freq, 'MANAGEMENT_BALANCE')
            if row['status'] == 'HANDOVER':
                transfer = row['handover']
                check(AT(transfer['upper_end']) < at < AT(transfer['active_since']) and row['safe'] >= 6
                      and D(row['gross']) > 0, 'HANDOVER')
                freq = transfer['active_frequency']
                current['steps'].append(dict(at=row['at'], action='HANDOVER', qty=0, left=size, price=None,
                                             reason='', freq=freq))
            continue
        order = parents[row['native_order_id']]
        key, uid, qty = row['contract'], row['native_trade_id'], row['quantity']
        check(0 < qty and AT(row['modeled_fill_at']) <= at, 'RECEIPT')
        if row['role'] == 'OPEN':
            if not size:
                check(not order.get('add_to') and uid in first, 'MISSING_ORIGIN')
                current = dict(first.pop(uid), steps=[])
                logged.append(current)
                freq, primary = current['frequency'], order['decision']
                action = 'OPEN'
            else:
                check(order.get('add_to') == primary and uid in current['entry_ids'][1:], 'WRONG_ADD')
                action = 'ADD'
            size += qty
        else:
            check(0 < qty <= size, 'EXIT_SIZE')
            action = 'EXIT'
            size -= qty
        check(current['contract'] == key and current['side'] == row['direction'] and
              row['positions_after'] == ({key: size if row['direction'] == 'LONG' else -size} if size else {}),
              'POSITION_CHAIN')
        current['steps'].append(dict(action=action, at=row['modeled_fill_at'], receipt=row['native_fill_at'],
                                     qty=qty, left=size, price=row['price'], reason='、'.join(order['reasons']),
                                     freq=freq))
        if not size:
            check(current['closed'] and not current['open_qty'], 'INCOMPLETE')
            current = None
    check(not first and ((not current and not size) or (current and size == current['open_qty'] > 0)), 'TERMINAL')
    return logged
