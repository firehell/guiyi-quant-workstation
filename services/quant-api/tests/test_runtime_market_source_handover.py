from datetime import UTC, date, datetime, time, timedelta
from hashlib import file_digest, sha256
import json
import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.retry import Retry
from sqlalchemy.engine import make_url

from app.market_data.observation_stream import ObservationEnvelope, ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.market_data.product_retirement import MARKET_FOUNDATION_RETIRED_PRODUCTS, PRODUCT_RETIREMENT_43_DELTA, PRODUCT_RETIREMENT_44_DELTA, PRODUCT_RETIREMENT_51_DELTA
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from app.runtime_cohort import CohortError, apply_cohort, freeze_cohort, market_source_recovery_direction, validate
from app.runtime_market_source_handover import (
    old_observation_snapshot,
    preserve_stopped_observations,
    read_staged_observations,
    redis_instance,
    stage_new_observations,
    verify_preserved_observations,
)
from tests.test_runtime_cohort import Host

OLD_DAY = date(2026, 10, 23)
NEW_DAY = date(2026, 10, 26)
OLD_SOURCE = "rqdata-tick:" + "a" * 32 + ":1"
AUDIT_DATABASE = make_url("postgresql+psycopg://operator@127.0.0.1:5432/guiyi_quant")
JOURNALS = (("source", ("live",)), ("completed", ()))


def _tick_event(kind, identity, product, contract, end):
    return ObservationEnvelope(
        identity, OLD_DAY, end, f"live:bar:{product}:1m",
        {"contract": contract, "bar_end": end.isoformat(), "trading_day": OLD_DAY.isoformat()}, True,
        raw_received_at=end, confirmed_at=end + timedelta(seconds=2) if kind == "completed" else None,
        source_generation=OLD_SOURCE,
    )


def _old_scope(redis):
    return {"database": AUDIT_DATABASE, "canonical": redis.fixture_canonical}


def _snapshot(redis, day=OLD_DAY, **kwargs):
    return old_observation_snapshot(redis, day, **_old_scope(redis), **kwargs)


def _preserve(redis, day, **kwargs):
    return preserve_stopped_observations(redis, day, **_old_scope(redis), **kwargs)


@pytest.fixture
def redis_pair(tmp_path):
    ports = [os.environ.get(name) for name in ("GUIYI_TEST_REDIS_PORT", "GUIYI_MARKET_TARGET_REDIS_PORT")]
    if None in ports:
        pytest.skip("requires two dedicated Redis instances")
    old_port, target_port = map(int, ports)
    assert old_port != target_port and all(1024 <= p <= 65535 and p != 6379 for p in (old_port, target_port))
    with Redis(host="127.0.0.1", port=old_port, decode_responses=True) as old, Redis(
        host="127.0.0.1", port=target_port, decode_responses=True, retry=Retry(NoBackoff(), 0),
    ) as target:
        assert old.dbsize() == target.dbsize() == 0 and redis_instance(old) != redis_instance(target)
        old.fixture_canonical = tmp_path
        fingerprint = sha256("\0".join(("formal-rqdata-tick-v1", str(tmp_path), "127.0.0.1", "5432",
                                        "guiyi_quant", "127.0.0.1", str(old_port))).encode()).hexdigest()
        old.mset({"live:market-foundation:formal-binding": fingerprint,
                  "live:market-foundation:source": "rqdata-tick-v1"})
        try:
            yield old, target
        finally:
            for redis in (old, target):
                for key in redis.scan_iter():
                    redis.delete(key)


@pytest.fixture
def disposable_market():
    from uuid import uuid4

    from sqlalchemy import create_engine, text

    from app.db.base import Base

    dsn = os.environ.get("GUIYI_MARKET_FOUNDATION_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires explicit disposable Market Foundation PostgreSQL")
    url = make_url(dsn)
    assert url.get_backend_name() == "postgresql" and not url.query and url.database == "guiyi_market_foundation"
    assert url.host in {"127.0.0.1", "localhost", "::1"} and url.port and url.port != 5432
    engine = create_engine(url)
    schema = "market_source_test_" + uuid4().hex
    try:
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT current_database()")) == url.database
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        bound = engine.execution_options(schema_translate_map={None: schema})
        try:
            Base.metadata.create_all(bound)
            yield bound
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        engine.dispose()


@pytest.mark.isolated_postgresql
@pytest.mark.parametrize(("retired_products", "preparation_file"), [
    (frozenset(), "market-day-metadata-preparation-minute-43.json"),
    (PRODUCT_RETIREMENT_43_DELTA, "market-day-metadata-preparation-minute-44.json"),
    (PRODUCT_RETIREMENT_43_DELTA | PRODUCT_RETIREMENT_44_DELTA, "market-day-metadata-preparation-minute-51.json"),
    (PRODUCT_RETIREMENT_43_DELTA | PRODUCT_RETIREMENT_44_DELTA | PRODUCT_RETIREMENT_51_DELTA, "market-day-metadata-preparation-tick-59.json"),
    (PRODUCT_RETIREMENT_43_DELTA | PRODUCT_RETIREMENT_44_DELTA | PRODUCT_RETIREMENT_51_DELTA | MARKET_FOUNDATION_RETIRED_PRODUCTS, "market-day-metadata-preparation.json"),
])
def test_source_handover_preserves_old_terminals_and_stages_current_products(
    tmp_path, redis_pair, disposable_market, monkeypatch, retired_products, preparation_file,  # noqa: F811
):
    from contextlib import contextmanager

    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.market_data.day_preparation import VERSION, metadata_preparation_binding
    from app.market_data.live_market import RedisLiveStore
    from app.models import Contract, Exchange, Instrument, MainContractMap, TradingCalendar, TradingSession
    from app.runtime_market_cohort_host import MarketCohortHost

    engine = disposable_market
    old, target = redis_pair
    products = load_operational_products()
    old_products = tuple(sorted((*products, *retired_products)))
    contracts = {product: f"{product.upper()}2701" for product in old_products}
    with Session(engine) as session:
        session.add(Exchange(code="GFEX", name="test"))
        session.flush()
        for offset in range((NEW_DAY - OLD_DAY).days + 2):
            day = OLD_DAY + timedelta(days=offset)
            session.add(TradingCalendar(
                exchange_code="GFEX", trade_date=day, is_trading_day=day in {OLD_DAY, NEW_DAY},
                has_night_session=False, provider="rqdata",
            ))
        session.add_all(Instrument(symbol=product, name=product, exchange_code="GFEX", is_active=True)
                        for product in old_products)
        session.flush()
        session.add_all(Contract(contract_code=contract, instrument_symbol=product, exchange_code="GFEX",
                                 listed_date=OLD_DAY, expired_date=NEW_DAY + timedelta(days=1), provider="rqdata")
                        for product, contract in contracts.items())
        session.flush()
        for day, scope in ((OLD_DAY, old_products), (NEW_DAY, products)):
            for product in scope:
                session.add(TradingSession(
                    exchange_code="GFEX", instrument_symbol=product, session_name="day",
                    start_time=time(9), end_time=time(15), effective_from=day, effective_to=day,
                    provider="rqdata",
                ))
                session.add(MainContractMap(symbol=product, trade_date=day, contract_code=contracts[product]))
        session.commit()

    @contextmanager
    def catalog_session(_settings):
        with Session(engine) as session, readonly_transaction(session, timeout_seconds=20):
            yield session, tmp_path

    monkeypatch.setenv("HOME", str(tmp_path))
    host = MarketCohortHost()
    monkeypatch.setattr(host, "_catalog_session", catalog_session)
    monkeypatch.setattr(host, "now", lambda: datetime.combine(OLD_DAY, time(7, 5), tzinfo=UTC))
    window, day, subscribed, windows, _, _ = host._authority({}, OLD_DAY, old_products)
    assert window["products"] == len(products) + len(retired_products)
    assert day == NEW_DAY
    assert tuple(subscribed) == products
    assert all(windows[product][2:] == (None, ()) for product in retired_products)
    host.directory.mkdir(parents=True)
    previous = host.directory / preparation_file
    with Session(engine) as session:
        previous.write_text(json.dumps({
            "version": VERSION,
            "binding_id": metadata_preparation_binding(session, tmp_path, old_products),
            "days": {NEW_DAY.isoformat(): {"status": "inflight"}},
        }))
    with pytest.raises(CohortError, match="METADATA_PREPARATION_READBACK_REQUIRED"):
        host._authority({}, OLD_DAY, old_products)
    assert previous.exists()
    terminals = host._terminals(windows, old_products, "1m")
    assert set(terminals) == set(old_products)
    for kind, consumers in JOURNALS:
        stream = ObservationStream(old, kind=kind)
        for product, (contract, end) in terminals.items():
            tail = stream.append(_tick_event(kind, f"{product}-terminal", product, contract, end))
        for consumer in consumers:
            stream.initialize(consumer, OLD_DAY, cursor=tail)
    proof = _preserve(
        old, OLD_DAY, attempt=tmp_path, check_budget=lambda: None, terminals=terminals,
    )
    assert all(proof[kind][str(OLD_DAY)]["count"] == len(old_products) for kind in ("source", "completed"))
    verify_preserved_observations(tmp_path, proof["archive_sha256"], check_budget=lambda: None)
    database = make_url("postgresql+psycopg://operator@127.0.0.1:5432/guiyi_quant")
    stage_new_observations(
        target, database, tmp_path, old_instance=proof["instance"], day=day, subscriptions=subscribed,
        expected_instance=redis_instance(target),
    )
    assert RedisLiveStore(target).subscriptions(NEW_DAY) == subscribed


