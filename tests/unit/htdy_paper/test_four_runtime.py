from datetime import UTC, datetime, timedelta
import json

from app.simulation_center.htdy_paper import four_runtime
from guiyi_quant.htdy_paper import FOUR, frequencies


def test_four_requires_fresh_bound_heartbeat(tmp_path):
    now = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)
    profile = dict(id="account", revision="fixed", activated=(now - timedelta(days=1)).isoformat())
    day = dict(day="2026-12-21")
    path = tmp_path / "heartbeat.json"
    assert four_runtime(tmp_path, profile, day, now)["status"] == "UNKNOWN"
    record = dict(**day, id="account", revision="fixed", activated_revision="fixed", at=now.isoformat(),
                  terms=dict.fromkeys(frequencies(FOUR), "READY"), status="RUNNING")
    path.touch(mode=0o600)

    def status(**changes):
        path.write_text(json.dumps(record | changes))
        return four_runtime(tmp_path, profile, day, now)["status"]

    assert status() == "RUNNING"
    assert status(id="other") == status(revision="other") == status(terms={}) == "UNKNOWN"
    assert status(day="2026-12-22") == status(at=(now + timedelta(seconds=1)).isoformat()) == "UNKNOWN"
    assert status(at=(now - timedelta(seconds=90)).isoformat()) == "STALE"
    assert status(status="BLOCKED:TEST") == "BLOCKED"
    assert status(status="RUNNING_WAITING_DAY_SESSION") == "RUNNING_WAITING_DAY_SESSION"
