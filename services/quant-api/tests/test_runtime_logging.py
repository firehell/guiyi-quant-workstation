from __future__ import annotations

import logging
import json
from pathlib import Path

import pytest



def test_reference_worker_installs_safe_diagnostic_handler(tmp_path, monkeypatch):
    from app.runtime_logging import install_runtime_diagnostics
    monkeypatch.setenv('GUIYI_LOG_DIR', str(tmp_path))
    logger = logging.getLogger('app')
    previous_level, previous_propagate = logger.level, logger.propagate
    handler = install_runtime_diagnostics('reference-worker')
    try:
        assert handler.baseFilename == str(tmp_path / 'reference-worker.log')
    finally:
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


@pytest.mark.parametrize("count", [30, 960, 8192])
def test_publication_receipts_do_not_hide_bounded_progress(count):
    from app.runtime_logging import _SafeFormatter
    publication = {"dataset": ["contract", "au", "AU2612", "1m"], "year": 2026,
                   "month": 10, "file_name": "part." + "a" * 64 + ".parquet",
                   "provenance": {"version": 1, "input_source": "rqdata",
                                  "input_sha256": "b" * 64}}
    progress = {
        "scheduled_date": "2026-10-09", "started_at": "2026-10-09T18:05:00+08:00",
        "products": ["au"], "stage": "publishing", "attempt": 1,
        "updated_at": "2026-10-09T18:06:00+08:00",
        "stage_started_at": "2026-10-09T18:06:00+08:00",
        "current_symbol": "au", "current_partition": None,
        "counters": {"publishing": {"completed": count}}, "stage_durations": {},
        "elapsed_seconds": 60., "retry_at": None,
    }
    record = logging.LogRecord("app.test", logging.INFO, "", 0, "AFTER_MARKET_PROGRESS", (), None)
    record.diagnostic_fields = {"progress": {**progress, "historical_publications": [publication] * count}}
    content = _SafeFormatter().format(record)
    assert json.loads(content).get("progress") == progress
    assert len(content) < 8192
    assert "input_sha256" not in content


def test_publication_evidence_failure_keeps_explicit_log_stage():
    from app.runtime_logging import _SafeFormatter
    record = logging.LogRecord("app.test", logging.WARNING, "", 0,
                               "AFTER_MARKET_ATTEMPT_FAILED", (), None)
    record.diagnostic_fields = {"stage": "publication_evidence",
                                "detail_code": "PUBLICATION_EVIDENCE_COUNT_MISMATCH"}
    payload = json.loads(_SafeFormatter().format(record))
    assert payload["stage"] == "publication_evidence"
    assert payload["detail_code"] == "PUBLICATION_EVIDENCE_COUNT_MISMATCH"


def test_progress_emission_does_not_revalidate_full_publication_evidence(caplog, monkeypatch):
    from app.market_data.after_market import AfterMarketUpdater
    updater = object.__new__(AfterMarketUpdater)
    updater._current = {
        "scheduled_date": "2026-10-09", "started_at": "2026-10-09T18:05:00+08:00",
        "products": ["au"], "stage": "publishing", "attempt": 1,
        "updated_at": "2026-10-09T18:06:00+08:00",
        "stage_started_at": "2026-10-09T18:06:00+08:00",
        "current_symbol": "au", "current_partition": None,
        "counters": {"publishing": {"completed": 960}}, "stage_durations": {},
        "elapsed_seconds": 60., "retry_at": None,
        # This untrusted body is neither a log field nor a log validity gate.
        "historical_publications": [{"invalid": True}] * 960,
    }
    logger = logging.getLogger("app.market_data.after_market")
    monkeypatch.setattr(logger, "disabled", False)
    with caplog.at_level(logging.INFO, logger=logger.name):
        updater._log_progress()
    records = [record for record in caplog.records if record.msg == "AFTER_MARKET_PROGRESS"]
    assert len(records) == 1
    progress = records[0].diagnostic_fields["progress"]
    assert progress["counters"]["publishing"]["completed"] == 960
    assert "historical_publications" not in progress


