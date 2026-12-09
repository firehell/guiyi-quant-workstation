"""Exercise the V2-specific shape, failure direction and immutable Redis frontier."""
from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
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


@pytest.mark.parametrize(("phase", "offset", "same_day", "phase_day", "next_day", "expected_error"), [
    ("break", 900, True, "registered", "registered", None),
    ("closed", 900, True, None, "registered", None),
    ("break", 900, False, "registered", "registered", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
    ("break", 900, True, None, "registered", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
    ("trading", 900, True, "registered", "registered", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
    ("break", 60, True, "registered", "registered", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
    ("break", 6540, True, "registered", "registered", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
    ("break", 900, True, "other", "registered", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
    ("break", 900, True, "registered", "other", "TICK_COHORT_TRADING_DAY_WOULD_CHANGE"),
])
def test_tick_session_proof_preserves_authority_during_midday_rest(
    monkeypatch, phase, offset, same_day, phase_day, next_day, expected_error,
):
    day = date(2026, 12, 4)
    dates = {"registered": day, "other": date(2026, 12, 7), None: None}
    close = datetime(2026, 12, 4, 3, 30, tzinfo=UTC)
    upcoming = close + timedelta(hours=2)
    now = close + timedelta(seconds=offset)
    finished = SimpleNamespace(start=close - timedelta(hours=1), end=close)
    next_window = SimpleNamespace(start=upcoming, end=upcoming + timedelta(hours=1))
    windows = (finished, next_window)
    products = tuple(f"product-{index}" for index in range(57))
    present_phase = SimpleNamespace(
        phase=tick.MarketPhase[phase.upper()],
        current_session=finished if phase == "trading" else None,
        next_session_start=upcoming,
        trading_day=dates[phase_day],
    )
    next_phase = SimpleNamespace(phase=tick.MarketPhase.TRADING, trading_day=dates[next_day])
    catalog = SimpleNamespace(exchange_for_symbol=lambda _: "exchange")
    market = SimpleNamespace(dominant_segment_for_day=lambda *args: SimpleNamespace(contract="X2601"))
    host = SimpleNamespace(
        settings=lambda: ({"REDIS_URL": "fixture"}, None),
        now=lambda: now,
        _catalog_session=lambda _: nullcontext((object(), object())),
    )
    monkeypatch.setattr(tick, "_redis", lambda _: nullcontext(object()))
    monkeypatch.setattr(tick, "ObservationStream", lambda *a, **k: SimpleNamespace(registered_day=lambda _: day))
    monkeypatch.setattr(tick, "load_operational_products", lambda: products)
    monkeypatch.setattr(tick, "MarketPhaseResolver", lambda _: SimpleNamespace(
        resolve=lambda symbol, at: next_phase if at == upcoming else present_phase,
    ))
    monkeypatch.setattr(tick, "MarketCatalog", lambda *a: catalog)
    monkeypatch.setattr(tick, "MarketDataService", lambda *a: market)
    monkeypatch.setattr(tick, "CanonicalMonthlyStore", lambda _: object())
    monkeypatch.setattr(tick, "catalog_day_ready", lambda *a: True)
    monkeypatch.setattr(tick, "catalog_day_fingerprint", lambda *a: "catalog")
    monkeypatch.setattr(tick, "session_windows_for_trading_day", lambda *a, **k: windows)
    if expected_error:
        with pytest.raises(CohortError, match=expected_error):
            tick.TickCohortHost._session_proof(host, same_day=same_day)
    else:
        proof = tick.TickCohortHost._session_proof(host, same_day=same_day)
        assert proof["day"] == day.isoformat()
        assert set(proof["subscriptions"]) == set(products)
        assert proof["next_session"] == upcoming.isoformat()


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


def test_uses_parked_reference_preimage_without_replacing_drain(prepared, monkeypatch):
    host, plan = prepared
    binding = host.old.services["reference-worker"]
    plan["installed"][binding.service] = {"parked_drain": {"request_id": "a" * 32}, "loaded_pid": 123}
    host._preserved_drain = lambda value, name: value["installed"][name]["parked_drain"]
    host._prove_preserved_reference = tick.TickCohortHost._prove_preserved_reference.__get__(host)
    def prove(_host, old, request, *, owner_guard_held):
        assert old == binding and request == "a" * 32
        assert not owner_guard_held
        return {"pid": 123}
    monkeypatch.setattr(tick, "parked_reference", prove)
    monkeypatch.setattr(tick, "request_drain", lambda *_a, **_kw: pytest.fail("replaced existing drain"))
    assert tick.TickCohortHost._park(host, binding, plan) == {"pid": 123}
    plan["installed"][binding.service]["loaded_pid"] = 124
    with pytest.raises(CohortError, match="TICK_COHORT_OLD_OWNER_UNPROVEN"):
        tick.TickCohortHost._park(host, binding, plan)


def test_new_cohort_requires_pause_proof_from_same_archive_receipt(prepared, monkeypatch):
    host, plan = prepared
    class BoundHost:
        directory = host.directory
        def verify_alert_retired(self, *_):
            pass
        def _boundary(self, *_):
            pass
        def _wait_ready(self, binding):
            return {"service": binding.service}

    plan["tick"]["frontier"] = {"reference_receipt": "b" * 64}
    reference = {"reference_retired": True, "reference_receipts": tick.REFERENCE_CALCULATION_PAUSED,
                 "market_archive_receipt": "b" * 64}
    monkeypatch.setattr(tick, "read_service_state", lambda *_a, **_k: {"proof": reference})
    readback = tick.TickCohortHost.consumers_ready(BoundHost(), plan, None)
    assert readback["reference-worker"]["legacy_reference"] == tick.REFERENCE_CALCULATION_PAUSED
    reference["market_archive_receipt"] = "c" * 64
    with pytest.raises(CohortError, match="TICK_COHORT_REFERENCE_PAUSE_UNPROVEN"):
        tick.TickCohortHost.consumers_ready(BoundHost(), plan, None)


def test_formal_worker_publishes_only_independent_panes(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from app import redis_connections
    from app.compute_runtime import formal_publications
    from app.market_data import market_archive, market_foundation_scope
    from app.market_data.newow import market_reference_after_close as reference
    from app.market_data.newow import indicator_archive

    receipt = SimpleNamespace(identity="a" * 64, revisions=dict.fromkeys(load_operational_products()))
    published = []
    monkeypatch.setattr(formal_publications, "FormalCanonicalPublications",
                        lambda *_a, **_k: pytest.fail("Research indicators ran in the archive Worker"))
    monkeypatch.setattr(redis_connections, "get_redis_connection", lambda: nullcontext(None))
    monkeypatch.setattr(market_foundation_scope, "require_formal_tick_binding", lambda *_: None)
    monkeypatch.setattr(market_archive, "formal_archive_root", lambda: tmp_path)
    monkeypatch.setattr(market_archive, "current_retained_receipt", lambda *_a, **_k: receipt)
    monkeypatch.setattr(reference, "deferred_reference_receipt", lambda *_: None)
    monkeypatch.setattr(reference, "run_receipt", lambda *_a, **_k: pytest.fail("legacy Reference ran"))
    archived = []
    def publish_window(root, witnessed, product, frequency, **_kwargs):
        assert root == tmp_path and witnessed is receipt
        archived.append((product, frequency))
        return True
    monkeypatch.setattr(indicator_archive, "publish_indicator_window", publish_window)
    owner = SimpleNamespace(assert_owned=lambda: None, should_drain=lambda: False,
                            mark_ready=lambda proof: published.append(dict(proof)), mark_not_ready=pytest.fail)
    reference.serve_formal_receipts(owner, stop_requested=lambda: len(published) == 2)
    assert len(archived) == 1
    assert all(proof["reference_receipts"] == tick.REFERENCE_CALCULATION_PAUSED
               and proof["market_archive_receipt"] == receipt.identity
               and proof["reference_retired"] is True and "canonical_compute" not in proof
               and proof["indicator_archive_receipt"] == receipt.identity
               and proof["indicator_archive"] == "calculating" for proof in published)
    assert published[-1]["indicator_archive_unavailable"] == 0


@pytest.mark.parametrize("old_exit", ["parked", "idle", "while_reading"])
def test_parked_reference_bootout_runs_only_after_cas_and_is_not_repeated(prepared, monkeypatch, old_exit):
    host, plan = prepared
    name = "reference-worker"
    binding = host.old.services[name]
    new = tick.registry(plan["new"])
    plan["installed"][name] = {"parked_drain": {"request_id": "a" * 32}, "loaded_pid": 123}
    effects = []
    loaded = iter([None] if old_exit == "idle" else [123, None])
    monkeypatch.setattr(tick, "owner_lock_available", lambda *_a, **_kw: True)
    class Cutover:
        directory = host.directory
        attempt = host.directory
        deadline = float("inf")
        bindings = lambda self: host.registry
        def _prove_preserved_reference(self, value, previous):
            assert value is plan and previous == binding
            if old_exit == "while_reading":
                raise CohortError("WORKSTATION_REFERENCE_PARK_UNPROVEN")
        def _preserved_drain(self, value, service):
            assert value is plan and service == name
        def loaded(self, previous, *, allow_idle):
            assert previous == binding and allow_idle
            return next(loaded)
        def launch(self, operation, *_):
            effects.append(operation)
        def _bootout_old_once(self, previous, pid, *, deadline):
            effects.append("bootout")
            tick._write(self.attempt / f"bootout-{name}.json", {"label": previous.label, "pid": pid})
        def _await_old_absent(self, previous, pid, *, deadline):
            assert previous == binding and pid == 123
            effects.append("readback")

    with pytest.raises(CohortError, match="TICK_COHORT_REFERENCE_CAS_UNPROVEN"):
        tick.TickCohortHost._close_parked_reference_after_commit(Cutover(), plan, new)
    assert effects == []
    host.registry = new
    tick.TickCohortHost._close_parked_reference_after_commit(Cutover(), plan, new)
    tick.TickCohortHost._close_parked_reference_after_commit(Cutover(), plan, new)
    assert effects == ["disable", "bootout", "readback"]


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
            if not prior_scope:
                cold = tick.journal_frontier(redis, day, active, retain_source_backlog=True)
                source_proof = cold["streams"]["source"][str(day)]
                assert source_proof["cursors"] == {"live": "0-0"}
                assert source_proof["sha256"] == proof["streams"]["source"][str(day)]["sha256"]
                assert source.cursor("live", day) == "0-0"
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
    from app.runtime_workstation_schema import HEAD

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
    host.tick_intent = lambda _: {"schema": HEAD, "frontier": {"retired_alert": {"fixture": True}}}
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
    from app.runtime_workstation_schema import HEAD

    migration = "services/quant-api/alembic/versions/retained.py"
    metadata = "services/quant-api/alembic/env.py"
    before = {migration: "past", metadata: "registered-models"}
    after = {migration: "past", metadata: "current-models"}
    monkeypatch.setattr(schema, "tracked_db_contract", lambda root: (root, [HEAD]))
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


@pytest.fixture
def cold_cutover(retirement):
    from app.runtime_cohort import registry
    from app.runtime_workstation_schema import HEAD

    host, _ = retirement
    old = asdict(host.old)
    for name in ("api", "web"):
        old["services"][name].update(
            tag="v2.0.10",
            commit="8b11b9aead5c7732bb939eaaa2d5e96b1a68887c",
            generation=36,
            launchd_label=f"com.guiyi.quant-{name}-candidate-{'a' * 32}",
        )
    host.old = host.registry = registry(old)
    window = {"day": "2026-12-02", "next_session": "2026-12-02T21:00:00+08:00"}
    host.session_proof = lambda: window
    host.tick_intent = lambda _: {"schema": HEAD, "frontier": {
        "retired_alert": {}, "reference_receipt": "a" * 64, "reference_material_sha256": None,
    }}
    host._boundary = lambda _: None
    host.root = host.root.with_name("release-v2.0.11")
    host.root.mkdir()
    host.prewarm = lambda plan: {"reference_archive_deferred": plan["tick"]["frontier"]["reference_receipt"]}
    plan = freeze_cohort(
        host, candidate_root=host.root, tag="v2.0.11", commit="a" * 40,
        same_redis_tick=True, retire_alert=True, cold_cutover=True,
    )
    return host, plan


def test_stopped_cutover_starts_after_old_exit_despite_pending_archive(cold_cutover):
    from app.runtime_cohort import COLD_CUTOVER_KIND

    host, plan = cold_cutover
    assert plan["kind"] == COLD_CUTOVER_KIND
    assert plan["tick"]["frontier"]["reference_material_sha256"] is None
    assert apply_cohort(host, plan, same_redis_tick=True)["status"] == "switched"
    assert host.calls.index("old_exited") < host.calls.index("commit") < host.calls.index("consumers")
    assert host.calls.index("consumers") < host.calls.index("feed")
    assert "alert" not in host.registry.services
    assert not host.registry.services["home-projection"].enabled


def test_stopped_cutover_halts_if_old_owners_do_not_exit(cold_cutover, monkeypatch):
    from app.runtime_cold_cutover import ColdCutoverHost
    host, plan = cold_cutover

    def old_owner_still_running(*_):
        raise CohortError("TICK_COHORT_OLD_OWNER_NOT_EXITED")

    monkeypatch.setattr(host, "stop_old", old_owner_still_running)
    monkeypatch.setattr(host, "restore_old", ColdCutoverHost().restore_old)
    with pytest.raises(CohortError, match="COHORT_RESTORE_UNKNOWN_READBACK_REQUIRED"):
        apply_cohort(host, plan, same_redis_tick=True)
    assert host.registry == host.old
    assert "consumers" not in host.calls and "commit" not in host.calls
    assert tick.read_outcome(host, plan)["phase"] == "restore_unknown"
    with pytest.raises(CohortError, match="COLD_CUTOVER_FORWARD_ONLY"):
        tick.restore(host, plan)


def test_stopped_cutover_resumes_from_exact_new_binding(cold_cutover):
    host, plan = cold_cutover
    host.failure = "cas_unknown"
    with pytest.raises(CohortError, match="COHORT_OUTCOME_UNKNOWN_READBACK_REQUIRED"):
        apply_cohort(host, plan, same_redis_tick=True)
    assert tick.read_outcome(host, plan)["registry"] == "new"
    host.failure = None

    def old_frontier_no_longer_current(_):
        pytest.fail("Forward resume must not require the retired predecessor frontier")

    host._boundary = old_frontier_no_longer_current
    assert tick.resume(host, plan)["status"] == "switched"
    assert host.calls.count("commit") == 1
    assert "restore_old" not in host.calls


def test_stopped_cutover_proves_stale_reference_by_process_and_owner_lock(monkeypatch):
    from app import runtime_cold_cutover as cold

    host = cold.ColdCutoverHost()
    item = SimpleNamespace(service="reference-worker", label="reference", root="/old", generation=8)
    owner = {"phase": "active", "generation": 8, "pid": 111, "ready": False,
             "at": "2026-12-02T05:30:00+00:00"}
    monkeypatch.setattr(host, "restored_owner_state", lambda _: owner)
    monkeypatch.setattr(cold, "read_launchd_service", lambda *_, **__: "exact loaded job")
    monkeypatch.setattr(host, "verify_loaded", lambda *args: None)
    monkeypatch.setattr(cold, "owner_process_matches", lambda *_: True)
    monkeypatch.setattr(host, "free", lambda _: False)
    host.prove_predecessor(item, 111)
    assert host.park_timeout(item) == 120
    with pytest.raises(CohortError, match="COLD_CUTOVER_OLD_OWNER_UNPROVEN"):
        host.prove_predecessor(item, 222)
    monkeypatch.setattr(host, "free", lambda _: True)
    with pytest.raises(CohortError, match="COLD_CUTOVER_OLD_OWNER_UNPROVEN"):
        host.prove_predecessor(item, 111)


def test_defer_only_frozen_reference_receipt(tmp_path):
    from app.market_data.newow.market_reference_after_close import (
        DEFERRED_REFERENCE_FILE,
        deferred_reference_receipt,
    )

    assert deferred_reference_receipt(tmp_path) is None
    path = tmp_path / ".run" / DEFERRED_REFERENCE_FILE
    tick._write(path, {"receipt": "b" * 64})
    assert deferred_reference_receipt(tmp_path) == "b" * 64
    tick._write(path, {"receipt": "invalid"})
    with pytest.raises(ValueError, match="MARKET_REFERENCE_DEFERRED_RECEIPT_INVALID"):
        deferred_reference_receipt(tmp_path)


def test_preinstalled_journal_transition_accepts_only_exact_additive_migrations():
    from app.runtime_schema_compatibility import digest
    from app.runtime_workstation_schema import (
        HEAD, JOURNAL_REVISIONS, PREDECESSOR_HEAD, journal_schema_transition,
        prove_preinstalled_journal_sources,
    )

    old = {"old migration": "c" * 40}
    new = {**old, **JOURNAL_REVISIONS}
    proof = prove_preinstalled_journal_sources(old, new, [PREDECESSOR_HEAD], [HEAD])
    assert proof == journal_schema_transition(digest(old), digest(new))
    first_migration = next(iter(JOURNAL_REVISIONS))
    for candidate in ({**new, first_migration: "0" * 40},
                      {**new, "old migration": "0" * 40},
                      {**new, "unexpected migration": "0" * 40}):
        with pytest.raises(CohortError, match="TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED"):
            prove_preinstalled_journal_sources(old, candidate, [PREDECESSOR_HEAD], [HEAD])
    with pytest.raises(CohortError, match="TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED"):
        prove_preinstalled_journal_sources(old, new, [PREDECESSOR_HEAD], ["unexpected revision"])


def test_reference_autogenerate_transition_keeps_the_exact_installed_schema():
    from hashlib import sha1
    from pathlib import Path

    from app.runtime_schema_compatibility import digest
    from app.runtime_workstation_schema import (
        HEAD, _AUTOGENERATE_PATH, _AUTOGENERATE_BEFORE, _REFERENCE_SCHEMA_SOURCES, prove_tick_schema_sources,
        reference_autogenerate_transition,
    )

    root = Path(__file__).resolve().parents[3]
    sources = {}
    for path in _REFERENCE_SCHEMA_SOURCES:
        content = (root / path).read_bytes()
        sources[path] = sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
    old = {_AUTOGENERATE_PATH: _AUTOGENERATE_BEFORE, "unchanged migration": "c" * 40}
    new = {**old, **sources}
    assert prove_tick_schema_sources(old, new, [HEAD], [HEAD]) == reference_autogenerate_transition(
        digest(old), digest(new),
    )
    with pytest.raises(CohortError, match="TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED"):
        prove_tick_schema_sources(old, {**new, "unchanged migration": "0" * 40}, [HEAD], [HEAD])


def test_reference_storage_accepts_complete_or_absent_but_blocks_partial():
    from app.db.reference_retirement import REFERENCE_TABLES, reference_storage_present

    class Session:
        def __init__(self, relations):
            self.relations = relations

        def execute(self, _statement, params):
            assert params == {"names": REFERENCE_TABLES}
            return self.relations

    installed = [(name, "r") for name in REFERENCE_TABLES]
    assert reference_storage_present(Session(installed)) is True
    assert reference_storage_present(Session([])) is False
    for broken in (installed[:-1], [*installed[:-1], (REFERENCE_TABLES[-1], "v")]):
        with pytest.raises(ValueError, match="REFERENCE_STORAGE_PARTIAL"):
            reference_storage_present(Session(broken))


def test_stopped_tick_plan_binds_installed_journal_proof(prepared):
    from copy import deepcopy
    from app.runtime_cohort import validate
    from app.runtime_schema_compatibility import digest
    from app.runtime_workstation_schema import HEAD, journal_schema_transition

    _, original = prepared
    plan = deepcopy(original)
    old_db = plan["old"]["services"]["api"]["contracts"]["db"]
    new_db = "a" * 64
    assert old_db != new_db
    for service in plan["new"]["services"].values():
        service["contracts"]["db"] = new_db
    plan["tick"]["schema"] = HEAD
    plan["schema_compatibility"] = {old_db: journal_schema_transition(old_db, new_db)}

    def seal(plan):
        plan["plan_sha256"] = digest({k: v for k, v in plan.items() if k != "plan_sha256"})
        return plan

    at = datetime.fromisoformat(plan["created_at"])
    validate(seal(plan), at, same_redis_tick=True)
    wrong_layout = deepcopy(plan)
    wrong_layout["schema_compatibility"][old_db]["installed_layout_sha256"] = "0" * 64
    wrong_revision = deepcopy(plan)
    wrong_revision["tick"]["schema"] = "20261128_0060"
    wrong_migration = deepcopy(plan)
    wrong_migration["schema_compatibility"][old_db]["added_migrations"] = {}
    for invalid in (wrong_layout, wrong_revision, wrong_migration):
        with pytest.raises(CohortError, match="TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED"):
            validate(seal(invalid), at, same_redis_tick=True)


@pytest.mark.parametrize("drift", [None, "file", "loaded"])
def test_replaced_api_plist_must_match_protected_original_before_removal(monkeypatch, tmp_path, drift):
    old = SimpleNamespace(service="api", label="old")
    new = SimpleNamespace(service="api", label="new")
    plan = {
        "old": SimpleNamespace(services={"api": old}),
        "new": SimpleNamespace(services={"api": new}),
        "installed": {"api": {"plist_hex": b"original".hex()}},
    }
    old_path = tmp_path / "old.plist"
    old_path.write_bytes(b"drift" if drift == "file" else b"original")
    monkeypatch.setattr(tick, "registry", lambda value: value)
    host = object.__new__(tick.TickCohortHost)
    host.path = lambda _: old_path
    host.definition_absent = lambda _: drift != "loaded"
    host.bytes = lambda path: path.read_bytes()
    if drift:
        with pytest.raises(CohortError, match="TICK_COHORT_OLD_DEFINITION_DRIFT"):
            host._retire_replaced_definitions(plan)
        assert old_path.exists()
        return
    host._retire_replaced_definitions(plan)
    host._verify_replaced_definitions_absent(plan)
    old_path.write_bytes(b"original")
    with pytest.raises(CohortError, match="TICK_COHORT_OLD_DEFINITION_PRESENT"):
        host._verify_replaced_definitions_absent(plan)
