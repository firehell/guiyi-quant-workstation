"""Read formal completed RQData minute-derived bars for the shared JM SimNow pilot."""

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
import re

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session

from app.compute_runtime.owned_live import verify_minute_original, verify_minute_provenance
from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.htdy_execution import signal_from_window
from app.market_data.catalog import MarketCatalog
from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
from app.market_data.htdy_observation import HtdyEvaluationError
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_foundation_scope import (
    FormalMarketReadRedis,
    require_formal_minute_binding,
)
from app.market_data.market_phase import MarketPhaseResolver
from app.market_data.market_read_service import MarketReadService, MarketReadWindowError
from app.market_data.observation_stream import DAILY_LIMIT, ObservationEnvelope, ObservationStream, _text
from app.market_data.operational_universe import load_operational_products
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import (
    read_private_settings_content,
    runtime_dependency_settings,
)
from app.runtime_handover import runtime_directory
from app.subing_model.pipeline import SH, bar as decode_bar
from app.subing_portfolio_journal import (
    PreparedObservation,
    SCHEDULE_FIELDS,
    encode_minute,
    stamp,
)
from app.subing_portfolio_supervision import refresh_facts
from app.subing_portfolio_worker import (
    prepare_day,
    registered_facts,
)
from guiyi_quant.reference_trading.htdy import CONTEXT_BARS
from guiyi_quant.subing_decision import _wire
from subing_simnow import PRODUCT, PilotError


def read_completed(stream, day, contexts, after):
    """Keep delayed originals identifiable for warmup. Never change their eligibility."""
    context = contexts[PRODUCT]
    contract = context["contract"]
    ends = {freq: {stamp(at) for at in context["expected_" + freq]}
            for freq in ("1m", "30m", "60m")}
    rows = stream.redis.xrange(stream.key(day), min=f"({after}", count=DAILY_LIMIT + 1)
    if len(rows) > DAILY_LIMIT:
        raise PilotError("PORTFOLIO_OBSERVATION_LIMIT")
    result = {}
    for identifier, fields in rows:
        event = ObservationEnvelope.from_json(
            fields.get(b"envelope", fields.get("envelope")), stream_id=_text(identifier)
        )
        frequency = event.channel.rsplit(":", 1)[-1]
        if frequency not in ends or event.channel != f"live:bar:{PRODUCT}:{frequency}":
            continue
        if stream.read_original(day, event.observation_id) != event:
            raise PilotError("PORTFOLIO_OBSERVATION_INVALID")
        if event.notification_eligible:
            end = verify_minute_original(event, PRODUCT, contract, frequency, day)
        else:
            end = verify_minute_provenance(event, PRODUCT, contract, frequency, day)
            if event.timely_for_forward(end, event.confirmed_at):
                raise PilotError("PORTFOLIO_OBSERVATION_INVALID")
        if end not in ends[frequency] or decode_bar(event.data).bar_end != end:
            raise PilotError("PORTFOLIO_OBSERVATION_INVALID")
        key = (end, PRODUCT, frequency)
        if key in result:
            raise PilotError("PORTFOLIO_OBSERVATION_DUPLICATE")
        result[key] = event
    return result, _text(rows[-1][0]) if rows else after


def formal_market_settings():
    """Bind to the fixed minute profile and the facts capture catalog."""
    directory = runtime_directory()
    try:
        minute = read_private_settings_content(directory / "market-minute.env")
        if b"# guiyi-market-source: rqdata_minute" not in minute.splitlines():
            raise ValueError
        settings = runtime_dependency_settings(minute)
        facts = runtime_dependency_settings(
            read_private_settings_content(directory / "project.env")
        )
        database = make_url(normalize_database_url(settings["DATABASE_URL"]))
        root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
        if (
            database != make_url(normalize_database_url(facts["DATABASE_URL"]))
            or root != Path(facts["GUIYI_CANONICAL_DATA_ROOT"])
            or not settings["REDIS_URL"]
        ):
            raise ValueError
    except (ArgumentError, KeyError, ValueError):
        raise PilotError("SUBING_SIMNOW_FORMAL_MARKET_SETTINGS_UNPROVEN") from None
    return settings, database, root