def test_after_market_structured_progress_reopens_rotated_log_and_bounds_fields(tmp_path):
    from app.runtime_logging import runtime_diagnostic_handler
    path = tmp_path / "after-market.log"
    handler = runtime_diagnostic_handler(path)
    progress = {
        "scheduled_date": "2026-08-10", "started_at": "2026-08-10T18:05:00+08:00",
        "products": ["au"], "stage": "publishing", "attempt": 1,
        "updated_at": "2026-08-10T18:06:00+08:00", "stage_started_at": "2026-08-10T18:06:00+08:00",
        "current_symbol": "au", "current_partition": {"dataset": ["continuous", "au", "MAIN", "1m"], "year": 2026, "month": 8},
        "counters": {"reading": {"completed": 2}, "publishing": {"completed": 1}},
        "stage_durations": {"reading": .5}, "elapsed_seconds": 60., "retry_at": None,
    }
    record = logging.LogRecord("app.test", logging.INFO, "", 0, "AFTER_MARKET_PROGRESS", (), None)
    record.diagnostic_fields = {"progress": {**progress, "untrusted": "password=secret"}}
    try:
        handler.handle(record)
        assert json.loads(path.read_text())["progress"] == progress
        path.rename(tmp_path / "rotated.log")
        handler.handle(record)
        assert json.loads(path.read_text())["progress"] == progress
        record.diagnostic_fields["progress"]["current_partition"]["dataset"][2] = "password=secret"
        handler.handle(record)
        assert "progress" not in json.loads(path.read_text().splitlines()[-1])
        assert "secret" not in path.read_text()
    finally:
        handler.close()


def test_after_market_exception_types_are_bounded_and_distinct(tmp_path):
    from app.runtime_logging import runtime_diagnostic_handler

    path = tmp_path / "after-market.log"
    handler = runtime_diagnostic_handler(path)
    logger = logging.getLogger("app.market_data.after_market")
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    try:
        from app.market_data.after_market import _diagnostic_warning

        for name in ("RuntimeError", "OSError", "SecretError_password=hidden"):
            _diagnostic_warning(
                "after_market_attempt_failed stage=canonical_update attempt=%s detail_code=%s exception_type=%s",
                1, "UNEXPECTED_UPDATE_EXCEPTION", name,
                stage="canonical_update", attempt=1,
                detail_code="UNEXPECTED_UPDATE_EXCEPTION", exception_type=name,
            )
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert [row["exception_type"] for row in rows] == ["RuntimeError", "OSError", "REDACTED"]
        assert "hidden" not in path.read_text()
    finally:
        logger.removeHandler(handler)
        handler.close()


def test_after_market_calendar_failure_context_is_bounded(tmp_path):
    from app.runtime_logging import runtime_diagnostic_handler

    path = tmp_path / "after-market.log"
    handler = runtime_diagnostic_handler(path)
    logger = logging.getLogger("app.market_data.after_market")
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    try:
        from app.market_data.after_market import _diagnostic_warning

        for context in (
            {"exchange_code": "DCE", "calendar_day": "2026-09-28",
             "reason_code": "SESSION_COVERAGE_INCOMPLETE"},
            {"exchange_code": "password=hidden", "calendar_day": "password=hidden",
             "reason_code": "password=hidden"},
        ):
            _diagnostic_warning(
                "after_market_attempt_failed stage=canonical_update attempt=%s "
                "detail_code=%s exception_type=%s",
                1, "CALENDAR_NIGHT_AUTHORITY_MISSING", "ValueError",
                stage="canonical_update", attempt=1,
                detail_code="CALENDAR_NIGHT_AUTHORITY_MISSING",
                exception_type="ValueError", failure_context=context,
            )
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert {key: rows[0][key] for key in context} == {
            "exchange_code": "DCE", "calendar_day": "2026-09-28",
            "reason_code": "SESSION_COVERAGE_INCOMPLETE",
        }
        assert all(key not in rows[1] for key in context)
        assert "hidden" not in path.read_text()
    finally:
        logger.removeHandler(handler)
        handler.close()


