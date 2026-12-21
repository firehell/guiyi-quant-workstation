"""Owner's review 13 and independent position answer, kept on separate routes."""
from datetime import datetime

from scripts.research import subing_original_owner28 as previous
from scripts.research import subing_original_review13 as page

PAGE_SHA = '97615eeee69d865b3cd339299a4cef8d6c61c89be703799e6e45f32611aa1214'
RULE_SHA = '3f53064864941dcd7dc88d809b499c65aa7eae281413d36ff09e58a19513f4ad'
RECORDED = datetime.fromisoformat('2026-12-13T09:12:22.297036+00:00')
follow = previous.follow
FIRST = follow.Answer(page.SEAL, page.RECEIPT, '8ba72438b4235d7d1d5b4cbb27026467d10680ed42db188407959fb7893c923c',
                      RECORDED, 'HOLD')


def report():
    answers = previous.intake.read_calibration('13', 'd9da298ab81f', page.PAGE, PAGE_SHA, RULE_SHA,
                                               ('S8', 'S9', *(row[0] for row in page.RULES)))
    return dict(answers=answers, sources={'13': RULE_SHA}, recorded_at=RECORDED.isoformat(),
                calibration_only=['13'], intent=None)


def verified_first():
    source = previous.intake.read(follow.TRANSCRIPTS / (FIRST.transcript + '.txt'), FIRST.transcript)
    if source.decode().splitlines() != [f'苏冰 Original · 独立图 02 · 持仓 01 · {page.SEAL[:12]}', '[10:15] 继续持有']:
        raise ValueError('OWNER29_ANSWER')
    return FIRST


def independent(*, capture=False, render=None):
    if capture and render is not None or render is not None and not previous.entries._digest(render):
        raise ValueError('OWNER29_INVALID_OPERATION')
    # Reproduce the second sealed question without consuming its later answer.
    snapshot = None if capture or render is not None else (
        previous.OPENING.digest, 'e0f29c1d5968fde41c0beb7c212d9d733e2265c2abe41b323a3541c04ce4643f')
    return follow._run(continuation_receipts=(previous.OPENING,),
                       continuation_answers=((previous.OPENING.digest, (verified_first(),)),),
                       capture=capture, render=render, snapshot=snapshot)
