"""Read the sealed second Original owner review and its exact chart sources."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = Path('output/subing-original-owner-review')
ANSWERS = DIRECTORY / 'owner-review-02.json'
ANSWERS_SHA256 = '8d1896fb8b61911bb3b6060794049e35335532fcc7b49d70d884bfbe8e390ecf'
APPROVED_IDS = ('A7', 'A8', 'A9', 'A10', 'A11', 'B8', 'B9', 'B10', 'B11', 'B12')
UNREVIEWED_IDS = ('C3', 'C4', 'C5', 'P3', 'P4', 'P5')
ITEM_GROUPS = {
    DIRECTORY / '02/a/items.json': APPROVED_IDS[:5],
    DIRECTORY / '02/b/items.json': APPROVED_IDS[5:],
    DIRECTORY / '02/c-final/items.json': UNREVIEWED_IDS,
}
SOURCE_PATHS = frozenset((
    DIRECTORY / 'review-02.html',
    DIRECTORY / '02/a/question-lock.json',
    DIRECTORY / '02/a/integrity.json',
    DIRECTORY / '02/b/input-lock.json',
    DIRECTORY / '02/b/artifact-sha256.json',
    DIRECTORY / '02/c-final/evidence.json',
    *ITEM_GROUPS,
))


def _checked_bytes(root: Path, path: Path, expected: str) -> bytes:
    absolute = (root / path).resolve()
    if not absolute.is_relative_to(root):
        raise ValueError('REVIEW02_SOURCE_PATH_OUT_OF_SCOPE')
    raw = absolute.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'REVIEW02_SOURCE_HASH_MISMATCH {path}')
    return raw


def read_answers(*, root: Path = ROOT) -> dict:
    """Return the sealed archive; unreviewed rows carry no answer or label."""
    root = root.resolve()
    bundle = json.loads(_checked_bytes(root, ANSWERS, ANSWERS_SHA256))
    answers = bundle['answers']
    if (bundle['mode'] != 'OWNER_APPROVED_AFTER_DRAFT' or bundle['review_id'] != '20261212-02'
            or bundle['page_id'] != '32d6b6f8268c' or bundle['original_blind_scoring'] is not False
            or tuple(bundle['unreviewed']) != UNREVIEWED_IDS
            or set(answers) != set((*APPROVED_IDS, *UNREVIEWED_IDS))):
        raise ValueError('REVIEW02_SCOPE_MISMATCH')

    source_hashes = bundle['source_sha256']
    if set(source_hashes) != {str(path) for path in SOURCE_PATHS}:
        raise ValueError('REVIEW02_SOURCE_SET_MISMATCH')
    sources = {path: _checked_bytes(root, path, source_hashes[str(path)]) for path in sorted(SOURCE_PATHS)}
    images = set()
    for path, ids in ITEM_GROUPS.items():
        items = json.loads(sources[path])
        if tuple(item['id'] for item in items) != ids:
            raise ValueError(f'REVIEW02_QUESTION_SET_MISMATCH {path}')
        for item in items:
            key = item['id']
            row_images = []
            for name in item['images']:
                filename = Path(name)
                if len(filename.parts) != 1 or filename.suffix != '.png':
                    raise ValueError(f'REVIEW02_IMAGE_PATH_OUT_OF_SCOPE {key}')
                row_images.append(str(path.parent / filename))
            confirmed = key in APPROVED_IDS
            expected = {field: item[field] for field in ('title', 'scenario')}
            expected.update(status='APPROVED' if confirmed else 'UNREVIEWED', images=row_images)
            if confirmed:
                response = item['draft']
                if not isinstance(response, str) or not response.strip():
                    raise ValueError(f'REVIEW02_APPROVED_RESPONSE_MISSING {key}')
                expected['response'] = response
            if answers[key] != expected:
                raise ValueError(f'REVIEW02_ANSWER_STATUS_OR_SOURCE_MISMATCH {key}')
            images.update(row_images)

    image_hashes = bundle['images_sha256']
    if set(image_hashes) != images:
        raise ValueError('REVIEW02_IMAGE_SET_MISMATCH')
    for name, digest in sorted(image_hashes.items()):
        _checked_bytes(root, Path(name), digest)
    return bundle


def approved_answers(*, root: Path = ROOT) -> dict[str, dict]:
    """Project only confirmed rows from a validated archive."""
    answers = read_answers(root=root)['answers']
    return {key: answers[key] for key in APPROVED_IDS}
