import plistlib
from types import SimpleNamespace

import pytest

from app import runtime_tick_cohort as tick


def _registry(root, *, enabled):
    return SimpleNamespace(services={
        name: SimpleNamespace(
            service=name, enabled=name != tick.HOME_PROJECTION or enabled,
            label=f"com.guiyi.quant-{name}", root=str(root), generation=2,
        )
        for name in (*tick.CONSUMERS, "market-feed", tick.HOME_PROJECTION, *tick.CALENDARS)
    })


@pytest.mark.parametrize("enabled", [True, False])
def test_tick_cohort_preserves_home_membership_and_readiness(monkeypatch, tmp_path, enabled):
    bindings = _registry(tmp_path, enabled=enabled)
    monkeypatch.setattr(tick, "registry", lambda _: bindings)
    monkeypatch.setattr(tick, "read_service_state", lambda *_args, **_kwargs: {
        "proof": {
            "reference_retired": True,
            "reference_receipts": tick.REFERENCE_CALCULATION_PAUSED,
            "market_archive_receipt": "receipt",
        },
    })
    executed = []

    def ready(item):
        executed.append(("read", item.service))
        return {"pid": 101}

    host = SimpleNamespace(
        directory=tmp_path,
        _close_parked_reference_after_commit=lambda *_: None,
        _start_bound=lambda item: executed.append(("start", item.service)),
        verify_alert_retired=lambda _: None,
        _wait_ready=ready,
        _boundary=lambda _: None,
    )
    plan = {"new": object(), "tick": {"frontier": {"reference_receipt": "receipt"}}}
    start = tick.TickCohortHost.start_consumers(host, plan)
    readback = tick.TickCohortHost.consumers_ready(host, plan, None)
    restore_order = tick.TickCohortHost.restored_service_order(host, bindings)
    assert (tick.HOME_PROJECTION in start["started"]) is enabled
    assert (tick.HOME_PROJECTION in readback) is enabled
    assert (tick.HOME_PROJECTION in tick._cohort_markers(bindings)) is enabled
    assert (restore_order.index(tick.HOME_PROJECTION) < restore_order.index("market-feed")) is enabled
    assert executed.count(("start", tick.HOME_PROJECTION)) == int(enabled)
    assert executed.count(("read", tick.HOME_PROJECTION)) == int(enabled)


@pytest.mark.parametrize("enabled", [True, False])
def test_tick_cohort_does_not_enable_or_park_a_disabled_home(monkeypatch, tmp_path, enabled):
    bindings = _registry(tmp_path, enabled=enabled)
    monkeypatch.setattr(tick, "registry", lambda _: bindings)
    monkeypatch.setattr(tick.BootstrapBackend, "_assert_recovery_calendar_safe", lambda *_: None)
    disabled = {item.label: not item.enabled for item in bindings.services.values()}
    loaded = {item.label for item in bindings.services.values() if item.enabled}
    executed = []
    host = SimpleNamespace(
        attempt=tmp_path,
        bindings=lambda: bindings,
        _plist=lambda _: plistlib.dumps({}),
        _start_bound=lambda _: True,
        verify_calendar=lambda _: None,
        definition_absent=lambda item: not item.enabled,
        launch=lambda *args: executed.append(args),
        authorities=lambda _: (disabled, loaded),
        verify_alert_retired=lambda _: None,
        _verify_replaced_definitions_absent=lambda _: None,
        request_drain=lambda name, generation: executed.append(("drain", name, generation)),
    )
    # Simulate already parked calendar definitions when testing the failure fence.
    plan = {"new": object(), "installed": {"reference-worker": {}}}
    tick.TickCohortHost.restore_calendars(host, plan)
    assert any(row[0] == "disable" and row[1].endswith(tick.HOME_PROJECTION) for row in executed) is not enabled
    executed.clear()
    host.definition_absent = lambda item: item.service in tick.CALENDARS or not item.enabled
    tick.TickCohortHost.halt_unknown(host, plan)
    assert (("drain", tick.HOME_PROJECTION, 2) in executed) is enabled


def test_tick_cohort_requires_exact_home_marker_without_activating_it(tmp_path):
    item = _registry(tmp_path, enabled=True).services[tick.HOME_PROJECTION]
    marker = tmp_path / ".run" / tick.HOME_MARKER
    marker.parent.mkdir()
    tick.TickCohortHost._check_home_marker(item, required=False)
    assert not marker.exists()
    with pytest.raises(tick.CohortError, match="TICK_COHORT_TARGET_MARKER_DRIFT"):
        tick.TickCohortHost._check_home_marker(item, required=True)
    marker.write_bytes(b"invalid\n")
    marker.chmod(0o600)
    with pytest.raises(tick.CohortError, match="TICK_COHORT_TARGET_MARKER_DRIFT"):
        tick.TickCohortHost._check_home_marker(item, required=False)
    marker.write_bytes(b"enabled\n")
    marker.chmod(0o644)
    with pytest.raises(tick.CohortError, match="TICK_COHORT_TARGET_MARKER_DRIFT"):
        tick.TickCohortHost._check_home_marker(item, required=True)
    marker.chmod(0o600)
    tick.TickCohortHost._check_home_marker(item, required=True)
    item.enabled = False
    with pytest.raises(tick.CohortError, match="TICK_COHORT_OPTIONAL_MARKER_PRESENT"):
        tick.TickCohortHost._check_home_marker(item, required=False)
