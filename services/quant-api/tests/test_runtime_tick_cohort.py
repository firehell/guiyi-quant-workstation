"""Exercise the V2-specific shape, failure direction and immutable Redis frontier."""
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from hashlib import sha256
import json
import os
from types import SimpleNamespace

import pytest

from app import runtime_tick_cohort as tick
from app.market_data.live_market import RedisLiveStore
from app.market_data.late_provider_recovery import _runtime_environment_matches
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.runtime_bindings import BindingRegistry
from app.runtime_cohort import CohortError, apply_cohort, freeze_cohort
from app.runtime_market_scope_cutover import _retained_subscription_key
from tests.test_runtime_cohort import Host


class TickHost(Host):
    def __init__(self, tmp):
        super().__init__(tmp)
        self.old = BindingRegistry(1, {
            **self.old.services,
            "home-projection": replace(self.old.services["api"], service="home-projection", enabled=False),
        })
        self.registry = self.old
        self.bootstrapped = []

    def binding_hash(self):
        return sha256(json.dumps(asdict(self.registry), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def tick_intent(self, plan):
        return {"frontier": "same-instance"}

    def verify_installed(self, new):
        assert self.registry == new

    def _boundary(self, plan):
        assert plan["tick"]["frontier"] == "same-instance"

    def _plist(self, item):
        from plistlib import dumps
        return dumps({})

    def restore_calendars(self, plan):
        super().restore_calendars(plan)
        self.bootstrapped.extend(tick.CALENDARS)


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_tick")
    monkeypatch.setattr(tick, "assert_no_unknown_deployment", lambda **_: None)
    monkeypatch.setattr(tick.BootstrapBackend, "_assert_recovery_calendar_safe", lambda *_a, **_k: None)
    host = TickHost(tmp_path)
    plan = freeze_cohort(host, candidate_root=host.root, tag="v1.16.5", commit="e" * 40, same_redis_tick=True)
    return host, plan


def test_v2_uses_one_registry_cas_and_preserves_disabled_entry(prepared):
    host, plan = prepared
    with pytest.raises(CohortError, match="COHORT_MARKET_SOURCE_HANDOVER_REQUIRED"):
        apply_cohort(host, plan)
    assert apply_cohort(host, plan, same_redis_tick=True)["status"] == "switched"
    assert not host.registry.services["home-projection"].enabled
    assert {row.root for row in host.registry.services.values()} == {str(host.root)}
    assert {row.generation for row in host.registry.services.values()} == {29}
    assert len(host.registry.services) == 10
    assert host.calls.index("commit") < host.calls.index("consumers_ready") < host.calls.index("feed")
    assert host.bootstrapped == list(tick.CALENDARS)
    assert tick.read_outcome(host, plan)["registry"] == "new"


def test_v2_pre_cas_failure_restores_exact_preimage(prepared):
    host, plan = prepared
    host.failure = "install"
    with pytest.raises(CohortError, match="COHORT_PRECONDITION_CANCELLED"):
        apply_cohort(host, plan, same_redis_tick=True)
    assert host.calls[-1] == "restore_old"
    assert tick.read_outcome(host, plan)["registry"] == "old"
    assert tick.read_outcome(host, plan)["phase"] == "cancelled"


def test_v2_lost_cas_reply_resumes_only_forward(prepared, monkeypatch):
    host, plan = prepared
    host.failure = "cas_unknown"
    with pytest.raises(CohortError, match="COHORT_OUTCOME_UNKNOWN_READBACK_REQUIRED"):
        apply_cohort(host, plan, same_redis_tick=True)
    assert host.calls[-1] == "halt_unknown"
    assert tick.read_outcome(host, plan)["registry"] == "new"
    with pytest.raises(CohortError, match="TICK_COHORT_OLD_READBACK_REQUIRED"):
        tick.restore(host, plan)
    host.failure = None
    assert tick.resume(host, plan)["status"] == "switched"
    assert host.calls.count("commit") == 1
    assert "restore_old" not in host.calls
    assert tick.resume(host, plan)["status"] == "switched"


def test_v2_claim_is_recoverable_before_global_pointer_write(prepared):
    host, plan = prepared
    attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
    attempt.mkdir(mode=0o700, parents=True)
    tick._write(attempt / "plan.json", plan)
    tick._write(attempt / "state.json", {
        "schema_version": 1, "phase": "claimed", "plan_sha256": plan["plan_sha256"], "effects": {},
    })
    assert tick.read_outcome(host, plan)["phase"] == "claim_before_pointer"
    assert tick.restore(host, plan) == {"status": "cancelled"}
    assert host.calls == []
    assert tick.read_outcome(host, plan)["phase"] == "cancelled"


def test_late_recovery_accepts_only_the_loaded_formal_profile(tmp_path):
    profile = tmp_path / "market-tick.env"
    binding = SimpleNamespace(tag="v2.0.0", generation=108)
    base = {"GUIYI_RUNTIME_TAG": binding.tag, "GUIYI_RUNTIME_GENERATION": "108"}
    tick_env = {**base, "GUIYI_RUNTIME_ENV": str(profile)}
    assert _runtime_environment_matches([tick_env], binding, formal_tick=True, profile=profile)
    assert not _runtime_environment_matches([base], binding, formal_tick=True, profile=profile)
    assert not _runtime_environment_matches([tick_env, {"REDIS_URL": "other"}], binding,
                                            formal_tick=True, profile=profile)
    assert not _runtime_environment_matches([{**base, "GUIYI_RUNTIME_ENV": "/other"}], binding,
                                            formal_tick=True, profile=profile)
    assert _runtime_environment_matches([base], binding, formal_tick=False, profile=profile)


def test_bootstrap_never_retries_an_unproved_start(tmp_path):
    calls = []

    class Host:
        attempt = tmp_path
        deadline = float("inf")
        loaded = False
        _start_bound = tick.TickCohortHost._start_bound

        def definition_absent(self, _):
            return not self.loaded

        def start(self, item):
            calls.append(item.service)
            self.loaded = True
            raise RuntimeError("lost reply")

        start_calendar = start

    host = Host()
    item = TickHost(tmp_path).old.services["api"]
    with pytest.raises(RuntimeError, match="lost reply"):
        host._start_bound(item)
    assert host._start_bound(item) is False
    host.loaded = False
    with pytest.raises(CohortError, match="TICK_COHORT_START_READBACK_REQUIRED"):
        host._start_bound(item)
    assert calls == ["api"]


@pytest.mark.parametrize("prior_scope", [False, True])
def test_real_redis_preserves_both_acks_and_envelopes(prior_scope):
    from redis import Redis

    port = os.environ.get("GUIYI_TEST_REDIS_PORT")
    if not port:
        pytest.skip("requires dedicated test Redis")
    assert 1024 <= int(port) <= 65535 and port != "6379"
    day = date(2026, 11, 30)
    now = datetime(2026, 11, 30, tzinfo=UTC)
    active = {product: product.upper() + "2701" for product in load_operational_products()}
    prior = {**active, "rs": "RS2701"} if prior_scope else active
    with Redis(host="127.0.0.1", port=int(port), socket_timeout=2) as redis:
        assert redis.dbsize() == 0
        try:
            active_key = RedisLiveStore._subscription_key(day)
            redis.set(active_key, json.dumps(active))
            if prior_scope:
                redis.set(_retained_subscription_key(day), json.dumps(prior))
            for kind, owner in (("source", "live"), ("completed", "alert")):
                stream = ObservationStream(redis, kind=kind)
                payload = {"contract": active["rb"]}
                if kind == "source":
                    payload["subscription_snapshot"] = prior
                identifier = stream.append(ObservationEnvelope(
                    f"{kind}-1", day, now, "live:bar:rb:1m", payload, True, raw_received_at=now,
                    source_generation="rqdata-tick:" + "b" * 32 + ":1",
                    confirmed_at=now if kind == "completed" else None,
                ))
                redis.set(stream.registration_key(owner), day.isoformat())
                redis.set(stream.cursor_key(owner, day), identifier)
            retired = tick.historical_redis(redis, day)
            assert retired["cursor_hex"][stream.registration_key("alert")] == day.isoformat().encode().hex()
            before = {key: redis.dump(key) for key in redis.scan_iter()}
            proof = tick.journal_frontier(redis, day, active)
            assert (proof["prior_selection_sha256"] is not None) is prior_scope
            assert proof["streams"]["completed"][str(day)]["cursors"] == {}
            assert {key: redis.dump(key) for key in redis.scan_iter()} == before
            redis.set(stream.cursor_key("alert", day), "0-0")
            with pytest.raises(CohortError, match="ALERT_RETIREMENT_REDIS_FRONTIER_UNPROVEN"):
                tick.historical_redis(redis, day)
            assert tick.journal_frontier(redis, day, active) == proof
            source = ObservationStream(redis, kind="source")
            redis.set(source.cursor_key("live", day), "0-0")
            with pytest.raises(CohortError, match="MARKET_SOURCE_OLD_BACKLOG"):
                tick.journal_frontier(redis, day, active)
            redis.set(source.cursor_key("live", day), proof["streams"]["source"][str(day)]["tail"])
            assert tick.journal_frontier(redis, day, active) == proof
        finally:
            keys = list(redis.scan_iter())
            if keys:
                redis.delete(*keys)


@pytest.fixture
def retirement(tmp_path, monkeypatch):
    from app.runtime_bindings import ALERT_PREDECESSOR
    from app.runtime_cohort import registry
    from app.runtime_alert_retirement import RETIREMENT_SCHEMA_HEAD

    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_tick")
    monkeypatch.setattr(tick, "assert_no_unknown_deployment", lambda **_: None)
    monkeypatch.setattr(tick.BootstrapBackend, "_assert_recovery_calendar_safe", lambda *_a, **_k: None)
    host = TickHost(tmp_path)
    old = asdict(host.old)
    version, commit = ALERT_PREDECESSOR
    for value in old["services"].values():
        value.update(tag=version, commit=commit)
    old["services"]["alert"] = {**old["services"]["api"], "service": "alert"}
    host.registry = host.old = registry(old)
    host.root = tmp_path / "release-v2.0.3"
    host.root.mkdir()
    target = {"candidate_root": host.root, "tag": "v2.0.3", "commit": "f" * 40}
    with pytest.raises(CohortError, match="COHORT_SERVICE_SET_INVALID"):
        freeze_cohort(host, **target, same_redis_tick=True)
    host.tick_intent = lambda _: {"schema": RETIREMENT_SCHEMA_HEAD, "frontier": {"retired_alert": {"fixture": True}}}
    host._boundary = lambda plan: assert_retired_frontier(plan)
    plan = freeze_cohort(host, **target, same_redis_tick=True, retire_alert=True)
    return host, plan


def assert_retired_frontier(plan):
    assert plan["tick"]["frontier"] == {"retired_alert": {"fixture": True}}


def test_exact_predecessor_is_removed_by_a_single_cas(retirement):
    from app.runtime_cohort import ALERT_RETIREMENT_KIND, continuous_services, registry

    host, plan = retirement
    assert plan["kind"] == ALERT_RETIREMENT_KIND
    assert len(continuous_services(registry(plan["old"]))) == 6
    assert len(continuous_services(registry(plan["new"]))) == 5
    assert set(plan["old"]["services"]) - set(plan["new"]["services"]) == {"alert"}
    assert host.registry.services["alert"].enabled
    assert apply_cohort(host, plan, same_redis_tick=True)["status"] == "switched"
    assert "alert" not in host.registry.services
    assert not host.registry.services["home-projection"].enabled
    assert host.calls.count("commit") == 1
    assert host.bootstrapped == list(tick.CALENDARS)


def test_retirement_rejects_changes_outside_the_exact_topology(retirement):
    from copy import deepcopy
    from app.reference_trading.recovery_campaign import digest

    host, plan = retirement
    for invalidated in ("remove_api", "old_alert_disabled", "activate_home"):
        changed = deepcopy(plan)
        if invalidated == "remove_api":
            changed["new"]["services"].pop("api")
        if invalidated == "old_alert_disabled":
            changed["old"]["services"]["alert"]["enabled"] = False
        if invalidated == "activate_home":
            changed["new"]["services"]["home-projection"]["enabled"] = True
        changed["plan_sha256"] = digest({k: v for k, v in changed.items() if k != "plan_sha256"})
        with pytest.raises((CohortError, ValueError)):
            apply_cohort(host, changed, same_redis_tick=True)
    assert host.calls == []


def test_retirement_recovers_forward_when_cas_reply_is_lost(retirement):
    host, plan = retirement
    host.failure = "cas_unknown"
    with pytest.raises(CohortError, match="COHORT_OUTCOME_UNKNOWN_READBACK_REQUIRED"):
        apply_cohort(host, plan, same_redis_tick=True)
    assert tick.read_outcome(host, plan)["registry"] == "new"
    with pytest.raises(CohortError, match="TICK_COHORT_OLD_READBACK_REQUIRED"):
        tick.restore(host, plan)
    host.failure = None
    assert tick.resume(host, plan)["status"] == "switched"
    assert host.calls.count("commit") == 1
    assert "restore_old" not in host.calls


def test_retirement_reverts_only_when_the_exact_predecessor_binding_remains(retirement):
    host, plan = retirement
    host.failure = "install"
    with pytest.raises(CohortError, match="COHORT_PRECONDITION_CANCELLED"):
        apply_cohort(host, plan, same_redis_tick=True)
    assert tick.read_outcome(host, plan)["registry"] == "old"
    assert tick.restore(host, plan) == {"status": "cancelled"}
    assert host.registry.services["alert"].enabled
    assert "commit" not in host.calls


def test_active_bindings_cannot_instantiate_the_retired_owner(retirement):
    from app.runtime_bindings import RuntimeBindingError, ServiceBinding
    from app.runtime_handover import HandoverError, RunOwnership

    host, plan = retirement
    with pytest.raises(RuntimeBindingError, match="INVALID_SERVICE_BINDING"):
        ServiceBinding(**plan["old"]["services"]["alert"])
    with pytest.raises(HandoverError, match="RUNTIME_CONTROL_INVALID"):
        RunOwnership("alert", runtime_dir=host.directory, generation=28, verify=lambda: None)


def test_registry_cas_compares_exact_transition_preimage(retirement, tmp_path):
    from app.runtime_bindings import (
        RuntimeBindingError, alert_retirement_preimage, read_bindings, registry_path,
        write_alert_retirement_bindings, write_bindings,
    )
    from app.runtime_cohort import registry

    host, plan = retirement
    path = registry_path(tmp_path)
    path.parent.mkdir(parents=True, mode=0o700)
    raw = json.dumps(plan["old"], sort_keys=True).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    expected = sha256(raw).hexdigest()
    current, identity, original = alert_retirement_preimage(home=tmp_path)
    assert (current, identity, original) == (host.old, expected, raw)
    new = registry(plan["new"])
    with pytest.raises(RuntimeBindingError, match="INVALID_BINDING_REGISTRY"):
        write_bindings(new, home=tmp_path, expected_sha256=expected)
    with pytest.raises(RuntimeBindingError, match="REGISTRY_DRIFT"):
        write_alert_retirement_bindings(new, home=tmp_path, expected_sha256="0" * 64)
    def expired():
        raise CohortError("COHORT_DOWNTIME_EXCEEDED")

    with pytest.raises(CohortError, match="COHORT_DOWNTIME_EXCEEDED"):
        write_alert_retirement_bindings(new, home=tmp_path, expected_sha256=expected, before_write=expired)
    assert path.read_bytes() == raw
    committed = write_alert_retirement_bindings(new, home=tmp_path, expected_sha256=expected)
    assert sha256(path.read_bytes()).hexdigest() == committed
    assert read_bindings(home=tmp_path) == new
    with pytest.raises(RuntimeBindingError, match="ALERT_RETIREMENT_TOPOLOGY_DRIFT"):
        write_alert_retirement_bindings(new, home=tmp_path, expected_sha256=expected)


def test_exact_retirement_schema_allows_metadata_updates_but_no_migration_change(monkeypatch):
    from app import runtime_schema_compatibility as schema
    from app.runtime_alert_retirement import verify_retirement_schema_sources
    from app.runtime_alert_retirement import RETIREMENT_SCHEMA_HEAD

    migration = "services/quant-api/alembic/versions/retained.py"
    metadata = "services/quant-api/alembic/env.py"
    before = {migration: "past", metadata: "registered-models"}
    after = {migration: "past", metadata: "current-models"}
    monkeypatch.setattr(schema, "tracked_db_contract", lambda root: (root, [RETIREMENT_SCHEMA_HEAD]))
    verify_retirement_schema_sources(before, after)
    after[migration] = "modified-past"
    with pytest.raises(CohortError, match="ALERT_RETIREMENT_SCHEMA_CHANGE_UNSUPPORTED"):
        verify_retirement_schema_sources(before, after)


def test_enabled_or_overridden_old_transport_blocks_retirement(tmp_path):
    from app.runtime_alert_retirement import (
        require_predecessor_launch_environment, require_predecessor_transport_idle,
    )

    config_key = "GUIYI_ALERT_NOTIFICATION_CONFIG_PATH"
    config = tmp_path / "disabled.json"
    profile = tmp_path / "runtime.env"
    profile.write_text(f'{config_key}="{config}"\n')
    profile.chmod(0o600)
    config.write_text('{"schema_version":1,"transport":"disabled","transport_config":{}}')
    config.chmod(0o600)
    assert require_predecessor_transport_idle(profile) == sha256(config.read_bytes()).hexdigest()
    with pytest.raises(CohortError, match="ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN"):
        require_predecessor_launch_environment({}, ({config_key: "/alternate"},))
    config.write_text('{"schema_version":1,"transport":"pushplus","transport_config":{}}')
    with pytest.raises(CohortError, match="ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN"):
        require_predecessor_transport_idle(profile)


def test_old_alert_process_can_retire_with_stale_business_readiness(retirement, monkeypatch):
    from contextlib import nullcontext

    fake, _ = retirement
    item = fake.old.services["alert"]
    checked = []

    class Host:
        directory = fake.directory
        now = fake.now
        prove_alert_predecessor = tick.TickCohortHost.prove_alert_predecessor

        def settings(self):
            return {"REDIS_URL": "isolated"}, None

        def restored_owner_state(self, name):
            assert name == "alert"
            return {"phase": "active", "generation": item.generation, "pid": 811,
                    "ready": False, "at": "2026-01-01T00:00:00+00:00"}

    host = Host()
    monkeypatch.setattr(tick, "owner_process_matches", lambda state, binding: binding == item)
    monkeypatch.setattr(tick, "owner_lock_available", lambda *_, **__: False)
    monkeypatch.setattr(tick, "_redis", lambda _: nullcontext(object()))
    monkeypatch.setattr(tick, "predecessor_heartbeat", lambda _redis, binding, now, day, **kwargs:
                        checked.append((binding, now, day, kwargs["not_before"])))
    host.prove_alert_predecessor(item, "2026-11-30", pid="811")
    assert checked == [(item, fake.now(), "2026-11-30", None)]
    with pytest.raises(CohortError, match="ALERT_RETIREMENT_OLD_OWNER_UNPROVEN"):
        host.prove_alert_predecessor(item, "2026-11-30", pid="812")
    monkeypatch.setattr(tick, "owner_lock_available", lambda *_, **__: True)
    with pytest.raises(CohortError, match="ALERT_RETIREMENT_OLD_OWNER_UNPROVEN"):
        host.prove_alert_predecessor(item, "2026-11-30", pid="811")


def test_old_global_override_blocks_exact_restore(tmp_path, monkeypatch):
    from app import runtime_alert_retirement as retirement

    def read(args, *, root):
        assert root == tmp_path
        assert args == ["/bin/launchctl", "getenv", "GUIYI_ALERT_NOTIFICATION_CONFIG_PATH"]
        return "/old-override"

    monkeypatch.setattr(retirement, "read_command", read)
    with pytest.raises(CohortError, match="ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN"):
        retirement.require_no_predecessor_transport_override(tmp_path)


def test_tick_schema_transition_checks_sources_and_installed_layout(prepared, monkeypatch):
    from app import runtime_schema_compatibility as source
    from app import runtime_workstation_schema as schema
    from app.runtime_cohort import validate

    host, _ = prepared
    before = {"services/quant-api/alembic/versions/previous.py": "f" * 40}
    after = {**before, schema.DECISION_MIGRATION: schema.DECISION_BLOB}
    old_hash, new_hash = source.digest(before), source.digest(after)
    host.old = host.registry = BindingRegistry(1, {
        key: replace(binding, contracts={**binding.contracts, "db": old_hash})
        for key, binding in host.old.services.items()
    })
    contracts = {**host.contracts(host.root), "db": new_hash}
    host.contracts = lambda root: contracts
    host.settings = lambda: ({"DATABASE_URL": "test"}, {})
    host.schema_compatibility = tick.TickCohortHost.schema_compatibility.__get__(host)
    host.tick_intent = lambda plan: {"schema": schema.HEAD, "frontier": "same-instance"}
    monkeypatch.setattr(source, "tracked_db_contract", lambda root: (
        (after, [schema.HEAD]) if root == host.root else (before, ["20261128_0060"])
    ))
    checks = []
    monkeypatch.setattr(tick, "verify_installed_schema", lambda root, url: checks.append((root, url)))
    plan = freeze_cohort(host, candidate_root=host.root, tag="v1.16.5", commit="e" * 40, same_redis_tick=True)
    old, new = validate(plan, host.now(), same_redis_tick=True)
    assert checks == [(host.root, "test")]
    assert plan["schema_compatibility"] == {old_hash: schema.expected_decision_proof(old_hash, new_hash)}
    host.check_schema_compatibility = tick.TickCohortHost.check_schema_compatibility.__get__(host)
    host.failure = "cas_unknown"
    with pytest.raises(CohortError, match="COHORT_OUTCOME_UNKNOWN_READBACK_REQUIRED"):
        apply_cohort(host, plan, same_redis_tick=True)
    calls = host.calls.copy()
    def drift(*_):
        raise CohortError("WORKSTATION_SCHEMA_LAYOUT_DRIFT")
    with monkeypatch.context() as patch:
        patch.setattr(tick, "verify_installed_schema", drift)
        with pytest.raises(CohortError, match="WORKSTATION_SCHEMA_LAYOUT_DRIFT"):
            tick.resume(host, plan)
    assert host.calls[len(calls):] == ["protected"]
    after[next(iter(before))] = "c" * 40
    with pytest.raises(CohortError, match="TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED"):
        host.schema_compatibility(old, new)
    plan["schema_compatibility"][old_hash]["added_blob"] = "a" * 40
    plan["plan_sha256"] = tick.digest({k: v for k, v in plan.items() if k != "plan_sha256"})
    with pytest.raises(CohortError, match="TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED"):
        validate(plan, host.now(), same_redis_tick=True)
