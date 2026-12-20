"""Continue the sealed owner path after the first full 30m bar. Keep the motive unassigned."""
from datetime import datetime
from decimal import Decimal as D
import json

from scripts.research import subing_original_owner34 as previous

follow, opening, intake = previous.follow, previous.opening, previous.intake
# Archive registration time, not a server-side message timestamp.
RECORDED = datetime.fromisoformat('2026-12-13T12:13:50.018331+00:00')
SEVENTH = follow.Answer(previous.NEXT_SEAL, previous.NEXT_RECEIPT,
                        '24f1b6bb3cf19db735322514e1da89ef12a572a663b1905c895b745baec53e05',
                        RECORDED, 'REDUCE', quantity=1)
ROOT = follow.OUTPUT / opening.digest


def verified_answers():
    source = intake.read(follow.TRANSCRIPTS / (SEVENTH.transcript + '.txt'), SEVENTH.transcript)
    public = ROOT / 'public'
    receipt = json.loads(intake.read(public / '0007-t5.receipt.json', SEVENTH.rendered))
    chart = intake.read(public / '0007-t5.html', receipt['page']).decode()
    question = json.loads(intake.read(ROOT / 'step-0007-t5.json', SEVENTH.seal))
    prior, current = question['packet']['contexts']['30m'][-2:]
    if (source.decode().splitlines()[0] != '14:30减1手' or receipt['seal'] != SEVENTH.seal
            or not follow._time(question['locked_at']) < follow._time(receipt['rendered_at']) < RECORDED
            or '2026-04-15 14:30' not in chart or '多仓 4 手' not in chart or '30m 管理' not in chart
            or D(current['low']) != 1078 or D(prior['low']) != D(current['close']) or D(current['close']) != 1079
            or SEVENTH.previous_low_confirmed):
        raise ValueError('OWNER39_REPLY')
    return (*previous.verified_answers(), SEVENTH)


def _continue(**kwargs):
    return follow._run(continuation_receipts=(opening,), continuation_answers=((opening.digest, verified_answers()),),
                       **kwargs)


def _before_tail():
    """Restore the exact previous prefix and apply the owner's answer without a synthetic fill."""
    from scripts.research import subing_original_entry_path as entries
    from scripts.research import subing_original_full_bar34 as t5

    trace = previous.independent()
    closed, = trace['completed']
    first = entries._first()
    prior = follow.ANSWERS[entries.opening_for(first)[2]['entry_owner_sha256']]
    leg = follow._resume_entry(first, closed, prior[-1].recorded_at)
    current = entries.opening_for(entries._advance(leg, opening))
    packet, _, _ = follow._first(ROOT, current, None, follow._version(), write=False)
    prefix = follow._walk(ROOT, current, verified_answers(), None, reviewed_prefix=7)
    if prefix['sha256'] != SEVENTH.seal or prefix['reviewed'][:-1] != trace['reviewed']:
        raise ValueError('OWNER39_REVIEW_PREFIX')
    history = []
    for index, answer in enumerate(verified_answers(), 1):
        name = 'step-0007-t5.json' if index == 7 else f'step-{index:04d}.json'
        data = json.loads(intake.read(ROOT / name, answer.seal))['packet']
        reviewed, digest = follow.h.read_json(ROOT / f'answer-{index:04d}.json')
        history.append(t5.path.PathStep(data, answer.seal, reviewed, digest))
    overlap = json.loads(intake.read(ROOT / 'step-0007.json', t5.OVERLAP))['packet']
    replay = t5._restore(*current[:2], packet, history, overlap)
    state = replay.study.owner_state
    pending = state.exit_state.pending
    if (state.quantity != 4 or not pending or pending.action != 'REDUCE' or pending.quantity != 1
            or pending.evidence_ids != (history[-1].answer_sha256,) or replay.study.owner_confirmed_previous_low_count):
        raise ValueError('OWNER39_REDUCTION_NOT_PENDING')
    return replay, history[-1].answer_sha256


