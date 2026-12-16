"""Recovery boundaries using the production supervisor, reducer and durable journal."""

from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Event
from types import SimpleNamespace

import pytest

from app.simulation_center.readback import ReadbackError, SECTIONS
from simnow_recovery import Recovery
from subing_simnow import Ledger, Pilot, PilotError, InstrumentVolume, HTDY, SUBING
import subing_simnow_host as host


def make_recovery(ledger, contract="JM2701"):
    pilot = Pilot(ledger, {"contract": "JM2701"})
    market = SimpleNamespace(contract=contract, day=datetime.now(UTC).date())
    updates = []
    projection = SimpleNamespace(status=lambda phase, detail: updates.append((phase, detail)))
    recovery = Recovery(pilot, market, projection, Event(), None, False)
    recovery.wait = lambda phase, delay: updates.append(("wait", delay))
    return recovery, updates


def fake_factory(history):
    def create(generation):
        history.append(("open", generation))
        gateway = SimpleNamespace(td_api=SimpleNamespace(login_status=False))
        cabinet = host.Cabinet(gateway, Queue(), Event(), Event(), None, None, None)
        cabinet.generation = generation
        return SimpleNamespace(close=lambda: history.append(("close", generation))), cabinet
    return create


@pytest.mark.parametrize("section", SECTIONS)
def test_missing_last_discards_whole_round_and_preserves_diagnostic(monkeypatch, tmp_path, section):
    with Ledger(tmp_path / "book") as ledger:
        recovery, updates = make_recovery(ledger)
        _, cabinet = fake_factory([])(1)
        cabinet.state.login(1, "20261215")
        monkeypatch.setattr(host, "QUERY_INTERVAL", 0)
        monkeypatch.setattr(host, "QUERY_TIMEOUT", .02)
        def query(name, state):
            request = SECTIONS.index(name) + 1
            state.request(name, request)
            for req, last in [(request - 1, True), (request, name != section)]:
                cabinet.messages.put(("reply", name, req, {}, 0, last, 0, datetime.now(UTC)))
        cabinet.gateway.query = query
        with pytest.raises(PilotError, match="NATIVE_QUERY_TIMEOUT") as caught:
            cabinet.sample()
        recovery.failed(cabinet, str(caught.value))
        recovery.transition("QUERY_RETRY")
        detail = updates[-1][1]
        assert detail["section"] == section and detail["request_id"] == SECTIONS.index(section) + 1
        assert detail["missing_sections"][0] == section and detail["elapsed_ms"] >= 20
        assert list(ledger.samples()) == []


def test_retries_then_manual_hold_survives_restart(tmp_path):
    book = tmp_path / "book"
    history = []
    def timeout(cabinet):
        raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")
    with Ledger(book) as ledger:
        recovery, updates = make_recovery(ledger)
        with pytest.raises(PilotError, match="QUERY_TIMEOUT"):
            recovery.run(fake_factory(history), timeout)
        assert [delay for kind, delay in updates if kind == "wait"] == [3, 10, 15, 60, 180, None]
        assert history == [(op, g) for g in range(1, 5) for op in ("open", "close")]
        hold = recovery.pilot.recovery["hold"]
    with Ledger(book) as ledger:
        recovery, _ = make_recovery(ledger)
        with pytest.raises(PilotError, match="MANUAL_REQUIRED"):
            recovery.run(fake_factory(history), timeout)
        assert len(history) == 8
        recovery.run(fake_factory(history), lambda cabinet: recovery.ready(datetime.now(UTC)), hold)
        assert history[-2:] == [("open", 5), ("close", 5)]
        assert not recovery.pilot.recovery["hold"]
        assert recovery.pilot.recovery["failure"]["recovered_at"]


def test_disconnect_during_query_backoff_and_late_callbacks(tmp_path):
    with Ledger(tmp_path / "book") as ledger:
        recovery, updates = make_recovery(ledger)
        history, attempts = [], []
        def session(cabinet):
            attempts.append(cabinet)
            if len(attempts) == 1:
                raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")
            if len(attempts) == 2:
                cabinet.messages.put(("disconnected", 1))
                raise ReadbackError("NOT_LOGGED_IN")
            assert cabinet.messages.empty()
            recovery.ready(datetime.now(UTC))
        recovery.run(fake_factory(history), session)
        assert [delay for kind, delay in updates if kind == "wait"] == [3, 15]
        assert attempts[0] is attempts[1] and attempts[1] is not attempts[2]
        assert recovery.connections == recovery.queries == 0


