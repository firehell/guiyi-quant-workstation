"""Read back the returned calibration sheets separately from the original blind answers."""
from pathlib import Path
import re

from scripts.research import subing_original_owner23 as review10


ROOT = Path(__file__).resolve().parents[2] / 'output'
ANSWERS = ROOT / 'subing-original-owner-review'
SHEETS = {
    '09': ('973c30678db5', '22', '6a1e16529d9c6eb076088f6c1ea1970cd808f0c0d525c8dcbfea4c70ae1f5839',
           '85336ee4453a4646274b222e9b1a6b690b55f47baa793782f00e1c303a7d2b5b', ('L1', 'L2', 'L3')),
    '11': ('8461a91d04f3', '24', 'c66d99d6414582510cf03fa93cd6911bf2bfef4063f93d1883399b9bef1aac31',
           'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba',
           ('S3', 'S4', 'P8', 'P9', 'T5', 'A19', 'A20', 'P10')),
}
read = review10.board.score._pinned


def _calibration(number):
    key, batch, page_sha, digest, expected = SHEETS[number]
    path = ROOT / f'subing-original-evidence-{batch}/public/review-{number}.html'
    return read_calibration(number, key, path, page_sha, digest, expected)


def read_calibration(number, key, path, page_sha, digest, expected):
    page = read(path, page_sha).decode()
    header, text = read(ANSWERS / (digest + '.txt'), digest).decode().split('\n', 1)
    if key not in page or header != f'苏冰 Original · 批注 {number} · 历史校准 · {key}':
        raise ValueError('ORIGINAL27_SHEET')
    answers = {}
    for item in re.split(r'\n(?=\[)', text):
        label, value = item.removeprefix('[').split('] ', 1)
        code = label.split()[0]
        if (not item.startswith('[') or f'data-id="{label}"' not in page or not value.strip()
                or code in answers):
            raise ValueError('ORIGINAL27_ANSWER')
        answers[code] = value
    if tuple(answers) != expected:
        raise ValueError('ORIGINAL27_SCOPE')
    return answers


def report():
    independent = review10.report()
    source = review10.RECEIPTS[0].sha256
    if independent['cell_status_counts'] != {'SCORED': 18} or independent['disposition'] != 'COMPLETE':
        raise ValueError('ORIGINAL27_SHORT_REVIEW')
    # Preserve the two slope explanations outside the unmodified sealed scorer.
    lines = read(ANSWERS / (source + '.txt'), source).decode().splitlines()[1:]
    answers = {line[1:4]: line[6:] for line in lines}
    if tuple(answers) != tuple(independent['items']):
        raise ValueError('ORIGINAL27_SHORT_IDENTITY')
    for number in SHEETS:
        answers.update(_calibration(number))
    return dict(answers=answers, independent=independent,
                sources={'09': SHEETS['09'][3], '10': source, '11': SHEETS['11'][3]},
                calibration_only=['09', '11'], intent=None)
