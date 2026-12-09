from datetime import date, datetime, timedelta
import json
from zoneinfo import ZoneInfo

import pytest

from app.market_data.feed_tick_capture import CaptureRequest, TickCapture
from app.market_data.tick_rqdata_client import _ObservedConnection


TZ = ZoneInfo("Asia/Shanghai")
START = datetime(2026, 12, 9, 23, 55, tzinfo=TZ)
END = datetime(2026, 12, 10, 0, 7, tzinfo=TZ)


def request():
    return CaptureRequest.from_document({
        "symbol": "sc", "contract": "SC2701", "trading_day": "2026-12-10", "feed_commit": "a" * 40,
        "start_at": START.isoformat(), "end_at": END.isoformat(),
        "sessions": [[(START - timedelta(hours=2)).isoformat(), (END + timedelta(hours=1)).isoformat()]],
    })


def payload(contract="SC2701", **extra):
    return json.dumps({"action": "feed", "channel": f"tick_{contract}", "order_book_id": contract,
                       "datetime": 20261209235500250, "last": 500, "volume": 10,
                       "total_turnover": 5000, "trading_date": 20261210, **extra}).encode()


def test_passive_capture_uses_existing_transport_and_preserves_order(tmp_path):
    now = [START - timedelta(seconds=1)]
    recorder = TickCapture(request(), tmp_path, clock=lambda: now[0])
    messages = iter([payload(), payload("AU2701"), payload(unrelated="redacted"), payload(last=501, datetime=20261210000658000)])

    class Transport:
        def recv(self):
            return next(messages)

    active = _ObservedConnection(Transport(), client_id="a" * 32, generation=1, capture=recorder)
    assert active.recv() == payload()  # outside window
    now[0] = START + timedelta(seconds=1)
    assert active.recv() == payload("AU2701")
    assert active.recv() == payload(unrelated="redacted")
    now[0] = END - timedelta(seconds=1)
    resumed = _ObservedConnection(Transport(), client_id="a" * 32, generation=2, capture=recorder)
    assert resumed.recv() == payload(last=501, datetime=20261210000658000)
    now[0] = END
    recorder.write()
    path, = tmp_path.glob("*.jsonl")
    header, one, two, footer = [json.loads(line) for line in path.read_text().splitlines()]
    assert path.stat().st_mode & 0o777 == 0o600
    assert header["trading_day"] == str(date(2026, 12, 10))
    assert (one["payload"]["last"], two["payload"]["last"]) == (500, 501)
    assert "unrelated" not in one["payload"]
    assert (one["connection"], two["connection"]) == (1, 2)
    assert one["received_at"] != two["received_at"]
    assert footer["capture_end"]["reason"] == "window_elapsed"
    assert footer["capture_end"]["counts"] == {"tick_SC2701": 2}


def test_capture_overflow_is_visible_and_does_not_stop_transport(tmp_path, monkeypatch):
    from app.market_data import feed_tick_capture

    monkeypatch.setattr(feed_tick_capture, "_QUEUE_LIMIT", 1)
    now = [START + timedelta(seconds=1)]
    recorder = TickCapture(request(), tmp_path, clock=lambda: now[0])

    class Transport:
        def recv(self):
            return payload()

    existing = _ObservedConnection(Transport(), client_id="a" * 32, generation=1, capture=recorder)
    assert existing.recv() == existing.recv() == existing.recv() == payload()
    recorder.write()
    assert list(tmp_path.glob("*.jsonl")) == []
    forensic, = tmp_path.glob("*.partial")
    assert json.loads(forensic.read_text().splitlines()[-1])["capture_end"]["reason"] == "queue_overflow"


def test_capture_rejects_scope_not_covering_midnight():
    with pytest.raises(ValueError, match="TICK_CAPTURE_SCOPE_INVALID"):
        CaptureRequest.from_document({
            "symbol": "sc", "contract": "SC2701", "trading_day": "2026-12-10", "feed_commit": "a" * 40,
            "start_at": START.isoformat(), "end_at": (START + timedelta(minutes=1)).isoformat(),
            "sessions": [[START.isoformat(), END.isoformat()]],
        })



