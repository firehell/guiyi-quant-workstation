"""Read the bounded formal completed stream without registering or advancing any Redis consumer."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from redis import Redis
from sqlalchemy import create_engine, make_url
from sqlalchemy.orm import Session

from app.compute_runtime.owned_live import verify_minute_original, verify_minute_provenance
from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.aggregation import expected_intraday_ends
from app.market_data.catalog import MarketCatalog
from app.market_data.htdy_observation import HtdyEvaluationError
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_foundation_scope import FormalMarketReadRedis, require_formal_minute_binding
from app.market_data.market_phase import MarketPhaseResolver
from app.market_data.market_read_service import MarketReadService, MarketReadWindowError
from app.market_data.observation_stream import (
    DAILY_LIMIT, FORWARD_MAX_DELAY, ObservationEnvelope, ObservationStream, _text,
)
from app.market_data.operational_universe import load_operational_products
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import read_private_settings_content, runtime_dependency_settings
from app.runtime_handover import runtime_directory
from app.subing_model.pipeline import bar
from guiyi_quant.htdy_paper import FOUR_CAPS, PRODUCTS, SHARED_PRODUCTS, ExecutionMinute, frequencies, product, require
from scripts.research.htdy_paper_observe import observe


def _routes():
    return {f"live:bar:{p}:{f}": (p, f) for p in PRODUCTS
            for f in ("1m", "60m", "5m") if f != "5m" or p == "zn"}


ROUTES = _routes()


def _schedule(mds, day, routes=ROUTES):
    contracts = {}
    sessions = {}
    for p in dict.fromkeys(p for p, _ in routes.values()):
        owners = mds.main_contracts(symbol=p, since=day, through=day)
        require(len(owners) == 1 and owners[0].trade_date == day and owners[0].symbol == p
                and product(owners[0].contract.upper()) == p, "PAPER_RANK1_UNPROVEN")
        contracts[p] = owners[0].contract.upper()
        sessions[p] = mds.session_windows(symbol=p, trading_day=day)
    ends = {key: expected_intraday_ends(sessions[key[0]], key[1]) for key in routes.values()}
    require(all(ends.values()), "PAPER_SESSIONS_MISSING")
    return contracts, ends


class _Day:
    """In-memory stream index only. Callers persist account watermarks separately."""
    def __init__(self, day, contracts, ends, *, synchronize=False):
        self.routes = {f"live:bar:{p}:{f}": (p, f) for p, f in ends}
        self.synchronize = synchronize
        self.day = day
        self.contracts = contracts
        self.ends = ends
        by_end = {}
        for key, times in ends.items():
            for end in times:
                by_end.setdefault(end, []).append(key)
        self.by_end = sorted(by_end.items())
        self.rows = {}
        self.cursor = None
        self.count = 0
        self.first_after = None
        self.invalid = set()
        self.stream_issues = set()

    def update(self, stream, after, *, isolated=False):
        # On initial attachment, do not let known pre-start observations participate
        # in today's activation. A later update cannot silently rewind our fence.
        if self.first_after is None:
            self.first_after = after
        require(after >= self.first_after, "PAPER_CURSOR_REWIND")
        # Read the last row inclusively to catch expiry/reset. Never advance past an invalid page.
        while True:
            page = stream.redis.xrange(stream.key(self.day), min=self.cursor or "-", count=512)
            if self.cursor:
                require(page and _text(page[0][0]) == self.cursor, "PAPER_STREAM_RESET")
            fresh = page[1:] if self.cursor else page
            require(self.count + len(fresh) <= DAILY_LIMIT, "PAPER_TOO_MANY_OBSERVATIONS")
            staged = {}
            for raw_id, fields in fresh:
                try:
                    event = ObservationEnvelope.from_json(fields.get(b"envelope", fields.get("envelope")),
                                                           stream_id=_text(raw_id))
                except (KeyError, ValueError, TypeError, OverflowError):
                    if not isolated:
                        raise
                    self.stream_issues.add("PAPER_MALFORMED_ENVELOPE")
                    continue
                if event.channel not in self.routes:
                    continue
                if event.confirmed_at is not None and event.confirmed_at <= self.first_after:
                    continue
                p, f = self.routes[event.channel]
                try:
                    end = verify_minute_provenance(event, p, self.contracts[p], f, self.day)
                except ValueError as exc:
                    if isolated:
                        self.stream_issues.add(f"{p}:{f}:ORIGINAL_INVALID")
                        continue
                    raise ValueError(f"PAPER_ORIGINAL_INVALID_{p.upper()}_{f.upper()}") from exc
                if isolated and end not in self.ends[p, f]:
                    self.stream_issues.add(f"{p}:{f}:OFF_SESSION")
                    continue
                require(end in self.ends[p, f], f"PAPER_OFF_SESSION_{p.upper()}_{f.upper()}")
                key = (end, p, f)
                if isolated and (key in staged or key in self.rows):
                    self.invalid.add(key)
                    self.stream_issues.add(f"{p}:{f}:DUPLICATE_ENDPOINT")
                    continue
                require(key not in staged and key not in self.rows, "PAPER_DUPLICATE_ENDPOINT")
                staged[key] = event
            self.rows.update(staged)
            self.count += len(fresh)
            if fresh:
                self.cursor = _text(fresh[-1][0])
            if len(page) < 512:
                return

    def eligible(self, stream, after, now):
        # One writer can publish several rows with the exact same confirmation time.
        # Hold back the whole minute until all its in-scope products and periods have arrived.
        result = []
        for end, keys in self.by_end:
            if end > now:
                break
            if end + FORWARD_MAX_DELAY <= after:
                continue
            batch = [self.rows.get((end, p, f)) for p, f in keys]
            if end <= after and not any(e and e.confirmed_at > after for e in batch):
                continue
            if any(e is None or e.confirmed_at > now for e in batch):
                p, f = next(k for k, e in zip(keys, batch) if e is None or e.confirmed_at > now)
                require(now <= end + FORWARD_MAX_DELAY,
                        f"PAPER_COMPLETED_STREAM_GAP_{p.upper()}_{f.upper()}_{end:%Y%m%dT%H%M}Z")
                break
            for event in batch:
                if event.confirmed_at <= after:
                    continue
                p, f = self.routes[event.channel]
                verify_minute_original(event, p, self.contracts[p], f, self.day)
                require(stream.read_original(self.day, event.observation_id) == event,
                        "PAPER_ORIGINAL_MISMATCH")
                bar(event.data)
                result.append(event)
        return sorted(result, key=lambda e: (e.confirmed_at, self.routes[e.channel][1] != "1m", e.channel))

    def isolated(self, stream, after, now, seen, resume_at):
        # Keep the durable cursor before an incomplete minute until its deadline.
        # Other routes can already commit their original IDs in the bars table.
        # This survives restart even if the missing row confirms earlier or ties.
        cursor = after
        issues = self.stream_issues.copy()
        events = []
        for end, keys in self.by_end:
            if end <= after:
                continue
            if end > now:
                break
            expired = now > end + FORWARD_MAX_DELAY or (resume_at is not None and end <= resume_at)
            # Keep 10 seconds for order processing. After the fence a missing
            # route invalidates the paired day, but cannot starve the healthy legs.
            sealed = expired or (self.synchronize and now >= end + timedelta(seconds=20))
            complete = True
            through = end
            batch_start = len(events)
            minute_ok = set()
            for p, f in sorted(keys, key=lambda key: key[1] != "1m"):
                key = (end, p, f)
                event = self.rows.get(key)
                if key in self.invalid:
                    continue
                if not event or event.confirmed_at > now:
                    if sealed:
                        issues.add(f"{p}:{f}:STREAM_GAP")
                    else:
                        complete = False
                    continue
                # A recovery publication can confirm hours after its endpoint.
                # Never advance the cursor over adjacent minutes on that timestamp.
                try:
                    verify_minute_original(event, p, self.contracts[p], f, self.day)
                except ValueError:
                    issues.add(f"{p}:{f}:INELIGIBLE")
                    continue
                through = max(through, event.confirmed_at)
                if event.observation_id not in seen:
                    if expired:
                        issues.add(f"{p}:{f}:EXPIRED")
                        continue
                    if f != "1m" and p not in minute_ok:
                        if sealed:
                            issues.add(f"{p}:{f}:MINUTE_MISSING")
                        else:
                            complete = False
                        continue
                    try:
                        require(stream.read_original(self.day, event.observation_id) == event,
                                "PAPER_ORIGINAL_MISMATCH")
                        bar(event.data)
                    except (KeyError, ValueError, TypeError, ArithmeticError):
                        issues.add(f"{p}:{f}:ORIGINAL_INVALID")
                        continue
                    events.append(event)
                if f == "1m":
                    minute_ok.add(p)
            if not complete:
                # Keep all routes at this endpoint behind one fence in the shared account.
                # A route absent at deadline can no longer supply an executable minute.
                if self.synchronize:
                    del events[batch_start:]
                break
            cursor = through
        if self.synchronize:
            events.sort(key=lambda e: (
                datetime.fromisoformat(e.data["bar_end"]), self.routes[e.channel][1] != "1m",
                self.routes[e.channel],
            ))
        else:
            events.sort(key=lambda e: (e.confirmed_at, self.routes[e.channel][1] != "1m", e.channel))
        return events, sorted(issues), cursor


class Feed:
    products = PRODUCTS
    routes = ROUTES
    synchronize = False

    def __init__(self):
        content = read_private_settings_content(runtime_directory() / "market-minute.env")
        require(b"# guiyi-market-source: rqdata_minute" in content.splitlines(), "PAPER_SOURCE_UNBOUND")
        settings = runtime_dependency_settings(content)
        db = make_url(normalize_database_url(settings["DATABASE_URL"]))
        self.root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
        self.scope = load_operational_products()
        require(set(self.products).issubset(self.scope), "PAPER_PRODUCTS_INACTIVE")
        self.redis = Redis.from_url(settings["REDIS_URL"], socket_connect_timeout=5, socket_timeout=5)
        try:
            require_formal_minute_binding(self.redis, db, self.root)
            self.store = FormalMarketReadRedis(self.redis, db, self.root)
            self.stream = ObservationStream(self.store, kind="completed")
            self.engine = create_engine(db, pool_pre_ping=True, connect_args={"connect_timeout": 5})
        except Exception:
            self.redis.close()
            raise
        self.days = {}
        self.latest = None

    def close(self):
        self.redis.close()
        self.engine.dispose()

    @contextmanager
    def _market(self):
        with Session(self.engine, autoflush=False) as session, readonly_transaction(session, timeout_seconds=8):
            yield (MarketDataService(MarketCatalog(session, self.root), CanonicalMonthlyStore(self.root)),
                   MarketPhaseResolver(session))

    def _bind(self, market, day):
        contracts, ends = _schedule(market, day, self.routes)
        if day in self.days:
            prior = self.days[day]
            require((prior.contracts, prior.ends) == (contracts, ends), "PAPER_SESSION_OR_CONTRACT_DRIFT")
        else:
            self.days[day] = _Day(day, contracts, ends, synchronize=self.synchronize)
            if len(self.days) > 3:
                del self.days[next(iter(self.days))]
        return self.days[day]

    def _day(self, day):
        if day not in self.days:
            with self._market() as (market, _):
                return self._bind(market, day)
        return self.days[day]

    def schedule(self, now: datetime) -> tuple[date, dict[str, str], dict[str, list[datetime]]]:
        require(now.utcoffset() is not None, "PAPER_NO_TIMEZONE")
        slot = now.replace(second=0, microsecond=0)
        if self.latest is None or (self.latest[0] != slot and not (
            self.synchronize and self.latest[0] < slot < self.resume_schedule
        )):
            with self._market() as (market, resolver):
                active = [resolver.completed_observation_trading_day(p, now) for p in self.products]
                require(all(active), "PAPER_TRADING_DAY_UNKNOWN")
                # Day-only products can still have the prior session as their latest started session.
                day = max(active)
                info = self._bind(market, day)
                for p, owner in zip(self.products, active, strict=True):
                    started = info.ends[p, "1m"][0] - timedelta(minutes=1) <= now
                    require((owner == day) == started, "PAPER_SESSION_OWNER_MISMATCH")
            if self.synchronize:
                # If the same trading day resumes after a break, revalidate the
                # mapping on its next session open. Never infer a new trade date.
                self.resume_schedule = next(
                    (end - timedelta(minutes=1) for end, _ in info.by_end if end > now), slot
                )
            self.latest = slot, info
        info = self.latest[1]
        return info.day, info.contracts.copy(), {p: list(info.ends[p, "1m"]) for p in self.products}

    def consecutive(self, previous: date, day: date) -> bool:
        if previous >= day:
            return False
        with self._market() as (market, _):
            return all(market.calendar_day_facts(symbol=p, since=day, through=day) == ((day, True),)
                       and market.previous_trading_day(p, day) == previous for p in self.products)

    def signal_ends(self, day, symbol, period):
        return list(self._day(day).ends[symbol, period])

    def poll(self, day: date, after: datetime, now: datetime) -> list[ObservationEnvelope]:
        require(after.utcoffset() is not None and now.utcoffset() is not None and after <= now,
                "PAPER_POLL_CLOCK")
        active = self._day(day)
        active.update(self.stream, after)
        return active.eligible(self.stream, after, now)

    def poll_isolated(self, day: date, after: datetime, now: datetime, seen: set[str],
                      *, resume_at: datetime | None = None):
        """Commit returned events, exclusion reasons and cursor together or retry with unchanged inputs."""
        require(after.utcoffset() is not None and now.utcoffset() is not None and after <= now,
                "PAPER_POLL_CLOCK")
        require(resume_at is None or (resume_at.utcoffset() is not None and resume_at <= now),
                "PAPER_POLL_CLOCK")
        active = self._day(day)
        if self.synchronize and not any(after < end <= now for end, _ in active.by_end):
            return [], [], after
        active.update(self.stream, after, isolated=True)
        return active.isolated(self.stream, after, now, seen, resume_at)

    def signal(self, event, group, now):
        p, f = self.routes[event.channel]
        require(p != "jm" and f == frequencies(group)[p]
                and self._day(event.trading_day).contracts[p] == event.data["contract"],
                "PAPER_SIGNAL_SCOPE")
        with self._market() as (market, resolver):
            reader = MarketReadService(market_data=market, phase_resolver=resolver,
                                       operational_products=self.scope, live_store=RedisLiveStore(self.store))
            try:
                return observe(reader, self.stream, group, event, day=event.trading_day, symbol=p, as_of=now)
            except MarketReadWindowError as exc:
                raise ValueError("PAPER_WINDOW_UNPROVEN") from exc
            except HtdyEvaluationError as exc:
                raise ValueError("PAPER_EVALUATION_UNPROVEN") from exc

    def minute(self, event, terms, slip):
        p, f = self.routes[event.channel]
        day = event.trading_day
        active = self._day(day)
        require(f == "1m" and terms.contract == active.contracts[p] and terms.day == day
                and type(slip) is int and 1 <= slip <= 3, "PAPER_MINUTE_SCOPE")
        end = verify_minute_original(event, p, terms.contract, f, day)
        require(end in active.ends[p, f] and terms.known <= end - timedelta(minutes=1)
                and self.stream.read_original(day, event.observation_id) == event, "PAPER_MINUTE_UNPROVEN")
        b = bar(event.data)
        return ExecutionMinute(terms.contract, day, end, event.confirmed_at, b.open, b.low, b.high,
                               b.volume, terms.limit_down, terms.limit_up, terms.tick, slip,
                               terms.multiplier, True, event.observation_id, terms.source_id)


class FourFeed(Feed):
    products = tuple(FOUR_CAPS)
    routes = {f"live:bar:{p}:{f}": (p, f) for p in FOUR_CAPS for f in ("1m", "60m")}
    synchronize = True


class SharedFeed(Feed):
    """Isolated cross-strategy reader. JM indicators are evaluated by the JM sleeve."""
    products = SHARED_PRODUCTS
    routes = {
        f"live:bar:{p}:{f}": (p, f)
        for p in SHARED_PRODUCTS
        for f in (("1m", "15m", "30m", "60m") if p == "jm" else ("1m", "60m"))
    }
    synchronize = True
