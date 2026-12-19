"""Only a new, service-marked flat JM interruption can own a future morning."""
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

import simnow_continuous as supervisor
import subing_simnow_host as host
from subing_simnow import AUTO_MORNING, Ledger, MARKET_DELAYS


FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)
DUE = datetime(2026, 12, 21, 0, 45, tzinfo=UTC)
NEXT = datetime(2026, 12, 18, 13, tzinfo=UTC)
CODE = "c" * 64
KEY = "a" * 64


def policy(workdir, *, after=1, original=b""):
    data = dict(schema=AUTO_MORNING, account_key=KEY, run_id="shared", code=CODE,
                after=after, pending_sha256=sha256(original).hexdigest())
    supervisor.save_once(workdir / "morning-policy.json", json.dumps(data))
    return data


def interrupt(workdir, *, reason="SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION", marked=True):
    book = workdir / "jm-shared-simnow.sqlite3"
    with Ledger(book, account_key=KEY) as ledger:
        ledger.append("baseline", dict(identity=dict(code=CODE, account_key=KEY, run_id="shared", balance="100")))
        ledger.append("observe", dict(technical=dict(trading_day=str(FRIDAY)),
                                      schedule=dict(next_open=NEXT.isoformat())))
        event = dict(phase="MANUAL_REQUIRED", hold="private", generation=1, failure=dict(
            reason=reason, generation=1, trading_day="20261218"))
        if marked:
            event["morning_policy"] = AUTO_MORNING
        ledger.append("connection", event)
    return book


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "execution_code", lambda: CODE)
    def check(previous, first):
        assert previous == FRIDAY and first == NEXT
        return MONDAY
    monkeypatch.setattr(supervisor, "following_day", check)
    return tmp_path.resolve()


