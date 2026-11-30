"""One read-only natural market inlet for a controlled multi-product SimNow host."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from sqlalchemy import text

from app.market_data.live_observation import parse_live_bar_trigger
from app.db.session import SessionLocal
from app.market_data.composition import build_market_read_service
from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.observation_stream import ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.redis_connections import get_redis_connection
from app.simnow_controlled_market import MarketBridge


@dataclass(frozen=True, slots=True)
class SessionPlan:
    trading_day: date | None
    active: bool
    connect_allowed: bool
    next_open_at: datetime | None


@dataclass(frozen=True, slots=True)
class AuditWindow:
    products: tuple[str, ...]
    trading_day: date
    boundary: datetime


class PortfolioMarket:
    """Shares one Redis pubsub while retaining MarketBridge's proof per product."""

    def __init__(
        self, products, *, redis=None, session_factory=None, receipt_clock=None,
        record_closed_tails=False, require_completed_journal=False, isolated_live_compute=None,
        isolated_canonical_root: Path | None = None, formal_live_compute=None, completed_journal_redis=None,
    ):
        operational = set(load_operational_products())
        chosen = tuple(product.upper() for product in products)
        if (
            not chosen
            or len(set(chosen)) != len(chosen)
            or any(product.lower() not in operational for product in chosen)
        ):
            raise ValueError("PRODUCT_NOT_OPERATIONAL")
        self.products = chosen
        self.closed_tails = {}
        self._session_factory = session_factory or SessionLocal
        self._receipt_clock = receipt_clock or (lambda: datetime.now(UTC))
        if isolated_live_compute is not None:
            from app.compute_runtime.isolated_simulation import require_isolated_market_binding

            if redis is None or session_factory is None or not require_completed_journal or isolated_canonical_root is None:
                raise ValueError("COMPUTE_LIVE_ISOLATION_REQUIRED")
            with session_factory() as db:
                require_isolated_market_binding(db.get_bind().url, redis, isolated_canonical_root)
        elif isolated_canonical_root is not None:
            raise ValueError("COMPUTE_LIVE_ISOLATION_REQUIRED")
        if formal_live_compute is not None and (
            isolated_live_compute is not None or not require_completed_journal or completed_journal_redis is None
        ):
            raise ValueError("COMPUTE_LIVE_BINDING_INVALID")
        self._isolated_canonical_root = isolated_canonical_root
        self.redis = redis if redis is not None else get_redis_connection()
        self.pubsub = self.redis.pubsub(ignore_subscribe_messages=True)
        self.pubsub.subscribe(
            *(f"live:bar:{product.lower()}:60m" for product in chosen)
        )
        self.started: datetime | None = None
        self.issues: dict[str, str] = {}
        self._pending: dict[str, tuple[Any, datetime]] = {}
        # These views allocate no Redis clients or subscriptions. They only reuse
        # the existing single-product authority, recovery and signal proofs.
        self._views: dict[str, MarketBridge] = {}
        journal_redis = completed_journal_redis if completed_journal_redis is not None else self.redis
        journal = ObservationStream(journal_redis, kind="completed") if require_completed_journal else None
        for product in chosen:
            view = self._authority_view(product)
            view.completed_observations = journal
            view.owned_live_compute = formal_live_compute or isolated_live_compute
            if record_closed_tails:
                view.closed_tails = self.closed_tails
            self._views[product] = view

    def _authority_view(self, product):
        """One product identity and the shared MDS reader, with no subscription."""
        view = object.__new__(MarketBridge)
        view.product = product
        view.identity = SeriesPageQuery(
            SeriesKind.ACTUAL_DOMINANT, product.lower(), BarFrequency.H1, limit=32
        )
        view.reader = self.reader
        return view

    def contract_authority(self, product, day, now, contract):
        """Authority for an owned legacy contract, without strategy calculation."""
        product = product.upper()
        if contract is None or product.lower() not in load_operational_products():
            raise ValueError("PRODUCT_NOT_OPERATIONAL")
        return self._authority_view(product).authority(day, now, contract)

    @contextmanager
    def reader(self):
        with self._session_factory() as db:
            if self._isolated_canonical_root is None:
                db.execute(text("SET TRANSACTION READ ONLY"))
                yield db, build_market_read_service(db, redis=self.redis)
            else:
                from app.compute_runtime.isolated_simulation import require_isolated_market_binding
                from app.db.readonly import readonly_transaction
                from app.market_data.catalog import MarketCatalog
                from app.market_data.live_market import RedisLiveStore
                from app.market_data.market_data_service import MarketDataService
                from app.market_data.market_read_service import MarketReadService
                from app.market_data.storage import CanonicalMonthlyStore

                root = self._isolated_canonical_root
                require_isolated_market_binding(db.get_bind().url, self.redis, root)
                with readonly_transaction(db, timeout_seconds=10):
                    yield db, MarketReadService(
                        market_data=MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root)),
                        phase_resolver=MarketPhaseResolver(db),
                        operational_products=tuple(product.lower() for product in self.products),
                        live_store=RedisLiveStore(self.redis),
                        after_market_status_path=root.parent / "after-market-status.json",
                    )

    def activate(self, now: datetime) -> None:
        # Any queued message predating activation is recovery, not first-seen.
        while self.pubsub.get_message(timeout=0) is not None:
            pass
        self.started = now
        self._pending.clear()
        for view in self._views.values():
            view.started = now

    @staticmethod
    def _channel_product(channel: object) -> str | None:
        if isinstance(channel, bytes):
            try:
                channel = channel.decode("utf-8")
            except UnicodeError:
                return None
        if not isinstance(channel, str):
            return None
        parts = channel.split(":")
        if len(parts) != 4 or parts[:2] != ["live", "bar"] or parts[3] != "60m":
            return None
        return parts[2].upper()

    def poll(self, now: datetime, after: datetime | Mapping[str, datetime], *, max_products=None):
        if self.started is None:
            raise ValueError("NATURAL_SOURCE_NOT_ACTIVATED")
        if max_products is not None and (type(max_products) is not int or max_products < 1):
            raise ValueError("NATURAL_BATCH_INVALID")
        latest = self._pending if max_products is not None else {}
        while (message := self.pubsub.get_message(timeout=0)) is not None:
            received_at = self._receipt_clock()
            if message.get("type") != "message":
                continue
            product = self._channel_product(message.get("channel"))
            if product not in self._views:
                continue
            trigger = parse_live_bar_trigger(
                message.get("channel"), message.get("data")
            )
            if (
                trigger is None
                or trigger.symbol != product.lower()
                or trigger.frequency != BarFrequency.H1
            ):
                latest.pop(product, None)
                self.issues[product] = "NATURAL_TRIGGER_INVALID"
                continue
            previous = latest.get(product)
            if previous is None or trigger.bar.bar_end > previous[0].bar.bar_end:
                latest[product] = (trigger, received_at)

        self.closed_tails.clear()
        signals = []
        selected = tuple(latest) if max_products is None else tuple(latest)[:max_products]
        for product in selected:
            trigger, received_at = latest.pop(product)
            floor = (
                after.get(product, after.get(product.lower(), self.started))
                if isinstance(after, Mapping)
                else after
            )
            try:
                signal = self._views[product].signal_from_trigger(
                    trigger, received_at, floor
                )
            except ValueError as exc:
                # Public issue values are fixed codes; no DB or provider diagnostics.
                self.issues[product] = (
                    str(exc)
                    if str(exc)
                    in {
                        "NATURAL_BAR_NOT_COMPLETED",
                        "LATEST_NATURAL_OBSERVATION_UNPROVEN",
                        "NATURAL_TRIGGER_INVALID",
                        "HTDY_EXECUTION_REQUIRES_60M_WINDOW32",
                        "HTDY_EXECUTION_REQUIRES_FIRST_SEEN",
                        "HTDY_COMPLETED_ORIGINAL_UNPROVEN",
                    }
                    else "MARKET_INPUT_UNPROVEN"
                )
                continue
            except Exception:
                self.issues[product] = "MARKET_INPUT_UNPROVEN"
                continue
            if self.issues.get(product) in {
                "NATURAL_TRIGGER_INVALID",
                "NATURAL_BAR_NOT_COMPLETED",
                "LATEST_NATURAL_OBSERVATION_UNPROVEN",
                "MARKET_INPUT_UNPROVEN",
                "HTDY_EXECUTION_REQUIRES_60M_WINDOW32",
                "HTDY_EXECUTION_REQUIRES_FIRST_SEEN",
                "HTDY_COMPLETED_ORIGINAL_UNPROVEN",
            }:
                self.issues.pop(product)
            if signal is not None:
                signals.append(signal)
        return tuple(
            sorted(
                signals,
                key=lambda item: (item.observed_at, item.product, item.source_id),
            )
        )

    def authority(self, product: str, day: date, now: datetime, contract=None):
        normalized = product.upper()
        if normalized not in self._views:
            raise ValueError("PRODUCT_NOT_OPERATIONAL")
        return self._views[normalized].authority(day, now, contract)

    def recovery(self, state, now: datetime, *, products=None):
        selected = self.products if products is None else tuple(products)
        if len(set(selected)) != len(selected) or set(selected) - set(self.products):
            raise ValueError("PRODUCT_NOT_OPERATIONAL")
        known = {item.product for item in state.products}
        result = []
        for product in selected:
            if product not in known:
                self.issues[product] = "RECOVERY_STATE_MISSING"
                continue
            try:
                result.extend(self._views[product].recovery(state, now))
            except Exception:
                self.issues[product] = "RECOVERY_INPUT_UNPROVEN"
            else:
                if self.issues.get(product) in {
                    "RECOVERY_STATE_MISSING",
                    "RECOVERY_INPUT_UNPROVEN",
                }:
                    self.issues.pop(product)
        return tuple(result)

    def closed_observation_allowed(self, now: datetime) -> bool:
        """Fresh authority for account-only observation; never an execution permit."""
        from app.db.readonly import readonly_transaction
        if now.tzinfo is None or now.utcoffset() is None:
            return False
        try:
            with self._session_factory() as db, readonly_transaction(db, timeout_seconds=15):
                resolver = MarketPhaseResolver(db)
                for product in self.products:
                    phase = resolver.resolve(product.lower(), now)
                    if (phase.phase is not MarketPhase.CLOSED
                            or getattr(phase, 'current_session', None) is not None
                            or phase.next_session_start is None
                            or phase.next_session_start <= now):
                        return False
                return bool(self.products)
        except Exception:
            return False

    def next_audit_boundary(self, now: datetime) -> datetime | None:
        """Compatibility inlet for callers that only need the earliest boundary."""
        window = self.audit_window(now)
        return window.boundary if window is not None else None

    def audit_window(self, now: datetime) -> AuditWindow | None:
        """Prove the active scope and stop before any H1/Session transition."""
        from app.market_data.aggregation import expected_intraday_ends
        from app.market_data.composition import build_market_data_service

        if now.tzinfo is None or now.utcoffset() is None:
            return None
        try:
            with self._session_factory() as db:
                db.execute(text("SET TRANSACTION READ ONLY"))
                resolver = MarketPhaseResolver(db)
                market = build_market_data_service(db)
                boundaries = []
                active = []
                days = set()
                for product in self.products:
                    phase = resolver.resolve(product.lower(), now)
                    if phase.phase in {MarketPhase.CLOSED, MarketPhase.BREAK}:
                        if (
                            phase.current_session is not None
                            or phase.next_session_start is None
                            or phase.next_session_start <= now
                        ):
                            return None
                        # A resumed product can introduce an earlier decision;
                        # re-resolve the scope before crossing its next open.
                        boundaries.append(phase.next_session_start)
                        continue
                    if (
                        phase.phase is not MarketPhase.TRADING
                        or phase.trading_day is None
                        or phase.current_session is None
                        or not phase.current_session.start <= now < phase.current_session.end
                    ):
                        return None
                    ends = expected_intraday_ends(
                        market.session_windows(
                            symbol=product.lower(), trading_day=phase.trading_day
                        ),
                        BarFrequency.H1,
                    )
                    upcoming = [
                        end for end in ends if now < end <= phase.current_session.end
                    ]
                    if not upcoming:
                        return None
                    active.append(product)
                    days.add(phase.trading_day)
                    boundaries.append(min(upcoming))
                if not active or len(days) != 1:
                    return None
                return AuditWindow(tuple(active), days.pop(), min(boundaries))
        except Exception:
            return None

    def ordinary_takeover_window(self, day, now: datetime):
        from app.simnow_takeover_window import authoritative_window
        return authoritative_window(now, target_day=day)

    def infrastructure_recovery_window(self, day, now: datetime):
        from app.simnow_infrastructure_readiness import recovery_window

        return recovery_window(day, now, redis=self.redis)

    def plan(self, now: datetime) -> SessionPlan:
        if now.tzinfo is None or now.utcoffset() is None:
            return SessionPlan(None, False, False, None)
        phases = []
        try:
            with self._session_factory() as db:
                db.execute(text("SET TRANSACTION READ ONLY"))
                resolver = MarketPhaseResolver(db)
                for product in self.products:
                    try:
                        phase = resolver.resolve(product.lower(), now)
                        if phase.phase is MarketPhase.UNKNOWN:
                            self.issues[product] = "MARKET_PHASE_UNKNOWN"
                            continue
                        if self.issues.get(product) in {
                            "MARKET_PHASE_UNKNOWN",
                            "CALENDAR_UNPROVEN",
                        }:
                            self.issues.pop(product)
                        phases.append((product, phase))
                    except Exception:
                        self.issues[product] = "MARKET_PHASE_UNKNOWN"
                active_days = {
                    phase.trading_day
                    for _, phase in phases
                    if phase.phase is MarketPhase.TRADING
                }
                if None in active_days or len(active_days) > 1:
                    for product in self.products:
                        self.issues[product] = "CALENDAR_UNPROVEN"
                    return SessionPlan(None, False, False, None)
                active = bool(active_days)
                next_open = min(
                    (
                        phase.next_session_start
                        for _, phase in phases
                        if phase.next_session_start and phase.next_session_start > now
                    ),
                    default=None,
                )
                day = next(iter(active_days), None)
                if day is None and next_open is not None:
                    opening_days = set()
                    for product, phase in phases:
                        if phase.next_session_start != next_open:
                            continue
                        try:
                            opening = resolver.resolve(product.lower(), next_open)
                        except Exception:
                            self.issues[product] = "MARKET_PHASE_UNKNOWN"
                            continue
                        if opening.phase is MarketPhase.TRADING:
                            opening_days.add(opening.trading_day)
                        else:
                            self.issues[product] = "MARKET_PHASE_UNKNOWN"
                    if None not in opening_days and len(opening_days) == 1:
                        day = next(iter(opening_days))
                if day is None:
                    break_days = {
                        phase.trading_day
                        for _, phase in phases
                        if phase.phase is MarketPhase.BREAK
                    }
                    if None not in break_days and len(break_days) == 1:
                        day = next(iter(break_days))
                connect_allowed = active or bool(
                    day is not None
                    and next_open is not None
                    and timedelta(0) <= next_open - now <= timedelta(seconds=120)
                )
                if phases and not active and next_open is None:
                    for product in self.products:
                        self.issues[product] = "CALENDAR_UNPROVEN"
                return SessionPlan(day, active, connect_allowed, next_open)
        except Exception:
            for product in self.products:
                self.issues[product] = "CALENDAR_UNPROVEN"
            return SessionPlan(None, False, False, None)

    def close(self) -> None:
        try:
            self.pubsub.close()
        finally:
            self.redis.close()
