"""The active boundary never creates old runs or hides missing authority facts."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
import json
from pathlib import Path
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.subing_portfolio_journal import PortfolioJournal, source_hashes, KIND
from app.subing_portfolio_worker import registered_facts
from app.subing_portfolio_supervision import refresh_facts
from guiyi_quant.subing_one_lot import (
    PORTFOLIO_PRODUCTS, LEGACY_EXPANDED_PORTFOLIO_PRODUCTS, EXPANDED_PORTFOLIO_PRODUCTS, portfolio_policy,
)
from test_subing_portfolio_journal import MemoryStore, inputs


@pytest.mark.parametrize("products", [PORTFOLIO_PRODUCTS, LEGACY_EXPANDED_PORTFOLIO_PRODUCTS])
def test_legacy_runs_have_read_only_replay_and_cannot_be_active(products):
    now = datetime.now(UTC)
    store = MemoryStore()
    with pytest.raises(ValueError, match='ACTIVE_SCOPE_RETIRED'):
        PortfolioJournal.create(store, 'old', now, products=products)
    assert store.record is None
    identity = dict(kind=KIND, policy=portfolio_policy(products),
        started_at=now.isoformat(), code_hashes=source_hashes())
    old = PortfolioJournal(store, 'historical14', identity)
    store.create(old.run_id, identity, old.projection())
    before = deepcopy(store.record)
    assert PortfolioJournal.restore(store, old.run_id).products == products
    with pytest.raises(ValueError, match='SCOPE_HANDOFF_PENDING'):
        PortfolioJournal.restore(store, old.run_id, active=True)
    with pytest.raises(ValueError, match='SCOPE_HANDOFF_PENDING'):
        old.submit(now.date(), now, now, {})
    assert store.record == before


def test_missing_facts_does_not_initialize(tmp_path):
    with pytest.raises(ValueError, match='EXECUTION_FACTS_MISSING_JM'):
        registered_facts(tmp_path, datetime.now(UTC).date(), {'jm': {'contract': 'JM2701'}}, datetime.now(UTC))
    assert list(tmp_path.iterdir()) == []


def test_old_model_http_is_gone_without_reading_state(monkeypatch):
    from app.api.subing_model import router
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get('/api/v1/subing-model/status').status_code == 410
        assert client.get('/api/v1/subing-model/accounts').status_code == 410


def test_old_worker_entrypoints_cannot_create_or_restore(monkeypatch):
    from app import subing_model_service
    from app.subing_model import worker
    for entry in (subing_model_service.main, worker.main):
        with pytest.raises(SystemExit, match='RETIRED'):
            entry()


def test_unknown_capture_attempt_is_never_retried(tmp_path, monkeypatch):
    import app.subing_portfolio_supervision as service
    now = datetime(2026, 11, 19, 1, 2, tzinfo=UTC)
    day = now.date()
    contexts = {p: dict(contract=p.upper()+'2701', first_open=(now-timedelta(minutes=2)).isoformat(),
        day_end=(now+timedelta(hours=5)).isoformat()) for p in EXPANDED_PORTFOLIO_PRODUCTS}
    for product in EXPANDED_PORTFOLIO_PRODUCTS:
        target = tmp_path / 'attempts' / f'{day}-{product}-0'
        target.mkdir(parents=True)
        (target / 'intent.json').write_text('{}')
    monkeypatch.setattr(service.subprocess, 'run', lambda *a, **k: pytest.fail('unknown provider attempt retried'))
    refresh_facts(tmp_path, day, contexts, now)
    assert not list(tmp_path.glob('*.json'))


def test_day_boundary_preserves_cash_and_rejects_skipped_day():
    contexts, batches = inputs()
    store = MemoryStore()
    journal = PortfolioJournal.create(store, 'shared', batches[0][1]-timedelta(minutes=1))
    journal.submit(*batches[0], contexts=contexts)
    original = journal.projection()
    restored = PortfolioJournal.restore(store, 'shared')
    assert restored.projection() == original
    # Open/pending positions and risk budget cannot be reset by day advancement.
    tomorrow = batches[0][0]+timedelta(days=1)
    changed = deepcopy(contexts)
    with pytest.raises(ValueError, match='DAY_CONTINUITY_UNPROVEN'):
        restored._next_minute(tomorrow, changed)
    assert restored.projection() == original


def test_losing_singleton_cannot_load_or_overwrite_owner_status(monkeypatch, tmp_path):
    import app.subing_portfolio_worker as worker
    from contextlib import nullcontext
    now = datetime.now(UTC)
    disposed = []
    monkeypatch.setattr(worker, 'STATE_ROOT', tmp_path)
    engine = SimpleNamespace(dispose=lambda: disposed.append('sql'))
    connection = SimpleNamespace(scalar=lambda statement: False)
    model_engine = SimpleNamespace(connect=lambda: nullcontext(connection), dispose=lambda: disposed.append('model'))
    monkeypatch.setattr(worker, 'settings_and_redis', lambda: ({'DATABASE_URL': 'unused'}, SimpleNamespace(close=lambda:None)))
    monkeypatch.setattr(worker, 'normalize_database_url', lambda value: value)
    monkeypatch.setattr(worker, 'create_engine', lambda *a, **k: engine)
    monkeypatch.setattr(worker, 'ObservationStream', lambda *a, **k: None)
    monkeypatch.setattr(worker, 'read_private_settings_content', lambda *a: b'private-url')
    monkeypatch.setattr(worker, 'ModelStore', lambda *a: SimpleNamespace(engine=model_engine))
    monkeypatch.setattr(worker, 'read_registration', lambda *a: pytest.fail('losing owner read registration'))
    monkeypatch.setattr(worker, 'atomic', lambda *a: pytest.fail('losing owner overwrote heartbeat'))
    monkeypatch.setattr('sys.argv', ['worker', '--day', str(now.date()), '--start', '15', '--once'])
    with pytest.raises(SystemExit, match='WORKER_ALREADY_RUNNING'):
        worker.main()
    assert set(disposed) == {'model', 'sql'}


def test_readonly_preflight_never_creates_model_store(monkeypatch, tmp_path):
    import app.subing_portfolio_worker as worker
    now = datetime.now(UTC)
    monkeypatch.setattr(worker, 'settings_and_redis', lambda: ({'DATABASE_URL': 'unused'}, SimpleNamespace(close=lambda:None)))
    monkeypatch.setattr(worker, 'normalize_database_url', lambda value: value)
    monkeypatch.setattr(worker, 'create_engine', lambda *a, **k: SimpleNamespace(dispose=lambda:None))
    monkeypatch.setattr(worker, 'completed_stream', lambda *a: None)
    monkeypatch.setattr(worker, 'prepare_day', lambda *a: ({'jm': {'contract': 'JM2701'}}, {}))
    monkeypatch.setattr(worker, 'preflight_prefix', lambda *a: {})
    monkeypatch.setattr(worker, 'ModelStore', lambda *a: pytest.fail('preflight created DB owner'))
    monkeypatch.setattr(worker, 'atomic', lambda *a: pytest.fail('preflight wrote state'))
    monkeypatch.setattr('sys.argv', ['worker', '--check', '15', '--day', str(now.date()), '--facts-registry', str(tmp_path)])
    with pytest.raises(SystemExit, match='EXECUTION_FACTS_MISSING_JM'):
        worker.main()
    assert list(tmp_path.iterdir()) == []


def test_lost_registration_recovers_original_shared_run_without_new_equity():
    from app.subing_portfolio_worker import recover_registration
    from contextlib import nullcontext
    def store_with(rows):
        connection = SimpleNamespace(execute=lambda query: SimpleNamespace(all=lambda: rows))
        return SimpleNamespace(engine=SimpleNamespace(connect=lambda:nullcontext(connection)))
    old = ('historical14', {'policy': portfolio_policy(PORTFOLIO_PRODUCTS)})
    shared = ('original16', {'policy': portfolio_policy(LEGACY_EXPANDED_PORTFOLIO_PRODUCTS)})
    assert recover_registration(store_with([old])) is None
    assert recover_registration(store_with([old, shared])) == {'run_id': 'original16'}
    successor = ('new16', {**shared[1], 'predecessor': {'run_id': 'original16'}})
    assert recover_registration(store_with([old, shared, successor])) == {'run_id': 'new16'}
    current = ('new15', {'policy': portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS),
                         'predecessor': {'run_id': 'new16'}})
    assert recover_registration(store_with([old, shared, successor, current])) == {'run_id': 'new15'}
    with pytest.raises(ValueError, match='SHARED_OWNER_AMBIGUOUS'):
        recover_registration(store_with([old, successor]))
    with pytest.raises(ValueError, match='SHARED_OWNER_AMBIGUOUS'):
        recover_registration(store_with([shared, ('duplicate16', shared[1])]))


def test_restart_requires_actual_gap_on_immediate_closed_successor(monkeypatch):
    from app import subing_portfolio_worker as worker

    day_end = datetime(2026, 11, 27, 7, tzinfo=UTC)
    contexts = {'jm': {'previous': '2026-11-26', 'day_end': day_end.isoformat()}}
    predecessor = {'through': '2026-11-26', 'missing_day': '2026-11-27'}
    monkeypatch.setattr(worker, 'prepare_day', lambda *a, **kw: (contexts, {}))
    monkeypatch.setattr(worker, 'preflight_prefix', lambda *a: {})
    with pytest.raises(ValueError, match='ORIGINAL_PREFIX_AVAILABLE'):
        worker.require_missing_prefix(None, None, None, predecessor, day_end + timedelta(minutes=2))

    def gap(*args):
        raise worker.ObservationGap('PORTFOLIO_INITIAL_PREFIX_INCOMPLETE', [(day_end, 'jm', '1m')], contexts)

    monkeypatch.setattr(worker, 'preflight_prefix', gap)
    worker.require_missing_prefix(None, None, None, predecessor, day_end + timedelta(minutes=2))
    with pytest.raises(ValueError, match='PREFIX_UNPROVEN'):
        worker.require_missing_prefix(None, None, None, predecessor, day_end)


def test_current_facts_reject_retrospective_and_malformed_before_opening(monkeypatch, tmp_path):
    import app.subing_portfolio_worker as worker
    from scripts.research.subing_model_facts import CAPTURE_VERSION, FEE_POLICY
    contexts, batches = inputs()
    day, at, now, prepared = batches[0]
    context = contexts['jm']
    body = deepcopy(prepared['jm'].execution_facts)
    contract = context['contract']
    body.update(capture_version=CAPTURE_VERSION, time_semantics='current_effective_execution_facts',
        fee_policy_version=FEE_POLICY, fee_assumption=dict(assumed=False, source_day=str(day),
        target_day=str(day), contract=contract))
    body['contracts'][contract].update(start=str(day), end=str(day),
        field_sources={'snapshot_at': body['captured_at']})
    monkeypatch.setattr(worker, 'facts_for', lambda *a: body)
    observations = {(at, 'jm', '1m'): prepared['jm'].envelope}
    assert worker.registered_facts(tmp_path, day, {'jm':context}, now, observations=observations)['jm'] == body
    body['time_semantics'] = 'retrospective'
    with pytest.raises(ValueError, match='CURRENT_FACTS_INVALID_JM'):
        worker.registered_facts(tmp_path, day, {'jm':context}, now, observations=observations)
    body['contracts'][contract] = {}
    with pytest.raises(ValueError, match='CURRENT_FACTS_INVALID_JM'):
        worker.registered_facts(tmp_path, day, {'jm':context}, now, observations=observations)


def test_night_minute_does_not_require_nontrading_day_product_facts(monkeypatch, tmp_path):
    import app.subing_portfolio_worker as worker
    contexts, batches = inputs()
    day, at, now, prepared = batches[0]
    calls = []
    class Clock:
        @staticmethod
        def now(tz): return now
    monkeypatch.setattr(worker, 'datetime', Clock)
    for product, context in contexts.items():
        context['expected_1m'] = [at.isoformat()] if product == 'jm' else [(at+timedelta(hours=8)).isoformat()]
        context['expected_30m'] = []
        context['expected_60m'] = []
    monkeypatch.setattr(worker, 'read_completed', lambda *a: ({(at,'jm','1m'):prepared['jm'].envelope}, '1-0'))
    monkeypatch.setattr(worker, 'refresh_facts', lambda registry, day, scope, now: calls.append(('capture',set(scope))))
    def facts(registry, day, scope, now, **kwargs):
        calls.append(('validate',set(scope)))
        return {'jm': prepared['jm'].execution_facts}
    monkeypatch.setattr(worker, 'registered_facts', facts)
    monkeypatch.setattr(worker, 'atomic', lambda *a: None)
    journal = SimpleNamespace(portfolio=SimpleNamespace(last_at=None), started_at=at-timedelta(minutes=1),
        day=None, run_id='shared', submit=lambda *a, **k:calls.append(('submit',set(a[3]))))
    factor = SimpleNamespace(observation=lambda *a:{}, structure_point={}, hourly={}, frame={'regime':'UNKNOWN'})
    worker.consume_day(journal, day, contexts, {'jm':factor}, None, tmp_path, once=True, refresh=True)
    assert calls == [('capture',{'jm'}), ('validate',{'jm'}), ('submit',{'jm'})]


def test_process_singleton_survives_database_backend_loss(monkeypatch, tmp_path):
    import app.subing_portfolio_worker as worker
    import fcntl
    monkeypatch.setattr(worker, 'STATE_ROOT', tmp_path)
    monkeypatch.setattr(worker, 'settings_and_redis', lambda: ({'DATABASE_URL':'unused'}, SimpleNamespace(close=lambda:None)))
    monkeypatch.setattr(worker, 'normalize_database_url', lambda value:value)
    monkeypatch.setattr(worker, 'create_engine', lambda *a, **k: SimpleNamespace(dispose=lambda:None))
    monkeypatch.setattr(worker, 'ObservationStream', lambda *a, **k:None)
    monkeypatch.setattr(worker, 'ModelStore', lambda *a:pytest.fail('second owner reached DB after backend lock was lost'))
    monkeypatch.setattr(worker, 'atomic', lambda *a:pytest.fail('second owner wrote heartbeat'))
    monkeypatch.setattr('sys.argv', ['worker','--day','2026-11-19','--start','15'])
    # No PostgreSQL lock exists here: the process lock alone must exclude owner 2.
    with (tmp_path/'owner.lock').open('w') as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit, match='WORKER_ALREADY_RUNNING'):
            worker.main()


@pytest.mark.parametrize("gate, code, expected", [
    ("closed", None, ["WARMING_UP", "light_context", "WAITING_EXECUTION_FACTS"]),
    ("calendar", "PORTFOLIO_CALENDAR_INCOMPLETE", ["WARMING_UP", "WAITING_MARKET_METADATA"]),
    ("mapping", "PORTFOLIO_OWNER_MAPPING_MISSING", ["WARMING_UP", "light_context", "WAITING_MARKET_METADATA"]),
    ("prefix", "PORTFOLIO_INITIAL_PREFIX_INCOMPLETE",
     ["WARMING_UP", "light_context", "warm_context", "prefix", "WAITING_OBSERVATIONS"]),
    ("lag", "PORTFOLIO_EXECUTION_FACTS_OBSERVATION_MISSING_JM",
     ["WARMING_UP", "light_context", "warm_context", "prefix", "WAITING_OBSERVATIONS"]),
    ("conflict", "PORTFOLIO_OBSERVATION_DUPLICATE",
     ["WARMING_UP", "light_context", "warm_context", "prefix", "BLOCKED"]),
    ("resume", "PORTFOLIO_INITIAL_PREFIX_INCOMPLETE",
     ["WARMING_UP", "light_context", "warm_context", "prefix", "WAITING_OBSERVATIONS",
      "prefix", "initial", "prefix", "register_facts", "created", "registered", "refresh", "consume"]),
])
def test_first_owner_waits_for_input_without_provider_or_run(monkeypatch, tmp_path, gate, code, expected):
    import app.subing_portfolio_worker as worker
    from contextlib import nullcontext
    now = datetime.now(UTC)
    open_at = now + timedelta(hours=1 if gate == "closed" else -1)
    first_open = open_at if gate == "closed" else now - timedelta(hours=1)
    contexts = {
        p: {"first_open": open_at.isoformat(), "sessions": [
            [open_at.isoformat(), (open_at + timedelta(hours=4)).isoformat()],
        ]} for p in EXPANDED_PORTFOLIO_PRODUCTS
    }
    calls = []
    monkeypatch.setattr(worker, 'STATE_ROOT', tmp_path)
    monkeypatch.setattr(worker, 'settings_and_redis', lambda: ({'DATABASE_URL':'unused'}, SimpleNamespace(close=lambda:None)))
    monkeypatch.setattr(worker, 'normalize_database_url', lambda value:value)
    monkeypatch.setattr(worker, 'create_engine', lambda *a, **k:SimpleNamespace(dispose=lambda:None))
    monkeypatch.setattr(worker, 'ObservationStream', lambda *a, **k:None)
    monkeypatch.setattr(worker, 'read_private_settings_content', lambda *a:b'private')
    monkeypatch.setattr(worker, 'runtime_dependency_settings', lambda *a:{'DATABASE_URL':'unused'})
    monkeypatch.setattr(worker, 'completed_stream', lambda *a: None)
    owner = SimpleNamespace(scalar=lambda *a:True)
    engine = SimpleNamespace(connect=lambda:nullcontext(owner), dispose=lambda:None)
    monkeypatch.setattr(worker, 'ModelStore', lambda *a:SimpleNamespace(engine=engine))
    monkeypatch.setattr(worker, 'read_registration', lambda *a:None)
    monkeypatch.setattr(worker, 'recover_registration', lambda *a:None)
    def trading_day(*args):
        if gate == "calendar":
            raise ValueError(code)
        return now.date(), first_open

    def prepare(*args, warmup=True):
        calls.append("warm_context" if warmup else "light_context")
        if gate == "mapping":
            raise ValueError(code)
        return contexts, {}

    def prefix(*args, **kwargs):
        assert gate in {"prefix", "conflict", "resume", "lag"}
        calls.append("prefix")
        if gate == "lag":
            return {(now, p, "1m"): SimpleNamespace(confirmed_at=now) for p in contexts if p != "jm"}
        if gate != "resume" or calls.count("prefix") == 1:
            raise ValueError(code)
        return ({}, "0-0") if kwargs.get("with_cursor") else {
            (now, p, "1m"): SimpleNamespace(confirmed_at=now) for p in contexts
        }

    def heartbeat(path, value):
        if path == worker.ACTIVE_PORTFOLIO:
            assert value == {"run_id": "new-run"}
            calls.append("registered")
            return
        calls.append(value["status"])
        if "code" in value:
            assert value["code"] == code

    monkeypatch.setattr(worker, "trading_day", trading_day)
    monkeypatch.setattr(worker, "prepare_day", prepare)
    monkeypatch.setattr(worker, "preflight_prefix", prefix)
    monkeypatch.setattr(worker, "atomic", heartbeat)
    monkeypatch.setattr(worker, "refresh_facts", lambda *a, **kw: pytest.fail("spent provider attempts without a complete prefix"))
    monkeypatch.setattr(worker.PortfolioJournal, "create", lambda *a, **k: pytest.fail("opened run without all inputs"))
    argv = ["worker", "--start", "15", "--refresh-facts"]
    if gate == "resume":
        def create(*args, **kwargs):
            calls.append("created")
            assert kwargs["products"] == EXPANDED_PORTFOLIO_PRODUCTS
            return SimpleNamespace(day=None, products=EXPANDED_PORTFOLIO_PRODUCTS)

        def write_registration(path, value):
            if path == worker.ACTIVE_PORTFOLIO:
                assert value["run_id"].startswith("subing-portfolio-15-")
                value = {"run_id": "new-run"}
            heartbeat(path, value)

        def consume(*args, **kwargs):
            calls.append("consume")
            assert kwargs["initial"][1] == "0-0"
            raise KeyboardInterrupt

        monkeypatch.setattr(worker, "atomic", write_registration)
        monkeypatch.setattr(worker.time, "sleep", lambda seconds: None)
        monkeypatch.setattr(worker, "registered_facts", lambda *a, **k: calls.append("register_facts"))
        monkeypatch.setattr(worker, "refresh_facts", lambda *a, startup_clock=None: calls.append("initial" if startup_clock else "refresh"))
        monkeypatch.setattr(worker.PortfolioJournal, "create", create)
        monkeypatch.setattr(worker, "consume_day", consume)
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(KeyboardInterrupt):
            worker.main()
        assert calls == expected
        return
    monkeypatch.setattr("sys.argv", [*argv, "--once"])
    if gate == "conflict":
        with pytest.raises(SystemExit, match=code):
            worker.main()
    else:
        worker.main()
    assert calls == expected


def test_day_only_open_holding_keeps_asof_and_pauses_risk_until_real_day_mark():
    day = datetime.now(UTC).date()
    now = datetime.now(UTC)
    old_mark = SimpleNamespace(bar=SimpleNamespace(trading_day=day-timedelta(days=1)))
    def holding():
        return SimpleNamespace(layers={'base':1}, model=SimpleNamespace(pending=None), pending_known_at=None)
    accounts = {'JM2701':holding(), 'LC2701':holding(), 'FLAT2701':SimpleNamespace(layers={})}
    portfolio = SimpleNamespace(accounts=accounts, marks={'JM2701':old_mark, 'LC2701':old_mark}, unproven_marks=set())
    journal = object.__new__(PortfolioJournal)
    journal.portfolio = portfolio
    journal.contexts = {'jm':{'contract':'JM2701'}, 'lc':{'contract':'LC2701'}}
    raw = {'execution_facts':{'captured_at':now.isoformat()}}
    journal.apply_current_knowledge({'jm':raw}, day, now)
    assert portfolio.unproven_marks == {'LC2701'}
    assert portfolio.marks['LC2701'] is old_mark
    portfolio.marks['JM2701'] = SimpleNamespace(bar=SimpleNamespace(trading_day=day))
    journal.apply_current_knowledge({'lc':raw}, day, now)
    assert portfolio.unproven_marks == set()


def test_prefix_gap_counts_only_due_observations(monkeypatch):
    from app import subing_portfolio_worker as worker
    now = datetime.fromisoformat('2026-11-20T02:05:00+00:00')
    hour = now - timedelta(minutes=5)
    contexts = {'jm': dict(contract='JM2701', expected_1m=[
        hour.isoformat(), (hour + timedelta(minutes=1)).isoformat(), now.isoformat()
    ], expected_30m=[hour.isoformat()], expected_60m=[hour.isoformat()])}
    observed = {(hour, 'jm', '30m'): SimpleNamespace(confirmed_at=hour)}
    monkeypatch.setattr(worker, 'read_completed', lambda *args: (observed, '1-0'))
    with pytest.raises(worker.ObservationGap, match='PORTFOLIO_INITIAL_PREFIX_INCOMPLETE') as raised:
        worker.preflight_prefix(None, now.date(), contexts, now)
    assert [(g['contract'], g['frequency'], g['first_missing_at'], g['count']) for g in raised.value.missing] == [
        ('JM2701', '1m', hour.isoformat(), 2), ('JM2701', '60m', hour.isoformat(), 1)
    ]


@pytest.mark.parametrize("case", ["sealed", "committed", "stale", "unrelated", "no_proof", "unbound", "revoked"])
def test_restart_resolves_sealed_predecessor_before_active_restore(monkeypatch, tmp_path, case):
    from contextlib import nullcontext
    from app import subing_portfolio_worker as worker

    old, new = {"run_id": "old16"}, {"run_id": "next15"}
    predecessor = dict(run_id="old16", missing_day="2026-11-27", sequence=776)
    head = new if case in {"committed", "unrelated"} else old
    proof_path = tmp_path / "proof.json"
    owner = SimpleNamespace(scalar=lambda *a: True)
    engine = SimpleNamespace(connect=lambda: nullcontext(owner), dispose=lambda: None)
    existing = predecessor if case == "committed" else {}
    store = SimpleNamespace(engine=engine, load=lambda key: ({"identity": {"predecessor": existing}}, []))
    monkeypatch.setattr(worker, "STATE_ROOT", tmp_path)
    monkeypatch.setattr(worker, "settings_and_redis", lambda: ({"DATABASE_URL": "test"}, SimpleNamespace(close=lambda: None)))
    monkeypatch.setattr(worker, "normalize_database_url", lambda x: x)
    monkeypatch.setattr(worker, "create_engine", lambda *a, **k: engine)
    monkeypatch.setattr(worker, "ModelStore", lambda *a: store)
    monkeypatch.setattr(worker, "read_private_settings_content", lambda path: b"private")
    def registration(path):
        if path == proof_path:
            return None if case == "revoked" and "missing" in calls else predecessor
        return None if case in {"unbound", "revoked"} else old
    monkeypatch.setattr(worker, "read_registration", registration)
    monkeypatch.setattr(worker, "recover_registration", lambda *a: head)
    monkeypatch.setattr(worker, "completed_stream", lambda *a: object())
    calls = []
    def validate(*args):
        calls.append("proof")
        if case == "stale":
            raise ValueError("PORTFOLIO_RESTART_PROOF_STALE")
        return predecessor
    def restore(store, key, *, active):
        assert active
        calls.append(key)
        if key == "old16":
            raise ValueError("PORTFOLIO_SCOPE_HANDOFF_PENDING")
        return SimpleNamespace(day=None)
    monkeypatch.setattr(worker, "validate_predecessor", validate)
    monkeypatch.setattr(worker, "require_missing_prefix", lambda *a: calls.append("missing"))
    monkeypatch.setattr(worker, "retire_binding", lambda *a: calls.append("retired"))
    monkeypatch.setattr(worker.PortfolioJournal, "restore", restore)
    monkeypatch.setattr(worker.PortfolioJournal, "create", lambda *a, **k: pytest.fail("duplicate cash"))
    monkeypatch.setattr(worker, "atomic", lambda path, value: calls.append(
        value["run_id"] + "-bound" if path == worker.ACTIVE_PORTFOLIO else value["status"]))
    now = datetime.now(UTC)
    monkeypatch.setattr(worker, "trading_day", lambda *a: (now.date(), now + timedelta(hours=3)))
    monkeypatch.setattr(worker, "prepare_day", lambda *a, **k: (
        {"jm": {"first_open": (now + timedelta(hours=3)).isoformat()}}, {}))
    argv = ["worker", "--start", "15", "--once"]
    if case != "no_proof":
        argv.extend(["--restart-from-proof", str(proof_path)])
    monkeypatch.setattr("sys.argv", argv)
    if case == "revoked":
        monkeypatch.setattr(worker, "prepare_day", lambda *a, **k: (
            {"jm": {"first_open": (now - timedelta(hours=1)).isoformat()}}, {}))
        monkeypatch.setattr(worker, "preflight_prefix", lambda *a, **k: ({}, "0-0"))
        monkeypatch.setattr(worker, "registered_facts", lambda *a, **k: {})
    if case in {"stale", "unrelated", "no_proof", "revoked"}:
        with pytest.raises(SystemExit, match="SCOPE_HANDOFF_PENDING" if case == "no_proof" else "PROOF_STALE"):
            worker.main()
        assert "next15-bound" not in calls
    else:
        worker.main()
        if case == "unbound":
            assert calls == ["WARMING_UP", "proof", "missing", "WAITING_EXECUTION_FACTS"]
            return
        assert calls == (["WARMING_UP", "proof", "missing", "retired", "WAITING_EXECUTION_FACTS"] if case == "sealed"
                         else ["WARMING_UP", "proof", "next15", "next15-bound", "SESSION_CLOSED"])


def test_paper_uses_formal_stream_and_checks_collector_identity(monkeypatch, tmp_path):
    from app import subing_portfolio_worker as worker
    from app.market_data import market_foundation_scope as scope
    import redis
    formal = b"# guiyi-market-source: rqdata_minute"
    project = {"DATABASE_URL": "postgresql://localhost/test", "GUIYI_CANONICAL_DATA_ROOT": str(tmp_path),
               "REDIS_URL": "redis://localhost/0"}
    minute = dict(project, REDIS_URL="redis://localhost/1")
    monkeypatch.setattr(worker, "read_private_settings_content",
                        lambda path: formal if path.name == "market-minute.env" else b"project")
    monkeypatch.setattr(worker, "runtime_dependency_settings", lambda raw: minute if raw == formal else project)
    calls = []
    monkeypatch.setattr(redis.Redis, "from_url", lambda url, **kw: calls.append(url) or object())
    monkeypatch.setattr(scope, "require_formal_minute_binding", lambda *a: calls.append("binding"))
    settings, client = worker.settings_and_redis()
    stream = worker.completed_stream(settings, client, worker.normalize_database_url(settings["DATABASE_URL"]))
    assert isinstance(stream.redis, scope.FormalMarketReadRedis)
    assert calls == [minute["REDIS_URL"], "binding"]
    for key in ("GUIYI_CANONICAL_DATA_ROOT", "DATABASE_URL"):
        with monkeypatch.context() as patch:
            patch.setitem(project, key, project[key] + "/other")
            with pytest.raises(ValueError, match="FORMAL_MARKET_SETTINGS_UNPROVEN"):
                worker.settings_and_redis()
    monkeypatch.setattr(worker, "read_private_settings_content", lambda path: b"project")
    with pytest.raises(ValueError, match="FORMAL_MARKET_SETTINGS_UNPROVEN"):
        worker.settings_and_redis()
    assert len(calls) == 2


def test_retire_only_matching_pointer_and_keep_immutable_proof(monkeypatch, tmp_path):
    from app import subing_portfolio_worker as worker
    active, path = tmp_path / "active.json", tmp_path / "proof.json"
    monkeypatch.setattr(worker, "ACTIVE_PORTFOLIO", active)
    old = {"run_id": "old"}
    proof = dict(old, sequence=776)
    worker.atomic(active, old)
    worker.atomic(path, proof)
    with pytest.raises(ValueError, match="PROOF_STALE"):
        worker.retire_binding(old, path, dict(proof, sequence=775))
    assert worker.read_registration(active) == old
    worker.retire_binding(old, path, proof)
    assert not active.exists() and worker.read_registration(path) == proof


def _failed_capture(out, *, complete=True):
    out.mkdir()
    calls = [dict(sequence=1, method='init', status='STARTED')]
    if complete:
        calls.append(dict(sequence=1, method='init', status='COMPLETED'))
    (out / 'journal.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in calls))
    return SimpleNamespace(returncode=2, stdout=b"known failure")


@pytest.mark.parametrize("delay", [0, 29])
def test_first_portfolio_uses_three_real_attempts_even_after_delayed_readiness(tmp_path, monkeypatch, delay):
    import app.subing_portfolio_supervision as service

    opening = datetime(2026, 12, 21, 1, tzinfo=UTC)
    ready = opening + timedelta(minutes=1 + delay)
    day = ready.date()
    contexts = {}
    for p in EXPANDED_PORTFOLIO_PRODUCTS:
        start = opening if p in {"ec", "cj", "lc", "ur"} else opening - timedelta(hours=60)
        end = opening + timedelta(hours=6)
        contexts[p] = dict(contract=p.upper() + "2701", first_open=start.isoformat(), day_end=end.isoformat(),
                           sessions=[[opening.isoformat(), end.isoformat()]])
    calls = []

    def capture(args, **kwargs):
        out = Path(args[args.index("--out") + 1])
        intent = json.loads((out.parent / "intent.json").read_bytes())
        assert intent["max_calls"] == 6
        calls.append((intent["product"], intent["slot"]))
        return _failed_capture(out)

    monkeypatch.setattr(service.subprocess, "run", capture)
    for seconds, count in [(0, 1), (239, 1), (240, 2), (1139, 2), (1140, 3), (3600, 3)]:
        refresh_facts(tmp_path, day, contexts, ready, startup_clock=lambda: ready + timedelta(seconds=seconds))
        for p in contexts:
            assert [slot for product, slot in calls if product == p] == list(range(count))
    assert len(calls) == 45


def test_startup_restart_recovers_success_and_never_replays_unknown_or_skips_slots(tmp_path, monkeypatch):
    import app.subing_portfolio_supervision as service

    now = datetime(2026, 12, 21, 1, 1, tzinfo=UTC)
    day = now.date()
    contexts = {p: dict(contract=p.upper()+"2701", sessions=[[
        (now-timedelta(minutes=1)).isoformat(), (now+timedelta(hours=2)).isoformat()
    ]]) for p in ("jm", "lc", "ec")}
    targets = {p: tmp_path / "attempts" / f"{day}-{p}-0" for p in contexts}
    for p, target in targets.items():
        target.mkdir(parents=True)
        (target / "intent.json").write_text(json.dumps(dict(day=str(day), product=p, slot=0,
            contract=contexts[p]["contract"], max_calls=6, attempted_at=now.isoformat())))
    # JM outcome unknown. LC completed but crashed before index registration. EC failed.
    asset = targets["lc"] / "capture" / "lc.json"
    asset.parent.mkdir()
    asset.write_text(json.dumps(dict(contracts={"LC2701": dict(start=str(day))})))
    _failed_capture(targets["jm"] / "capture", complete=False)
    (targets["jm"] / "result.json").write_text('{"returncode":2}')
    _failed_capture(targets["ec"] / "capture")
    (targets["ec"] / "result.json").write_text('{"returncode":2}')
    calls = []

    def capture(args, **kwargs):
        calls.append(args[args.index("--contract")+1])
        return _failed_capture(Path(args[args.index("--out") + 1]))

    monkeypatch.setattr(service.subprocess, "run", capture)
    for minutes in (30, 30, 44, 120):
        refresh_facts(tmp_path, day, contexts, now, startup_clock=lambda: now + timedelta(minutes=minutes))
    assert calls == ["EC2701"]
    assert (tmp_path / "attempts" / f"{day}-ec-1").exists()
    assert not (tmp_path / "attempts" / f"{day}-ec-2").exists()
    assert service.facts_for(tmp_path / "lc.json", day)["contracts"]["LC2701"]["start"] == str(day)


def test_startup_serial_capture_uses_actual_time_and_stops_at_session_break(tmp_path, monkeypatch):
    import app.subing_portfolio_supervision as service

    now = datetime(2026, 12, 21, 2, 10, tzinfo=UTC)
    day = now.date()
    session = [[(now - timedelta(hours=1)).isoformat(), (now + timedelta(minutes=5)).isoformat()]]
    contexts = {p: dict(contract=p.upper()+"2701", sessions=session) for p in ("jm", "lc", "ec")}
    clock = iter(now + timedelta(minutes=i) for i in (0, 3, 5))

    def capture(args, **kwargs):
        return _failed_capture(Path(args[args.index("--out") + 1]))

    monkeypatch.setattr(service.subprocess, "run", capture)
    refresh_facts(tmp_path, day, contexts, now, startup_clock=lambda: next(clock))
    intents = list((tmp_path / "attempts").glob("*/intent.json"))
    assert sorted(json.loads(p.read_bytes())["attempted_at"] for p in intents) == [
        now.isoformat(), (now + timedelta(minutes=3)).isoformat()]


def test_startup_timeout_preserves_intent_without_blocking_other_captures(tmp_path, monkeypatch):
    import app.subing_portfolio_supervision as service

    now = datetime(2026, 12, 21, 1, 1, tzinfo=UTC)
    end = now + timedelta(hours=1)
    contexts = {p: dict(contract=p.upper()+"2701", sessions=[[now.isoformat(), end.isoformat()]])
                for p in ("jm", "lc")}
    calls = []

    def capture(args, **kwargs):
        calls.append(args[args.index("--contract")+1])
        raise service.subprocess.TimeoutExpired(args, 180)

    monkeypatch.setattr(service.subprocess, "run", capture)
    for delta in (0, 25):
        refresh_facts(tmp_path, now.date(), contexts, now, startup_clock=lambda: now + timedelta(minutes=delta))
    assert sorted(calls) == ["JM2701", "LC2701"]
    assert len(list((tmp_path / "attempts").glob("*/intent.json"))) == 2
