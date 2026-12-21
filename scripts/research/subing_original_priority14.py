"""Replay completed priority evidence over the opened JM2605 training archive."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import date, datetime
from hashlib import file_digest, sha256
import json
from pathlib import Path

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original_priority14 import (
    ClosedEndpoint, EndpointFinalization, Observation, POLICY, PriorityCursor, observation, review_priority,
)
from scripts.research import subing_original_period_sequence as base


OUTPUT = base.ROOT / 'output/subing-original-evidence-14/priority-v2.json'
SEGMENT = 'JM2605_OPENED_TRAINING_RANK1'
COURSES = Path('/Volumes/扩展盘/期货学习资料/苏冰一二三期合集/3.第三期训练营课程（23集）')
ORIGINAL_MEDIA = {
    'c006_r02': ('006.第六节 交易快捷键设置1.6.mp4', 'c6a4ff315fcf71874c4a84a0a41abce976a81f576b099ca0f01f9bbba55377b3',
                  (1254, 1273), 'e39a4acc226786e076bcff44f80cb1c1de2c719347c42cac9e8b3ed6241aed8e', (1240, 1270)),
    'c016_r02': ('016.专项训练1 震荡行情把握交易机会.mp4', '5632735531a8a54ee4e32dbf442be6c0fe503b691d9c68c5e1c99ac82679e525',
                  (666, 683), '67b381cb0671f0a2d86b093d67967a0ea516ab0a17950a3a43157e1532915b87', (672, 725)),
}


def _original_media():
    result = {}
    for rule, (name, expected, interval, audio_hash, visual) in ORIGINAL_MEDIA.items():
        path = COURSES / name
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError(f'PRIORITY14_ORIGINAL_VIDEO_IDENTITY {rule}')
        result[rule] = {'path': str(path), 'source_sha256': expected, 'audio_seek_seconds': interval,
                        'audio_clip_sha256': audio_hash, 'visual_seek_seconds': visual,
                        'review': 'FRAME_VISUAL_CHECK_AND_LOCAL_RAW_AUDIO_ASR'}
    return result


def _restore(cursor):
    """Exercise restart from the JSON checkpoint representation used by the study."""
    value = json.loads(json.dumps(asdict(cursor), default=str, sort_keys=True))
    closed = tuple(ClosedEndpoint(
        datetime.fromisoformat(row['bar_end']), date.fromisoformat(row['trading_day']),
        tuple(Observation(**(item | {'confirmed_at': datetime.fromisoformat(item['confirmed_at'])}))
              for item in row['observations']), datetime.fromisoformat(row['finalized_at']), row['finalization_source'],
    ) for row in value.pop('closed'))
    return PriorityCursor(**value, closed=closed)


def replay():
    groups, warm, days, hashes, account, covered = base._read_inputs()
    prior_days = dict(zip(days[1:], days[:-1], strict=True))
    recent = {frequency: base._ema(frequency, row, hashes) for frequency, row in warm.items()}
    cursor = PriorityCursor(base.PRODUCT, base.CONTRACT, SEGMENT)
    state = DecisionState(base.PRODUCT, base.CONTRACT)
    candidates = {datetime.fromisoformat(row['bar_end']): row['signal'] for row in account['candidates']}
    holdings = {datetime.fromisoformat(row['bar_end']): row for row in account['holding_trace']}
    fills = iter(account['fills'])
    fill = next(fills, None)
    trace = []
    statuses, management, relations, conflicts = Counter(), Counter(), Counter(), Counter()
    duplicated = restarted = incomplete = 0
    endpoints = tuple(sorted(groups))
    for index, endpoint in enumerate(endpoints):
        group = groups[endpoint]
        as_of = endpoint + base.TICK
        while fill is not None and (fill_at := datetime.fromisoformat(fill['fill_at'])) <= endpoint:
            state = base._fill(state, fill, fill_at)
            fill = next(fills, None)
        day, = {date.fromisoformat(row['trading_day']) for _, row in group.values()}
        completed = tuple(base._ema(frequency, row, hashes) for frequency, (_, row) in group.items())
        crosses = tuple(item for frequency, (prior, row) in group.items()
                        if (item := base._cross(frequency, prior, row, hashes)) is not None)
        incoming = (*completed, *crosses)
        prediction, managing = candidates.pop(endpoint, None), holdings.pop(endpoint, None)
        if prediction is not None:
            if prediction['counterfactual'] or not any(c.fact.frequency == '15m' and c.fact.side == 'LONG' for c in crosses):
                raise ValueError('PRIORITY14_TRAINING_SIGNAL_IDENTITY')
            if prediction['status'] == 'OPEN':
                incoming += (base._fact('15m', group['15m'][1], hashes, 'LONG', 'INDEPENDENT_ENTRY',
                                        source_ref=f'{account["model_sha256"]}:training:{endpoint.isoformat()}'),)
        if managing is not None:
            if managing['quantity'] != state.quantity or managing['frequency'] != state.period.active_frequency:
                raise ValueError('PRIORITY14_TRAINING_HOLDING_IDENTITY')
            if managing['status'] == 'EXIT_INTENT':
                state = base._obligation(state, managing, as_of)
                freq = managing['frequency']
                incoming += (base._fact(freq, group[freq][1], hashes, state.exit_state.side, 'EXIT_ONLY',
                                        source_ref=state.exit_state.pending.intent_id),)
        options = dict(segment=SEGMENT, incoming=incoming, background=tuple(recent.values()),
                       endpoint=endpoint, as_of=as_of, trading_day=day, expected_frequency=frozenset(group),
                       expected_previous_endpoint=endpoints[index-1] if index else None,
                       prior_trading_day=prior_days.get(day), scope=base.JM_SCOPE,
                       prior_endpoints=tuple((endpoint, frequency, recent[frequency].fact.bar_end)
                                             for frequency in ('30m', '60m')))
        # Finalize after deriving every role from the verified OHLCV and ledger,
        # before emulating partial delivery or retries of that fixed inventory.
        inventory = tuple(observation(item) for item in incoming)
        source = sha256(json.dumps([*hashes.values(), base.previous.REPORT_SHA,
                                   [asdict(item) for item in inventory]],
                                  sort_keys=True, default=str).encode()).hexdigest()
        options['finalization'] = EndpointFinalization(base.PRODUCT, base.CONTRACT, SEGMENT, endpoint, day,
                                                       as_of, source, inventory)
        if crosses or managing is not None:
            partial = review_priority(cursor, state, **(options | {'incoming': incoming[:-1]}))
            if partial.status != 'WAIT_INCOMPLETE_ENDPOINT' or partial.cursor != cursor or partial.sequence is not None:
                raise ValueError('PRIORITY14_PARTIAL_ROLE_ACCEPTED')
            incomplete += 1
        outcome = review_priority(cursor, state, **options)
        if outcome.sequence is None or outcome.status != 'REVIEWED':
            raise ValueError('PRIORITY14_ENDPOINT_UNPROVEN')
        cursor = outcome.cursor
        seq = outcome.sequence
        # Re-inject actual completed sources in reverse delivery order.
        if crosses or managing is not None:
            duplicate = review_priority(cursor, state, **(options | {'incoming': tuple(reversed(incoming))}))
            if duplicate.status != 'REPLAY_NO_CHANGE' or duplicate.cursor != cursor or duplicate.sequence is not None:
                raise ValueError('PRIORITY14_REAL_DUPLICATE_REISSUED')
            duplicated += duplicate.repeated_observations
            statuses[seq.entry.status] += 1
            management[seq.management] += 1
            relations.update(f'{v.signal.frequency}->{v.frequency}:{v.relation}' for v in seq.comparisons)
            conflicts.update(seq.conflicts)
            trace.append({'endpoint': endpoint, 'trading_day': day, 'status': seq.entry.status,
                          'reasons': seq.entry.reasons, 'crosses': [asdict(item) for item in crosses],
                          'comparisons': [asdict(item) for item in seq.comparisons], 'conflicts': seq.conflicts,
                          'management': seq.management, 'active_period': seq.active_frequency,
                          'warnings': [asdict(x) for x in seq.lower_period_warnings],
                          'pending_exit': asdict(seq.entry.exit_obligation) if seq.entry.exit_obligation else None,
                          'deduplicated_deliveries': duplicate.repeated_observations})
        if index in {0, len(groups) // 2, len(groups) - 1}:
            checkpoint = _restore(cursor)
            if checkpoint != cursor or review_priority(checkpoint, state, **options).status != 'REPLAY_NO_CHANGE':
                raise ValueError('PRIORITY14_RESTART_REISSUED')
            cursor = checkpoint
            restarted += 1
        if managing is not None and managing['status'] == 'HANDOVER':
            state = base._handover(state, managing, as_of)
        recent.update({item.fact.frequency: item for item in completed})
        state = replace(state, as_of=as_of)
    if fill is not None or candidates or holdings or state.quantity != account['remaining_quantity']:
        raise ValueError('PRIORITY14_TRAINING_ARCHIVE_CONTINUITY')
    return {'policy': POLICY, 'scope': SEGMENT, 'since': days[0], 'through': days[-1],
            'trading_days': len(days), 'covered_bars': dict(covered) | {'1d': len(days)},
            'verified_endpoint_batches': len(cursor.closed), 'trace_count': len(trace),
            'source_sha256': {**hashes, 'account': base.previous.REPORT_SHA, 'tape': base.previous.TAPE_SHA},
            'course_and_owner_sources': base._source_notes(), 'original_media': _original_media(),
            'code_sha256': {Path(p).name + ':' + name: sha256(Path(p).read_bytes()).hexdigest()
                            for name, p in (('core', review_priority.__code__.co_filename), ('replay', __file__))},
            'statuses': statuses, 'management': management,
            'crosses': Counter(f'{item["fact"]["frequency"]}:{item["fact"]["side"]}'
                               for row in trace for item in row['crosses']),
            'strict_prior_relations': relations, 'conflicts': conflicts, 'duplicate_observations': duplicated,
            'restart_checkpoints': restarted, 'rejected_incomplete_deliveries': incomplete,
            'independent_entry_scope': 'FROZEN_TRAINING_FORECAST_REVIEW_ONLY',
            'unproven': ('CROSS_PERIOD_WINNER_AMONG_INDEPENDENT_ENTRIES', 'CROSS_PERIOD_EQUIVALENCE_FOR_DISTINCT_SIGNALS',
                         'AUTOMATIC_WEAK_DAY_EXCEPTION_OUTSIDE_APPROVED_EXAMPLES'), 'trace': trace}


def main():
    report = replay()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False, default=str) + '\n'
    with OUTPUT.open('x', encoding='utf-8') as file:
        file.write(content)
    print(OUTPUT, sha256(content.encode()).hexdigest())


if __name__ == '__main__':
    main()
