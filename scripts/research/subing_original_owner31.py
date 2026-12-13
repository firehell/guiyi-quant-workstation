"""Close routine calibration with review 15. Only the separate HOLD receipt advances replay."""
from datetime import datetime
import json

from scripts.research import subing_original_entry_path as entries
from scripts.research import subing_original_owner30 as previous
from scripts.research import subing_original_review15 as page

PAGE_SHA = '92d27d748bc2e52218e2f3fa9da995ef1cbff950f38cc12e6a5135570b45a6e7'
RULE_SHA = '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612'
RECORDED = datetime.fromisoformat('2026-12-13T10:14:53.975660+00:00')
follow, opening, intake = previous.follow, previous.opening, previous.intake
THIRD = follow.Answer(page.SEAL, page.RECEIPT, '3595557a7c0ae351bdf589ac490eb6f760fcaedcec5ec32c9c111a6d01673257',
                      RECORDED, 'HOLD')
NEXT_SEAL = 'dfc7784df83e0fa0bb7dce7ee4feb208a28f87a414d624ccc8a547fefd63a7f7'
NEXT_RECEIPT = '73c02b2e95515d050c9cb33ed3b508d8eaf581d6740e3b8d75b9f10ebde478cb'


def report():
    answers = intake.read_calibration('15', '5a027f87d093', page.PAGE, PAGE_SHA, RULE_SHA,
                                      ('P17', 'P18', 'B19', 'A32', 'A33', 'A34'))
    return dict(answers=answers, sources={'15': RULE_SHA}, recorded_at=RECORDED.isoformat(),
                pending=[], calibration_only=['15'], intent=None)


def verified_answers():
    source = intake.read(follow.TRANSCRIPTS / (THIRD.transcript + '.txt'), THIRD.transcript)
    if source.decode().splitlines() != [f'苏冰 Original · 独立图 02 · 持仓 03 · {page.SEAL[:12]}', '[11:00] 继续持有']:
        raise ValueError('OWNER31_ANSWER')
    return (*previous.verified_answers(), THIRD)


def independent(*, capture=False, render=None):
    if render is not None and (capture or not entries._digest(render) or render != NEXT_SEAL):
        raise ValueError('OWNER31_INVALID_OPERATION')
    snapshot = None if capture or render is not None else (opening.digest, NEXT_SEAL)
    return follow._run(continuation_receipts=(opening,), continuation_answers=((opening.digest, verified_answers()),),
                       capture=capture, render=render, snapshot=snapshot)


def reviewed_path():
    """Verify both boundaries without revealing or rendering a pending model decision."""
    before = previous.independent()
    now = independent()
    if (before['sha256'] != THIRD.seal or before['number'] != 3 or now['number'] != 4
            or before['entries'] != now['entries'] or now['reviewed'][:-1] != before['reviewed']
            or now['sha256'] != NEXT_SEAL or now['status'] != 'AWAITING_ANSWER'
            or now['reviewed'][-1]['action'] != THIRD.action):
        raise ValueError('OWNER31_HOLDING_CHAIN')
    folder = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(folder / '0004.receipt.json', NEXT_RECEIPT))
    chart = intake.read(folder / '0004.html', receipt['page']).decode()
    if (receipt['seal'] != NEXT_SEAL or not RECORDED < follow._time(now['locked_at']) < follow._time(receipt['rendered_at'])
            or '2026-04-15 11:15' not in chart or '多仓 4 手' not in chart or '15m 管理' not in chart):
        raise ValueError('OWNER31_NEXT_PUBLIC_RECEIPT')
    return dict(seal=NEXT_SEAL, conditional=now['conditional'], independent=now['independent'],
                reviewed=len(now['reviewed']), pending=now['number'])