def test_after_market_target_failure_log_keeps_only_bounded_identity(tmp_path):
    from app.market_data.after_market import _log_first_maintenance_failure
    from app.runtime_logging import runtime_diagnostic_handler

    path = tmp_path / "after-market.log"
    handler = runtime_diagnostic_handler(path)
    logger = logging.getLogger("app.market_data.after_market")
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    try:
        _log_first_maintenance_failure({
            "dataset": ("contract", "rs", "RS2609", "1d"),
            "year": 2025, "month": 11,
            "reason_code": "SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED",
        }, 1, 2)
        _log_first_maintenance_failure({
            "dataset": ("contract", "password=hidden", "RS2609", "1d"),
            "reason_code": "password=hidden",
        }, 1, 1)
        _log_first_maintenance_failure({
            "dataset": ("continuous", "rs", "MAIN", "1d"),
            "year": 2026, "month": 9,
            "reason_code": "StorageError",
        }, 1, 1)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert rows[0]["code"] == "AFTER_MARKET_TARGET_FAILURE"
        assert rows[0]["reason_code"] == "SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED"
        assert (rows[0]["symbol"], rows[0]["contract"], rows[0]["year"], rows[0]["month"]) == (
            "rs", "RS2609", 2025, 11,
        )
        assert rows[1]["reason_code"] == "OTHER_TARGET_FAILURE"
        assert rows[2]["symbol"] == "rs"
        assert "contract" not in rows[2]
        assert "hidden" not in path.read_text()
    finally:
        logger.removeHandler(handler)
        handler.close()


def test_runtime_log_reopens_removed_file_and_redacts_untrusted_exception(tmp_path):
    from app.runtime_logging import runtime_diagnostic_handler

    path = tmp_path / "live-market.log"
    handler = runtime_diagnostic_handler(path)
    logger = logging.getLogger("app.test_diagnostics")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        logger.warning("LIVE_GAP_DETECTED", extra={"diagnostic_fields": {"symbol": "jm", "missing_count": 1}})
        assert "LIVE_GAP_DETECTED" in path.read_text()
        path.unlink()
        logger.warning("LIVE_RECOVERY_REJECTED")
        assert "LIVE_RECOVERY_REJECTED" in path.read_text()
        assert "LIVE_GAP_DETECTED" not in path.read_text()
        try:
            raise ValueError("password=do-not-display")
        except ValueError:
            logger.exception("untrusted password=%s", "do-not-display")
        assert "do-not-display" not in path.read_text()
        assert "Traceback" not in path.read_text()
        assert "RUNTIME_DIAGNOSTIC_REDACTED" in path.read_text()
    finally:
        logger.removeHandler(handler)
        handler.close()


def test_runtime_log_refuses_symlink_without_touching_target(tmp_path):
    from app.runtime_logging import runtime_diagnostic_handler

    target = tmp_path / "other"
    target.write_text("keep")
    path = tmp_path / "live-market.log"
    path.symlink_to(target)
    with pytest.raises(ValueError, match="RUNTIME_LOG_UNSAFE"):
        runtime_diagnostic_handler(path)
    assert target.read_text() == "keep"


