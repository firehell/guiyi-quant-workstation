"""Cross-check the P6 basis against physical archived prices, separate from the account."""
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
import json

from scripts.research import subing_original_close24 as close
from scripts.research import subing_original_entry24 as entry
from scripts.research import subing_original_holding24 as short
from scripts.research import subing_original_long24 as long


def _averages(rows):
    result = {}
    # Independent audit only. The archive stores the displayed value to six decimals.
    for freq in ('15m', '30m', '60m'):
        avg = D(0)
        last = None
        for i, row in enumerate(rows[freq], 1):
            at, price = datetime.fromisoformat(row['bar_end']), D(row['close'])
            if last is not None and at <= last:
                raise ValueError('COMBINED24_BAR_ORDER')
            last = at
            if i < 21:
                avg += price
                if row['ema'] is not None:
                    raise ValueError('COMBINED24_PREMATURE_EMA')
                continue
            avg = (avg + price) / 21 if i == 21 else (10 * avg + price) / 11
            if round(avg, 6) != D(str(row['ema'])):
                raise ValueError('COMBINED24_PREFIX_EMA')
            result[freq, at] = round(avg, 6)
    return result


def _bind(ledger, side, averages, sources):
    for identity, (basis, plan) in ledger['opening_plans'].items():
        key = basis['frequency'], datetime.fromisoformat(basis['bar_end'])
        if (basis['contract'] != 'JM2605' or basis['side'] != side or basis['source_identity'] != sources[identity]
                or D(basis['ema']) != averages[key] or plan['target_lots'] != 4
                or D(plan['formula_price']) != averages[key] + (15 if side == 'SHORT' else -15)):
            raise ValueError('COMBINED24_UNBOUND_PROTECTION')
    if set(ledger['opening_plans']) != set(sources):
        raise ValueError('COMBINED24_PLAN_SCOPE')


def verify():
    _, rows, _, hashes = long.training.load_inputs()
    averages = _averages(rows)
    a = entry.replay()
    states = Counter(cell['strict']['status'] for row in a['charts'].values() for cell in row['cells'].values())
    if (states != {'DO_NOT_OPEN': 10, 'WAIT_EVIDENCE': 13} or a['intent'] is not None
            or a['independent_score'] is not None):
        raise ValueError('COMBINED24_CALIBRATION')
    b = short.replay()
    if (b['sources']['market_sha256'] != hashes or b['autonomous_entries'] or b['independent_score'] is not None
            or len(b['origins']) != 7):
        raise ValueError('COMBINED24_SHORT_SCOPE')
    seen = set()
    for origin in b['origins']:
        for path in (origin['p6_p7'], origin['if_given_handover']):
            if path is None:
                continue
            key = path['request']['decision_id']
            if (key in seen or path['status'] != 'FLAT_AFTER_EXECUTION' or path['quantity']
                    or len(path['account']['closed_rounds']) != 1
                    or not {'opening_pending', 'technical_exit_pending'} <= path['restart_checks'].keys()):
                raise ValueError('COMBINED24_SHORT_PATH')
            _bind(path['account'], 'SHORT', averages, {key: hashes[origin['frequency'] + '.json']})
            seen.add(key)
    if len(seen) != 9:
        raise ValueError('COMBINED24_GIVEN_HANDOVER_COUNT')
    c = long.replay()
    actual, strict = c['conditional'], c['strict_latest']
    sources = {r['request_id']: r['prefix_sha256'] for r in actual['signals'] if 'request_id' in r}
    _bind(actual['account'], 'LONG', averages, sources)
    if (c['market_sources'] != hashes or c['minutes'] != 14715 or c['independent_score'] is not None
            or strict['entries'] or strict['statuses'] != {'DO_NOT_OPEN': 16, 'WAIT_EVIDENCE': 19}
            or len(sources) != 9 or len(actual['fills']) != 19 or len(actual['account']['closed_rounds']) != 8
            or len(actual['p7_pauses']) != 2 or len(actual['restarts']) != 3
            or len([v for v in actual['account']['recoveries'] if v['allowed']]) != 2):
        raise ValueError('COMBINED24_CONDITIONAL_LONG')
    tail = close.replay()
    if (tail['market_sha256'] != hashes or tail['autonomous_entries'] or tail['independent_score'] is not None
            or len(tail['episodes']) != 129 or len(tail['rows']) != 387
            or any(row['after']['UNRESOLVED'] != 2 or row['fully_cleared'] != 2 for row in tail['summary'].values())):
        raise ValueError('COMBINED24_TAIL')
    for episode in tail['episodes']:
        key = episode['scope'], datetime.fromisoformat(episode['entry_at'])
        if D(episode['stop']) != averages[key] + 15:
            raise ValueError('COMBINED24_TAIL_PROTECTION')
    return dict(averages_checked=len(averages), calibration=states, given_short_origins=len(b['origins']),
                given_short_paths=len(seen), strict_long=strict, conditional_long_rounds=len(actual['trades']),
                tail=tail['summary'], additional_accepted_items=[])


if __name__ == '__main__':
    print(json.dumps(verify(), sort_keys=True))