class IsolatedHost(Host):
    def __init__(self, tmp, old_redis, target_redis):
        super().__init__(tmp)
        self.old_redis, self.target = old_redis, target_redis
        self.database = make_url("postgresql+psycopg://operator@127.0.0.1:5432/guiyi_quant")
        self.canonical = tmp
        self.subscriptions = {p: f"{p.upper()}2701" for p in load_operational_products()}
        self.active_writer = "old"
        self.stage_count = 0
        self.lost_replies = 0
        self.seed_old()

    def seed_old(self):
        for kind, consumers in JOURNALS:
            stream = ObservationStream(self.old_redis, kind=kind)
            tail = stream.append(_tick_event(kind, "old", "rb", "RB2701", self.now()))
            for consumer in consumers:
                stream.initialize(consumer, OLD_DAY, cursor=tail)

    def freeze_market_source_handover(self, old, new, window):
        return {
            "old_instance": redis_instance(self.old_redis), "target_instance": redis_instance(self.target),
            "old_day": str(OLD_DAY), "target_day": str(NEW_DAY),
            "catalog_sha256": "a" * 64, "tqkq_sha256": "b" * 64, "subing_sha256": "c" * 64,
        }

    def check_market_source_plan(self, plan):
        assert self.freeze_market_source_handover(None, None, None) == plan["market_source_handover"]

    def stop_old(self, plan, proof):
        super().stop_old(plan, proof)
        self.active_writer = None

    def target_arguments(self, plan):
        intent = plan["market_source_handover"]
        return dict(expected_instance=intent["target_instance"], day=NEW_DAY,
                    subscriptions=self.subscriptions)

    def preserve_market_source(self, plan, proof, attempt):
        assert self.in_guard and self.active_writer is None
        return _preserve(
            self.old_redis, OLD_DAY, attempt=attempt, check_budget=lambda: None,
        )

    def stage_market_source(self, plan, proof, retained):
        assert self.in_guard and self.active_writer is None
        attempt = self.directory / "cohort-attempts" / plan["plan_sha256"]
        persisted = json.loads((attempt / "state.json").read_text())
        assert persisted["phase"] == "market_source_stage"
        assert persisted["effects"]["market_source_preserve"] == retained
        self.stage_count += 1
        parse_response = self.target.parse_response

        def lose_stage_reply(connection, command, **options):
            value = parse_response(connection, command, **options)
            if self.failure == "redis_unknown" and command == "EVAL":
                self.lost_replies += 1
                raise RedisConnectionError("response lost after staging")
            return value

        with patch.object(self.target, "parse_response", lose_stage_reply):
            return stage_new_observations(
                self.target, self.database, self.canonical, old_instance=retained["instance"],
                **self.target_arguments(plan),
            )

    def check_staged_market_source(self, plan, proof, retained, staged):
        old = _snapshot(self.old_redis, check_budget=lambda: None)
        assert old == {k: v for k, v in retained.items() if k != "archive_sha256"}
        assert read_staged_observations(
            self.target, self.database, self.canonical, **self.target_arguments(plan),
        ) == staged

    def verify_market_source_restore(self, plan, effects):
        self.calls.append("verify_restore")
        assert self.active_writer != "tick"
        if "market_source_stage" in effects:
            self.check_staged_market_source(
                plan, None, effects["market_source_preserve"], effects["market_source_stage"],
            )

    def market_source_consumers_ready(self, plan, proof):
        assert self.active_writer is None
        return self.consumers_ready(plan, proof)

    def verify_market_source(self, plan, proof):
        assert self.active_writer == "tick"
        return self.verify(plan, proof)

    def start_feed(self, plan):
        assert self.active_writer is None
        super().start_feed(plan)
        self.active_writer = "tick"

    def restore_old(self, plan):
        super().restore_old(plan)
        self.active_writer = "old"


def _plan(host):
    return freeze_cohort(host, candidate_root=host.root, tag="v1.16.5", commit="e" * 40, market_source=True)


@pytest.mark.parametrize("failure", [None, "install", "redis_unknown", "cas_unknown", "verify"])
def test_two_redis_handover_preserves_original_and_never_retries(tmp_path, redis_pair, failure):
    host = IsolatedHost(tmp_path, *redis_pair)
    plan = _plan(host)
    host.failure = failure
    if failure:
        with pytest.raises(CohortError):
            apply_cohort(host, plan)
    else:
        assert apply_cohort(host, plan)["status"] == "switched"

    attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
    state = json.loads((attempt / "state.json").read_text())
    assert state["phase"] == {
        None: "switched", "install": "cancelled", "redis_unknown": "restore_unknown",
        "cas_unknown": "outcome_unknown", "verify": "outcome_unknown",
    }[failure]
    assert host.stage_count == 1
    assert host.lost_replies == (1 if failure == "redis_unknown" else 0)
    assert "restore_old" in host.calls if failure == "install" else "restore_old" not in host.calls
    assert ("halt_unknown" in host.calls) == (failure in {"cas_unknown", "verify"})
    assert ("verify_restore" in host.calls) == (failure == "install")
    if failure in {"redis_unknown", "cas_unknown", "verify"}:
        direction = "target_readback_required" if failure == "redis_unknown" else "forward_only"
        assert market_source_recovery_direction(plan, state, host.registry) == direction
    if failure == "cas_unknown":
        for phase in ("committing", "committed", "consumers", "feed"):
            assert market_source_recovery_direction(plan, {**state, "phase": phase}, host.registry) == "forward_only"
        assert market_source_recovery_direction(plan, {**state, "phase": "committing"}, host.old) == "binding_readback_required"
    with pytest.raises(CohortError):
        apply_cohort(host, plan)
    assert host.stage_count == 1
    original = attempt / "old-observation-originals.jsonl"
    with original.open("rb") as stream:
        retained_hash = file_digest(stream, "sha256").hexdigest()
    assert len(original.read_bytes().splitlines()) == 2
    assert state["effects"]["market_source_preserve"]["archive_sha256"] == retained_hash
    verify_preserved_observations(attempt, retained_hash, check_budget=lambda: None)
    with original.open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(CohortError, match="MARKET_SOURCE_ORIGINALS_DRIFT"):
        verify_preserved_observations(attempt, retained_hash, check_budget=lambda: None)
    assert ObservationStream(host.old_redis, kind="source").tail(OLD_DAY) != "0-0"
    assert ObservationStream(host.target, kind="source").cursor("live", NEW_DAY) == "0-0"
    assert not host.target.exists("live:observations:registered:completed:reference")
    # Independent readback can prove the staged write after an unknown reply.
    assert read_staged_observations(host.target, host.database, host.canonical, **host.target_arguments(plan))
    with pytest.raises(CohortError, match="COHORT_MARKET_SOURCE_RECOVERY_REQUIRED"):
        validate(plan, host.now())