@pytest.mark.parametrize("reason", sorted(MARKET_DELAYS))
def test_weekend_registration_restart_and_exclusive_claim(work, reason):
    policy(work)
    book = interrupt(work, reason=reason)
    before = sha256(book.read_bytes()).hexdigest()
    request, due = supervisor.scheduled_request(work, NEXT)
    assert due == DUE
    assert request == dict(day=str(MONDAY), code=CODE, book=before, incident=3, policy=AUTO_MORNING)
    assert supervisor.scheduled_request(work, DUE - timedelta(seconds=1)) == (request, due)
    with pytest.raises(ValueError, match="NOT_DUE"):
        supervisor.scheduled_request(work, DUE - timedelta(seconds=1), claim=True)
    assert supervisor.scheduled_request(work, DUE, claim=True) == (request, due)
    assert supervisor.scheduled_request(work, DUE, claim=True) is None
    assert supervisor.scheduled_request(work, DUE + timedelta(days=1)) is None
    assert sha256(book.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("fault", ["manual", "not_enabled", "old", "login", "funds", "risk", "unknown",
                                   "expired", "code", "drift", "disabled", "different_account", "missing_plan"])
def test_no_automatic_retry_or_other_holds(work, fault, monkeypatch):
    reasons = dict(login="SUBING_SIMNOW_LOGIN_TIMEOUT", funds="SIMNOW_MARKET_ACCOUNT_CONFLICT",
                   risk="DAY_LOSS", unknown="SUBING_SIMNOW_UNKNOWN_ORDER")
    if fault != "not_enabled":
        policy(work, after=3 if fault == "old" else 1)
    book = interrupt(work, marked=fault != "manual", reason=reasons.get(fault, "SUBING_SIMNOW_COMPLETED_GAP"))
    if fault == "different_account":
        file = work / "morning-policy.json"
        file.write_text(json.dumps(dict(json.loads(file.read_bytes()), account_key="f" * 64)))
    if fault == "expired":
        assert supervisor.scheduled_request(work, DUE + timedelta(minutes=1)) is None
    elif fault in {"code", "drift", "disabled", "missing_plan"}:
        if fault != "missing_plan":
            assert supervisor.scheduled_request(work, NEXT)
        if fault == "code":
            monkeypatch.setattr(host, "execution_code", lambda: "b"*64)
        if fault == "drift":
            with Ledger(book, account_key=KEY) as ledger:
                ledger.publish({"observed_at": NEXT.isoformat()})
        if fault == "disabled":
            (work / "morning-policy.json").unlink()
            assert supervisor.scheduled_request(work, DUE, claim=True) is None
        else:
            with pytest.raises(ValueError, match="APPROVAL_CHANGED"):
                supervisor.scheduled_request(work, DUE, claim=True)
    else:
        assert supervisor.scheduled_request(work, NEXT) is None
    assert not list(work.glob("*.claimed"))


def test_exact_one_shot_takes_priority_and_cannot_be_replaced(work):
    book = interrupt(work, marked=False)
    original = json.dumps(dict(incident=3, day=str(MONDAY), book=sha256(book.read_bytes()).hexdigest(),
                               code="b"*64))
    path = work / "morning-reconciliation.json"
    supervisor.save_once(path, original)
    config = policy(work, after=3, original=original.encode())
    ticket, due = supervisor.scheduled_request(work, NEXT)
    assert ticket["code"] == CODE and "policy" not in ticket and due == DUE
    assert ticket["handoff"] == config["pending_sha256"]
    assert path.read_text() == original and not (work / "morning-3.json").exists()
    path.write_text(json.dumps(dict(json.loads(original), code=CODE)))
    with pytest.raises(ValueError, match="APPROVAL_CHANGED"):
        supervisor.scheduled_request(work, DUE, claim=True)
    path.write_text(original)
    assert supervisor.scheduled_request(work, DUE, claim=True) == (ticket, due)
    assert supervisor.scheduled_request(work, DUE, claim=True) is None
    assert not (work / "morning-3.json").exists()


def test_calendar_must_match_exact_preceding_session(monkeypatch):
    monkeypatch.setattr(supervisor, "formal_market_settings", lambda: ({}, "isolated", None))
    monkeypatch.setattr(supervisor, "create_engine", lambda *a, **k: SimpleNamespace(dispose=lambda: None))
    monkeypatch.setattr(supervisor, "trading_day", lambda *a: (MONDAY, NEXT))
    assert supervisor.following_day(FRIDAY, NEXT) == MONDAY
    with pytest.raises(ValueError, match="CALENDAR_MISMATCH"):
        supervisor.following_day(FRIDAY, NEXT + timedelta(days=1))


def test_supervisor_schedules_only_new_fault_and_stops_on_failed_check(work, monkeypatch):
    import sys
    folder = work / "simnow-jm-shared-pilot"
    folder.mkdir(mode=0o700)
    policy(folder)
    book = folder / "jm-shared-simnow.sqlite3"
    with Ledger(book, account_key=KEY) as ledger:
        ledger.append("baseline", dict(identity=dict(code="b"*64, balance="100")))
        ledger.append("query_warmup", dict(identity=dict(code=CODE, balance="100")))
    moment = NEXT - timedelta(hours=6)
    calls = []
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment
    class Stop:
        def is_set(self):
            return False
        def wait(self, delay):
            nonlocal moment
            assert delay > 0 and moment < DUE
            moment = DUE
    def child(command, stop):
        calls.append(command)
        if len(calls) == 1:
            assert "--run" in command and "--resume-flat-run-from" not in command
            with Ledger(book, account_key=KEY) as ledger:
                ledger.append("observe", dict(technical=dict(trading_day=str(FRIDAY)),
                                              schedule=dict(next_open=NEXT.isoformat())))
                ledger.append("connection", dict(phase="MANUAL_REQUIRED", generation=1, hold="private",
                              morning_policy=AUTO_MORNING, failure=dict(generation=1, trading_day="20261218",
                              reason="SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION")))
        else:
            assert len(calls) == 2 and moment == DUE and command[-1] == "--scheduled-morning"
            assert "private" not in command
            assert supervisor.scheduled_request(folder, moment, claim=True)[0]["incident"] == 4
        return 1
    monkeypatch.setattr(supervisor, "runtime_directory", lambda: work)
    monkeypatch.setattr(supervisor, "active_day", lambda now: FRIDAY)
    monkeypatch.setattr(supervisor, "datetime", Clock)
    monkeypatch.setattr(supervisor, "Event", Stop)
    monkeypatch.setattr(supervisor, "supervise", child)
    monkeypatch.setattr(supervisor.signal, "signal", lambda *args: None)
    monkeypatch.setattr(sys, "argv", ["simnow_continuous.py", "--previous-code", "b"*64])
    assert supervisor.main() == 1
    assert len(calls) == 2