def test_auth_not_ready_retries_but_credentials_and_rollover_stop(tmp_path):
    with Ledger(tmp_path / "book") as ledger:
        recovery, updates = make_recovery(ledger)
        def login(cabinet):
            cabinet.messages.put(("login_failed", "NATIVE_AUTH_REJECTED", 7 if cabinet.generation == 1 else 63))
            cabinet.receive(0)
        with pytest.raises(PilotError, match="AUTH_REJECTED"):
            recovery.run(fake_factory([]), login)
        assert [delay for kind, delay in updates if kind == "wait"] == [15, None]
        assert recovery.failure["native_code"] == 63
    with Ledger(tmp_path / "other") as ledger:
        recovery, _ = make_recovery(ledger, "JM2705")
        with pytest.raises(PilotError, match="CONTRACT_CHANGED"):
            recovery.run(lambda _: pytest.fail("opened new contract"), login)
        assert recovery.pilot.recovery["hold"]


def test_pair_restarts_on_change_and_claim_deadline_is_absolute(tmp_path):
    with Ledger(tmp_path / "book") as ledger:
        recovery, _ = make_recovery(ledger)
        _, cabinet = fake_factory([])(1)
        cabinet.recovery = recovery
        rows = dict(account={}, positions=[], orders=[], fills=[])
        pairs = iter([(rows, n) for n in (0, 1, 1, 1)])
        cabinet.sample = lambda: next(pairs)
        cabinet.gateway.check_fence = lambda fence: None
        assert cabinet.stable_sample() == (rows, rows)
        recovery.pilot.claim = {"claimed_at": (datetime.now(UTC) - timedelta(seconds=36)).isoformat()}
        with pytest.raises(PilotError, match="UNKNOWN_ORDER"):
            recovery.check_claim()


def test_outage_keeps_technical_state_without_backfilling_entry(tmp_path):
    from app.subing_model.account import encode_execution
    from tests.unit.subing_one_lot.test_policy import fixture
    items, tech, schedule, structures = fixture([100, 101, 102], {0: {"near_zero_golden": True}})
    first = items[0].bar
    at = first.bar_end
    day = str(first.trading_day)
    identity = dict(day=day, contract=first.physical_contract, run_id="pilot", balance="100000")
    body = dict(execution=encode_execution(items[0]), technical=tech[at],
                structure=structures[at.isoformat()], schedule=schedule[day],
                htdy=dict(contract=first.physical_contract, bar_end=at.isoformat(),
                          directions=["buy"], previous_bar_end=None, input_hash="a" * 64, source_id="one",
                          observed_at=(at + timedelta(seconds=1)).isoformat()))
    with Ledger(tmp_path / "book") as ledger:
        pilot = Pilot(ledger, identity)
        pilot.start(dict(trading_day=day, observed_at=(at - timedelta(minutes=1)).isoformat(),
                         account=dict(equity="100000", available="100000", margin="0",
                                      frozen_margin="0", frozen_fee="0"), positions=[], orders=[], fills=[]))
        pilot.bind_volume(day, InstrumentVolume(1, 10))
        market = SimpleNamespace(day=first.trading_day, poll=lambda *args, **kwargs: [body])
        recovery = Recovery(pilot, market, SimpleNamespace(status=lambda *args: None), Event(), None, False)
        recovery.observe()
        assert pilot.evaluations[HTDY]["actions"] == ["buy"]
        assert not pilot.evaluations[SUBING]["reconciled"]
        assert pilot.latest["technical"]["day_loss"] is None
        recovery.ready(at)
        replayed = Pilot(ledger, identity)
        assert replayed.evaluations == pilot.evaluations
        assert replayed.prepare({}, at + timedelta(seconds=2)) is None
        assert not replayed.known_orders


def test_prior_position_defers_new_day_until_account_is_known(tmp_path):
    with Ledger(tmp_path / "book") as ledger:
        pilot = Pilot(ledger, {"contract": "JM2701"})
        pilot.activation_after = datetime.now(UTC) - timedelta(hours=12)
        pilot.position_owner = HTDY
        pilot.position_quantity = 1
        now = datetime.now(UTC)
        body = {"technical": {"at": now.isoformat(), "trading_day": str(now.date()), "event_id": "next"}}
        market = SimpleNamespace(day=now.date(), poll=lambda *a, **kw: [body])
        recovery = Recovery(pilot, market, None, Event(), None, False)
        assert recovery.after == pilot.activation_after
        recovery.observe()
        assert list(pilot.deferred) == ["next"]
        with pytest.raises(PilotError, match="PREVIOUS_DAY_UNRESOLVED"):
            pilot.resume_execution(now)


def test_reconnect_rechecks_rank_one_and_session(monkeypatch):
    import subing_simnow_market as market
    instance = object.__new__(market.MarketDay)
    instance.root, instance.sql, instance.day = ".", None, datetime.now(UTC).date()
    instance.contract = "JM2701"
    instance.context = {"contract": "JM2701", "sessions": []}
    current = {"jm": dict(instance.context)}
    monkeypatch.setattr(market, "prepare_day", lambda *a, **kw: (current, {}))
    instance.verify_session()
    current["jm"]["sessions"] = ["changed"]
    with pytest.raises(PilotError, match="SESSION_CHANGED"):
        instance.verify_session()
    current["jm"]["contract"] = "JM2705"
    with pytest.raises(PilotError, match="CONTRACT_CHANGED"):
        instance.verify_session()