@pytest.mark.parametrize(("failure", "inactive"), [
    ("before_replace", False), ("after_replace", False), ("after_commit", False),
    ("forward_pointer_write", False), ("forward_pointer_sync", False),
    ("before_replace", True), ("after_replace", True),
])
def test_macos_recovery_reads_actual_registry_after_interrupted_cas(tmp_path, redis_pair, monkeypatch, failure, inactive):
    from contextlib import contextmanager, ExitStack
    from hashlib import sha256

    from app.market_data.aggregation import SessionWindow
    from app.reference_trading.recovery_campaign import digest
    from app import runtime_bindings as bindings
    from app.runtime_cohort import registry, terminal_cohort_state
    from app.runtime_handover import _write
    from app.runtime_market_cohort_host import MarketCohortHost
    from app.runtime_market_forward_recovery import forward_completed, recover_market_source_forward

    home = tmp_path / "isolated-home"
    monkeypatch.setenv("HOME", str(home))
    native = MarketCohortHost()
    monkeypatch.setattr("app.runtime_market_forward_recovery._bound_operational_products",
                        lambda _registry: load_operational_products())
    native.directory.mkdir(mode=0o700, parents=True)
    old, target = redis_pair
    redis_urls = [f"redis://127.0.0.1:{client.connection_pool.connection_kwargs['port']}/0"
                  for client in (old, target)]
    stable = (f'GUIYI_CANONICAL_DATA_ROOT="{tmp_path}"\n'
              'DATABASE_URL=postgresql+psycopg://operator@127.0.0.1:5432/guiyi_quant\n').encode()
    original = stable + b"REDIS_URL=redis://127.0.0.1:6379/0\n"
    legacy = stable + f"REDIS_URL={redis_urls[0]}\n# guiyi-market-source: rqdata_tick\n".encode()
    proposed = stable + f"REDIS_URL={redis_urls[1]}\n# guiyi-market-source: rqdata_minute\n".encode()
    native._private_original(native.project_config, original)
    native._private_original(native.legacy_source_config, legacy)
    native._target_config_sha = sha256(proposed).hexdigest()
    accounts = (
        {"tqkq": {"disposition": "retired_history"}, "subing": {"disposition": "offline_preserved"}}
        if inactive else {"tqkq": {"pid": 1234, "helper_pid": 1235}, "subing": {"pid": 1236}}
    )
    native._accounts = accounts
    for folder in ("tqkq-simulation", "subing-paper"):
        path = native.directory / folder
        path.mkdir(mode=0o700)
        native._private_original(path / "owner.lock", b"")
    if inactive:
        monkeypatch.setattr("app.runtime_market_cohort_host.inactive_owner", lambda *_: None)
        monkeypatch.setattr("app.runtime_market_cohort_host.retired_tq", lambda *_: accounts["tqkq"])
        monkeypatch.setattr("app.runtime_market_cohort_host.offline_subing", lambda *_: accounts["subing"])
    old_end = datetime(2026, 10, 23, 7, tzinfo=UTC)
    old_session = (SessionWindow(old_end - timedelta(minutes=1), old_end),)

    class NativeRegistryHost(IsolatedHost):
        def seed_old(self):
            for kind, consumers in JOURNALS:
                stream = ObservationStream(old, kind=kind)
                for product, contract in self.subscriptions.items():
                    tail = stream.append(_tick_event(kind, product, product, contract, old_end))
                for consumer in consumers:
                    stream.initialize(consumer, OLD_DAY, cursor=tail)

        def bindings(self):
            return bindings.read_bindings(home=home)

        def binding_hash(self):
            return bindings.bindings_sha256(home=home)

        def protected(self, old):
            return {"files": {str(native.project_config): sha256(original).hexdigest(),
                              str(native.legacy_source_config): sha256(legacy).hexdigest()}}

        def freeze_market_source_handover(self, old_registry, new, window):
            intent = super().freeze_market_source_handover(old_registry, new, window)
            journals = _snapshot(old, check_budget=lambda: None)
            return {**intent, **{f"{name}_sha256": digest(row) for name, row in accounts.items()},
                    **({"account_policy": "preserve_inactive"} if inactive else {}),
                    "host_sha256": digest({"old_config": sha256(legacy).hexdigest(),
                                           "target_config": native._target_config_sha, "journals": journals})}

        def stop_old(self, plan, proof):
            super().stop_old(plan, proof)
            return {"old_pids_exited": True, "accounts": accounts}

        def install(self, plan, attempt):
            super().install(plan, attempt)
            copies = attempt / "originals"
            copies.mkdir(mode=0o700)
            native._private_original(copies / "000.bin", original)
            native._private_original(copies / "001.bin", legacy)
            native._private_original(copies / "index.json", json.dumps({"files": [
                {"source": str(native.project_config), "file": "000.bin"},
                {"source": str(native.legacy_source_config), "file": "001.bin"},
            ]}).encode())
            native._replace_plist(native.project_config, proposed)

        def stage_market_source(self, plan, proof, retained):
            binding = super().stage_market_source(plan, proof, retained)
            return {"binding": binding, "config_sha256": native._target_config_sha}

        def check_staged_market_source(self, plan, proof, retained, staged):
            super().check_staged_market_source(plan, proof, retained, staged["binding"])

        def commit(self, plan):
            assert self.in_guard and self.active_writer is None
            assert json.loads((self.directory / "cohort-release.json").read_text())["phase"] == "committing"
            self.calls.append("commit")
            native.deadline = self.deadline
            return native.commit(plan)

    host = NativeRegistryHost(tmp_path, old, target)
    host.directory = native.directory
    monkeypatch.setattr(native, "_assert_stopped", lambda _plan: host.active_writer is None or pytest.fail("writer active"))
    bindings.write_bindings(host.old, home=home, expected_sha256=None)
    plan = _plan(host)
    host.failure = "verify" if failure in {"after_commit", "forward_pointer_write", "forward_pointer_sync"} else None
    raw_replace = os.replace
    registry_path = bindings.registry_path(home)
    replace_count = 0

    def replace_registry(src, dst):
        nonlocal replace_count
        if dst != registry_path:
            return raw_replace(src, dst)
        replace_count += 1
        if failure == "before_replace":
            raise OSError("isolated registry replace rejected")
        return raw_replace(src, dst)

    with monkeypatch.context() as faults:
        faults.setattr(bindings.os, "replace", replace_registry)
        if failure == "after_replace":
            write_registry = bindings.write_bindings

            def lose_cas_reply(*args, **kwargs):
                write_registry(*args, **kwargs)
                raise OSError("isolated reply lost after fsync")

            faults.setattr(bindings, "write_bindings", lose_cas_reply)
        with pytest.raises(CohortError, match="COHORT_OUTCOME_UNKNOWN_READBACK_REQUIRED"):
            apply_cohort(host, plan)

    supplied = native.directory / "cohort-attempts" / plan["plan_sha256"] / "plan.json"
    registry_image = registry_path.read_bytes()
    recovery = MarketCohortHost().read_market_source_recovery(supplied)
    assert recovery["registry"] == ("legacy" if failure == "before_replace" else "target")
    assert recovery["direction"] == ("binding_readback_required" if failure == "before_replace" else "forward_only")
    assert recovery["active_configuration"] == "target"
    assert bindings.read_bindings(home=home) == (host.old if failure == "before_replace" else registry(plan["new"]))
    state_path = supplied.with_name("state.json")
    state = json.loads(state_path.read_text())
    interrupted = {**state, "phase": "committing"}
    _write(state_path, interrupted)  # Private state persisted just ahead of the global pointer.
    interrupted_raw = state_path.read_bytes()
    observed = MarketCohortHost().read_market_source_recovery(supplied)
    assert observed["direction"] == recovery["direction"]
    assert (observed["private_phase"], observed["pointer_phase"]) == ("committing", "outcome_unknown")
    with pytest.raises(CohortError, match="COHORT_RECOVERY_READBACK_REQUIRED"):
        apply_cohort(host, plan)
    assert "restore_old" not in host.calls and host.calls.count("commit") == replace_count == 1
    assert registry_path.read_bytes() == registry_image

    successor = MarketCohortHost()
    if failure == "before_replace":
        with pytest.raises(CohortError, match="MARKET_SOURCE_FORWARD_CAS_UNPROVEN"):
            recover_market_source_forward(successor, supplied)
        return

    @contextmanager
    def guards(_plan):
        with ExitStack() as locks:
            successor._account_guards = locks
            yield

    new = registry(plan["new"])
    calls = []
    loaded = set()

    def start(binding):
        assert binding == new.services[binding.service] and binding.service not in loaded
        loaded.add(binding.service)
        calls.append(binding.service)

    def read_accounts(plan, proof):
        assert "market-feed" not in loaded and successor._accounts == accounts
        if inactive:
            assert successor._live_account_names() == ()
            _, locked = successor._inactive_account_guards
            assert set(locked) == {"tqkq", "subing"}
            assert successor._inactive_accounts_unchanged() == accounts
        calls.append("account_readback")
        return {"accounts": "verified"}

    def verify(plan, proof):
        assert "market-feed" in loaded
        if failure == "after_commit":
            raise CohortError("ISOLATED_VERIFICATION_FAILURE")
        calls.append("verify")
        return {"continuous_identity": "matched"}

    def check_controller(settings):
        assert settings["REDIS_URL"] == os.environ["REDIS_URL"] == redis_urls[1]
        assert os.environ["GUIYI_MARKET_SOURCE"] == "rqdata_minute"

    monkeypatch.setenv("REDIS_URL", "unset-before-forward")
    for name, replacement in {
        "guards": guards, "assert_new_installed": lambda _new: None,
        "verify_release": lambda *args: None, "check_schema_compatibility": lambda _plan: None,
        "check_controller_catalog": check_controller,
        "assert_protected": lambda _plan: None, "_pid_absent": lambda _pid: True,
        "_verify_stopped_accounts": lambda _plan, _windows: None,
        "_account_absent": lambda _name: True, "definition_absent": lambda binding: binding.service not in loaded,
        "_authority": lambda *_args: (None, NEW_DAY, None, {
            name: (contract, old_session, contract, ()) for name, contract in host.subscriptions.items()
        }, None, None),
        "_target_arguments": lambda *_args: {**host.target_arguments(plan), "database": host.database,
                                             "canonical": host.canonical},
        "start": start, "market_source_consumers_ready": read_accounts, "verify_market_source": verify,
        "restore_calendars": lambda _plan: calls.append("calendars"),
        "halt_unknown": lambda _plan: calls.append("halt_unknown"),
    }.items():
        monkeypatch.setattr(successor, name, replacement)
    if failure == "after_replace":
        # A stale native account preimage cannot effect any launch.
        with monkeypatch.context() as drift:
            def drifted_account(*_args):
                raise CohortError("MARKET_SOURCE_STOPPED_TQ_CONFIG_DRIFT")

            drift.setattr(successor, "_verify_stopped_accounts", drifted_account)
            with pytest.raises(CohortError, match="MARKET_SOURCE_STOPPED_TQ_CONFIG_DRIFT"):
                recover_market_source_forward(successor, supplied)
            assert not calls
        candidate_source = ObservationStream(target, kind="source")
        candidate_source.append(ObservationEnvelope(
            "unverified-new-observation", NEW_DAY, host.now(), "live:bar:rb:1m", {}, True,
        ))
        with pytest.raises(CohortError, match="MARKET_SOURCE_FORWARD_TARGET_NOT_PRISTINE"):
            recover_market_source_forward(successor, supplied)
        assert not calls
        target.delete(candidate_source.key(NEW_DAY), candidate_source.identity_key(NEW_DAY))
        assert recover_market_source_forward(successor, supplied)["status"] == "recovered"
        assert calls[-4:] == ["account_readback", "market-feed", "verify", "calendars"]
        assert forward_completed(successor, plan, interrupted)
    else:
        if failure in {"forward_pointer_write", "forward_pointer_sync"}:
            def lose_pointer(path, value):
                if path.name == "cohort-release.json" and value.get("phase") == "switched":
                    if failure == "forward_pointer_sync":
                        _write(path, value)
                    raise OSError("isolated forward pointer write rejected")
                _write(path, value)

            monkeypatch.setattr("app.runtime_market_forward_recovery._write", lose_pointer)
            if failure == "forward_pointer_sync":
                def fail_sync(_path):
                    raise OSError("isolated persistent directory sync error")

                monkeypatch.setattr("app.runtime_market_forward_recovery._sync_published", fail_sync)
        with pytest.raises(CohortError, match="MARKET_SOURCE_FORWARD_READBACK_REQUIRED"):
            recover_market_source_forward(successor, supplied)
        assert calls[-1] == "halt_unknown" and "market-feed" in calls
        assert MarketCohortHost().read_market_source_recovery(supplied)["same_generation_recovery"] == "readback_required"
        pointer = json.loads((successor.directory / "cohort-release.json").read_text())
        assert not terminal_cohort_state(successor.directory, pointer)
        expected_error = "MARKET_SOURCE_FORWARD_CAS_UNPROVEN" if failure == "forward_pointer_sync" else "MARKET_SOURCE_FORWARD_ATTEMPT_CONSUMED"
        with pytest.raises(CohortError, match=expected_error):
            recover_market_source_forward(successor, supplied)
    assert state_path.read_bytes() == interrupted_raw
    assert registry_path.read_bytes() == registry_image


