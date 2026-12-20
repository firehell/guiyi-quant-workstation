"""Continue the second blind position alone. No additional rule questionnaire."""
from datetime import datetime
import json

from scripts.research import subing_original_owner31 as previous

follow, opening, intake = previous.follow, previous.opening, previous.intake
RECORDED = datetime.fromisoformat('2026-12-13T10:32:54.126007+00:00')
FOURTH = follow.Answer(previous.NEXT_SEAL, previous.NEXT_RECEIPT,
                       '6901695cedc4bae0c6fa6e5c271c1cf1b36392b7e807462a40feb40ae4f982a0', RECORDED, 'HOLD')
NEXT_SEAL = '46628ed6d69126fd5d5075ffef7923429ef675a13b09360c99bd91ea74889661'
NEXT_RECEIPT = 'a54e98ab7cd043c23467f3942a03cd2af7e1485bd07ca8f43841c732ad5db797'


def verified_answers():
    source = intake.read(follow.TRANSCRIPTS / (FOURTH.transcript + '.txt'), FOURTH.transcript)
    folder = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(folder / '0004.receipt.json', FOURTH.rendered))
    chart = intake.read(folder / '0004.html', receipt['page']).decode()
    if (source.decode() != '11:15 继续持有4手' or receipt['seal'] != FOURTH.seal
            or follow._time(receipt['rendered_at']) >= RECORDED or '2026-04-15 11:15' not in chart
            or '多仓 4 手' not in chart or '15m 管理' not in chart):
        raise ValueError('OWNER32_ANSWER')
    return (*previous.verified_answers(), FOURTH)


def independent(*, capture=False, render=None):
    if render is not None and (capture or render != NEXT_SEAL):
        raise ValueError('OWNER32_INVALID_OPERATION')
    snapshot = None if capture or render is not None else (opening.digest, NEXT_SEAL)
    return follow._run(continuation_receipts=(opening,), continuation_answers=((opening.digest, verified_answers()),),
                       capture=capture, render=render, snapshot=snapshot)


def reviewed_path():
    """Report only answered comparisons, keeping the new prediction sealed."""
    prior = previous.independent()
    now = independent()
    if (prior['sha256'] != FOURTH.seal or prior['number'] != 4 or now['number'] != 5
            or prior['entries'] != now['entries'] or now['reviewed'][:-1] != prior['reviewed']
            or now['sha256'] != NEXT_SEAL or now['status'] != 'AWAITING_ANSWER'
            or now['reviewed'][-1]['action'] != FOURTH.action):
        raise ValueError('OWNER32_HOLDING_CHAIN')
    public = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(public / '0005.receipt.json', NEXT_RECEIPT))
    chart = intake.read(public / '0005.html', receipt['page']).decode()
    if (receipt['seal'] != NEXT_SEAL or not RECORDED < follow._time(now['locked_at']) < follow._time(receipt['rendered_at'])
            or '2026-04-15 11:30' not in chart or '多仓 4 手' not in chart or '15m 管理' not in chart):
        raise ValueError('OWNER32_NEXT_PUBLIC_RECEIPT')
    return dict(seal=NEXT_SEAL, conditional=now['conditional'], independent=now['independent'],
                reviewed=len(now['reviewed']), pending=now['number'])