def test_managed_log_reopens_after_entire_directory_is_removed(tmp_path, monkeypatch):
    from app.runtime_logging import ensure_runtime_log_directory, runtime_diagnostic_handler

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    parent = tmp_path / "Library/Logs"
    parent.mkdir(parents=True)
    path = parent / "GuiyiQuant/live-market.log"
    ensure_runtime_log_directory(tmp_path)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    handler = runtime_diagnostic_handler(path)
    try:
        path.unlink()
        path.parent.rmdir()
        handler.handle(logging.LogRecord("app.test", logging.ERROR, "", 0, "LIVE_RECOVERY_REJECTED", (), None))
        assert json.loads(path.read_text())["code"] == "LIVE_RECOVERY_REJECTED"
    finally:
        handler.close()


def test_managed_log_directory_rejects_aliased_parent(tmp_path):
    from app.runtime_logging import ensure_runtime_log_directory

    (tmp_path / "Library").mkdir()
    target = tmp_path / "target"
    target.mkdir()
    (tmp_path / "Library/Logs").symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="RUNTIME_LOG_UNSAFE"):
        ensure_runtime_log_directory(tmp_path)
    assert not (target / "GuiyiQuant").exists()


def test_log_reopen_failure_does_not_dump_original_record(tmp_path, capsys):
    from app.runtime_logging import runtime_diagnostic_handler

    path = tmp_path / "live-market.log"
    handler = runtime_diagnostic_handler(path)
    path.unlink()
    target = tmp_path / "other"
    target.write_text("keep")
    path.symlink_to(target)
    try:
        handler.handle(logging.LogRecord("app.test", logging.ERROR, "", 0, "password=%s", ("hidden-value",), None))
        captured = capsys.readouterr()
        assert "hidden-value" not in captured.err
        assert "RUNTIME_LOG_UNAVAILABLE" in captured.err
        assert target.read_text() == "keep"
    finally:
        handler.close()


def test_minute_wire_acknowledgment_and_reconnect_are_bounded_and_distinct(monkeypatch, caplog):
    from types import SimpleNamespace

    from app.market_data.minute_rqdata_client import create_minute_client
    from app.runtime_logging import _SafeFormatter

    class Socket:
        def __init__(self):
            self.frames = iter([
                b'{"status":"ok"}',
                b'{"action":"subscribe_reply","subscribed":["bar_RB2705","bar_RB2705","tick_SECRET"]}',
                b'{"action":"feed","channel":"bar_RB2705"}',
            ])

        def send(self, _payload):
            pass

        def recv(self, **_kwargs):
            try:
                return next(self.frames)
            except StopIteration:
                raise ConnectionError('opaque-failure-must-not-leak') from None

    class SDK:
        def __init__(self):
            self._ws_server_uri = 'wss://example.invalid'
            self._proxy_url = None
            self._connect_and_login({'token': 'opaque-token-must-not-leak'})

    monkeypatch.setattr('app.market_data.minute_rqdata_client.connect', lambda *args, **kwargs: Socket())
    with caplog.at_level(logging.INFO):
        client = create_minute_client(SimpleNamespace(client_version='3.5.6.1',
                             api=SimpleNamespace(LiveMarketDataClient=SDK)))
        assert b'subscribe_reply' in client._client.recv()
        assert b'feed' in client._client.recv()
        with pytest.raises(ConnectionError):
            client._client.recv()
        client._connect_and_login({'token': 'opaque-token-must-not-leak'})
    payloads = [json.loads(_SafeFormatter().format(record)) for record in caplog.records]
    assert [row['code'] for row in payloads] == [
        'MINUTE_TRANSPORT_CONNECTED', 'MINUTE_SUBSCRIPTION_CONFIRMED', 'MINUTE_TRANSPORT_RECEIVE_FAILED',
        'MINUTE_RECONNECT_ATTEMPT', 'MINUTE_TRANSPORT_RECONNECTED',
    ]
    assert payloads[1]['contracts'] == ['RB2705']
    assert payloads[1]['count'] == 1
    assert payloads[2]['error_type'] == 'ConnectionError'
    assert payloads[-1]['connection_generation'] == 2
    assert len({row['client_id'] for row in payloads}) == 1
    assert 'opaque-' not in str(payloads)