def test_predecessor_backlog_blocks_before_target_stage(tmp_path, redis_pair):
    host = IsolatedHost(tmp_path, *redis_pair)
    event = _tick_event("source", "unconsumed", "rb", "RB2701", datetime.now(UTC))
    ObservationStream(host.old_redis, kind="source").append(event)
    with pytest.raises(CohortError, match="COHORT_PRECONDITION_CANCELLED"):
        apply_cohort(host, _plan(host))
    assert host.stage_count == 0 and host.target.dbsize() == 0
    assert "commit" not in host.calls and host.active_writer == "old"


def test_old_market_terminal_proof_ignores_neither_missing_route_nor_wrong_contract(redis_pair):
    old, _ = redis_pair
    end = datetime(2026, 10, 23, 7, tzinfo=UTC)
    for kind, consumers in JOURNALS:
        stream = ObservationStream(old, kind=kind)
        tail = stream.append(_tick_event(kind, "known", "rb", "RB2701", end))
        for consumer in consumers:
            stream.initialize(consumer, OLD_DAY, cursor=tail)
    options = {"check_budget": lambda: None}
    assert _snapshot(old, terminals={"rb": ("RB2701", end)}, **options)["source"]
    for terminals in ({"rb": ("RB2705", end)}, {"rb": ("RB2701", end), "jm": ("JM2701", end)}):
        with pytest.raises(CohortError, match="MARKET_SOURCE_OLD_TERMINAL_UNPROVEN"):
            _snapshot(old, terminals=terminals, **options)


@pytest.mark.parametrize(("kind", "contract"), [("source", "RB2705"), ("completed", "RB2701")])
def test_old_market_terminal_proof_rejects_two_distinct_originals_at_frozen_end(redis_pair, kind, contract):
    old, _ = redis_pair
    end = datetime(2026, 10, 23, 7, tzinfo=UTC)
    for stream_kind, consumers in JOURNALS:
        stream = ObservationStream(old, kind=stream_kind)
        tail = stream.append(_tick_event(stream_kind, "expected", "rb", "RB2701", end))
        if stream_kind == kind:
            tail = stream.append(_tick_event(stream_kind, "duplicate", "rb", contract, end))
        for consumer in consumers:
            stream.initialize(consumer, OLD_DAY, cursor=tail)

    with pytest.raises(CohortError, match="MARKET_SOURCE_OLD_TERMINAL_UNPROVEN"):
        _snapshot(old, check_budget=lambda: None, terminals={"rb": ("RB2701", end)})


def test_old_market_retention_byte_budget_is_combined_and_enforced_before_stop(tmp_path, redis_pair, monkeypatch):
    old, _ = redis_pair
    IsolatedHost(tmp_path, *redis_pair)
    options = dict(check_budget=lambda: None)
    snapshot = _preserve(old, OLD_DAY, attempt=tmp_path, **options)
    original = tmp_path / "old-observation-originals.jsonl"
    assert _snapshot(old, **options) == {
        key: value for key, value in snapshot.items() if key != "archive_sha256"
    }
    rows = original.read_bytes().splitlines(keepends=True)
    assert len(rows) == 2
    limit = len(b"".join(rows)) - 1
    assert max(map(len, rows)) <= limit
    monkeypatch.setattr("app.runtime_market_source_handover._MAX_RETAINED_BYTES", limit)
    with pytest.raises(CohortError, match="MARKET_SOURCE_RETENTION_LIMIT"):
        _snapshot(old, **options)


def test_old_audit_requires_the_retired_binding_and_rejects_successor_originals(tmp_path, redis_pair):
    from dataclasses import replace

    old, target = redis_pair
    host = IsolatedHost(tmp_path, old, target)
    original = _snapshot(old, check_budget=lambda: None)
    assert original["source"][str(OLD_DAY)]["cursors"] == {"live": original["source"][str(OLD_DAY)]["tail"]}
    assert original["completed"][str(OLD_DAY)]["cursors"] == {}
    with pytest.raises(CohortError, match="MARKET_SOURCE_OLD_BINDING_UNPROVEN"):
        old_observation_snapshot(old, OLD_DAY, database=AUDIT_DATABASE, canonical=tmp_path / "other",
                                 check_budget=lambda: None)
    stream = ObservationStream(old, kind="completed")
    event = _tick_event("completed", "successor", "rb", "RB2701", host.now())
    stream.append(replace(event, source_generation="rqdata-minute:" + "e" * 32 + ":1",
                          data={**event.data, "market_source": "rqdata-minute-v1"}))
    with pytest.raises(CohortError, match="MARKET_SOURCE_OLD_IDENTITY_UNPROVEN"):
        _snapshot(old, check_budget=lambda: None)
    assert target.dbsize() == 0


def test_macos_market_configuration_preserves_pinned_account_parser_and_other_settings(tmp_path):
    from app.runtime_market_cohort_host import _market_config_pair

    old, target = (tmp_path / name for name in ("project.env", "market-minute.env"))
    stable = (f'GUIYI_CANONICAL_DATA_ROOT="{tmp_path}"\n'
              'DATABASE_URL=postgresql+psycopg://test@127.0.0.1:25491/guiyi_quant\n').encode()
    old.write_bytes(stable + b"REDIS_URL=redis://127.0.0.1:26391/0\n# guiyi-market-source: rqdata_tick\n")
    target.write_bytes(stable + b"REDIS_URL=redis://127.0.0.1:26392/0\n# guiyi-market-source: rqdata_minute\n")
    for path in (old, target):
        path.chmod(0o600)
    assert _market_config_pair(old, target)[3]["REDIS_URL"] == "redis://127.0.0.1:26392/0"
    target.write_bytes(target.read_bytes() + b"# unrelated change\n")
    with pytest.raises(CohortError, match="MARKET_SOURCE_CONFIG_TRANSITION_INVALID"):
        _market_config_pair(old, target)


