"""Continue the second blind position alone. No additional rule questionnaire."""
from datetime import datetime
import json

from scripts.research import subing_original_owner32 as previous

follow, opening, intake = previous.follow, previous.opening, previous.intake
RECORDED = datetime.fromisoformat('2026-12-13T10:47:43.516026+00:00')
FIFTH = follow.Answer(previous.NEXT_SEAL, previous.NEXT_RECEIPT,
                       '13afe0d45d1ad63725772f7daf70048ae26f09bc0995452e927daba2c0b97d3a', RECORDED, 'HOLD')
NEXT_SEAL = '07f8ed569a7706209f8bc16e8fe7cd426c732db985b3e43124a171d67aa0baef'
NEXT_RECEIPT = '9169488528fb1efd5d658a3ad2b71304b30740eb1d6f35e2001865563289abf1'


def verified_answers():
    source = intake.read(follow.TRANSCRIPTS / (FIFTH.transcript + '.txt'), FIFTH.transcript)
    folder = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(folder / '0005.receipt.json', FIFTH.rendered))
    chart = intake.read(folder / '0005.html', receipt['page']).decode()
    if (source.decode() != '11:30继续持有4手' or receipt['seal'] != FIFTH.seal
            or follow._time(receipt['rendered_at']) >= RECORDED or '2026-04-15 11:30' not in chart
            or '多仓 4 手' not in chart or '15m 管理' not in chart):
        raise ValueError('OWNER33_ANSWER')
    return (*previous.verified_answers(), FIFTH)


def independent(*, capture=False, render=None):
    if render is not None and (capture or render != NEXT_SEAL):
        raise ValueError('OWNER33_INVALID_OPERATION')
    snapshot = None if capture or render is not None else (opening.digest, NEXT_SEAL)
    return follow._run(continuation_receipts=(opening,), continuation_answers=((opening.digest, verified_answers()),),
                       capture=capture, render=render, snapshot=snapshot)


def reviewed_path():
    """Report only answered comparisons, keeping the new prediction sealed."""
    prior = previous.independent()
    now = independent()
    if (prior['sha256'] != FIFTH.seal or prior['number'] != 5 or now['number'] != 6
            or prior['entries'] != now['entries'] or now['reviewed'][:-1] != prior['reviewed']
            or now['sha256'] != NEXT_SEAL or now['status'] != 'AWAITING_ANSWER'
            or now['reviewed'][-1]['action'] != FIFTH.action):
        raise ValueError('OWNER33_HOLDING_CHAIN')
    public = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(public / '0006.receipt.json', NEXT_RECEIPT))
    chart = intake.read(public / '0006.html', receipt['page']).decode()
    if (receipt['seal'] != NEXT_SEAL or not RECORDED < follow._time(now['locked_at']) < follow._time(receipt['rendered_at'])
            or '2026-04-15 13:45' not in chart or '多仓 4 手' not in chart or '15m 管理' not in chart):
        raise ValueError('OWNER33_NEXT_PUBLIC_RECEIPT')
    return dict(seal=NEXT_SEAL, conditional=now['conditional'], independent=now['independent'],
                reviewed=len(now['reviewed']), pending=now['number'])
