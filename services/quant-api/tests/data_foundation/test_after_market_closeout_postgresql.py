"""Disposable-only PostgreSQL closeout locking and committed-view verification."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.base import Base
from app.market_data.catalog import MarketCatalog
from app.models import Contract, Exchange, Instrument
from tests.data_foundation.test_catalog_publication_postgresql import isolated_postgresql  # noqa: F401
from tests.data_foundation.test_daily_maintenance import daily_manager
from tests.data_foundation.test_observation_stream import isolated_redis  # noqa: F401
from tests.data_foundation.test_after_market_closeout import (
    close, closeout_case, test_real_partial_catalog_and_parquet_closeout_is_readonly as assert_partial,  # noqa: F401
)

pytestmark = pytest.mark.isolated_postgresql


def test_closeout_postgresql_busy_and_partial_readonly(isolated_postgresql, tmp_path, closeout_case):  # noqa: F811
    Base.metadata.create_all(isolated_postgresql)
    with Session(isolated_postgresql) as db:
        db.add(Exchange(code="DCE", name="DCE"))
        db.add(Instrument(symbol="jm", name="JM", exchange_code="DCE", is_active=True))
        db.flush()
        db.add(Contract(contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
            listed_date=date(2025, 1, 1), expired_date=date(2026, 1, 1), provider="rqdata"))
        db.commit()
        manager = daily_manager.__wrapped__(db, tmp_path)
        closeout_case["manager"] = manager
        with Session(isolated_postgresql) as other:
            lease = MarketCatalog(other, manager.store.root).acquire_maintenance_lock()
            assert lease is not None
            try:
                result = close(closeout_case, apply=True)
                assert result["status"] == "blocked" and result["status_written"] is False
                assert closeout_case["path"].read_bytes() == closeout_case["content"]
            finally:
                lease.release()
        audit = manager.audit
        def readonly_audit(*args, **kwargs):
            assert db.scalar(text("SHOW transaction_read_only")) == "on"
            assert db.scalar(text("SHOW transaction_isolation")) == "repeatable read"
            return audit(*args, **kwargs)
        manager.audit = readonly_audit
        assert_partial(manager, closeout_case)


@pytest.mark.parametrize("formal_late", [False, True])
def test_candidate_archive_reads_commits_in_fresh_postgresql_transaction_and_keeps_night_redis(
    isolated_postgresql, isolated_redis, tmp_path, monkeypatch, formal_late,  # noqa: F811
):
    from contextlib import contextmanager
    from decimal import Decimal

    from app.market_data.catalog import MarketCatalog
    from app.market_data.coverage_source import DatabaseCoverageSource
    from app.market_data.domain import CanonicalBar
    from app.market_data.historical_data_manager import UpdateRequest
    from app.market_data.live_market import RedisLiveStore, _bar_payload
    from app.market_data.observation_stream import ObservationEnvelope, ObservationStream
    from app.market_data.market_archive import verified_archive_readback
    from tests.data_foundation.test_daily_maintenance import _manager

    Base.metadata.create_all(isolated_postgresql)
    with Session(isolated_postgresql) as db:
        db.add(Exchange(code="DCE", name="DCE"))
        db.add(Instrument(symbol="jm", name="JM", exchange_code="DCE", is_active=True))
        db.flush()
        db.add(Contract(contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
            listed_date=date(2025, 1, 1), expired_date=date(2026, 1, 1), provider="rqdata"))
        db.commit()
        manager = daily_manager.__wrapped__(db, tmp_path)
        day = date(2025, 3, 7)
        next_day = date(2025, 3, 10)
        live = RedisLiveStore(isolated_redis)
        live.set_subscriptions(day, {"jm": "JM2509"})
        live.set_subscriptions(next_day, {"jm": "JM2509"})
        journal = ObservationStream(isolated_redis, kind="completed")
        for observed_day in (day, next_day):
            endpoint = datetime.combine(observed_day, datetime.min.time(), tzinfo=UTC)
            price = Decimal(10)
            bar = CanonicalBar(endpoint, observed_day, price, price, price, price, price, price, price)
            live.put_bar(observed_day, "jm", "1m", bar, contract="JM2509")
            journal.append(ObservationEnvelope(
                "fixture", observed_day, endpoint, "live:bar:jm:1m",
                _bar_payload(bar, contract="JM2509"), True,
            ))
        prior_immutable = isolated_redis.xrange(journal.key(day))
        next_immutable = isolated_redis.xrange(journal.key(next_day))
        assert prior_immutable and next_immutable

        @contextmanager
        def open_read():
            with Session(isolated_postgresql) as reader:
                coverage = DatabaseCoverageSource(
                    reader, tmp_path / "starts.csv", history_floor_path=tmp_path / "floor.txt",
                    now=manager.coverage._now,
                )
                candidate = _manager(reader, manager.store.root, coverage, manager.provider)
                original = candidate._plan_daily_recovery
                def plan(*args):
                    assert reader.scalar(text("SHOW transaction_read_only")) == "on"
                    return original(*args)
                candidate._plan_daily_recovery = plan
                yield candidate

        with pytest.raises(ValueError, match="MARKET_ARCHIVE_SCOPE_INCOMPLETE"):
            with verified_archive_readback(open_read, ("jm",), day, []):
                pytest.fail("incomplete history must not allow cleanup")
        assert live.subscriptions(day) == {"jm": "JM2509"}

        if formal_late:
            from app.market_data.after_market import AfterMarketResult, AfterMarketUpdater
            from app.market_data import late_provider_recovery as late
            from app.market_data.market_archive import current_retained_receipt
            from app.market_data.session_clock import SHANGHAI

            now = datetime(2025, 3, 9, 19, 5, tzinfo=SHANGHAI)
            schedule = tmp_path / "late-provider-recovery-status.json"
            monkeypatch.setattr(late, "load_operational_products", lambda: ("jm",))
            # Calendar, Session and rank1 are already seeded in the test Catalog.
            monkeypatch.setattr(late, "_sync_archive_metadata", lambda *_: None)
            late.schedule_failure(
                schedule, AfterMarketResult("failed", day, 2, "RQDATA_NOT_READY"),
                ("jm",), datetime(2025, 3, 7, 18, 5, tzinfo=SHANGHAI),
                archive_scope=lambda: None,
            )

            @contextmanager
            def inspect_archive(products, target_day, publications):
                with verified_archive_readback(open_read, products, target_day, publications,
                                               verify_rank1_day=True) as revisions:
                    with Session(isolated_postgresql) as other:
                        assert MarketCatalog(other, manager.store.root).acquire_maintenance_lock() is None
                    yield revisions

            root = tmp_path / "receipts"
            updater = AfterMarketUpdater(
                manager=manager, rqdata=None, live_store=live, now=lambda: now,
                status_path=tmp_path / "after-market-status.json", archive_readback=inspect_archive,
                archive_root=root, sleep=lambda _: pytest.fail("retry"),
            )
            result = late.run_scheduled(
                manager, path=schedule, now=lambda: now, ready=lambda target: target == day,
                invalidate=lambda: None, verify_identity=lambda: None, live_store=live, formal_archive=updater,
            )
            assert result["status"] == "passed", late._read(schedule)["runs"][day.isoformat()].get("recovery_error")
            assert manager.publication_evidence
            assert current_retained_receipt(root, now=now).trading_day == day
            assert not updater.status_path.exists()
        else:
            result = manager.update(UpdateRequest(
                ("jm",), None, day, apply=True, mode="daily",
                require_source_ready=True, sync_current_day_metadata=False,
            ))
            assert result.status == "passed" and manager.publication_evidence
            original_calls = len(manager.provider.calls)
            with verified_archive_readback(open_read, ("jm",), day, manager.publication_evidence) as revisions:
                assert set(revisions) == {"jm"}
                with Session(isolated_postgresql) as other:
                    assert MarketCatalog(other, manager.store.root).acquire_maintenance_lock() is None
                live.cleanup_trading_day(day)
            assert len(manager.provider.calls) == original_calls
        assert live.subscriptions(day) is None
        assert live.subscriptions(next_day) == {"jm": "JM2509"}
        assert live.cleanup_readback(day) == {"remaining_bar_keys": 0, "subscription_present": False}
        assert live.cleanup_readback(next_day) == {"remaining_bar_keys": 1, "subscription_present": True}
        assert isolated_redis.xrange(journal.key(day)) == prior_immutable
        assert isolated_redis.xrange(journal.key(next_day)) == next_immutable

        publications = manager.publication_evidence
        bad = [*publications[:-1], {**publications[-1], "file_name": "part." + "a" * 64 + ".parquet"}]
        with pytest.raises(ValueError, match="MARKET_ARCHIVE_POINTER_CHANGED"):
            with verified_archive_readback(open_read, ("jm",), day, bad):
                pytest.fail("pointer mismatch must not qualify")
