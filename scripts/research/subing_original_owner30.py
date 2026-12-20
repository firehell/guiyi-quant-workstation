"""Review 14. Only the independently returned holding answer advances the sealed path."""
from datetime import datetime

from scripts.research import subing_original_owner29 as previous
from scripts.research import subing_original_review14 as page

PAGE_SHA = 'da2964f3a3dbba5f1822f6f1e093eec6206ac966a664eedcd7885e6935c69517'
RULE_SHA = '31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6'
RECORDED = datetime.fromisoformat('2026-12-13T09:55:04.180697+00:00')
follow = previous.follow
opening = previous.previous.OPENING
intake = previous.previous.intake
SECOND = follow.Answer(page.SEAL, page.RECEIPT, '4c9d2ba82614389610e90a1ec883a1b4e7882ca343d511d348e5f13d30337794',
                       RECORDED, 'HOLD')


def report():
    answers = intake.read_calibration('14', '72f080bd5d98', page.PAGE, PAGE_SHA, RULE_SHA,
                                      ('B17', 'B18', 'B20', 'A28', 'A29', 'A30', 'A31'))
    return dict(answers=answers, sources={'14': RULE_SHA}, recorded_at=RECORDED.isoformat(),
                pending=['P17', 'P18', 'A32', 'B19'], calibration_only=['14'], intent=None)


def verified_answers():
    source = intake.read(follow.TRANSCRIPTS / (SECOND.transcript + '.txt'), SECOND.transcript)
    if source.decode().splitlines() != [f'苏冰 Original · 独立图 02 · 持仓 02 · {page.SEAL[:12]}', '[10:45] 继续持有']:
        raise ValueError('OWNER30_ANSWER')
    return previous.verified_first(), SECOND


def independent(*, capture=False, render=None):
    if render is not None and (capture or not previous.previous.entries._digest(render)):
        raise ValueError('OWNER30_INVALID_OPERATION')
    snapshot = None if capture or render is not None else (
        opening.digest, 'f513ba906be6044348edf31cf0385534d5f549b16eb93d2777c99dff65fa2091')
    return follow._run(continuation_receipts=(opening,), continuation_answers=((opening.digest, verified_answers()),),
                       capture=capture, render=render, snapshot=snapshot)