@pytest.mark.parametrize("code,reason,delay", [
    (-1, "SUBING_SIMNOW_CABINET_DISCONNECTED", 15),
    (-2, "NATIVE_QUERY_BACKLOG", 3),
    (-3, "NATIVE_QUERY_RATE_LIMIT", 3),
    (99, "NATIVE_QUERY_REJECTED", None),
])
def test_only_documented_query_return_codes_recover(tmp_path, code, reason, delay):
    with Ledger(tmp_path / "book") as ledger:
        recovery, updates = make_recovery(ledger)
        def session(cabinet):
            if len(updates) > 1:
                return
            cabinet.state.login(1, "20261215")
            def query(section, state):
                state.request(section, 4)
                cabinet.gateway.query_code = code
                raise ReadbackError("NATIVE_QUERY_REJECTED")
            cabinet.gateway.query = query
            cabinet.sample()
        if delay is None:
            with pytest.raises(PilotError, match=reason):
                recovery.run(fake_factory([]), session)
        else:
            recovery.run(fake_factory([]), session)
        assert [v for k, v in updates if k == "wait"] == [delay]
        detail = updates[1][1]
        assert (detail["reason"], detail["section"], detail["native_code"]) == (reason, "account", code)
        assert not list(ledger.samples())


def test_timeout_then_busy_and_rate_limit_share_one_budget(tmp_path):
    with Ledger(tmp_path / "book") as ledger:
        recovery, updates = make_recovery(ledger)
        errors = iter(["SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT", "NATIVE_QUERY_BACKLOG"]
                      + ["NATIVE_QUERY_RATE_LIMIT"] * 4)
        def session(cabinet):
            raise PilotError(next(errors))
        with pytest.raises(PilotError, match="RATE_LIMIT"):
            recovery.run(fake_factory([]), session)
        assert [v for k, v in updates if k == "wait"] == [3, 10, 15, 60, 180, None]
        assert recovery.pilot.recovery["hold"]


def test_slow_account_query_keeps_one_request_and_bounds_the_whole_round(monkeypatch):
    _, cabinet = fake_factory([])(1)
    cabinet.config = SimpleNamespace(user="fixture")
    cabinet.pilot = object()
    cabinet.state.login(1, "20261215")
    cabinet.gateway.check_fence = lambda fence: None
    cabinet.query_after = 0
    now, calls, log = [0.0], [], []
    monkeypatch.setattr(host, "monotonic", lambda: now[0])
    monkeypatch.setattr(host, "diagnostic", lambda kind, **kw: log.append((kind, kw["section"])))
    monkeypatch.setattr(cabinet.state, "complete", lambda *args: {"account": {}})

    def query(section, state):
        calls.append(section)
        state.request(section, len(calls))

    delays = {"account": 12, "positions": 1}
    cabinet.gateway.query = query

    def receive(timeout):
        now[0] += timeout
        if cabinet.state.pending:
            section, req = cabinet.state.pending
            if now[0] - cabinet.sent_at >= delays.get(section, 0):
                data = dict(FrozenMargin=0, FrozenCommission=0, PreBalance=1) if section == "account" else {}
                return "reply", section, req, data, 0, True, 1, datetime.now(UTC)
        return ()

    cabinet.receive = receive
    cabinet.sample()
    assert calls == list(SECTIONS) and log == [("SLOW_QUERY", "account")]
    delays["positions"] = 15
    start = now[0]
    with pytest.raises(PilotError, match="QUERY_TIMEOUT"):
        cabinet.sample()
    assert now[0] - start == pytest.approx(25)
    assert cabinet.outstanding == ("positions", 6)


def test_unfinished_native_request_blocks_resubmission(monkeypatch):
    _, cabinet = fake_factory([])(1)
    cabinet.state.login(1, "20261215")
    monkeypatch.setattr(host, "SLOW_QUERY_LIMIT", 0.01)
    cabinet.pilot = object()
    calls = []

    def query(section, state):
        calls.append(section)
        state.request(section, len(calls))

    cabinet.gateway.query = query
    with pytest.raises(PilotError, match="QUERY_TIMEOUT"):
        cabinet.sample()
    for section, req, last in [("positions", 1, True), ("account", 0, True), ("account", 1, False)]:
        cabinet.messages.put(("reply", section, req, {}, 0, last, 0, datetime.now(UTC)))
    with pytest.raises(PilotError, match="QUERY_TIMEOUT"):
        cabinet.sample()
    assert calls == ["account"]
    cabinet.messages.put(("reply", "account", 1, {"late": True}, 0, True, 0, datetime.now(UTC)))
    with pytest.raises(PilotError, match="QUERY_TIMEOUT"):
        cabinet.sample()
    assert calls == ["account", "account"]
    assert cabinet.state.rows == {"account": []} and cabinet.outstanding == ("account", 2)
