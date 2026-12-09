"""Release the same Tick owners between two trading days after verified archive cleanup."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from app.market_data.after_market import _evidence_hash
from app.market_data.catalog import MarketCatalog
from app.market_data.day_preparation import catalog_day_fingerprint, catalog_day_ready
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_archive import formal_archive_directory
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.observation_stream import ObservationStream
from app.market_data.session_clock import session_windows_for_trading_day
from app.reference_trading.recovery_campaign import digest
from app.runtime_cohort import require
from app.runtime_market_scope_cutover import admitted_history, archived_tick_frontier, retirement_prefix
from app.runtime_tick_cohort import TickCohortHost


class ArchivedTickCohortHost(TickCohortHost):
    """Keep the registered day and the original streams through the next opening."""

    def __init__(self, *, archived_commit=None):
        super().__init__()
        self.archived_commit = archived_commit

    def session_proof(self):
        previous = self._session_proof(same_day=False)
        day = date.fromisoformat(previous["day"])
        settings, _ = self.settings()
        products = tuple(previous["subscriptions"])
        now = self.now()
        starts = {}
        windows = {}
        with self._catalog_session(settings) as (session, canonical):
            resolver = MarketPhaseResolver(session)
            catalog = MarketCatalog(session, canonical)
            for product in products:
                phase = resolver.resolve(product, now)
                start = phase.next_session_start
                require(phase.phase is MarketPhase.CLOSED and phase.current_session is None
                        and start is not None and start > now + timedelta(seconds=660),
                        "TICK_COHORT_QUIET_WINDOW_REQUIRED")
                upcoming = resolver.resolve(product, start)
                require(upcoming.phase is MarketPhase.TRADING and upcoming.trading_day is not None
                        and upcoming.trading_day > day and upcoming.current_session is not None
                        and upcoming.current_session.start == start,
                        "TICK_COHORT_NEXT_DAY_UNPROVEN")
                target_day = upcoming.trading_day
                planned = session_windows_for_trading_day(
                    session, exchange=catalog.exchange_for_symbol(product), symbol=product,
                    trading_day=target_day,
                )
                require(planned and planned[0] == upcoming.current_session, "TICK_COHORT_NEXT_DAY_UNPROVEN")
                starts[product] = (target_day, start)
                windows[product] = [[window.start.isoformat(), window.end.isoformat()] for window in planned]
            next_days = {target_day for target_day, _ in starts.values()}
            require(len(next_days) == 1, "TICK_COHORT_NEXT_DAY_UNPROVEN")
            next_day = next(iter(next_days))
            require(catalog_day_ready(session, products, next_day), "TICK_COHORT_NEXT_DAY_CATALOG_UNPROVEN")
            targets_sha = catalog_day_fingerprint(session, products, next_day)
        require(min(start for _, start in starts.values()) == datetime.fromisoformat(previous["next_session"]),
                "TICK_COHORT_SESSION_CHANGED")
        return {
            **previous,
            "after_archive": {
                "next_trading_day": next_day.isoformat(),
                "next_catalog_sha256": targets_sha,
                "next_session_sha256": digest(windows),
            },
        }

    def _journal_authority(self, redis, window):
        day = date.fromisoformat(window["day"])
        next_day = date.fromisoformat(window["after_archive"]["next_trading_day"])
        store = RedisLiveStore(redis)
        source = ObservationStream(redis, kind="source")
        completed = ObservationStream(redis, kind="completed")
        require(source.registered_day("live") == day and store.subscriptions(day) is None
                and store.subscriptions(next_day) is None
                and not redis.exists(source.key(next_day), source.identity_key(next_day),
                                     completed.key(next_day), completed.identity_key(next_day)),
                "TICK_COHORT_ARCHIVE_BOUNDARY_UNPROVEN")
        commit = self.archived_commit
        if commit is None:
            commit = self.bindings().services["after-market"].commit
        products = tuple(window["subscriptions"])
        _, config_sha256 = self.settings()
        # The same formal binding is checked by TickCohortHost. A restart
        # cannot prove historical continuity on its own: the prior scope
        # plans must match the full config and their sealed bytes are checked.
        retirement = retirement_prefix(redis, self.directory, runtime_config_sha256=config_sha256)
        admission = admitted_history(redis, self.directory, day, products, runtime_config_sha256=config_sha256)
        archived = archived_tick_frontier(
            redis, formal_archive_directory(), day=day, products=products, archive_commit=commit, now=self.now(),
            retirement=retirement, admission=admission,
        )
        require(archived["rank1_sha256"] == _evidence_hash(window["subscriptions"]),
                "TICK_COHORT_ARCHIVE_BOUNDARY_UNPROVEN")
        return {"streams": archived["streams"],
                "after_archive": {key: value for key, value in archived.items() if key != "streams"}}
