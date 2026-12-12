"""Read the signed-off Review 03 examples without rewriting Review 02's unanswered items."""

from datetime import datetime
import json
from pathlib import Path

from scripts.research import subing_original_review02_answers as previous
from scripts.research.subing_original_review03 import LOCK_SHA

ROOT = previous.ROOT
DIRECTORY = previous.DIRECTORY
ANSWERS = DIRECTORY / 'owner-review-03.json'
ANSWERS_SHA256 = '79a506c6cd63d5fb3071cb5463f636f9cdb236a0a5d6930719af82b0ca8054c4'
APPROVED_IDS = (*previous.UNREVIEWED_IDS, 'A12', 'A13', 'A14', 'A15')


def _verify_scope(receipt, sheet):
    rows = [row for _, _, group in sheet['groups'] for row in group]
    if (receipt['mode'] != 'OWNER_APPROVED_AFTER_DRAFT' or receipt['review_id'] != '20261212-03'
            or not receipt['page_id'] == sheet['page_id'] == '052f17b41678'
            or receipt['original_blind_scoring'] is not False or sheet['original_blind_scoring'] is not False
            or receipt['previous_answers_sha256'] != previous.ANSWERS_SHA256
            or receipt['unreviewed'] != [] or sheet['question_sha256'] != LOCK_SHA
            or datetime.fromisoformat(receipt['recorded_at']).utcoffset() is None
            or tuple(row[0] for row in rows) != APPROVED_IDS
            or set(receipt['answers']) != set(APPROVED_IDS)):
        raise ValueError('REVIEW03_SCOPE_MISMATCH')
    for key, title, _, draft, *_ in rows:
        if not draft.strip() or receipt['answers'][key] != dict(status='APPROVED', title=title, response=draft):
            raise ValueError(f'REVIEW03_APPROVAL_MISMATCH {key}')


def read_answers(*, root: Path = ROOT) -> dict:
    root = root.resolve()
    checked = previous._checked_bytes
    receipt = json.loads(checked(root, ANSWERS, ANSWERS_SHA256))
    sheet = json.loads(checked(root, DIRECTORY / '03/items.json', receipt['items_sha256']))
    _verify_scope(receipt, sheet)
    previous.read_answers(root=root)
    checked(root, DIRECTORY / 'review-03.html', sheet['html_sha256'])
    checked(root, DIRECTORY / '03/question-lock.json', LOCK_SHA)
    for path, digest in sheet['image_sha256'].items():
        checked(root, DIRECTORY / path, digest)
    return receipt