def tail_checkpoint(*, write=False):
    """Review P14 on its own prefix before the next completed 30m bar, without changing the sealed policy."""
    from datetime import timedelta
    from guiyi_quant import subing_original_risk29 as risk
    from scripts.research import subing_original_full_bar34 as t5

    replay, digest = _before_tail()
    study = replay.study
    record = ROOT / 'tail-0007-p14.json'
    end = datetime.fromisoformat('2026-04-15T14:50:00+08:00')
    rows = None
    if write and not record.exists():
        rows = []
        at, day = study.owner.last_at, study.owner.day
        with follow.h.readonly_source(follow.h.ARCHIVE) as source:
            while at < end:
                at, day = t5.path.first._endpoint(source, t5.path.BarFrequency.M1, day, at)
                if at > end:
                    raise ValueError('OWNER39_TAIL_ENDPOINT')
                rows.append(follow.h.minute_record(source.minute(at, day)))
    facts, identity, locked = follow._sealed(record, dict(parent=digest, policy=risk.VERSION), RECORDED,
                                             rows, write=write)
    if len(facts) != 20:
        raise ValueError('OWNER39_TAIL_COVERAGE')
    for row in facts:
        minute = follow.h.recorded_minute(row)
        bar = minute.execution.bar
        if bar.bar_end != study.owner.last_at + timedelta(minutes=1) or not minute.active_rank1:
            raise ValueError('OWNER39_TAIL_MINUTES')
        replay.take_minute(minute)
    position = study.owner.positions[follow.h.CONTRACT]
    if (bar.bar_end != end or minute.received_at != end or not bar.observation_eligible
            or study.owner_state.period.active_frequency != '30m' or position.side != 'LONG'):
        raise ValueError('OWNER39_TAIL_SCOPE')
    gross = sum((bar.close-lot.price)*lot.quantity*minute.execution.facts.multiplier for lot in position.lots)
    reason = risk.tail_reason('30m', observed_at=end, final_session_open=bar.session_open_at,
                              day_close=bar.session_close_at, remaining_gross=gross)
    return dict(sha256=identity, locked=locked, reason=reason, quantity=position.quantity, gross=gross,
                fills=study.projection()[study.owner.run_id]['fills'], minutes=facts)


TAIL = 'adfc139bca7448b866b437a4d4cfb056a81c107a2932c465c0949e8fc7aed99f'
NEXT_SEAL = '60ef4114acba4bd13250d7d9f505456b9059934e50a8eaf23f10e7eb3c0ada92'


def independent(*, render=None):
    if render is not None and render != NEXT_SEAL:
        raise ValueError('OWNER39_WRONG_QUESTION')
    tail = tail_checkpoint()
    step = json.loads(intake.read(ROOT / 'step-0008.json', NEXT_SEAL))
    data = step['packet']
    if (tail['sha256'] != TAIL or tail['reason'] or tail['quantity'] != 3
            or tail['minutes'] != data['minutes'][:20] or len(data['minutes']) != 30
            or tail['locked'] >= follow._time(step['locked_at']) or data['management_frequency'] != '30m'
            or follow._time(data['cutoff']) != datetime.fromisoformat('2026-04-15T15:00:00+08:00')
            or data['projection']['2026-04-15-holding-owner']['fills'] != tail['fills']):
        raise ValueError('OWNER39_TAIL_DRIFT')
    result = _continue(snapshot=(opening.digest, NEXT_SEAL))
    if (result['number'] != 8 or result['status'] != 'AWAITING_ANSWER' or
            result['reviewed'][-1]['conditional'] != 'DIFFERENCE' or result['independent'] != {'NO_MODEL_POSITION': 7}):
        raise ValueError('OWNER39_RESTORE')
    return result if render is None else _continue(render=render)


NEXT_RECEIPT = '201443d233e729ff93d46d6f6bc4255f47684844677ed64cb6adecd27c20b8d9'


def reviewed_path():
    now = independent()
    public = ROOT / 'public'
    receipt = json.loads(intake.read(public / '0008.receipt.json', NEXT_RECEIPT))
    page = intake.read(public / '0008.html', receipt['page']).decode()
    if (receipt['seal'] != NEXT_SEAL or follow._time(receipt['rendered_at']) <= follow._time(now['locked_at'])
            or '2026-04-15 15:00' not in page or '多仓 3 手' not in page or '30m 管理' not in page
            or '无待成交退出' not in page
            or any(word in page for word in ('forecast', 'given_owner_position', 'autonomous_model_decision'))):
        raise ValueError('OWNER39_NEXT_RECEIPT')
    return dict(conditional=now['conditional'], independent=now['independent'], seal=NEXT_SEAL,
                reviewed=len(now['reviewed']), pending=now['number'])


if __name__ == '__main__':
    print(json.dumps(reviewed_path(), ensure_ascii=False))
