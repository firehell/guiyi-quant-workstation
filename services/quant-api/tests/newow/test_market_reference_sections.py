from datetime import UTC, datetime

from fastapi import HTTPException
import pytest

from app.api.reference_trading import _run
from app.market_data.after_market_history import publish_history
from app.market_data.newow import market_reference_sections as sections


def test_archive_sections_bind_each_receipt_without_overwriting_legacy_proof(tmp_path):
    reference = {"stream_id": "reference-stream:" + "c" * 64, "revision_id": "revision",
                 "seq": 1, "cutoff": datetime(2026, 11, 27, 7, tzinfo=UTC)}
    old, new = "a" * 64, "b" * 64

    def publish(identity, receipt):
        payload = {**reference, "schema": sections._SCHEMA, "receipt": receipt,
                   "cutoff": reference["cutoff"].isoformat(), "chart": {}, "sections": {}}
        path = sections._path(tmp_path, identity)
        publish_history(path, {**payload, "sha256": sections._digest(payload)})
        return path

    previous_path = publish(reference, old)
    previous_bytes = previous_path.read_bytes()
    previous = {**reference, "receipt": old}
    current = {**reference, "receipt": new}
    assert sections._load(tmp_path, previous)["receipt"] == old
    assert sections._load(tmp_path, current) is None

    current_path = publish(current, new)
    assert current_path != previous_path
    assert sections._load(tmp_path, previous)["receipt"] == old
    assert sections._load(tmp_path, current)["receipt"] == new
    assert previous_path.read_bytes() == previous_bytes

    current_path.write_bytes(previous_bytes)
    with pytest.raises(ValueError, match="^MARKET_REFERENCE_SECTION_IDENTITY_INVALID$"):
        sections._load(tmp_path, current)


@pytest.mark.parametrize(("code", "status", "public_code"), [
    ("MARKET_REFERENCE_RESULT_INVALID", 409, "MARKET_REFERENCE_RESULT_INVALID"),
    ("MARKET_REFERENCE_ACK_INVALID", 409, "MARKET_REFERENCE_ACK_INVALID"),
    ("MARKET_ARCHIVE_RECEIPT_INVALID", 409, "MARKET_ARCHIVE_RECEIPT_INVALID"),
    ("MARKET_ARCHIVE_RECEIPT_SCOPE_INVALID", 409, "MARKET_ARCHIVE_RECEIPT_SCOPE_INVALID"),
    ("internal detail", 422, "QUERY_INVALID"),
])
def test_reference_conflicts_expose_only_public_diagnostics(code, status, public_code):
    def read():
        raise ValueError(code)

    with pytest.raises(HTTPException) as failure:
        _run(read)
    assert (failure.value.status_code, failure.value.detail) == (status, {"code": public_code})
