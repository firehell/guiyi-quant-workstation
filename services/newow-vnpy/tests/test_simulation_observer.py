from datetime import UTC, datetime
from queue import Queue
from threading import Event
from types import SimpleNamespace

import pytest

import simulation_observer as observer
from simulation_observer import build_gateway, claim_workdir
from app.simulation_center.readback import ReadbackError, SECTIONS


def test_isolated_veighna_read_only_assembly(tmp_path):
    messages = Queue()
    workdir = tmp_path.resolve()
    workdir.chmod(0o700)
    with claim_workdir(workdir, "isolated-a"):
        engine, gateway = build_gateway(messages, Event())
        td = gateway.td_api
        try:
            td.brokerid = "9999"
            td.userid = "fixture-account"
            td.front_open = True
            td.reqid = 1
            settlement_calls = []
            td.reqSettlementInfoConfirm = lambda *args: settlement_calls.append(args)
            td.onRspUserLogin({"TradingDay": "20261130", "BrokerID": td.brokerid, "UserID": td.userid}, {}, 1, True)
            assert messages.get(timeout=2) == ("login", "20261130")
            assert settlement_calls == []
            assert not gateway.md_api.connect_status
            td.onRspQryOrder({}, {}, 2, True)
            assert messages.get(timeout=2)[:6] == ("reply", "orders", 2, {}, 0, True)
            td.onRspError({"ErrorID": 17, "ErrorMsg": "private fixture payload"}, 3, True)
            assert messages.get(timeout=2) == ("response_error", 3, 17, True)
            td.onRtnTrade({"InvestorID": td.userid})
            assert messages.get(timeout=2) == ("changed",)
            with pytest.raises(ReadbackError, match="NATIVE_FENCE_CHANGED"):
                gateway.publish(None, ({},), 1)
            for method in (gateway.send_order, gateway.cancel_order, td.send_order, td.cancel_order):
                with pytest.raises(ReadbackError, match="OBSERVER_READ_ONLY"):
                    method(None)
        finally:
            engine.close()


def test_one_shot_authentication_ignores_duplicate_and_stale_callbacks(tmp_path):
    messages = Queue()
    workdir = tmp_path.resolve()
    workdir.chmod(0o700)
    with claim_workdir(workdir, "isolated-a"):
        engine, gateway = build_gateway(messages, Event(), single_connection=True)
        td = gateway.td_api
        try:
            commands = []
            td.auth_code = "fixture-auth"
            td.brokerid, td.userid, td.appid = "9999", "fixture-account", "fixture-app"
            td.authenticate = lambda: commands.append("auth")
            td.login = lambda: commands.append("login")
            td.reqid = 1
            response = {"BrokerID": td.brokerid, "UserID": td.userid, "AppID": td.appid}
            td.onFrontConnected()
            td.onRspAuthenticate(response, {}, 2, True)
            td.onRspAuthenticate(response, {}, 1, False)
            td.onRspAuthenticate(response, {}, 1, True)
            td.onRspAuthenticate(response, {}, 1, True)
            td.onFrontDisconnected(4097)
            td.onFrontConnected()
            td.onRspAuthenticate(response, {}, 1, True)
            assert commands == ["auth", "login"]
        finally:
            engine.close()


def test_not_inited_requires_a_current_final_auth_callback(tmp_path):
    messages = Queue()
    workdir = tmp_path.resolve()
    workdir.chmod(0o700)
    with claim_workdir(workdir, "isolated-a"):
        engine, gateway = build_gateway(messages, Event())
        td = gateway.td_api
        try:
            td.front_open, td.reqid = True, 4
            error = {"ErrorID": 7}
            td.onRspAuthenticate({}, error, 3, True)
            td.onRspAuthenticate({}, error, 4, False)
            assert not td.auth_resolved
            td.onRspAuthenticate({}, error, 4, True)
            td.onRspAuthenticate({}, error, 4, True)
            assert td.auth_failed
            assert messages.get(timeout=2) == ("login_failed", "NATIVE_AUTH_REJECTED", 7)
            assert gateway.fence == 1
        finally:
            engine.close()


def test_account_process_owns_native_workdir(tmp_path):
    workdir = tmp_path.resolve()
    workdir.chmod(0o700)
    with claim_workdir(workdir, "isolated-a"):
        with pytest.raises(OSError):
            with claim_workdir(workdir, "isolated-a"):
                pytest.fail("duplicate runtime")
    with pytest.raises(ReadbackError, match="WORKDIR_ACCOUNT_CONFLICT"):
        with claim_workdir(workdir, "isolated-b"):
            pytest.fail("different account cannot reuse the directory")


class ObserverStop:
    def __init__(self, *, stop_on_wait=False):
        self.stopped = False
        self.delays = []
        self.stop_on_wait = stop_on_wait

    def is_set(self):
        return self.stopped

    def wait(self, delay):
        self.delays.append(delay)
        self.stopped |= self.stop_on_wait
        return self.stopped


