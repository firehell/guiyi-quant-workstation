"""Reconcile the frozen JM2605 development entry funnel without answer labels."""
from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = 'output/subing-adaptive-40/entry'
WINDOWS = (
    (36, '2025-12-05', '2026-02-05', 71, '8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd'),
    (37, '2026-02-06', '2026-03-16', 42, '487364df028daa71fb71dc658d2aaca4f7db5e6989a6db4fa1bf1df5ed33d5ea'),
)
EARLY_SIGNALS = '0d240799b8ac933d0afecf34e62a06a46ea05455db55554fbd55fca04afe4460'
EARLY_ALIGNMENT = 'cf254635153e3aabda78b8196203edd997f03345b3497c67913c8975aed66043'
ANSWER_COMPARISON = 'fb1003d66a93fc197ef8905a2d34b154be30d9753e3bd78a90779c89e3a4b595'
QUOTES = {
    36: ('output/subing-original-evidence-33', '05f5eb4bee16c69eb51898e840fc8e7186609d10fdedfdd2cce40533e16f9861'),
    37: ('output/subing-original-evidence-37/plus', 'ec25ec2f8dff2498fafe3eaa70b486c0e2ce25d81dff61fda4e992755cb1ba48'),
}
POLICIES = ('base', 'candidate', 'aligned')
SIDES = ('LONG', 'SHORT')
STATES = {'EXISTING_POSITION_OR_OBLIGATION', 'SAME_CLOCK_REENTRY_UNCONFIRMED', 'SAME_CLOCK_PENDING_TERMINAL'}
RISK = {'P7_PRODUCT_NET_LOSS_STREAK', 'P7_RECOVERY_SESSION_END_UNPROVEN'}
TERMINAL = {'FILLED', 'REJECTED', 'CANCELLED', 'EXPIRED', 'SUPERSEDED'}
RANGE_PASS = {'P17_RANGE_EXIT_CONFIRMED', 'VWAP_STRENGTH_RECHECK'}


def _require(condition, identifier):
    if not condition:
        raise ValueError(f'ENTRY40_{identifier}')


def _clock(value):
    at = datetime.fromisoformat(value)
    _require(at.utcoffset() is not None, 'NAIVE_CLOCK')
    return at


def _digest(value):
    return sha256(_json(value)).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _checked(root, path, digest):
    raw = (root / path).read_bytes()
    _require(sha256(raw).hexdigest() == digest, 'ARCHIVE_DIGEST')
    return json.loads(raw)


def _by_key(rows, key):
    result = {}
    for row in rows:
        identity = key(row)
        _require(identity not in result, 'DUPLICATE_IDENTITY')
        result[identity] = row
    return result


def _signal_key(row):
    _require(row['side'] in SIDES, 'DIRECTION')
    return _clock(row['at']), row['side']


