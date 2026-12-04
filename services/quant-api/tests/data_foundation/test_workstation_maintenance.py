from datetime import date
from hashlib import sha256
import json

import pytest

from app.market_data import workstation_maintenance as maintenance


def test_manual_receipt_only_matches_exact_physical_target_month(tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "runtime_directory", lambda: tmp_path)
    month = date(2026, 11, 1)
    assert maintenance.read_contract_maintenance("jm", "JM2701", month)["state"] == "no_evidence"
    directory = tmp_path / "market-foundation/manual-maintenance/jm/JM2701"
    directory.mkdir(parents=True)
    receipt = {
        "schema_version": 2, "command": "data.contract-warmup", "readonly": False,
        "symbol": "jm", "contract": "JM2701", "status": "partial", "plan_sha256": "a" * 64,
        "applied": 1, "failed": 1, "blocked": 0,
        "effective_window": {"start": "2026-01-01", "through": "2026-11-30"},
        "targets": [{
            "dataset": ["contract", "jm", "JM2701", "1m"], "year": 2026, "month": 11,
            "missing_start": "2026-11-26T13:01:00+00:00", "missing_end": "2026-11-26T13:59:00+00:00",
        }],
    }
    data = json.dumps(receipt).encode()
    digest = sha256(data).hexdigest()
    path = directory / f"{digest}.json"
    path.write_bytes(data)
    result = maintenance.read_contract_maintenance("jm", "JM2701", month)
    assert result["items"][0]["receipt_sha256"] == digest
    assert result["items"][0]["status"] == "partial"
    assert result["items"][0]["publications"] == []
    assert maintenance.read_contract_maintenance("jm", "JM2701", date(2026, 10, 1))["items"] == []
    noop = json.dumps({**receipt, "status": "noop", "applied": 0, "failed": 0, "targets": []}).encode()
    (directory / f"{sha256(noop).hexdigest()}.json").write_bytes(noop)
    assert len(maintenance.read_contract_maintenance("jm", "JM2701", month)["items"]) == 1
    path.write_bytes(data + b" ")
    with pytest.raises(ValueError, match="MAINTENANCE_EVIDENCE_DIGEST_MISMATCH"):
        maintenance.read_contract_maintenance("jm", "JM2701", month)
