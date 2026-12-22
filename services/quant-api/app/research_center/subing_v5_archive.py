"""Frozen independent V5 accounts for the historical research matrix only."""
from hashlib import sha256
import json
from pathlib import Path

from app.research_result_files import read_result_file, safe_result_root

STUDY = "subing-v5-universe-v1"
POLICY = "subing15_V5"
ARCHIVE = Path(__file__).with_name("subing_v5_results.json")
ARCHIVE_SHA256 = "b0ff8a4b8f860ad1ebf29c4eb9108471740f1fbe1dcac391ff02e4ff00401877"


def load():
    safe_result_root(ARCHIVE.parent)
    raw = read_result_file(ARCHIVE)
    if sha256(raw).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("V5_CATALOG_CHANGED")
    archive = json.loads(raw)
    if (archive["study"], archive["decision_policy"]) != (STUDY, POLICY):
        raise ValueError("V5_STUDY_MISMATCH")
    return archive