def test_macos_current_preflight_pins_the_formal_minute_account_source(tmp_path, redis_pair, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app import runtime_market_macos as module

    old, target = redis_pair
    port = target.connection_pool.connection_kwargs["port"]
    url = f"redis://127.0.0.1:{port}/0"
    day = NEW_DAY
    end = datetime(2026, 10, 26, 7, tzinfo=UTC)
    subscriptions = {product: f"{product.upper()}2701" for product in load_operational_products()}
    stage_new_observations(target, AUDIT_DATABASE, tmp_path,
                           expected_instance=redis_instance(target), old_instance=redis_instance(old),
                           day=day, subscriptions=subscriptions)
    for kind, _consumers in JOURNALS:
        stream = ObservationStream(target, kind=kind)
        stream.append(ObservationEnvelope(
            kind, day, end, "live:bar:rb:1m", {"market_source": "rqdata-minute-v1"}, True,
            raw_received_at=end, confirmed_at=end + timedelta(seconds=2) if kind == "completed" else None,
            source_generation="rqdata-minute:" + "e" * 32 + ":1",
        ))
    binding = SimpleNamespace(services={name: SimpleNamespace(commit="a" * 40)
                                        for name in ("market-feed", "live")})
    monkeypatch.setattr(module, "read_bindings", lambda **_: binding)
    monkeypatch.setattr(module, "Session", lambda _: nullcontext(
        SimpleNamespace(get_bind=lambda: SimpleNamespace(url=AUDIT_DATABASE)),
    ))
    monkeypatch.setattr(module, "readonly_transaction", lambda *_, **__: nullcontext())
    monkeypatch.setattr(module, "_account_terminals", lambda *args: {})
    requested = []
    def paper(*_args, **kwargs):
        requested.append(kwargs["generation_prefix"])
        return {"status": "verified"}
    monkeypatch.setattr(module, "_paper", paper)
    directory = tmp_path / "Library/Application Support/GuiyiQuant"
    directory.mkdir(parents=True, mode=0o700)
    config = directory / "project.env"
    body = (f'GUIYI_CANONICAL_DATA_ROOT="{tmp_path}"\nDATABASE_URL={AUDIT_DATABASE}\nREDIS_URL={url}\n')
    config.write_text(body + "# guiyi-market-source: rqdata_minute\n")
    config.chmod(0o600)
    assert module.read_current(tmp_path, day, end + timedelta(seconds=3), consumer="subing")["status"] == "watermarks_verified"
    assert requested == ["rqdata-minute:"]
    config.write_text(body)
    with pytest.raises(ValueError, match="MARKET_BAR_WRITER_NAMESPACE_CONFLICT"):
        module.read_current(tmp_path, day, end + timedelta(seconds=3), consumer="subing")
    assert requested == ["rqdata-minute:"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS process socket readback")
def test_macos_uses_target_redis_socket_and_native_account_watermark(redis_pair, tmp_path):
    from app.runtime_market_account_readback import tq_watermark
    from app.runtime_market_cohort_host import _connects_to
    from guiyi_quant.htdy_account_execution import model
    from guiyi_quant.htdy_account_execution.reducer import start
    from guiyi_quant.htdy_account_execution.store import LocalStore
    from guiyi_quant.trading_universe import TRADING_PRODUCTS, TRADING_SCOPE_VERSION
    from tests.unit.tq_simulation.test_execution import A, rb

    old, target = redis_pair
    account = tmp_path / "account.sqlite"
    products = tuple(name.upper() for name in TRADING_PRODUCTS)
    old_end = datetime(2026, 10, 23, 7, tzinfo=UTC)
    new_end = datetime(2026, 10, 26, 7, tzinfo=UTC)
    activated = old_end - timedelta(hours=1)
    store = LocalStore(account, start(A, products, activated, rb(activated)),
                       execution_identity="TQKQ:" + A + ":htdy_tqkq_v1")

    def expected(end):
        return {name.lower(): (name + "2701", end) for name in products}

    def record(close, previous):
        observed = close + timedelta(seconds=2)
        for product in products:
            identifier = f"{product}:{close.isoformat()}"
            signal = model.Signal(identifier, product, product + "2701", close, observed, previous, (), "b" * 64)
            assert not store.execute(identifier, signal).effects
        assert not store.execute("readback:" + close.isoformat(), rb(observed)).effects

    port = target.connection_pool.connection_kwargs["port"]
    channels = [f"live:bar:{name}:60m" for name in TRADING_PRODUCTS]
    checking_old = old_end + timedelta(seconds=3)
    checking_new = new_end + timedelta(seconds=3)
    try:
        store.execute("scope", model.TqKqTradingScopeV1(
            activated, products, TRADING_SCOPE_VERSION, model.TQ_EXACT_SCOPE_POLICY,
        ))
        for product in products:
            store.execute("owner:" + product, model.Owner(product, product + "2701", activated, "owner:" + product))
        record(old_end, None)
        assert tq_watermark(account, A, expected(old_end), checking_old)["status"] == "verified"
        assert tq_watermark(account, A, expected(old_end), checking_new)["status"] == "blocked"
        assert tq_watermark(account, A, expected(old_end), checking_new, stopped=True)["status"] == "verified"
        with subprocess.Popen([sys.executable, "-c", """
import sys
from redis import Redis
with Redis(host='127.0.0.1', port=int(sys.argv[1])) as client, client.pubsub() as pubsub:
    pubsub.subscribe(*sys.argv[2:])
    for _ in sys.argv[2:]:
        assert pubsub.get_message(timeout=3)['type'] == 'subscribe'
    print('ready', flush=True)
    sys.stdin.read()
""", str(port), *channels], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as owner:
            try:
                assert owner.stdout.readline().strip() == "ready"
                # Docker Desktop may translate the host socket to another TCP tuple.
                subscriptions = [row for row in target.client_list() if int(row["sub"]) == len(channels)]
                assert len(subscriptions) == 1
                assert _connects_to(target, owner.pid) == (subscriptions[0]["laddr"] == f"127.0.0.1:{port}")
                assert not _connects_to(old, owner.pid)
                # Redis connectivity by itself does not advance the native tip.
                assert tq_watermark(account, A, expected(new_end), checking_old)["status"] == "blocked"
                record(new_end, old_end)
            finally:
                owner.stdin.close()
        assert tq_watermark(account, A, expected(new_end), checking_new)["status"] == "verified"
        assert tq_watermark(account, A, expected(old_end), checking_new)["status"] == "blocked"
    finally:
        store.close()


@pytest.mark.parametrize(("subscribers", "verified"), [
    ([{"addr": "127.0.0.1:30100", "laddr": "127.0.0.1:16400", "db": 0, "sub": None}], True),
    ([{"addr": "127.0.0.1:30100", "laddr": "127.0.0.1:16400", "db": 6, "sub": None}], False),
    ([{"addr": "127.0.0.1:30101", "laddr": "127.0.0.1:16400", "db": 0, "sub": None}], False),
    ([{"addr": "192.168.0.2:30100", "laddr": "192.168.0.3:6379", "db": 0, "sub": None}], False),
    ([{"addr": "127.0.0.1:30100", "laddr": "127.0.0.1:16400", "db": 0, "sub": "extra"}], False),
])
def test_macos_redis_socket_requires_same_pid_tcp_tuple_and_database(monkeypatch, subscribers, verified):
    from types import SimpleNamespace

    from app import runtime_market_cohort_host as host

    monkeypatch.setattr(host, "command_result", lambda *_args, **_kwargs: SimpleNamespace(
        returncode=0, stdout="n127.0.0.1:30100->127.0.0.1:16400\n",
    ))
    expected = len(host.TRADING_PRODUCTS)
    rows = [{**row, "sub": expected if row["sub"] is None else expected + 1} for row in subscribers]
    redis = SimpleNamespace(
        connection_pool=SimpleNamespace(connection_kwargs={"host": "127.0.0.1", "port": 16400}),
        client_list=lambda: rows,
        pubsub_numsub=lambda *channels: [(channel, 1) for channel in channels],
    )
    assert host._connects_to(redis, 123) is verified


@pytest.mark.parametrize("late", [False, True])
def test_target_first_completed_minutes_use_exact_session_and_indexed_original(tmp_path, redis_pair, late):
    from decimal import Decimal

    from app.market_data.aggregation import SessionWindow
    from app.market_data.domain import CanonicalBar
    from app.market_data.live_market import _bar_payload
    from app.market_data.observation_stream import completed_observation_id
    from app.runtime_market_source_handover import read_first_completed_minutes

    _, target = redis_pair
    subscriptions = {product: f"{product.upper()}2701" for product in load_operational_products()}
    stage_new_observations(
        target, make_url("postgresql+psycopg://operator@127.0.0.1:5432/guiyi_quant"), tmp_path,
        expected_instance=redis_instance(target), old_instance=redis_instance(redis_pair[0]),
        day=NEW_DAY, subscriptions=subscriptions,
    )
    night = datetime(2026, 10, 25, 13, 1, tzinfo=UTC)
    day = night + timedelta(hours=12)
    expected = {product: (contract, day if product == "ec" else night) for product, contract in subscriptions.items()}
    sessions = {product: (contract, (SessionWindow(end - timedelta(minutes=1), end + timedelta(hours=1)),))
                for product, (contract, end) in expected.items()}
    stream = ObservationStream(target, kind="completed")
    generation = "rqdata-minute:" + "a" * 32 + ":1"

    def append(product, contract, end, *, delay=2):
        identity = completed_observation_id(NEW_DAY, contract, "1m", end)
        confirmed = end + timedelta(seconds=delay)
        price = Decimal("10")
        bar = CanonicalBar(end, NEW_DAY, price, price, price, price, Decimal("2"), None, None)
        stream_id = stream.append(ObservationEnvelope(
            identity, NEW_DAY, end, f"live:bar:{product}:1m",
            {**_bar_payload(bar, contract=contract), "market_source": "rqdata-minute-v1"}, delay <= 30,
            raw_received_at=end, confirmed_at=confirmed, source_generation=generation,
        ))
        return identity, stream_id

    rb_end = night + timedelta(minutes=1)
    rb_identity, rb_stream_id = append("rb", subscriptions["rb"], rb_end)
    first = read_first_completed_minutes(target, NEW_DAY, sessions=sessions, now=night + timedelta(minutes=2))
    assert first["status"] == "first_completed_incomplete"
    assert first["products"]["ec"]["status"] == "pending"
    assert first["products"]["au"]["status"] == "missing"
    assert first["products"]["rb"]["status"] == "verified"
    assert first["products"]["rb"]["opening_is_first"] is False

    for product, (contract, end) in expected.items():
        if product != "rb":
            append(product, contract, end, delay=31 if late and product == "ec" else 2)
    now = day + timedelta(minutes=1)
    final = read_first_completed_minutes(target, NEW_DAY, sessions=sessions, now=now)
    assert final["status"] == ("first_completed_incomplete" if late else "first_completed_verified")
    assert final["products"]["ec"]["status"] == ("late" if late else "verified")
    assert set(final["products"]) == set(load_operational_products())
    assert final["products"]["rb"] == {
        "status": "verified", "contract": subscriptions["rb"], "bar_end": rb_end.isoformat(),
        "opening_bar_end": night.isoformat(), "opening_is_first": False,
        "observation_id": rb_identity, "stream_id": rb_stream_id, "source_generation": generation,
        "confirmed_at": (rb_end + timedelta(seconds=2)).isoformat(),
    }
    assert target.mget(stream.registration_key("alert"), stream.cursor_key("alert", NEW_DAY)) == [None, None]
    target.xdel(stream.key(NEW_DAY), rb_stream_id)
    with pytest.raises(CohortError, match="MARKET_SOURCE_TARGET_COMPLETED_PREFIX_UNPROVEN"):
        read_first_completed_minutes(target, NEW_DAY, sessions=sessions, now=now)


@pytest.mark.parametrize("invalid", ["payload", "confirmation", "index", "old_generation", "unmarked"])
def test_target_first_completed_rejects_unproved_payload_confirmation_or_identity(redis_pair, invalid):
    from decimal import Decimal

    from app.market_data.aggregation import SessionWindow
    from app.market_data.domain import CanonicalBar
    from app.market_data.live_market import RedisLiveStore, _bar_payload
    from app.market_data.observation_stream import completed_observation_id
    from app.runtime_market_source_handover import read_first_completed_minutes

    _, target = redis_pair
    end = datetime(2026, 10, 26, 1, 1, tzinfo=UTC)
    sessions = {"rb": ("RB2701", (SessionWindow(end - timedelta(minutes=1), end),))}
    RedisLiveStore(target).set_subscriptions(NEW_DAY, {"rb": "RB2701"})
    price = Decimal("10")
    bar = CanonicalBar(end, NEW_DAY, price, price, price, price, Decimal("2"), None, None)
    data = _bar_payload(bar, contract="RB2701")
    if invalid != "unmarked":
        data["market_source"] = "rqdata-minute-v1"
    if invalid == "payload":
        del data["volume"]
    stream = ObservationStream(target, kind="completed")
    identity = completed_observation_id(NEW_DAY, "RB2701", "1m", end)
    stream.append(ObservationEnvelope(
        identity, NEW_DAY, end, "live:bar:rb:1m", data, True,
        raw_received_at=end, confirmed_at=end + timedelta(seconds=1 if invalid == "confirmation" else 2),
        source_generation=OLD_SOURCE if invalid == "old_generation" else "rqdata-minute:" + "a" * 32 + ":1",
    ))
    if invalid == "index":
        target.hdel(stream.identity_key(NEW_DAY), identity)
    with pytest.raises(CohortError, match="MARKET_SOURCE_TARGET_FIRST_MINUTE_UNPROVEN"):
        read_first_completed_minutes(target, NEW_DAY, sessions=sessions, now=end + timedelta(seconds=5))


def test_macos_restores_exact_config_after_known_pre_cas_failure_with_expired_apply_budget(tmp_path, redis_pair, monkeypatch):
    from hashlib import sha256
    from time import monotonic

    from app.market_data.aggregation import SessionWindow
    from app.runtime_market_cohort_host import MarketCohortHost, _market_config_pair

    fixture = IsolatedHost(tmp_path, *redis_pair)
    plan = _plan(fixture)
    native = MarketCohortHost()
    native.directory = fixture.directory
    private = native.project_config
    source = native.legacy_source_config
    candidate = native.target_config
    old_redis_url, target_redis_url = [f"redis://127.0.0.1:{r.connection_pool.connection_kwargs['port']}/0"
                                      for r in redis_pair]
    stable = (f'GUIYI_CANONICAL_DATA_ROOT="{tmp_path}"\n'
              'DATABASE_URL=postgresql+psycopg://test@127.0.0.1:5432/guiyi_quant\n').encode()
    original = stable + f"REDIS_URL={old_redis_url}\n".encode()
    legacy = original + b"# guiyi-market-source: rqdata_tick\n"
    proposed = stable + f"REDIS_URL={target_redis_url}\n# guiyi-market-source: rqdata_minute\n".encode()
    native._private_original(private, original)
    native._private_original(source, legacy)
    native._private_original(candidate, proposed)
    plan["protected"] = {"files": {
        str(private): sha256(original).hexdigest(), str(source): sha256(legacy).hexdigest(),
    }}
    _, native._old_settings, _, _ = _market_config_pair(source, candidate)
    native._target_config_sha = sha256(proposed).hexdigest()
    native._old_terminals = None
    start = datetime(2026, 10, 26, 1, tzinfo=UTC)
    native._old_windows = {
        product: (contract, (), contract, (SessionWindow(start, start + timedelta(hours=1)),))
        for product, contract in fixture.subscriptions.items()
    }
    native.deadline = monotonic() + 30
    attempt = native._attempt(plan)
    attempt.mkdir(mode=0o700, parents=True)
    native._old_journal = _snapshot(fixture.old_redis, check_budget=lambda: None)
    monkeypatch.setattr(native, "_assert_stopped", lambda _plan: None)
    monkeypatch.setattr(native, "_target_arguments", lambda *_: {
        **fixture.target_arguments(plan), "database": fixture.database, "canonical": fixture.canonical,
    })
    retained = native.preserve_market_source(plan, None, attempt)
    fixture.target.connection_pool.disconnect()
    staged = native.stage_market_source(plan, None, retained)
    originals = attempt / "originals"
    originals.mkdir(mode=0o700)
    native._private_original(originals / "000.bin", original)
    native._private_original(originals / "001.bin", legacy)
    native._private_original(originals / "index.json", json.dumps({"files": [
        {"source": str(private), "file": "000.bin"},
        {"source": str(source), "file": "001.bin"},
    ]}).encode())
    native._replace_plist(private, proposed)
    native.deadline = monotonic() - 1
    native._accounts = {"tqkq": {}, "subing": {}}  # This case isolates the profile and journal preimages.
    native.verify_market_source_restore(plan, {"market_source_preserve": retained, "market_source_stage": staged})
    assert private.read_bytes() == original
    assert source.read_bytes() == legacy
    kept, settings = native.retained_market_source_config(plan)
    assert kept == legacy and settings["REDIS_URL"] == old_redis_url
    assert fixture.target.dbsize() > 0


def test_ordinary_controller_refuses_sealed_cross_instance_plan(tmp_path):
    with pytest.raises(CohortError, match="COHORT_MARKET_SOURCE_HANDOVER_REQUIRED"):
        _plan(Host(tmp_path))



def test_ordinary_apply_rejects_cross_instance_plan(tmp_path, redis_pair):
    host = IsolatedHost(tmp_path, *redis_pair)
    frozen = _plan(host)
    # Bind the ordinary host contract to the same control directory and identity
    # without inheriting any cross-instance callbacks.
    ordinary = object.__new__(Host)
    ordinary.__dict__.update(host.__dict__)
    with pytest.raises(CohortError, match="COHORT_MARKET_SOURCE_HANDOVER_REQUIRED"):
        apply_cohort(ordinary, frozen)
    assert not host.calls


@pytest.mark.parametrize("key, db", [
    ("live:feed:heartbeat", 0),
    ("live:observations:cursor:source:live:2026-10-22", 0),
    ("foreign", 1),
])
def test_staged_readback_rejects_any_extra_key(tmp_path, redis_pair, key, db):
    host = IsolatedHost(tmp_path, *redis_pair)
    plan = _plan(host)
    stage_new_observations(host.target, host.database, host.canonical,
                           old_instance=redis_instance(host.old_redis), **host.target_arguments(plan))
    port = host.target.connection_pool.connection_kwargs["port"]
    with Redis(host="127.0.0.1", port=port, db=db) as other:
        other.set(key, "unexpected")
        try:
            with pytest.raises(CohortError, match="MARKET_SOURCE_STAGED_BASELINE_UNPROVEN"):
                read_staged_observations(host.target, host.database, host.canonical, **host.target_arguments(plan))
        finally:
            other.delete(key)


def test_lua_checks_target_identity_in_same_operation_as_write(tmp_path, redis_pair):
    from app.market_data.market_foundation_scope import stage_empty_formal_minute_namespace

    host = IsolatedHost(tmp_path, *redis_pair)
    with pytest.raises(ValueError, match="MARKET_MINUTE_INITIAL_INSTANCE_DRIFT"):
        stage_empty_formal_minute_namespace(
            host.target, host.database, host.canonical, day=NEW_DAY, subscriptions=host.subscriptions,
            expected_run_id=host.old_redis.info("server")["run_id"],
        )
    assert host.target.dbsize() == 0


def test_missing_middle_row_and_index_are_still_detected(tmp_path, redis_pair):
    host = IsolatedHost(tmp_path, *redis_pair)
    source = ObservationStream(host.old_redis, kind="source")
    original = source.tail(OLD_DAY)
    successor = source.append(_tick_event("source", "next", "rb", "RB2701", host.now()))
    source.ack("live", OLD_DAY, expected_cursor=original, next_id=successor)
    host.old_redis.xdel(source.key(OLD_DAY), original)
    host.old_redis.hdel(source.identity_key(OLD_DAY), "old")
    with pytest.raises(CohortError, match="MARKET_SOURCE_RETENTION_GAP"):
        _snapshot(host.old_redis, check_budget=lambda: None)



def test_staging_refuses_redis_client_with_transparent_retries(tmp_path, redis_pair):
    host = IsolatedHost(tmp_path, *redis_pair)
    port = host.target.connection_pool.connection_kwargs["port"]
    with Redis(host="127.0.0.1", port=port) as retrying:
        with pytest.raises(ValueError, match="MARKET_MINUTE_INITIAL_RETRY_FORBIDDEN"):
            stage_new_observations(
                retrying, host.database, host.canonical, old_instance=redis_instance(host.old_redis),
                **host.target_arguments(_plan(host)),
            )
    assert host.target.dbsize() == 0


def test_macos_account_job_rejects_program_override(tmp_path, monkeypatch):
    import plistlib
    from app import runtime_market_macos as macos

    label = macos.SUBING_PAPER_LABEL
    agents = tmp_path / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    args = ("/bin/bash", "expected-script")
    (agents / f"{label}.plist").write_bytes(plistlib.dumps({
        "Label": label, "ProgramArguments": list(args), "Program": "/usr/bin/false",
        "WorkingDirectory": str(tmp_path),
    }))
    def launchd(*_args, **_kwargs):
        pytest.fail("unexpected launchd read for invalid installed launcher")
    monkeypatch.setattr(macos, "read_launchd_service", launchd)
    with pytest.raises(CohortError, match="MARKET_HANDOFF_ACCOUNT_LAUNCHER_MISMATCH"):
        macos._job(tmp_path, label, args, tmp_path)


def test_macos_account_job_recognizes_exact_definition_waiting_for_its_first_pid(tmp_path, monkeypatch):
    import plistlib
    from app import runtime_market_macos as macos

    label = macos.SUBING_PAPER_LABEL
    agents = tmp_path / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    args = ("/bin/bash", "expected-script")
    (agents / f"{label}.plist").write_bytes(plistlib.dumps({
        "Label": label, "ProgramArguments": list(args), "WorkingDirectory": str(tmp_path),
    }))
    output = (f"gui/501/{label} = {{\n\tstate = spawn scheduled\n\tprogram = /bin/bash\n"
              f"\tworking directory = {tmp_path}\n\targuments = {{\n\t\t/bin/bash\n"
              "\t\texpected-script\n\t}\n\tenvironment = {\n\t}\n}")
    monkeypatch.setattr(macos, "read_launchd_service", lambda *_args, **_kwargs: output)
    with pytest.raises(CohortError, match="MARKET_HANDOFF_ACCOUNT_STARTING"):
        macos._job(tmp_path, label, args, tmp_path)


def test_macos_unknown_outcome_attempts_each_account_stop_independently(tmp_path, monkeypatch):
    from dataclasses import asdict

    from app.runtime_cohort_host import CohortHost
    from app.runtime_market_cohort_host import MarketCohortHost, _ACCOUNTS

    fixture = Host(tmp_path)
    native = MarketCohortHost()
    native.directory = fixture.directory
    native._successor_start_requests = ["tqkq", "subing"]
    plan = {"new": asdict(fixture.old)}
    monkeypatch.setattr(native, "bindings", lambda: fixture.old)
    monkeypatch.setattr(CohortHost, "halt_unknown", lambda *_args: None)
    subing_label, subing_folder = _ACCOUNTS["subing"]
    directory = native.directory / subing_folder
    directory.mkdir(mode=0o700)
    native._private_original(directory / "owner.lock", b"")
    requests = []

    def launch(action, target):
        requests.append((action, target.rsplit("/", 1)[1]))
        if target.endswith(_ACCOUNTS["tqkq"][0]):
            raise OSError("isolated TQ launchctl failure")

    monkeypatch.setattr(native, "launch", launch)
    monkeypatch.setattr(native, "_account_absent", lambda name: name == "subing" and ("bootout", subing_label) in requests)
    assert native.halt_unknown(plan)["account_stops"] == {"tqkq": "unproven", "subing": "stopped"}
    assert requests[-2:] == [("disable", subing_label), ("bootout", subing_label)]


@pytest.mark.parametrize("case", [
    "released_ancestor", "released_exact", "missing", "lightweight", "unrelated",
    "wrong_declaration", "invalid_candidate",
])
def test_candidate_market_identity_uses_its_published_version(tmp_path, case):
    import subprocess

    from app.runtime_cohort_errors import CohortError
    from app.runtime_market_cohort_host import _candidate_market_component

    def git(*arguments):
        return subprocess.check_output(
            ["/usr/bin/git", *arguments], cwd=tmp_path, text=True, stderr=subprocess.DEVNULL,
        ).strip()

    def commit(version):
        declaration.write_text('"""Release version for the Market Foundation component."""\n\n'
                               f'MARKET_RELEASE_VERSION = "{version}"\n')
        git("add", ".")
        git("commit", "--allow-empty", "-m", version)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    declaration = tmp_path / "services/quant-api/app/market_version.py"
    declaration.parent.mkdir(parents=True)
    base = commit("0.0.0")
    commit("0.1.0")
    git("tag", "-a", "market-foundation/v0.1.0", "-m", "previous component")
    git("checkout", "--detach", base)
    release = commit("0.1.0" if case == "wrong_declaration" else "0.1.1")
    tag = "market-foundation/v0.1.1"
    if case == "lightweight":
        git("tag", tag)
    elif case != "missing":
        git("tag", "-a", tag, "-m", "current component")
    if case == "unrelated":
        git("checkout", "--detach", base)
        (tmp_path / "controller").write_text("a different release")
    if case != "released_exact":
        commit("0.1.01" if case == "invalid_candidate" else "0.1.1")
    if case.startswith("released_"):
        assert _candidate_market_component(tmp_path) == (tag, release)
    else:
        with pytest.raises(CohortError, match="^MARKET_SOURCE_COMPONENT_TAG_UNPROVEN$"):
            _candidate_market_component(tmp_path)


def test_component_drift_blocks_staged_handover_before_cas(tmp_path, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace

    from app import runtime_market_cohort_host as module

    host = module.MarketCohortHost()
    host._market_component = ("market-foundation/v0.1.1", "a" * 40)
    host.check_commit = lambda _plan: None
    host._assert_stopped = lambda _plan: None
    host._verify_stopped_namespaces = lambda *_args: None
    host.assert_protected = lambda _plan: None
    monkeypatch.setattr(module, "_private_configuration", lambda _path: (b"candidate", {}))
    monkeypatch.setattr(module, "_private", lambda _path: b"candidate")
    monkeypatch.setattr(module, "registry", lambda _raw: SimpleNamespace(
        services={"api": SimpleNamespace(root=str(tmp_path))},
    ))
    monkeypatch.setattr(module, "_candidate_market_component",
                        lambda _root: ("market-foundation/v0.1.1", "b" * 40))
    with pytest.raises(module.CohortError, match="^MARKET_SOURCE_COMPONENT_TAG_UNPROVEN$"):
        host.check_staged_market_source(
            {"new": {}}, {}, {}, {"config_sha256": sha256(b"candidate").hexdigest()},
        )


@pytest.mark.parametrize("mismatch", [None, "installed", "loaded", "ambient", "settings"])
def test_controller_uses_profile_proven_by_all_bound_market_owners(tmp_path, monkeypatch, mismatch):
    import plistlib
    from types import SimpleNamespace

    from app import runtime_market_cohort_host as module
    from app.runtime_bindings import CONTRACTS, ServiceBinding, authorized_program_arguments

    host = module.MarketCohortHost()
    host.home = tmp_path
    host.directory = tmp_path / "runtime"
    host.directory.mkdir(mode=0o700)
    stable = (f'GUIYI_CANONICAL_DATA_ROOT="{tmp_path}"\n'
              'DATABASE_URL=postgresql+psycopg://test@127.0.0.1:5432/guiyi_quant\n').encode()
    host._private_original(host.project_config, stable + b"REDIS_URL=redis://127.0.0.1:6395/0\n")
    host._private_original(host.legacy_source_config, stable + b"REDIS_URL=redis://127.0.0.1:6396/0\n"
                           + module._TICK_MARKER + b"\n")
    target = stable + b"REDIS_URL=redis://127.0.0.1:6397/0\n" + module._MINUTE_MARKER + b"\n"
    if mismatch == "settings":
        target += b"CORS_ORIGINS=changed\n"
    host._private_original(host.target_config, target)

    contracts = {key: "a" * 64 for key in CONTRACTS}
    services = {name: ServiceBinding(name, str(tmp_path), "v2.0.66", "c" * 40, 130, True, contracts)
                for name in module._SOURCE_OWNERS}
    installed, loaded = {}, {}
    for name, binding in services.items():
        profile = {
            "GUIYI_PROJECT_ROOT": binding.root, "GUIYI_RUNTIME_COMMIT": binding.commit,
            "GUIYI_RUNTIME_TAG": binding.tag, "GUIYI_RUNTIME_GENERATION": str(binding.generation),
            "GUIYI_OBSERVATION_STREAM_ENABLED": "1", "GUIYI_RUNTIME_HANDOVER_ENABLED": "1",
            "GUIYI_RUNTIME_ENV": str(host.legacy_source_config),
        }
        arguments = authorized_program_arguments(binding, host.home)
        installed_environment = dict(profile)
        if name == "market-feed" and mismatch == "installed":
            installed_environment.pop("GUIYI_RUNTIME_ENV")
        installed[host.path(binding)] = plistlib.dumps({
            "Label": binding.label, "ProgramArguments": list(arguments),
            "WorkingDirectory": binding.root, "EnvironmentVariables": installed_environment,
            "RunAtLoad": False, "KeepAlive": False, "StartCalendarInterval": {"Hour": 18},
        })
        if name == "live" and mismatch == "loaded":
            profile["GUIYI_RUNTIME_TAG"] = "v2.0.65"
        state = "state = not running" if name == "after-market" else "state = running\npid = 42"
        ambient = []
        if name == "live" and mismatch == "ambient":
            ambient = ["inherited environment = {", f"GUIYI_RUNTIME_ENV => {host.project_config}", "}"]
        loaded[binding.label] = "\n".join([
            f"gui/501/{binding.label} = {{", state, f"working directory = {binding.root}",
            "arguments = {", *arguments, "}", "environment = {",
            *(f"{key} => {value}" for key, value in profile.items()), "}", *ambient, "}",
        ])

    monkeypatch.setattr(host, "bindings", lambda: SimpleNamespace(services=services))
    monkeypatch.setattr(host, "bytes", installed.__getitem__)
    monkeypatch.setattr(module, "read_launchd_service", lambda label, *, root: loaded[label])
    for key in (*module._CONTROLLER_DEPENDENCIES, "GUIYI_MARKET_SOURCE",
                "GUIYI_RUNTIME_HANDOVER_ENABLED", "GUIYI_OBSERVATION_STREAM_ENABLED"):
        monkeypatch.setenv(key, "caller-value")

    if mismatch is not None:
        code = "MARKET_SOURCE_CONFIG_TRANSITION_INVALID" if mismatch == "settings" else "MARKET_SOURCE_LEGACY_BINDINGS_UNPROVEN"
        with pytest.raises(CohortError, match=code):
            host.configure_controller()
        assert os.environ["REDIS_URL"] == "caller-value"
    else:
        host.configure_controller()
        assert os.environ["REDIS_URL"] == "redis://127.0.0.1:6396/0"
        assert os.environ["DATABASE_URL"].startswith("postgresql+psycopg://test")
        assert "REDIS_PASSWORD" not in os.environ
        assert os.environ["GUIYI_MARKET_SOURCE"] == "rqdata_tick"


def test_market_source_cli_dispatch_is_explicit(tmp_path, monkeypatch, capsys):
    from app import runtime_cohort as cli, runtime_market_forward_recovery as forward
    from app.runtime_market_cohort_host import MarketCohortHost

    calls = []
    monkeypatch.setattr(MarketCohortHost, "configure_controller", lambda self: calls.append("verified-old"))
    monkeypatch.setattr(cli, "freeze_cohort", lambda host, **kwargs: (
        calls.append((type(host), kwargs["market_source"])) or {"status": "plan"}
    ))
    monkeypatch.setattr(cli, "apply_cohort", lambda host, plan: (
        calls.append((type(host), plan["market_source_handover"])) or {"status": "applied"}
    ))
    monkeypatch.setattr(forward, "recover_market_source_forward",
                        lambda host, plan_path, *, prepare_controller, require_inactive_policy: (
        calls.append((type(host), plan_path, prepare_controller, require_inactive_policy)) or {"status": "recovered"}
    ))
    source = tmp_path / "source-plan.json"
    intent = {"account_policy": "preserve_inactive"}
    monkeypatch.setattr(cli, "read_plan", lambda path: json.dumps(
        {"market_source_handover": intent} if path == source else {}
    ))
    assert cli.main(["plan-market-source", "--candidate-root", str(tmp_path),
                     "--tag", "v2.0.67", "--commit", "c" * 40]) == 0
    assert cli.main(["apply-plan", "--plan", str(source)]) == 1
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["code"] == "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED"
    assert cli.main(["apply-market-source", "--plan", str(tmp_path / "ordinary.json")]) == 1
    assert cli.main(["apply-market-source", "--plan", str(source)]) == 0
    assert cli.main(["recover-market-source-forward", "--plan", str(source)]) == 0
    assert calls == ["verified-old", (MarketCohortHost, True), "verified-old", (MarketCohortHost, intent),
                     (MarketCohortHost, source, None, True)]


def test_market_source_controller_reloads_exact_program_once(monkeypatch):
    from app import runtime_cohort as cli

    forwarded = ["plan-market-source", "--tag", "v2.0.67"]
    monkeypatch.setattr(sys, "argv", ["runtime_cohort.py", *forwarded])
    monkeypatch.delenv("GUIYI_COHORT_CONTROLLER_REEXEC", raising=False)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6396/0")
    spawned = []
    monkeypatch.setattr(os, "execve", lambda executable, argv, env: spawned.append((executable, argv, env)))

    cli._reexec_market_source_controller()
    assert len(spawned) == 1
    executable, command, environment = spawned[0]
    assert executable == sys.executable
    assert command == [sys.executable, "-I", "-B", "-m", "app.runtime_cohort", *forwarded]
    assert environment["REDIS_URL"] == "redis://127.0.0.1:6396/0"
    monkeypatch.setenv("GUIYI_COHORT_CONTROLLER_REEXEC", environment["GUIYI_COHORT_CONTROLLER_REEXEC"])
    cli._reexec_market_source_controller()
    assert len(spawned) == 1 and "GUIYI_COHORT_CONTROLLER_REEXEC" not in os.environ


def test_inactive_account_proofs_hold_owner_locks_until_handover_finishes(tmp_path, monkeypatch):
    import fcntl
    from app import runtime_market_cohort_host as module

    host = module.MarketCohortHost()
    host.home = tmp_path
    host.directory = tmp_path
    for _, folder in module._ACCOUNTS.values():
        (tmp_path / folder).mkdir(mode=0o700)
        (tmp_path / folder / "owner.lock").touch(mode=0o600)
    monkeypatch.setattr(module, "read_launchd_service", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "inactive_owner", lambda *_: None)
    monkeypatch.setattr(module, "retired_tq", lambda *_: {"disposition": "retired_history", "original": "tq"})
    monkeypatch.setattr(module, "offline_subing", lambda *_: {"disposition": "offline_preserved", "sequence": 776})
    with host.market_account_guards():
        host._accounts = host._account_frontiers(None, None, OLD_DAY, None)
        assert host._live_account_names() == ()
        assert host._inactive_accounts_unchanged() == host._accounts
        for _, folder in module._ACCOUNTS.values():
            with (tmp_path / folder / "owner.lock").open("rb") as other:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        monkeypatch.setattr(module, "offline_subing", lambda *_: {"disposition": "offline_preserved", "sequence": 777})
        with pytest.raises(CohortError, match="MARKET_SOURCE_INACTIVE_ACCOUNT_DRIFT"):
            host._inactive_accounts_unchanged()
    for _, folder in module._ACCOUNTS.values():
        with (tmp_path / folder / "owner.lock").open("rb") as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_an_active_account_still_requires_a_verified_current_watermark(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from app import runtime_market_cohort_host as module

    host = module.MarketCohortHost()
    host.home = host.directory = tmp_path
    def read(label, **_):
        return "loaded" if label == module.SUBING_PAPER_LABEL else None

    monkeypatch.setattr(module, "read_launchd_service", read)
    monkeypatch.setattr(module, "_account_lock", lambda *_, **_kw: nullcontext())
    monkeypatch.setattr(host, "_inactive_account", lambda name: {"disposition": "retired_history", "account": name})
    monkeypatch.setattr(host, "_terminals", lambda *_: {})
    monkeypatch.setattr(module, "_paper", lambda *_, **_kw: {"status": "blocked"})
    monkeypatch.setattr(module, "redis_instance", lambda _: "fixture")

    class RedisWithTail:
        def xrevrange(self, key, *, count):
            assert count == 1 and key
            return []

    with pytest.raises(CohortError, match="MARKET_SOURCE_ACCOUNT_WATERMARK_UNPROVEN"):
        host._account_frontiers(RedisWithTail(), "redis://fixture", OLD_DAY, None)


def test_historical_accounts_are_never_started_by_successor(tmp_path, monkeypatch):
    from app.runtime_market_cohort_host import MarketCohortHost

    host = MarketCohortHost()
    host._accounts = {"tqkq": {"disposition": "retired_history"}, "subing": {"disposition": "offline_preserved"}}
    monkeypatch.setattr(host, "_await_target", lambda *_args, **_kwargs: {"live": "ready"})
    monkeypatch.setattr(host, "_resumed_accounts", lambda _plan: host._accounts)
    monkeypatch.setattr(host, "launch", lambda *_: pytest.fail("a detached account must stay off"))
    host.deadline = float("inf")
    result = host.market_source_consumers_ready({}, None)
    assert result["accounts"] == host._accounts
    assert host._successor_start_requests == []