def test_tick_received_after_midnight_with_old_exchange_timestamp_stays_partial(tmp_path):
    now = [END - timedelta(seconds=1)]
    recorder = TickCapture(request(), tmp_path, clock=lambda: now[0])
    recorder.offer(payload(), client_id="a" * 32, generation=1)
    now[0] = END
    recorder.write()
    assert list(tmp_path.glob("*.jsonl")) == []
    incomplete, = tmp_path.glob("*.partial")
    assert json.loads(incomplete.read_text().splitlines()[-1])["capture_end"]["reason"] == "midnight_unproven"


def test_capture_error_keeps_underlying_recv_and_invalidates_evidence(tmp_path, monkeypatch):
    now = [START + timedelta(seconds=1)]
    recorder = TickCapture(request(), tmp_path, clock=lambda: now[0])

    class Transport:
        def recv(self):
            return payload()

    def failed(*_args, **_kwargs):
        raise RuntimeError("test capture failure")

    monkeypatch.setattr(recorder, "offer", failed)
    existing = _ObservedConnection(Transport(), client_id="a" * 32, generation=1, capture=recorder)
    assert existing.recv() == existing.recv() == payload()
    recorder.write()
    incomplete, = tmp_path.glob("*.partial")
    assert json.loads(incomplete.read_text().splitlines()[-1])["capture_end"]["reason"] == "enqueue_failed"


def test_capture_needs_exact_supervised_feed_pid(monkeypatch):
    import os
    from types import SimpleNamespace

    from app import runtime_bindings, runtime_handover, runtime_identity
    from app.core.env import PROJECT_ROOT
    from app.market_data.feed_tick_capture import _bound_feed_process

    binding = SimpleNamespace(enabled=True, root=str(PROJECT_ROOT), commit="a" * 40,
                              tag="market-foundation/v0.2.11", generation=2, label="com.guiyi.quant-market-feed")
    monkeypatch.setenv("GUIYI_RUNTIME_COMMIT", binding.commit)
    monkeypatch.setenv("GUIYI_RUNTIME_TAG", binding.tag)
    monkeypatch.setenv("GUIYI_RUNTIME_GENERATION", str(binding.generation))
    monkeypatch.setattr(runtime_bindings, "resolve_service_binding", lambda service: binding)
    monkeypatch.setattr(runtime_handover, "read_service_state",
                        lambda service: {"pid": os.getpid(), "phase": "active", "generation": binding.generation})
    loaded = (
        f"gui/fixture = {{\nstate = running\npid = {os.getpid()}\nworking directory = {PROJECT_ROOT}\n"
        f"environment = {{\nGUIYI_PROJECT_ROOT => {PROJECT_ROOT}\nGUIYI_RUNTIME_COMMIT => {binding.commit}\n"
        f"GUIYI_RUNTIME_TAG => {binding.tag}\nGUIYI_RUNTIME_GENERATION => 2\n}}\n}}"
    )
    monkeypatch.setattr(runtime_identity, "read_launchd_service", lambda *_args, **_kwargs: loaded)
    assert _bound_feed_process()
    monkeypatch.setattr(runtime_identity, "read_launchd_service",
                        lambda *_args, **_kwargs: loaded.replace(f"pid = {os.getpid()}", "pid = 987654"))
    assert not _bound_feed_process()



def test_single_channel_capture_replays_all_interior_minutes_from_both_dates(tmp_path):
    from scripts.market_foundation.compare_tick import replay

    now = [START]
    recorder = TickCapture(request(), tmp_path, clock=lambda: now[0])
    for index in range(24):
        at = START + timedelta(seconds=15 + index * 30)
        now[0] = at + timedelta(milliseconds=250)
        tick_time = int(at.strftime("%Y%m%d%H%M%S")) * 1000
        recorder.offer(payload(datetime=tick_time, volume=index + 10, total_turnover=(index + 10) * 500),
                       client_id="a" * 32, generation=1)
    now[0] = END
    recorder.write()
    captured, = tmp_path.glob("*.jsonl")
    parsed = replay(captured)
    assert parsed["contract"] == "SC2701"
    assert parsed["tick_completed"] >= 10
    assert parsed["live_1m"] == 0
    rows = captured.read_bytes().splitlines(keepends=True)
    captured.write_bytes(b"".join(rows[:-1]))
    with pytest.raises(ValueError, match="CAPTURE_FEED_INCOMPLETE"):
        replay(captured)