def _admission(row, mode):
    """Reapply frozen geometric/range filters to the archived causal rule evidence."""
    at, side = _signal_key(row)
    reason, ratio, range_reason = row['base_reason'], Fraction(row['ratio']), row['range_reason']
    _require(_clock(row['last_reference']) < at and ratio > 0, 'BACKGROUND_CLOCK')
    open_side = 'OPEN_' + side
    background = {
        'BACKGROUND_AT_MOST_HALF_MEDIAN': ratio <= Fraction(1, 2),
        'BACKGROUND_AT_LEAST_TWICE_MEDIAN': ratio >= 2,
        'BACKGROUND_INSIDE_MEDIAN_BAND': Fraction(1, 2) < ratio < 2,
    }
    if reason in background:
        _require(background[reason], 'BACKGROUND_REASON')
        expected = {
            'BACKGROUND_AT_MOST_HALF_MEDIAN': open_side,
            'BACKGROUND_AT_LEAST_TWICE_MEDIAN': 'DO_NOT_OPEN',
            'BACKGROUND_INSIDE_MEDIAN_BAND': 'WAIT_EVIDENCE',
        }[reason]
    else:
        # Earlier rule engine already resolved the direction/range-independent finding.
        expected = row['base']
        _require(expected == 'DO_NOT_OPEN', 'UNRECOGNIZED_BASE_REASON')
    base = 'WAIT_OPENING_RANGE' if expected == open_side and range_reason not in RANGE_PASS else expected
    _require(base == row['base'], 'BASE_ADMISSION')
    candidate = base
    if reason == 'BACKGROUND_INSIDE_MEDIAN_BAND' and ratio <= 1:
        candidate = open_side if range_reason in RANGE_PASS else 'WAIT_OPENING_RANGE'
    _require(candidate == row['candidate'], 'CANDIDATE_ADMISSION')

    proof = row['proof']
    _require(_signal_key(proof) == (at, side) and proof['before'] == candidate, 'ALIGNMENT_IDENTITY')
    upper = proof['upper']
    _require(set(upper) <= {'30m', '60m'}, 'UPPER_PERIOD')
    for period, prior in upper.items():
        _require(_clock(prior['at']) <= _clock(prior['confirmed_at']) < at and
                 prior['source'].endswith(f":{period}:{prior['at']}"), 'UPPER_CLOCK')
    aligned, why = candidate, 'NO_PRIOR_ADMISSION'
    if candidate == open_side:
        if len(upper) != 2:
            aligned, why = 'WAIT_EVIDENCE', 'MISSING_PRIOR_COMPLETION'
        elif not all(Decimal(prior['slope']) * (1 if side == 'LONG' else -1) > 0 for prior in upper.values()):
            aligned, why = 'DO_NOT_OPEN', 'UPPER_NOT_ALIGNED'
        else:
            why = 'BOTH_UPPERS_ALIGNED'
    _require(proof['after'] == aligned == row['aligned'] and proof['reason'] == why, 'ALIGNMENT_ADMISSION')

    action = {'base': base, 'candidate': candidate, 'aligned': aligned}[mode]
    if mode == 'aligned' and aligned != candidate:
        return action, why
    if action == 'WAIT_OPENING_RANGE':
        return action, range_reason
    if mode != 'base' and base != candidate:
        return action, 'BACKGROUND_AT_MOST_ONE_MEDIAN'
    return action, reason


def _request_events(events, fill, request_id, side, contract, confirmed, through):
    _require(bool(events) and _clock(events[0]['at']) == confirmed, 'REQUEST_CLOCK')
    first = events[0]
    _require((first['status'], first['reason']) in
             {('PENDING', 'AFTER_CONFIRMATION_ONLY'), ('REJECTED', 'OPEN_CONTEXT_BLOCKED')}, 'REQUEST_STATUS')
    _require(first['contract'] == contract, 'REQUEST_CONTRACT')
    if first['status'] == 'REJECTED':
        _require(len(events) == 1 and fill is None, 'SUBMISSION_REJECTION')
        return {'events': events, 'terminal': first, 'fill': None}
    terminal = None
    previous = confirmed
    for event in events[1:]:
        at = _clock(event['at'])
        _require(event['contract'] == contract and previous < at <= through and terminal is None,
                 'EXECUTION_CLOCK_OR_IDENTITY')
        _require(event['status'] in TERMINAL | {'UNFILLED'}, 'EXECUTION_EVENT_STATUS')
        if event['status'] in TERMINAL:
            terminal = event
        previous = at
    filled = terminal is not None and terminal['status'] == 'FILLED'
    _require(filled == bool(fill), 'FILL_EVENT_RECONCILIATION')
    if filled:
        _require(fill['decision_id'] == request_id and (fill['contract'], fill['side']) == (contract, side) and
                 _clock(fill['fill_at']) == _clock(terminal['at']) == _clock(fill['bar_end']), 'FILL_IDENTITY')
    return {'events': events, 'terminal': terminal, 'fill': fill}