class MarketDay:
    def __init__(self, day):
        settings, database, self.root = formal_market_settings()
        with ExitStack() as resources:
            try:
                redis = Redis.from_url(
                    settings["REDIS_URL"], socket_timeout=5, socket_connect_timeout=5
                )
                resources.callback(redis.close)
                require_formal_minute_binding(redis, database, self.root)
            except (RedisError, ValueError):
                raise PilotError("SUBING_SIMNOW_FORMAL_MINUTE_BINDING_UNPROVEN") from None
            self.stream = ObservationStream(
                FormalMarketReadRedis(redis, database, self.root), kind="completed"
            )
            self.sql = create_engine(database, connect_args={"connect_timeout": 5})
            resources.callback(self.sql.dispose)
            self.contexts, factors = prepare_day(settings, self.sql, day, (PRODUCT,))
            self.context, self.factor = self.contexts[PRODUCT], factors[PRODUCT]
            self.contract = self.context["contract"]
            if not re.fullmatch(r"JM[0-9]{4}", self.contract):
                raise PilotError("SUBING_SIMNOW_PHYSICAL_CONTRACT_UNPROVEN")
            self.operational_products = load_operational_products()
            self.day = day
            self.htdy_identity = SeriesPageQuery(
                SeriesKind.ACTUAL_DOMINANT, PRODUCT, BarFrequency.H1, limit=CONTEXT_BARS
            )
            self.ends = {
                frequency: {stamp(raw) for raw in self.context[f"expected_{frequency}"]}
                for frequency in ("60m", "30m", "1m")
            }
            self.minutes = sorted(self.ends["1m"])
            self.resources = resources.pop_all()
        self.rows, self.cursor = {}, "0-0"
        self.recovered_warmup = {}
        self.recovery_through = None
        self.delayed_through = None
        self.index = 0
        self.facts = None

    def close(self):
        self.resources.close()

    def active(self, now):
        return any(
            stamp(start) <= now < stamp(end) for start, end in self.context["sessions"]
        )

    def verify_session(self):
        contexts, _ = prepare_day(
            {"GUIYI_CANONICAL_DATA_ROOT": self.root}, self.sql, self.day, (PRODUCT,), warmup=False
        )
        if contexts[PRODUCT]["contract"] != self.contract:
            raise PilotError("SIMNOW_SHARED_CONTRACT_CHANGED")
        if contexts[PRODUCT] != self.context:
            raise PilotError("SIMNOW_SHARED_SESSION_CHANGED")

    def reader(self, db):
        return MarketReadService(
            market_data=MarketDataService(
                MarketCatalog(db, self.root), CanonicalMonthlyStore(self.root)
            ),
            phase_resolver=MarketPhaseResolver(db),
            operational_products=self.operational_products,
            live_store=RedisLiveStore(self.stream.redis),
        )

    def load_recovered_warmup(self, missing, now):
        self.recovered_warmup = {}
        self.recovery_through = None
        if not missing:
            return
        store = RedisLiveStore(self.stream.redis)
        try:
            state = store.recovery_state(self.day, PRODUCT, self.contract)
            if (
                state is None
                or not max(at for at, _, _ in missing) <= state.recovered_through <= now
            ):
                raise ValueError
            recovered = {}
            with (
                Session(self.sql, autoflush=False) as db,
                readonly_transaction(db, timeout_seconds=5),
            ):
                reader = self.reader(db)
                for frequency, scheduled in self.ends.items():
                    gaps = {at for at, _, period in missing if period == frequency}
                    if not gaps:
                        continue
                    first, end = min(gaps), max(gaps)
                    limit = sum(first <= at <= end for at in scheduled)
                    window = reader.bars_until(
                        SeriesPageQuery(
                            SeriesKind.ACTUAL_DOMINANT, PRODUCT, BarFrequency(frequency)
                        ),
                        trading_day=self.day,
                        end=end,
                        limit=limit,
                    )
                    if (
                        window.contract != self.contract
                        or window.trading_day != self.day
                        or window.recovery_state != state
                        or window.cutoff != end
                    ):
                        raise ValueError
                    live = {
                        item.bar.bar_end: item.bar
                        for item in store.bar_observations(
                            self.day,
                            PRODUCT,
                            frequency,
                            first,
                            end,
                            inclusive_after=True,
                            expected_contract=self.contract,
                        )
                    }
                    for bar, owner in zip(
                        window.bars, window.bar_contracts, strict=True
                    ):
                        if (
                            bar.bar_end in gaps
                            and bar.trading_day == self.day
                            and owner == self.contract
                            and live.get(bar.bar_end) == bar
                        ):
                            recovered[bar.bar_end, PRODUCT, frequency] = bar
            if (
                recovered.keys() != missing
                or store.recovery_state(self.day, PRODUCT, self.contract) != state
            ):
                raise ValueError
        except (MarketReadWindowError, ValueError, RedisError):
            raise PilotError("SIMNOW_SHARED_COMPLETED_PREFIX_PENDING") from None
        self.recovered_warmup = recovered
        self.recovery_through = state.recovered_through

    def require_recovery_before(self, activation):
        if self.recovery_through is not None and self.recovery_through > activation:
            raise PilotError("SIMNOW_SHARED_RECOVERY_AFTER_ACTIVATION")

    def htdy_signal(self, end, original):
        """Evaluate the official H1 window at its indexed minute-derived original."""
        try:
            with (
                Session(self.sql, autoflush=False) as db,
                readonly_transaction(db, timeout_seconds=5),
            ):
                reader = self.reader(db)
                window = reader.bars_until(
                    self.htdy_identity,
                    trading_day=self.day,
                    end=end,
                    limit=CONTEXT_BARS,
                )
                if (
                    window.trading_day != self.day
                    or window.contract != self.contract
                    or window.cutoff != end
                    or not window.bars
                    or window.bars[-1] != decode_bar(original.data)
                ):
                    raise PilotError("HTDY_SIMNOW_COMPLETED_ORIGINAL_CONFLICT")
                signal = signal_from_window(
                    reader,
                    window,
                    source_id=original.observation_id,
                    observed_at=original.confirmed_at,
                )
        except PilotError:
            raise
        except (HtdyEvaluationError, MarketReadWindowError, ValueError):
            raise PilotError("HTDY_SIMNOW_WINDOW_UNAVAILABLE") from None
        return {
            "source_id": signal.source_id,
            "bar_end": signal.bar_end.isoformat(),
            "observed_at": signal.observed_at.isoformat(),
            "directions": list(signal.directions),
            "contract": signal.contract,
            "previous_bar_end": signal.previous_bar_end.isoformat()
            if signal.previous_bar_end
            else None,
            "input_hash": signal.input_hash,
        }

    def poll(self, now, after, registry, *, capture=False):
        try:
            fresh, self.cursor = read_completed(
                self.stream, self.day, self.contexts, self.cursor
            )
        except RedisError:
            raise PilotError("SUBING_SIMNOW_COMPLETED_STREAM_UNAVAILABLE") from None
        except ValueError as exc:
            if str(exc) in {
                "MARKET_FORMAL_BINDING_INVALID",
                "MARKET_FORMAL_BINDING_UNPROVEN",
            }:
                raise PilotError("SUBING_SIMNOW_FORMAL_MINUTE_BINDING_UNPROVEN") from None
            raise
        if (
            fresh.keys() & self.rows.keys()
            or self.index
            and any(at <= self.minutes[self.index - 1] for at, _, _ in fresh)
        ):
            raise PilotError("SUBING_SIMNOW_COMPLETED_CONFLICT")
        self.rows.update(fresh)
        for end in self.minutes[self.index :]:
            if end > now:
                return
            keys = [
                (end, PRODUCT, frequency)
                for frequency in self.ends
                if end in self.ends[frequency]
            ]
            if not all(
                key in self.rows or (end <= after and key in self.recovered_warmup)
                for key in keys
            ):
                if now - end > timedelta(minutes=2):
                    raise PilotError("SUBING_SIMNOW_COMPLETED_GAP")
                return
            if any(
                self.rows[key].confirmed_at > now for key in keys if key in self.rows
            ):
                raise PilotError("SUBING_SIMNOW_COMPLETED_FROM_FUTURE")
            if any(
                not self.rows[key].notification_eligible and self.rows[key].confirmed_at > after
                for key in keys if key in self.rows
            ):
                raise PilotError("SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION")
            if end <= after:
                for key in keys:
                    event = self.rows.pop(key, None)
                    recovered = self.recovered_warmup.get(key)
                    if (
                        event is not None
                        and recovered is not None
                        and decode_bar(event.data) != recovered
                    ):
                        raise PilotError("SUBING_SIMNOW_COMPLETED_CONFLICT")
                    if key[-1] != "1m":
                        self.factor.step(
                            key[-1], decode_bar(event.data) if event else recovered
                        )
                self.index += 1
                continue
            signal_known_at = max(self.rows[key].confirmed_at for key in keys)
            if end > after and self.facts is None:
                if capture:
                    refresh_facts(registry, self.day, self.contexts, now)
                    now = datetime.now(UTC)
                self.facts = registered_facts(
                    registry, self.day, self.contexts, now, observations=self.rows
                )[PRODUCT]
            htdy = None
            if end in self.ends["60m"] and after < end:
                htdy = self.htdy_signal(end, self.rows[end, PRODUCT, "60m"])
            originals = {key[-1]: self.rows[key].observation_id for key in keys}
            for key in keys:
                event = self.rows.pop(key)
                item = decode_bar(event.data)
                frequency = key[-1]
                if frequency != "1m":
                    self.factor.step(frequency, item)
            self.index += 1
            local = end.astimezone(SH)
            technical = self.factor.observation(
                item,
                local.date() == self.day and (local.hour, local.minute) >= (14, 50),
            )
            structure = _wire(
                dict(
                    self.factor.structure_point or {},
                    hourly=self.factor.hourly,
                    base_regime=self.factor.frame["regime"],
                )
            )
            proof = encode_minute(
                PRODUCT,
                PreparedObservation(event, self.facts, technical, structure),
                self.context,
                end,
                self.day,
                now,
            )
            yield {
                **proof,
                "originals": originals,
                "schedule": {key: self.context[key] for key in SCHEDULE_FIELDS},
                "sessions": self.context["sessions"],
                "signal_known_at": signal_known_at.isoformat(),
                "htdy": htdy,
            }
