"""Returned review 12. Replay the original entry model separately from calibration."""
from datetime import date, datetime

from scripts.research import subing_original_entry_path as entries
from scripts.research import subing_original_follow as follow
from scripts.research import subing_original_owner27 as intake
from scripts.research import subing_original_review12 as review

PAGE_SHA = 'b5758962645f19a7cb90e0494a01e15245e6b993377efd3d4494fc8bd01de8b3'
HISTORY_SHA = '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19'
RULE_SHA = '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40'
SHORT_SHA = '1376ce9bd1c67a50f5baadb4f24b1cb15d1f3f744da9d4b2f7b802c58819aaf0'
OPENING = entries.EntryReceipt(
    2, date(2026, 4, 15), review.SEAL, review.RECEIPT,
    '73dcf3943055e047b4ec9a36e6ee4e3dde0065ede0a9121b02cd9a54c296ed24',
    datetime.fromisoformat('2026-12-13T08:51:51.344712+00:00'),
)


def report():
    rules = intake.read_calibration('12', '773fa28b9538', review.PAGE, PAGE_SHA, RULE_SHA,
                                    tuple(row[0] for row in review.RULES) + ('S6', 'S7'))
    history = intake.read_calibration('08', '0b8a85e317a2', review.optional.PAGE, HISTORY_SHA, SHORT_SHA,
                                      tuple(f'K{i}' for i in range(1, 9)))
    if any(v != '近零｜开空｜' for v in history.values()):
        raise ValueError('OWNER28_SHORT_SCOPE')
    return dict(answers={**rules, **history}, sources={'12': RULE_SHA, '08': SHORT_SHA},
                calibration_only=['12', '08'], intent=None)


def independent(*, capture=False, render=None):
    """One operation at a time. The original image must be reproducible in the rendering environment."""
    if capture and render is not None:
        raise ValueError('OWNER28_CAPTURE_BEFORE_RENDER')
    if render is not None and not entries._digest(render):
        raise ValueError('OWNER28_SEAL')
    # A later answer must not change the read-only report from review 12.
    snapshot = None if capture or render is not None else (
        OPENING.digest, '0b799539a0e96fd4d9d6169ebf170301f5c8d5fe20fe762431bb711c64d9d8a4')
    result = follow._run(continuation_receipts=(OPENING,), capture=capture, render=render, snapshot=snapshot)
    if result['completed'][0]['sha256'] != review.PARENT:
        raise ValueError('OWNER28_PARENT')
    return result