def build_entry_evidence(run, signals, *, window, contract, frequency, first_day, last_day):
    """Return one row per physical crossover. Signal facts and later execution have separate clocks."""
    mode = run['key']
    _require(mode in POLICIES and run['study_only'] and run['restart_reconciled'], 'RUN_SCOPE')
    snapshot = run['account']['account']
    through = _clock(snapshot['last_command_at'])
    market = _by_key(signals, _signal_key)
    candidates = _by_key(run['candidates'], _signal_key)
    _require(market.keys() == candidates.keys(), 'SIGNAL_COVERAGE')
    _require(len({at for at, _ in market}) == len(market), 'CROSS_ENDPOINT')
    events = defaultdict(list)
    for event in snapshot['order_events']:
        events[event['decision_id']].append(event)
    fills = _by_key((row for row in run['fills'] if row['action'] == 'OPEN'), lambda row: row['decision_id'])
    _require(len({fill['fill_id'] for fill in fills.values()}) == len(fills), 'DUPLICATE_FILL')
    requests = _by_key((row for row in candidates.values() if 'request_id' in row), lambda row: row['request_id'])
    opening_receipts = {identity for identity, life in events.items()
                        if life[0]['reason'] in ('AFTER_CONFIRMATION_ONLY', 'OPEN_CONTEXT_BLOCKED')}
    _require(requests.keys() == opening_receipts and snapshot['fills'] == run['fills'], 'LEDGER_PROJECTION')
    _require(fills.keys() <= requests.keys(), 'UNOWNED_OPEN_FILL')
    _require(len(requests) == run['summary']['requests'] and len(fills) == run['summary']['autonomous_entries'],
             'LEDGER_TOTAL')
    _require(Counter(fill['side'] for fill in fills.values()) == run['summary']['opens_by_side'], 'DIRECTION_TOTAL')
    pending = set()
    rows = []
    for (at, side), candidate in sorted(candidates.items()):
        row = market[at, side]
        action, reason = _admission(row, mode)
        confirmed = _clock(candidate['confirmed_at'])
        trading_day = date.fromisoformat(candidate['trading_day'])
        _require(at < confirmed <= through and first_day <= trading_day <= last_day, 'SIGNAL_CLOCK')
        _require(all(candidate[key] == row[key] for key in ('source', 'last_reference', 'range_reason')) and
                 row['source'].endswith(f":{frequency}:{row['at']}"), 'MARKET_IDENTITY')
        _require(candidate['action'] == action, 'ACCOUNT_ADMISSION')
        result, request_id = candidate['result'], candidate.get('request_id')
        admitted = action == 'OPEN_' + side
        prior_pause = None
        if not admitted:
            _require(result == 'NO_ADMISSION', 'NO_ADMISSION')
            stage = 'MARKET_FILTER'
        elif result in STATES:
            _require(any(candidate[key] for key in ('prior_side', 'prior_pending_side', 'held_side',
                         'pending_side', 'pending_exit_id')), 'ACCOUNT_STATE_PROOF')
            stage = 'ACCOUNT_STATE'
        elif result in RISK:
            prior_pause = max((p for p in run['pauses'] if _clock(p['at']) < confirmed),
                              key=lambda pause: _clock(pause['at']), default=None)
            _require(prior_pause is not None, 'ACCOUNT_PAUSE_PROOF')
            stage = 'ACCOUNT_RISK'
        else:
            _require(result == 'RESEARCH_OPEN_QUEUED' and request_id is not None, 'UNRECOGNIZED_ACCOUNT_OUTCOME')
            stage = 'REQUESTED'
        _require(candidate['submission_events'] == int(request_id is not None) == int(stage == 'REQUESTED'),
                 'REQUEST_STATE')
        if request_id:
            _require(request_id.startswith(run['run_id'] + ':') and request_id.endswith(':' + row['at']) and
                     all(candidate[key] is None for key in ('prior_side', 'prior_pending_side', 'held_side',
                         'pending_side', 'pending_exit_id')), 'REQUEST_OWNERSHIP')
        execution = _request_events(events[request_id], fills.get(request_id), request_id, side, contract, confirmed,
                                    through) if request_id else None
        if execution and execution['terminal'] is None:
            pending.add(request_id)
        opening_at = candidate.get('p17_first_exit_at')
        _require(opening_at is None or _clock(opening_at) <= at, 'OPENING_RANGE_CLOCK')
        rows.append({
            'cross_id': f'{contract}/{frequency}/{row["at"]}/{side}',
            'run_id': run['run_id'], 'window': window, 'mode': mode, 'contract': contract, 'frequency': frequency,
            'at': row['at'], 'trading_day': candidate['trading_day'], 'side': side,
            'signal': {'known_at': candidate['confirmed_at'], 'action': action, 'reason': reason, 'admitted': admitted,
                       'source': row['source'], 'crossing': row['crossing'], 'ratio': row['ratio'],
                       'last_reference': row['last_reference'], 'base_reason': row['base_reason'],
                       'range_reason': row['range_reason'], 'range_exit_at': opening_at, 'aligned_proof': row['proof']},
            'account': {'stage': stage, 'reason': result, 'prior_pause': prior_pause,
                        **{k: candidate[k] for k in ('prior_side', 'prior_position_id', 'prior_pending_side',
                                                    'prior_exit_id', 'held_side', 'held_quantity', 'pending_side',
                                                    'pending_exit_id')}},
            'request_id': request_id, 'execution': execution,
        })
    _require(bool(pending) == run['summary']['terminal_pending_open'], 'TERMINAL_PENDING_OPEN')
    return rows


