"""Blind holding 06. Both replies belong to the same chart, including the new management clock."""
from datetime import datetime
import json

from scripts.research import subing_original_owner33 as previous

follow, opening, intake = previous.follow, previous.opening, previous.intake
RECORDED = datetime.fromisoformat('2026-12-13T11:03:18.315591+00:00')
SIXTH = follow.Answer(previous.NEXT_SEAL, previous.NEXT_RECEIPT,
                      'e1c2ab863a66a4849899a9bb4cdd12bcf8f8306ae5c5aa33b2a65496a03f6106',
                      RECORDED, 'HOLD', handover_to='30m')
NEXT_SEAL = '4ffae78416e9bfb069f958d509c4afd454975bd2993e8032230ae5fc83a4fee8'


def verified_answers():
    source = intake.read(follow.TRANSCRIPTS / (SIXTH.transcript + '.txt'), SIXTH.transcript)
    folder = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(folder / '0006.receipt.json', SIXTH.rendered))
    chart = intake.read(folder / '0006.html', receipt['page']).decode()
    if (source.decode() != '13:45继续持有4手\n30m吧' or receipt['seal'] != SIXTH.seal
            or follow._time(receipt['rendered_at']) >= RECORDED or '2026-04-15 13:45' not in chart
            or '多仓 4 手' not in chart or '15m 管理' not in chart):
        raise ValueError('OWNER34_ANSWER')
    return (*previous.verified_answers(), SIXTH)


def independent(*, capture=False, render=None):
    if render is not None and (capture or render != NEXT_SEAL):
        raise ValueError('OWNER34_INVALID_OPERATION')
    snapshot = None if capture or render is not None else (opening.digest, NEXT_SEAL)
    return follow._run(continuation_receipts=(opening,), continuation_answers=((opening.digest, verified_answers()),),
                       capture=capture, render=render, snapshot=snapshot)


NEXT_RECEIPT = '7f64241e974f065b79b1eb68f9762e10af583f5ce9c44f28980298c962bc380a'


def reviewed_path():
    """Publish only the prior six comparisons and the identity of the first full 30m chart."""
    before = previous.independent()
    now = independent()
    last = now['reviewed'][-1]
    if (before['sha256'] != SIXTH.seal or before['number'] != 6 or now['number'] != 7
            or now['reviewed'][:-1] != before['reviewed'] or now['entries'] != before['entries']
            or now['status'] != 'AWAITING_ANSWER' or now['sha256'] != NEXT_SEAL
            or (last['action'], last['handover_to']) != ('HOLD', '30m')):
        raise ValueError('OWNER34_CHAIN')
    public = follow.OUTPUT / opening.digest / 'public'
    receipt = json.loads(intake.read(public / '0007-t5.receipt.json', NEXT_RECEIPT))
    chart = intake.read(public / '0007-t5.html', receipt['page']).decode()
    if (receipt['seal'] != NEXT_SEAL or not RECORDED < follow._time(now['locked_at']) < follow._time(receipt['rendered_at'])
            or '2026-04-15 14:30' not in chart or '多仓 4 手' not in chart or '30m 管理' not in chart
            or '已确认收破前低次数 0' not in chart):
        raise ValueError('OWNER34_NEXT_PUBLIC_RECEIPT')
    return dict(seal=NEXT_SEAL, conditional=now['conditional'], independent=now['independent'],
                reviewed=len(now['reviewed']), pending=now['number'])
