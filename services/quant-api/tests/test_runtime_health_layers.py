from datetime import UTC, datetime


from app.services import runtime_health as health


def _build(monkeypatch, *, live=None):
    monkeypatch.delenv('GUIYI_RUNTIME_COMMIT', raising=False)
    monkeypatch.setattr(health, 'resolve_service_binding', lambda _: None)
    monkeypatch.setattr(health, '_collect_db_health', lambda _: {'status': 'ok'})
    monkeypatch.setattr(health, '_collect_redis_health', lambda _: (None, {'status': 'ok'}))
    monkeypatch.setattr(health, '_collect_live_market_health', lambda *a, **k: live or {'status': 'ok'})
    monkeypatch.setattr(health, '_collect_after_market_health', lambda *a, **k: {'status': 'ok'})
    monkeypatch.setattr(health, 'weekly_audit_health', lambda *a, **k: {'status': 'disabled'})
    monkeypatch.setattr(health, 'load_operational_products', lambda: ())
    return health.build_runtime_health(None, now=datetime(2026, 10, 30, 13, 6, tzinfo=UTC),
        live_runtime_enabled=True, after_market_automation_enabled=True,
        weekly_audit_enabled=False)


def test_live_data_lag_remains_operational_failure(monkeypatch):
    result = _build(monkeypatch, live={'status': 'degraded', 'coverage_state': 'lagging'})
    assert result['status'] == 'degraded'


def test_on_demand_indicators_do_not_need_a_background_owner(monkeypatch):
    result = _build(monkeypatch)
    assert result["status"] == "ok"
    assert not ({"reference_worker", "indicator_archive"} & result["components"].keys())