def _verify_open_quotes(accounts, native, contract, first_day, last_day):
    _require(native['contract'] == contract and Decimal(native['tick']) > 0, 'MINUTE_CONTRACT')
    minutes = { _clock(row[0]): row for row in native['prices'] }
    _require(len(minutes) == len(native['prices']) and
             all(first_day <= row[1] <= last_day for row in minutes.values()), 'MINUTE_WINDOW')
    endpoints = sorted(minutes)
    tick = Decimal(native['tick'])
    for rows in accounts.values():
        for row in rows:
            execution = row['execution']
            terminal = execution['terminal'] if execution else None
            if terminal is None or terminal['reason'] not in {'OPEN', 'SLIPPAGE_OUTSIDE_BAR'}:
                continue
            at = _clock(terminal['at'])
            offset = bisect_right(endpoints, _clock(execution['events'][-2]['at']))
            _require(offset < len(endpoints) and endpoints[offset] == at, 'NEXT_MINUTE')
            quote = minutes[at]
            high, low, close = map(Decimal, quote[3:6])
            price = close + (tick if row['side'] == 'LONG' else -tick)
            if terminal['status'] == 'FILLED':
                _require(low <= price <= high and Decimal(execution['fill']['price']) == price and
                         execution['fill']['trading_day'] == quote[1], 'OPEN_QUOTE_FILL')
            else:
                _require(terminal['status'] == 'REJECTED' and not low <= price <= high, 'OPEN_QUOTE_REJECTION')
            execution['quote'] = {'known_at': terminal['at'], 'close': str(close), 'low': str(low), 'high': str(high),
                                  'tick': str(tick), 'price_with_slippage': str(price), 'trading_day': quote[1]}


def evidence_as_of(rows, as_of):
    """Hide unobserved decisions and redact future fills, order events and terminals."""
    _require(as_of.utcoffset() is not None, 'NAIVE_CLOCK')
    visible = []
    for row in rows:
        if _clock(row['signal']['known_at']) > as_of:
            continue
        execution = row['execution']
        if execution is not None:
            terminal, fill = execution['terminal'], execution['fill']
            events = [event for event in execution['events'] if _clock(event['at']) <= as_of]
            quote = execution.get('quote')
            execution = {'terminal': terminal if terminal in events else None, 'events': events,
                         'fill': fill if fill and _clock(fill['fill_at']) <= as_of else None}
            if quote and _clock(quote['known_at']) <= as_of:
                execution['quote'] = quote
        visible.append(dict(row, execution=execution))
    return visible


def summarize(rows):
    stages, filters, blockers, execution_reasons = Counter(), Counter(), Counter(), Counter()
    for row in rows:
        signal, account, execution = row['signal'], row['account'], row['execution']
        stages['crosses'] += 1
        if not signal['admitted']:
            filters[signal['reason']] += 1
            stages['market_filtered'] += 1
            continue
        stages['admitted'] += 1
        if execution is None:
            stages[account['stage'].lower()] += 1
            blockers[account['reason']] += 1
            continue
        stages['submitted'] += 1
        terminal = execution['terminal']
        if terminal:
            stages[terminal['status'].lower()] += 1
            execution_reasons[terminal['reason']] += 1
        else:
            stages['pending'] += 1
    return {'counts': dict(stages), 'market_reasons': dict(filters), 'account_reasons': dict(blockers),
            'execution_reasons': dict(execution_reasons)}


