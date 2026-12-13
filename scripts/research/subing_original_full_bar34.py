"""T5 migration for the already sealed overlap. Never feed an artificial HOLD to the old clock."""
from dataclasses import replace
from datetime import timedelta

from scripts.research import subing_original_holding_path as path

OVERLAP = 'a52f91d62998301f7112ffd06174436872c44dc60d3020b7ad2ddf3deb574cda'
ANSWER = 'e1c2ab863a66a4849899a9bb4cdd12bcf8f8306ae5c5aa33b2a65496a03f6106'


def applies(history):
    return len(history) >= 6 and history[5].answer['transcript'] == ANSWER


def _restore(case, model, first, history, overlap):
    if not applies(history) or history[5].answer['handover_to'] != '30m':
        raise ValueError('T5_HANDOVER_REQUIRED')
    replay = path._restore(case, model, first, history[:6])
    study = replay.study
    state = study.owner_state
    end = path._time(overlap['cutoff'])
    since = study.owner.last_at
    if study.states[study.model.run_id].quantity or study.states[study.model.run_id].pending_entry:
        raise ValueError('T5_NOT_CONDITIONAL_ONLY')
    if (state.period.active_frequency != '30m' or state.exit_state.last_bar_end is not None
            or not since <= state.period.active_since < end or overlap['model_steps']
            or state.exit_state.pending or study.owner_confirmed_previous_low_count != 0):
        raise ValueError('T5_MIGRATION_SCOPE')
    for record in overlap['minutes']:
        replay.take_minute(path.old.recorded_minute(record))
    rows = overlap['contexts']['30m']
    start = path._read_context('30m', end, rows, overlap['provenance']['30m'], replay.minutes, None)
    if (study.owner.last_at != end or not start < since < end or end - start != timedelta(minutes=30)
            or study.projection() != overlap['projection'] or study.owner_state != state):
        raise ValueError('T5_OVERLAP_DRIFT')
    # Update only the technical predecessor. No decision, exit count, position or holding duration advances.
    held = replace(state.exit_state, last_bar_end=end, last_confirmed_at=end + path.old.TIME_TICK)
    study.states[study.owner.run_id] = replace(state, exit_state=held)
    replay.contexts['30m'] = rows
    for step in history[6:]:
        replay.restore_packet(step.packet)
        replay.answer(step)
    return replay


def first_full(packet, overlap):
    if packet['status'] != 'AWAITING_ANSWER':
        return
    at = path._time(overlap['cutoff'])
    context = packet['contexts']['30m']
    if (path._time(packet['cutoff']) != at + timedelta(minutes=30)
            or path._time(context[-2]['bar_end']) != at or len(packet['minutes']) != 30
            or packet['forecast']['owner_confirmed_previous_low_count'] != 0):
        raise ValueError('T5_FIRST_FULL_CLOCK')


def validate(case, model, first, history, overlap, packet):
    replay = _restore(case, model, first, history, overlap)
    if len(history) == 6:
        first_full(packet, overlap)
    replay.restore_packet(packet)
    return replay.study.projection()


def advance(case, model, first, history, overlap, source):
    replay = _restore(case, model, first, history, overlap)
    study = replay.study
    if replay.answer_application['status'] == 'HANDOVER_REQUEST_NOT_SUPPORTED':
        raise ValueError('T5_UNPROVEN_TRANSFER')
    mark, day = study.owner.last_at, study.owner.day
    due = path._due(source, study.owner_state, day, mark)
    target, trading_day, freq = due
    schedule = dict(owner=path._schedule_entry(due), model=[])
    rows = []
    while mark < target:
        mark, day = path.first._endpoint(source, path.BarFrequency.M1, day, mark)
        if mark > target:
            raise ValueError('T5_MISSING_MINUTE')
        minute = source.minute(mark, day)
        replay.take_minute(minute)
        rows.append(path.old.minute_record(minute))
        if not study.owner_state.quantity:
            return replay.packet('FLAT', rows, [], schedule=schedule)
    context, proof = source.context(path.FREQUENCIES[freq], trading_day, target)
    start = max(path._time(context[-2]['bar_end']), minute.execution.bar.session_open_at)
    if start < study.owner_state.period.active_since:
        raise ValueError('T5_INCOMPLETE_UPPER_BAR')
    packet = replay.packet('AWAITING_ANSWER', rows, [], schedule=schedule, cutoff=target,
                           frequency=freq, context=context, evidence=proof)
    if len(history) == 6:
        first_full(packet, overlap)
    return packet
