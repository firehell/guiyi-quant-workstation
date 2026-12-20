"""Only Feed and Live progress govern new handover plans."""

from datetime import date
import json

import pytest

from app.runtime_cohort import CohortError, apply_cohort
from app.runtime_cohort_host import CohortHost
from tests.test_runtime_cohort import Host, plan as cohort_plan

DAY = date(2026, 10, 25)


def native_drain(tmp_path, monkeypatch, *, other_backlog=None):
    from app import runtime_cohort_host as module
    from app import redis_connections

    fixture = Host(tmp_path)
    plan = cohort_plan(fixture)
    host = object.__new__(CohortHost)
    host.deadline = 100
    host.now = lambda: fixture.now()
    host.loaded = lambda *args, **kwargs: 123
    host.request_drain = lambda name, generation: "drain-" + name
    host.session_proof = lambda: {}
    monkeypatch.setattr(module, "monotonic", lambda: 0)
    monkeypatch.setattr(
        module,
        "read_service_state",
        lambda name: {"phase": "parked", "generation": 28, "pid": 123},
    )
    monkeypatch.setattr(module, "owner_lock_available", lambda name: True)
    progress = {
        name: {DAY.isoformat(): {"cursor": "12-0", "tail": "12-0"}}
        for name in ("market-feed", "live")
    }
    if other_backlog:
        progress[other_backlog] = {DAY.isoformat(): {"cursor": "10-0", "tail": "12-0"}}
    monkeypatch.setattr(module, "observation_progress", lambda name: progress[name])
    feed = fixture.old.services["market-feed"]

    class Redis:
        def get(self, key):
            return json.dumps(
                {
                    "runtime_commit": feed.commit,
                    "runtime_generation": feed.generation,
                    "input_pending_count": 0,
                    "input_failure": None,
                    "subscribed_count": 0,
                    "generated_at": fixture.now().isoformat(),
                }
            )

        def close(self):
            pass

    monkeypatch.setattr(redis_connections, "get_redis_connection", Redis)

    return host, plan


@pytest.mark.parametrize("other", ("market-feed", "live"))
def test_active_consumer_backlog_still_refuses_native_drain(tmp_path, monkeypatch, other):
    host, plan = native_drain(tmp_path, monkeypatch, other_backlog=other)
    with pytest.raises(CohortError, match="COHORT_OBSERVATION_BACKLOG"):
        host.drain(plan)


def test_retired_handover_rejected_before_effects_even_when_resigned(tmp_path):
    from app.reference_trading.recovery_campaign import digest

    host = Host(tmp_path)
    plan = cohort_plan(host)
    plan["reference_receiving_handover"] = {}
    plan["plan_sha256"] = digest({k: v for k, v in plan.items() if k != "plan_sha256"})
    before = host.calls.copy()
    with pytest.raises(CohortError, match="COHORT_PLAN_INVALID"):
        apply_cohort(host, plan)
    assert host.calls == before


def test_previous_worker_registration_is_for_historical_validation_only(tmp_path):
    from app.runtime_bindings import RuntimeBindingError
    from app.runtime_cohort import validate
    from app.reference_trading.recovery_campaign import digest

    host = Host(tmp_path)
    plan = cohort_plan(host)
    for side in ("old", "new"):
        services = plan[side]["services"]
        services["reference-worker"] = dict(services["api"], service="reference-worker")
    plan["plan_sha256"] = digest({k: v for k, v in plan.items() if k != "plan_sha256"})
    previous, target = validate(plan, host.now(), historical=True)
    assert previous.services["reference-worker"].enabled and target.services["reference-worker"].enabled
    with pytest.raises(RuntimeBindingError):
        validate(plan, host.now())
    plan["reference_receiving_handover"] = {}
    plan["plan_sha256"] = digest({k: v for k, v in plan.items() if k != "plan_sha256"})
    with pytest.raises(CohortError, match="COHORT_REFERENCE_BACKLOG_UNPROVEN"):
        validate(plan, host.now(), historical=True)


def test_minute_prewarm_verifies_market_receipt_scope_without_indicator_archive(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app import redis_connections
    from app.market_data import composition, market_archive, market_foundation_scope, operational_universe
    from app.runtime_cohort import _verify_market_binding

    client = object()
    receipt = SimpleNamespace(identity="a" * 64, revisions={"rb": "revision"})
    monkeypatch.setattr(redis_connections, "get_redis_connection", lambda: nullcontext(client))
    monkeypatch.setattr(composition, "canonical_root", lambda: tmp_path)
    monkeypatch.setattr(operational_universe, "load_operational_products", lambda: ["rb"])
    monkeypatch.setattr(market_archive, "formal_archive_root", lambda: tmp_path)
    monkeypatch.setattr(market_archive, "current_retained_receipt", lambda path, *, now: receipt)

    def binding(connection, database, canonical):
        assert connection is client and canonical == tmp_path
        return "bound"

    monkeypatch.setattr(market_foundation_scope, "require_formal_minute_binding", binding)
    assert _verify_market_binding() == {
        "receipt_only": True, "binding": "bound", "receipt": receipt.identity, "natural_archive_verified": False,
    }
    receipt.revisions = {"al": "wrong-scope"}
    with pytest.raises(ValueError, match="MARKET_ARCHIVE_RECEIPT_SCOPE_INVALID"):
        _verify_market_binding()