def _label_free_report(root):
    early = _checked(root, f'output/subing-original-evidence-35/prefix/{EARLY_SIGNALS}.json', EARLY_SIGNALS)
    alignment = _checked(root, f'output/subing-original-evidence-36/signals/{EARLY_ALIGNMENT}.json', EARLY_ALIGNMENT)
    _require(_digest(early['decisions']) == early['signal_hash'] == alignment['prior'], 'SIGNAL_DIGEST')
    proofs = _by_key(alignment['decisions'], _signal_key)
    early_rows = [dict(row, aligned=proofs[_signal_key(row)]['after'], proof=proofs[_signal_key(row)])
                  for row in early['decisions']]
    windows = []
    seen = set()
    for window, first, last, expected, digest in WINDOWS:
        path = f'output/subing-original-evidence-{window}/joint/{digest}.json'
        joint = _checked(root, path, digest)
        signals = early_rows if window == 36 else joint['signals']
        _require(len(signals) == expected and set(joint['accounts']) == set(POLICIES), 'WINDOW_COVERAGE')
        accounts = {}
        for mode, run in joint['accounts'].items():
            if window == 36:
                _require(run['input_signal_sha256'] == early['signal_hash'], 'RUN_TAPE_DIGEST')
            else:
                _require(run['input_signal_sha256'] == _digest(signals), 'RUN_TAPE_DIGEST')
            _require(mode == run['key'], 'RUN_IDENTITY')
            accounts[mode] = build_entry_evidence(run, signals, window=window, contract='JM2605', frequency='15m',
                                                   first_day=date.fromisoformat(first), last_day=date.fromisoformat(last))
        identities = {row['cross_id'] for row in accounts['base']}
        _require(not seen.intersection(identities), 'CROSS_WINDOW_DUPLICATE')
        seen.update(identities)
        quote_folder, quote_digest = QUOTES[window]
        native = _checked(root, f'{quote_folder}/{quote_digest}.json', quote_digest)
        _verify_open_quotes(accounts, native, 'JM2605', first, last)
        windows.append({'batch': window, 'first_trading_day': first, 'last_trading_day': last, 'source_sha256': digest,
                        'quote_sha256': quote_digest, 'crosses': expected, 'accounts': accounts})
    by_mode = {mode: [row for window in windows for row in window['accounts'][mode]] for mode in POLICIES}
    summary = {mode: {side: summarize(row for row in rows if row['side'] == side) for side in SIDES}
               for mode, rows in by_mode.items()}
    return {'schema': 'subing_adaptive_entry40_v1', 'unique_crosses': len(seen),
            'windows': windows, 'by_mode_and_side': summary, 'signal_sources': [EARLY_SIGNALS, EARLY_ALIGNMENT]}


def report(root=ROOT):
    result = _label_free_report(root)
    result['label_free_sha256'] = _digest(result)
    # The old answered charts have a different cohort and no account/order evidence. Read after the funnel is fixed.
    answered = _checked(root, 'output/subing-original-evidence-39/short/report.json', ANSWER_COMPARISON)
    result['answered_39'] = {
        'source_sha256': ANSWER_COMPARISON,
        'metrics': answered['metrics'],
        'items': {key: {field: row[field] for field in ('contract', 'frequency', 'at', 'answers')}
                  for key, row in answered['items'].items()},
    }
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output-root', type=Path, default=ROOT / OUTPUT)
    args = parser.parse_args()
    result = report()
    data = _json(result)
    path = args.output_root / (sha256(data).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(data)
    _require(path.read_bytes() == data, 'OUTPUT_DRIFT')
    print(path)
    print(result['unique_crosses'], result['label_free_sha256'])
    for mode, sides in result['by_mode_and_side'].items():
        print(mode, {side: evidence['counts'] for side, evidence in sides.items()})


if __name__ == '__main__':
    main()
