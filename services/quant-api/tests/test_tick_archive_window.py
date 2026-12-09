from contextlib import nullcontext
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import runtime_tick_archive_window as module
from app.market_data.aggregation import SessionWindow
from app.market_data.after_market import _evidence_hash
from app.market_data.market_phase import MarketPhase, ProductMarketPhase
from app.runtime_cohort import _valid_tick_archive_window
from app.runtime_cohort_errors import CohortError


DAY = date(2026, 12, 9)
NEXT = date(2026, 12, 10)
NOW = datetime.fromisoformat("2026-12-09T20:30:00+08:00")
START = datetime.fromisoformat("2026-12-09T21:00:00+08:00")
WINDOW = SessionWindow(START, START + timedelta(hours=2))
PREVIOUS = {"day": DAY.isoformat(), "subscriptions": {"rb": "RB2705"}, "next_session": START.isoformat()}


@pytest.fixture
def host(monkeypatch):
    instance = object.__new__(module.ArchivedTickCohortHost)
    instance.archived_commit = "a" * 40
    instance.directory = None
    instance._session_proof = lambda *, same_day: PREVIOUS if not same_day else pytest.fail("same-day contract used")
    instance.now = lambda: NOW
    instance.settings = lambda: ({}, None)
    instance._catalog_session = lambda settings: nullcontext((object(), None))
    monkeypatch.setattr(module, "MarketCatalog", lambda *_: SimpleNamespace(exchange_for_symbol=lambda _: "SHFE"))
    monkeypatch.setattr(module, "session_windows_for_trading_day", lambda _s, **kw: (WINDOW,))
    monkeypatch.setattr(module, "catalog_day_fingerprint", lambda *_: "b" * 64)
    monkeypatch.setattr(module, "catalog_day_ready", lambda _s, products, day: products == ("rb",) and day == NEXT)
    return instance


def set_phase(monkeypatch, *, next_day=NEXT, start=START, phase=MarketPhase.CLOSED):
    def resolve(symbol, at):
        if at == NOW:
            return ProductMarketPhase(symbol, phase, DAY, None, start)
        return ProductMarketPhase(symbol, MarketPhase.TRADING, next_day, WINDOW, None)

    monkeypatch.setattr(module, "MarketPhaseResolver", lambda _: SimpleNamespace(resolve=resolve))


def test_archived_tick_window_proves_next_exchange_day_not_natural_date(host, monkeypatch):
    set_phase(monkeypatch)
    proven = host.session_proof()
    assert proven["day"] == "2026-12-09"
    assert proven["after_archive"]["next_trading_day"] == "2026-12-10"
    assert proven["after_archive"]["next_catalog_sha256"] == "b" * 64
    assert len(proven["after_archive"]["next_session_sha256"]) == 64
    assert _valid_tick_archive_window(proven, proven["after_archive"])
    assert not _valid_tick_archive_window(proven, {**proven["after_archive"], "next_trading_day": proven["day"]})


@pytest.mark.parametrize(
    ("scenario", "code"),
    [
        ("active", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
        ("too_near", "TICK_COHORT_QUIET_WINDOW_REQUIRED"),
        ("same_day", "TICK_COHORT_NEXT_DAY_UNPROVEN"),
        ("missing_rank1", "TICK_COHORT_NEXT_DAY_CATALOG_UNPROVEN"),
    ],
)
def test_archived_tick_window_rejects_unproven_restart(host, monkeypatch, scenario, code):
    set_phase(monkeypatch, next_day=DAY if scenario == "same_day" else NEXT,
              start=NOW + timedelta(minutes=11) if scenario == "too_near" else START,
              phase=MarketPhase.TRADING if scenario == "active" else MarketPhase.CLOSED)
    if scenario == "missing_rank1":
        monkeypatch.setattr(module, "catalog_day_ready", lambda *_: False)
    with pytest.raises(CohortError, match=f"^{code}$"):
        host.session_proof()


@pytest.mark.parametrize("drift", [None, "old_subscription", "new_stream", "archive_mapping"])
def test_archived_tick_frontier_rejects_namespace_or_receipt_drift(host, monkeypatch, drift):
    monkeypatch.setattr(module, "RedisLiveStore", lambda _:
                       SimpleNamespace(subscriptions=lambda day: {"rb": "RB2705"} if
                                       day == DAY and drift == "old_subscription" else None))
    monkeypatch.setattr(module.ObservationStream, "registered_day", lambda _self, _: DAY)
    monkeypatch.setattr(module, "retirement_prefix", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "admitted_history", lambda *_a, **_k: None)
    calls = []

    def archived(_redis, _root, **kw):
        calls.append(kw)
        return {
            "streams": {"source": {}, "completed": {}},
            "rank1_sha256": "0" * 64 if drift == "archive_mapping" else _evidence_hash(PREVIOUS["subscriptions"]),
        }

    monkeypatch.setattr(module, "archived_tick_frontier", archived)
    redis = SimpleNamespace(exists=lambda *_: drift == "new_stream")
    window = {**PREVIOUS, "after_archive": {"next_trading_day": NEXT.isoformat()}}
    if drift:
        with pytest.raises(CohortError, match="^TICK_COHORT_ARCHIVE_BOUNDARY_UNPROVEN$"):
            host._journal_authority(redis, window)
    else:
        assert host._journal_authority(redis, window)["streams"] == {"source": {}, "completed": {}}
        assert calls == [{"day": DAY, "products": ("rb",), "archive_commit": "a" * 40, "now": NOW, "retirement": None, "admission": None}]