class ObserverWriter:
    def __init__(self):
        self.snapshots = []
        self.states = []
        self.failures = []

    def status(self, value):
        self.states.append(value)

    def failed_readback(self, value):
        self.failures.append(value)


def test_not_inited_recovery_keeps_last_readback_and_resets_backoff(monkeypatch, capsys):
    writer, stop = ObserverWriter(), ObserverStop()
    lifetimes, queried = [], []
    reject = ("login_failed", "NATIVE_AUTH_REJECTED", 7)
    day = "20261210"
    account = {"AccountID": "INV", "BrokerID": "9999", "TradingDay": day, "CurrencyID": "CNY",
               "Balance": 100, "Available": 100, "CurrMargin": 0, "Deposit": 0, "Withdraw": 0}
    events = iter([("login", day), reject, reject, reject, ("login", day), ("login", day)])

    def build(messages, overflow, **kwargs):
        if lifetimes:
            assert lifetimes[-1] == "close"
        start = next(events)
        queries = []
        queried.append(queries)

        def connect(config):
            lifetimes.append("connect")
            messages.put_nowait(start)

        def close():
            lifetimes.append("close")
            messages.put_nowait(("login_failed", "NATIVE_LOGIN_REJECTED", 3))

        def query(section, state):
            queries.append(section)
            request_id = len(queries)
            state.request(section, request_id)
            facts = account if section == "account" else {}
            messages.put_nowait(("reply", section, request_id, facts, 0, True, 1, datetime.now(UTC)))

        def publish(target, snapshots, fence):
            target.snapshots.extend(snapshots)
            if len(target.snapshots) == 1:
                messages.put_nowait(("disconnected", 4097))
                messages.put_nowait(reject)
            elif len(target.snapshots) == 2:
                messages.put_nowait(reject)
            else:
                stop.stopped = True
            return True

        return SimpleNamespace(close=close), SimpleNamespace(connect=connect, query=query, publish=publish)

    monkeypatch.setattr(observer, "build_gateway", build)
    monkeypatch.setattr(observer, "QUERY_INTERVAL", 0)
    observer.observe(SimpleNamespace(user="INV"), writer, stop)

    assert stop.delays == [60, 300, 900, 900, 60]
    assert lifetimes == ["connect", "close"] * 6
    assert queried == [list(SECTIONS), [], [], [], list(SECTIONS), list(SECTIONS)]
    assert [snapshot["generation"] for snapshot in writer.snapshots] == [1, 2, 3]
    assert [failure["reason"] for failure in writer.failures] == ["NATIVE_AUTH_NOT_READY"] * 5
    assert all(failure["missing_sections"] == list(SECTIONS) for failure in writer.failures)
    assert writer.states == ["RECONCILING", "DISCONNECTED", "RECONCILING", "RECONCILING", "STOPPED"]
    assert "delay_seconds=900" in capsys.readouterr().err


@pytest.mark.parametrize("verify,stage,code,stop_on_wait,expected_reason", [
    (False, "NATIVE_AUTH_REJECTED", 7, True, "NATIVE_AUTH_NOT_READY"),
    (False, "NATIVE_AUTH_REJECTED", 0, False, "NATIVE_AUTH_REJECTED"),
    (False, "NATIVE_AUTH_REJECTED", 3, False, "NATIVE_AUTH_REJECTED"),
    (False, "NATIVE_LOGIN_REJECTED", 7, False, "NATIVE_LOGIN_REJECTED"),
    (True, "NATIVE_AUTH_REJECTED", 7, False, None),
])
def test_observer_retry_scope_and_shutdown(monkeypatch, verify, stage, code, stop_on_wait, expected_reason):
    writer, stop = ObserverWriter(), ObserverStop(stop_on_wait=stop_on_wait)
    closed = []

    def build(messages, overflow, *, single_connection):
        assert not closed
        assert single_connection is verify
        return SimpleNamespace(close=lambda: closed.append(True)), SimpleNamespace(
            connect=lambda config: messages.put_nowait(("login_failed", stage, code)))

    monkeypatch.setattr(observer, "build_gateway", build)
    if stop_on_wait:
        observer.observe(SimpleNamespace(), writer, stop, verify=verify)
        assert writer.states == ["STOPPED"]
        assert stop.delays == [60]
    else:
        with pytest.raises(ReadbackError, match=f"{stage} code={code}"):
            observer.observe(SimpleNamespace(), writer, stop, verify=verify)
        assert writer.states == ["OBSERVER_FAILED"]
        assert stop.delays == []
    assert closed == [True]
    assert writer.snapshots == []
    assert [failure["reason"] for failure in writer.failures] == ([expected_reason] if expected_reason else [])
