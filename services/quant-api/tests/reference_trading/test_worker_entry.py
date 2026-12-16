import pytest

from app.reference_trading import worker_entry as worker


def test_marker_requires_exact_activation(tmp_path, monkeypatch):
    marker = tmp_path / "reference-worker-enabled"
    monkeypatch.setattr(worker, "ACTIVATION_MARKER", marker)
    for value in (None, b"enabled", b"disabled\n", b"\xff"):
        if value is not None:
            marker.write_bytes(value)
        with pytest.raises(RuntimeError, match="REFERENCE_WORKER_NOT_ENABLED"):
            worker.require_worker_enabled()
    marker.write_bytes(b"enabled\n")
    worker.require_worker_enabled()


@pytest.mark.parametrize("formal,bound,legacy", [
    (False, True, False), (True, False, False), (True, True, True), (True, True, False),
])
def test_archive_only_in_bound_formal_mode(monkeypatch, formal, bound, legacy):
    calls = []
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    monkeypatch.setattr("app.runtime_logging.install_runtime_diagnostics", lambda *_: None)
    monkeypatch.setattr("app.market_data.market_foundation_scope.formal_minute_requested", lambda: formal)
    monkeypatch.setattr("app.runtime_bindings.resolve_service_binding", lambda _: object() if bound else None)
    monkeypatch.setenv("GUIYI_RUNTIME_LEGACY_MODE", str(int(legacy)))
    monkeypatch.setattr(worker, "require_worker_enabled", lambda: calls.append("marker"))
    monkeypatch.setattr("app.runtime_handover.run_supervised", lambda name, run, **_: run(name))
    monkeypatch.setattr("app.market_data.newow.market_reference_after_close.serve_formal_receipts",
                        lambda owner, **_: calls.append(owner))
    if formal and bound and not legacy:
        assert worker.main() == 0
        assert calls == ["marker", "reference-worker"]
    else:
        with pytest.raises(SystemExit, match="SUPERVISOR_REQUIRED" if formal else "STRATEGY_RETIRED"):
            worker.main()
        assert not calls
    if not formal:
        with pytest.raises(RuntimeError, match="STRATEGY_RETIRED"):
            worker.warmup_reference_worker()
