"""Native execution for an admitted physical contract."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal, localcontext
from math import isfinite
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from guiyi_quant.newow.decision_adapter import (
    CompletedMarketPayload,
    MarketSource,
)
from guiyi_quant.newow.models import NewowDailyBar
from guiyi_quant.newow.product_contracts import ActionKind, ProductBar, ProductFrequency
from guiyi_quant.reference_trading.adapters import strategy_input_fingerprint

from . import ao_delivery, ao_execution, ao_listing, ec_reviewed
from .cffex_reporting import OPENING_LIMIT_POLICY as CFFEX_OPENING_LIMIT_POLICY
from .codec import digest
from .errors import BacktestError, ExpiryInterrupted
from .execution_ticks import CHANGES, POLICY as TICK_POLICY, bind_native_tick, execution_tick, tick_identity
from .ec_transition import LIMIT_ORDER_POLICIES, bind_native_transition, limit_price as ec_limit_price
from .incremental import VERSION as INCREMENTAL_VERSION
from .incremental import Continuation, capture_native, checkpoint, execution_identity
from .native_products import GUIDED_PRODUCTS
from .native_signal_bars import (
    INTRADAY_AVAILABILITY as AVAILABILITY,
    PUBLISHED_ACCOUNT_SCOPE,
    PUBLISHED_AVAILABILITY_POLICY,
    PUBLISHED_EXECUTION_POLICY,
    PUBLISHED_FREQUENCIES,
    PublishedSignalBar,
    execution_days,
    intraday_endpoints,
    next_intraday_open,
    next_published_open,
    published_schedule,
)
from .native_strategy import strategy_for
from .plus_costs import DatedCostDataSource, DatedCosts, MINIMUM_SIZE_EXECUTION_POLICY, PS_GROSS_OPENING_BUDGET
from .plus_inputs import MINUTE, InputSlice, Minute, NativeConfig, finite, local, native_trading_hours, preflight
from .plus_reconcile import (
    ACCOUNT_BINARY_TOLERANCE,
    MONEY_CONTEXT,
    MONEY_POLICY,
    ZERO,
    AccountWitness,
    candidate_quote,
    metrics,
    money,
    parse_rates,
    raw_money,
    text,
    trade_amounts,
)

AVAILABILITY_POLICY = "historical_completed_5m_plus_2_seconds_v1"
EXECUTION_POLICY_VERSION = "single_physical_long_next_same_session_1m_v1"
ROLL_POLICY_VERSION = "interrupt_single_physical_v1"


def availability_policy(frequency: str) -> str:
    if frequency in PUBLISHED_FREQUENCIES:
        return PUBLISHED_AVAILABILITY_POLICY
    return AVAILABILITY_POLICY if frequency == "5m" else f"historical_completed_{frequency}_plus_2_seconds_v1"


class LicenseChannel:
    """Allow the pinned vendor runtime to verify entitlement without data fallback."""

    def __init__(self):
        self.inside = False
        self.calls = 0
        self.blocked = False
        self.granted_transport = False
        self.active = True
        self.error: str | None = None

    def audit(self, event, _):
        if self.active and not self.inside and event in {
            "socket.connect", "socket.sendto", "socket.getaddrinfo",
            "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
        }:
            self.blocked = True
            raise BacktestError("PLUS_NON_LICENSE_NETWORK_BLOCKED")

    @contextmanager
    def guard(self):
        from requests import RequestException, Session

        original = Session.request
        channel = self

        def request(session, method, url, **kwargs):
            target = urlsplit(url)
            if (
                self.calls or method.upper() != "GET" or target.scheme != "https"
                or target.netloc != "www.ricequant.com"
                or target.path != "/api/rqlicense/rqsdk/get_permissions"
                or target.query or target.fragment
                or kwargs.get("params", {}).get("permission_id") != "rqsdk__mod_backtest_future"
            ):
                self.blocked = True
                raise BacktestError("PLUS_NON_LICENSE_NETWORK_BLOCKED")
            self.calls += 1
            self.inside = True
            try:
                kwargs.update(timeout=10, allow_redirects=False, verify=True)
                response = original(session, method, url, **kwargs)
                if response.status_code != 200:
                    self.error = "PLUS_LICENSE_UNVERIFIED"
                    raise BacktestError(self.error)
                self.granted_transport = True
                return response
            except RequestException:
                self.error = "PLUS_LICENSE_SERVICE_UNREACHABLE"
                raise BacktestError(self.error) from None
            finally:
                self.inside = False

        sys.addaudithook(channel.audit)
        Session.request = request
        try:
            yield
        finally:
            Session.request = original
            self.active = False


class SubmissionPrice:
    """Delegate native pricing except for the market order's admission quote."""
    def __init__(self, native):
        self.native = native
        self.override: tuple[str, float] | None = None

    @contextmanager
    def freeze(self, contract: str, price: Decimal):
        self.override = (contract, float(price))
        try:
            yield
        finally:
            self.override = None

    def get_last_price(self, contract):
        if self.override is not None:
            if contract != self.override[0]:
                raise BacktestError("PLUS_FOREIGN_CONTRACT_DURING_SUBMISSION")
            return self.override[1]
        return self.native.get_last_price(contract)

    def __getattr__(self, attribute):
        return getattr(self.native, attribute)


def _bar_input(rows: list[Minute], revision: str, config: NativeConfig, owner: str) -> CompletedMarketPayload:
    first, last = rows[0], rows[-1]
    bar = NewowDailyBar(
        product=config.product, physical_contract=config.contract, segment_id=owner,
        trading_day=last.session.day, bar_end=last.end, open=first.open,
        high=max(row.high for row in rows), low=min(row.low for row in rows),
        close=last.close, volume=sum(row.volume for row in rows), open_interest=last.open_interest,
        source_identity=revision, observation_eligible=last.session.day >= config.start,
        completed=True, series_kind="physical_futures",
    )
    return CompletedMarketPayload(
        ProductBar(bar, ProductFrequency(config.signal_frequency), series_kind="physical_futures"),
        MarketSource.RQALPHA_PLUS, revision, f"{config.contract}:1m:{last.end.isoformat()}", owner,
        (last.session.start, last.session.end), last.end + AVAILABILITY,
        availability_policy(config.signal_frequency),
        confirmed_at=last.end + AVAILABILITY, observed_at=last.end, turnover=sum((row.turnover for row in rows), ZERO),
    )


def _published_payload(
    item: PublishedSignalBar, session, revision: str, config: NativeConfig, owner: str,
) -> CompletedMarketPayload:
    official = item.bar
    bar = NewowDailyBar(
        product=config.product, physical_contract=config.contract, segment_id=owner,
        trading_day=official.trading_day, bar_end=official.bar_end, open=official.open,
        high=official.high, low=official.low, close=official.close, volume=int(official.volume),
        open_interest=int(official.open_interest) if official.open_interest is not None else None,
        source_identity=item.source_sha256, observation_eligible=not item.warmup_only and official.trading_day >= config.start,
        completed=True, series_kind="physical_futures",
    )
    return CompletedMarketPayload(
        ProductBar(bar, ProductFrequency(config.signal_frequency), series_kind="physical_futures"),
        MarketSource.RQALPHA_PLUS, revision,
        f"{item.archive_sha256 or 'warmup'}:{item.partition_sha256}:{item.source_sha256}", owner,
        (session.start, session.end), item.available_at, PUBLISHED_AVAILABILITY_POLICY,
        confirmed_at=item.available_at, observed_at=item.available_at, turnover=official.turnover,
    )


def _candidate(payload: CompletedMarketPayload, delay: int = 0) -> datetime | None:
    # The order callback is tagged with the predecessor's close/open boundary.
    # That minute's close is unavailable at the modeled order time.
    return next_intraday_open(payload.available_at, payload.session[1], delay)


def _config(native: NativeConfig, packet: InputSlice, engine_start):
    from rqalpha.const import PERSIST_MODE, RUN_TYPE
    from rqalpha.utils import RqAttrDict
    from rqalpha.utils.config import default_config

    # Use the installed Plus defaults, without local project/user overrides.
    cfg = RqAttrDict(default_config())
    base = cfg.base
    base.start_date, base.end_date = engine_start, next(reversed(packet.days))
    base.data_bundle_path = str(packet.root)
    base.frequency, base.run_type = "1m", RUN_TYPE.BACKTEST
    base.accounts, base.init_positions, base.future_info = {"FUTURE": float(native.initial_capital)}, [], {}
    base.rqdatac_uri = "disabled"
    base.auto_update_bundle = base.persist = base.forced_liquidation = False
    base.partial_fill_on_insufficient_cash = False
    base.capital_gain_tax_rate = 0
    base.futures_time_series_trading_parameters = True
    base.persist_mode = PERSIST_MODE.REAL_TIME
    cfg.extra.log_level = "error"
    cfg.extra.log_file = None
    allow = {"ricequant_data", "sys_simulation", "sys_accounts", "sys_risk", "sys_transaction_cost", "sys_analyser"}
    for name in cfg.mod.__dict__:
        cfg.mod.__dict__[name].enabled = name in allow
    cfg.mod.ricequant_data.tick_type = "h5"
    cfg.mod.ricequant_data.night_trading = True
    cfg.mod.sys_accounts.futures_settlement_price_type = "settlement"
    cfg.mod.sys_simulation.update({
        "matching_type": "next_bar", "signal": False, "price_limit": True, "volume_limit": True,
        "volume_percent": 1, "inactive_limit": True, "slippage_model": "TickSizeSlippage",
        "slippage": native.slippage_ticks, "management_fee": [],
    })
    cfg.mod.sys_transaction_cost.update({"futures_commission_multiplier": float(native.commission_multiplier)})
    cfg.mod.sys_analyser.update({"benchmark": None, "record": True, "output_file": None,
                                "report_save_path": None, "plot": False, "plot_save_file": None})
    return cfg


def _input_identity(packet: InputSlice, costs: DatedCosts, signal_publications=()) -> str:
    identity = {"market_slice": packet.slice_hash, "cost_rows": costs.rows_sha256}
    if signal_publications:
        identity["signal_publications"] = digest(signal_publications)
        identity["native_account_scope"] = PUBLISHED_ACCOUNT_SCOPE
        identity["dated_cost_trading_days"] = [day.isoformat() for day in costs.rows]
    return digest(identity)


def instrument_identity(ins, product: str) -> str:
    spec = GUIDED_PRODUCTS[product]
    return digest({
        "contract": ins.order_book_id, "exchange": ins.exchange, "listed": ins.listed_date.isoformat(),
        "expiry": ins.de_listed_date.isoformat(), "tick": text(spec.tick), "multiplier": spec.multiplier,
        "trading_hours": [[w.start.isoformat(), w.end.isoformat()] for w in ins.trading_hours],
        **({"tick_policy_version": TICK_POLICY} if product in CHANGES else {}),
    })


class CheckedRun:
    def checked(self, callback):
        def invoke(*args):
            try:
                # Installed Plus imports stock APIs which set the ambient precision to 10.
                with localcontext(MONEY_CONTEXT):
                    return callback(*args)
            except BacktestError as exc:
                self.error = exc.code
                if isinstance(exc, ExpiryInterrupted):
                    self.interruption = exc
                raise
        return invoke


class NativeRun(CheckedRun):
    def __init__(self, packet: InputSlice, config: NativeConfig, run_id: str, admit: Callable[[dict], None],
                 license_channel: LicenseChannel, costs: DatedCosts, identity: str | None = None,
                 continuation: Continuation | None = None, *, signal_through: date | None = None):
        self.packet = packet
        self.config = config
        self.run_id = run_id
        self.admit = admit
        self.license_channel = license_channel
        self.costs = costs
        self.execution_identity = identity
        self.continuation = continuation
        self.ec_transition = None
        self.limit_orders = costs is not None and costs.order_policy in (
            *LIMIT_ORDER_POLICIES, ao_listing.POLICY, ao_execution.POLICY, ec_reviewed.POLICY,
        )
        self.ao_dated_orders = costs is not None and costs.order_policy == ao_execution.POLICY
        opening_budget = costs.opening_budget if costs is not None else None
        self.gross_opening_budget = (opening_budget.days
                                     if opening_budget is not None and opening_budget.policy in {PS_GROSS_OPENING_BUDGET, CFFEX_OPENING_LIMIT_POLICY} else None)
        self.native_checkpoint: dict | None = None
        self.first_evaluation_state: dict | None = None
        self.contract = config.contract
        self.strategy = strategy_for(config.strategy_id)
        self.state = self.strategy.seed()
        frequency = config.signal_frequency
        self.publication_signals = frequency in PUBLISHED_FREQUENCIES
        self.daily_signal_execution_proofs: list[dict] = []
        self.weekly_maintenance_signal_proofs: list[dict] = []
        self.legacy_daily_signal_proofs: list[dict] = []
        self.legacy_weekly_signal_proofs: list[dict] = []
        self.signal_through = signal_through or config.end
        initial_session = next(session for session in packet.sessions if session.day >= config.start)
        self.signal_warmup = ()
        if self.publication_signals:
            if continuation is not None:
                raise BacktestError("BACKTEST_INCREMENTAL_SIGNAL_PERIOD_UNSUPPORTED")
            published = published_schedule(
                packet, frequency, config.signal_publications, self.signal_through, activation_start=initial_session.day,
            )
            self.daily_signal_execution_proofs = [
                {"contract": self.contract, "signal_source": "rqdata_exchange_daily", "execution_source": "rqalpha_plus_1m",
                 **item.proof()}
                for item in published.values() if item.execution_minutes is not None
            ]
            self.weekly_maintenance_signal_proofs = [
                {"contract": self.contract, **item.proof()} for item in published.values() if item.maintenance_readback
            ]
            self.legacy_daily_signal_proofs = [
                {"contract": self.contract, **item.proof()} for item in published.values() if item.legacy_daily_readback
            ]
            self.legacy_weekly_signal_proofs = [
                {"contract": self.contract, **item.proof()} for item in published.values() if item.legacy_weekly_readback
            ]
            self.signal_warmup = tuple(item for item in published.values() if item.warmup_only)
            self.published = {stamp: item for stamp, item in published.items() if not item.warmup_only}
            self.signal_ends = self.published.keys()
            self.order_sessions = tuple(session for session in packet.sessions if session.day <= self.signal_through)
        else:
            self.signal_ends = intraday_endpoints(packet.sessions, frequency)
        self.rows: list[Minute] = []
        self.pending: CompletedMarketPayload | None = None
        self.pending_publications: deque[CompletedMarketPayload] = deque()
        self.outstanding: tuple[object, dict] | None = None
        self.awaiting_submission: tuple[ActionKind, CompletedMarketPayload, datetime, dict] | None = None
        self.fills: list[dict] = []
        self.attempts: list[dict] = []
        self.equity: list[dict] = []
        self.bars: list[dict] = []
        self.markers: list[dict] = []
        self.hints: list[dict] = []
        self.settlements: list[dict] = []
        self.pre_settlement_account: dict | None = None
        self.fills_hash = strategy_input_fingerprint({"run_id": run_id, "native_fills": []})
        self.account_as_of = packet.sessions[0].start
        self.execution_days = execution_days(config, packet)
        self.execution_day_set = frozenset(self.execution_days)
        self.engine_start = next(day for day in self.execution_days if continuation is None or day > continuation.through)
        self.visited = (stamp for stamp, row in packet.minutes.items() if row.session.day >= self.engine_start)
        self.executed_minutes = 0
        self.peak = config.initial_capital
        self.evaluation_days = [day.isoformat() for day in packet.days if day >= config.start]
        self.initial_session = initial_session.start
        self.started = False
        self.error: str | None = None
        self.interruption: ExpiryInterrupted | None = None

    def init(self, _):
        from rqalpha import api
        from rqalpha.const import INSTRUMENT_TYPE, MARKET, MATCHING_TYPE
        from rqalpha.core.events import EVENT
        from rqalpha.environment import Environment
        from rqalpha.mod.rqalpha_mod_sys_simulation.simulation_broker import SimulationBroker
        from rqalpha_mod_ricequant_data.data_sources.bundle_data_source import BundleDataSource

        self.env = env = Environment.get_instance()
        if (
            not isinstance(env.data_source, BundleDataSource) or not isinstance(env.broker, SimulationBroker)
            or env.rqdatac_init or env.config.mod.sys_simulation.matching_type is not MATCHING_TYPE.NEXT_BAR_OPEN
            or (env.config.base.start_date, env.config.base.end_date) != (
                self.engine_start, next(reversed(self.packet.days))
            )
        ):
            raise BacktestError("PLUS_NATIVE_RUNTIME_CONTRACT_MISMATCH")
        if not self.license_channel.granted_transport:
            raise BacktestError("PLUS_LICENSE_UNVERIFIED")
        ins = env.data_proxy.instrument(self.contract)
        spec = GUIDED_PRODUCTS[self.config.product]
        if (
            ins is None or ins.type != INSTRUMENT_TYPE.FUTURE or ins.exchange != spec.exchange or ins.market is not MARKET.CN
            or ins.order_book_id != self.contract or ins.underlying_symbol != self.config.product.upper()
            or ins.listed_date.date() > next(iter(self.packet.days))
            or ins.de_listed_date.date() < next(reversed(self.packet.days))
        ):
            raise BacktestError("PLUS_PHYSICAL_CONTRACT_OUTSIDE_LIFETIME")
        if tuple((window.start, window.end) for window in ins.trading_hours) != native_trading_hours(self.contract):
            raise BacktestError("PLUS_NATIVE_INSTRUMENT_SESSIONS_UNVERIFIED")
        self.expiry = ins.de_listed_date.date()
        if any(facts.delivery_settlement and day != self.expiry for day, facts in self.packet.days.items()):
            raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
        self.owner = f"rqalpha_plus:{self.contract}:{ins.listed_date.date().isoformat()}"
        multiplier = finite(ins.contract_multiplier, positive=True)
        if multiplier != spec.multiplier:
            raise BacktestError("PLUS_NATIVE_CONTRACT_SPEC_UNVERIFIED")
        bind_native_tick(env, ins, self.config.product, "PLUS_NATIVE_CONTRACT_SPEC_UNVERIFIED")
        self.multiplier = int(multiplier)
        self.instrument_identity = instrument_identity(ins, self.config.product)
        if self.continuation is not None and self.continuation.checkpoint.get("instrument") != self.instrument_identity:
            raise BacktestError("BACKTEST_INCREMENTAL_PREFIX_CHANGED")
        self.instrument = ins
        self.cost_data_source = DatedCostDataSource(env.data_source, self.costs)
        env.set_data_source(self.cost_data_source)
        env.data_proxy._data_source = self.cost_data_source
        self.ec_transition = bind_native_transition(env, self.contract, self.packet.days)
        self.rates = {
            day: parse_rates(env.data_proxy.get_futures_trading_parameters(self.contract, datetime.combine(day, datetime.min.time())))
            for day in self.execution_days
        }
        for day in self.execution_days:
            facts = self.packet.days[day]
            settlement = env.data_proxy.get_settle_price(self.contract, datetime.combine(day, datetime.min.time()))
            if finite(settlement, positive=True) != facts.settlement:
                raise BacktestError("PLUS_NATIVE_SETTLEMENT_PRICE_MISMATCH")
        self.witness = AccountWitness(self.config.initial_capital, self.contract, self.multiplier)
        self.board = SubmissionPrice(env.price_board)
        env.set_price_board(self.board)
        env.data_proxy._price_board = self.board
        env.event_bus.add_listener(EVENT.TRADE, self.checked(self.fill))
        env.event_bus.add_listener(EVENT.PRE_BAR, self.checked(self.guard_candidate))
        env.event_bus.add_listener(EVENT.PRE_SETTLEMENT, self.checked(self.pre_settlement))
        env.event_bus.add_listener(EVENT.POST_SETTLEMENT, self.checked(self.post_settlement))
        api.subscribe(self.contract)
        if self.continuation is not None:
            self.continuation.restore(self)
        if self.execution_identity is not None:
            env.event_bus.add_listener(EVENT.POST_STRATEGY_RUN, self.checked(self.capture_boundary))
        snapshot = self.packet.snapshot()
        snapshot.update(self.costs.snapshot())
        snapshot["data_files"]["dated_cost_profile.json"] = self.costs.artifact_sha256
        snapshot["input_sha256"] = _input_identity(self.packet, self.costs, self.config.signal_publications)
        snapshot.update({
            "decision_policy": self.strategy.decision_policy,
            "research_profile_id": self.strategy.research_profile(self.config.product, self.config.signal_frequency),
            "evaluation_trading_days": self.evaluation_days,
            "physical_contract": self.contract, "contract_expiry": self.expiry.isoformat(),
            "tick_size": text(execution_tick(self.config.product, self.execution_days[0])),
            "contract_multiplier": self.multiplier, **tick_identity(self.config.product, self.execution_days[-1]),
            "source_instrument": spec.exchange,
            "execution_policy_version": MINIMUM_SIZE_EXECUTION_POLICY if self.config.minimum_order_size else EXECUTION_POLICY_VERSION,
            "roll_policy_version": ROLL_POLICY_VERSION, "money_policy": MONEY_POLICY,
            "availability_policy": availability_policy(self.config.signal_frequency),
            "execution_delay_minutes": self.config.execution_delay_minutes,
            "effective_costs": {day.isoformat(): {
                name: text(value) if isinstance(value, Decimal) else value for name, value in rates.items()
            } for day, rates in self.rates.items()},
        })
        if self.config.minimum_order_size:
            snapshot["order_size_policy"] = MINIMUM_SIZE_EXECUTION_POLICY
        if self.publication_signals:
            snapshot.update(signal_publications_sha256=digest((self.config.signal_publications,)),
                            signal_execution_policy=PUBLISHED_EXECUTION_POLICY,
                            native_account_scope=PUBLISHED_ACCOUNT_SCOPE,
                            native_account_trading_days=self.evaluation_days,
                            signal_warmup_scopes=sorted({item.proof_scope for item in self.signal_warmup}))
        if self.execution_identity is not None:
            snapshot["continuation_policy"] = INCREMENTAL_VERSION
        if self.continuation is not None:
            snapshot["incremental"] = {
                "source_run_id": self.continuation.run_id, "through": self.continuation.through.isoformat(),
            }
        self.admit(snapshot)
        self.started = True

    @property
    def account(self):
        return self.env.get_account(self.contract)

    def seed_published_warmup(self, through: datetime) -> None:
        if (self.witness.open_fill is not None or self.account_as_of > through
                or any(item.available_at > through for item in self.signal_warmup)):
            raise BacktestError("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID")
        revision = self.execution_identity or self.packet.dataset_revision
        prefix_available_at = self.account_as_of
        warmup, self.signal_warmup = self.signal_warmup, ()
        for item in warmup:
            # Consume an ordered formula prefix once all input up to each bar is known.
            prefix_available_at = max(prefix_available_at, item.available_at)
            session = self.packet.minutes[item.bar.bar_end].session
            self.pending = _published_payload(
                replace(item, available_at=prefix_available_at), session, revision, self.config, self.owner,
            )
            self.advance(prefix_available_at, trading=False)

    def advance_publications(self, at: datetime | None) -> None:
        while self.pending_publications and (at is None or self.pending_publications[0].available_at <= at):
            payload = self.pending_publications.popleft()
            self.pending = payload
            self.advance(payload.available_at if at is None else at, trading=at is not None)

    def finish_signals(self) -> None:
        # Late terminal publications still enter analysis at their own clock.
        self.advance_publications(None)
        if self.pending is not None:
            self.advance(self.pending.available_at, trading=False)

    def advance(self, at: datetime, *, trading: bool) -> None:
        payload = self.pending
        if payload is None or payload.available_at > at:
            return
        self.pending = None
        eligible = payload.bar.bar.observation_eligible
        if eligible and self.publication_signals:
            if self.signal_warmup:
                self.seed_published_warmup(payload.available_at)
            self.account_as_of = max(self.account_as_of, self.initial_session)
        position = Decimal(self.witness.open_fill is not None)
        self.state, decision = self.strategy.advance(
            self.state, payload, scope_id=self.execution_identity or self.run_id,
            config_revision=self.execution_identity or self.packet.slice_hash,
            account_as_of=self.account_as_of, fill_prefix_ref=self.fills_hash,
            position=position, position_contract=self.contract,
        )
        if not eligible:
            return
        if self.first_evaluation_state is None:
            self.first_evaluation_state = {
                "contract": self.contract, "trading_day": payload.bar.bar.trading_day.isoformat(),
                "completed_at": local(payload.bar.bar.bar_end).isoformat(),
                "signal_available_at": payload.available_at.isoformat(),
                "state": decision.state.value,
                "action": decision.main_action.value if decision.main_action else None,
            }
        bar = payload.bar.bar
        self.bars.append({"at": local(bar.bar_end).isoformat(), "open": text(bar.open),
                          "high": text(bar.high), "low": text(bar.low), "close": text(bar.close),
                          "trading_day": bar.trading_day.isoformat(), "contract": self.contract})
        self.hints.extend({"kind": hint.kind, "hint_id": hint.hint_id, "contract": self.contract,
                           "bar_end": local(hint.bar_end).isoformat(),
                           "known_at": max(hint.known_at, payload.available_at).isoformat(),
                           "anchor_price": text(hint.anchor_price) if hint.anchor_price is not None else None,
                           "quantity_effect": hint.quantity_effect}
                          for hint in getattr(decision, "hints", ()))
        if decision.main_action is None:
            return
        reason = decision.reason
        delay = self.config.execution_delay_minutes
        opening = (next_published_open(self.order_sessions, payload.available_at, delay)
                   if self.publication_signals else _candidate(payload, delay))
        attempt = {
            "signal_id": decision.decision_id, "action": decision.main_action.value, "reason": reason,
            "signal_bar_end": local(bar.bar_end).isoformat(), "signal_observed_at": payload.observed_at.isoformat(),
            "signal_confirmed_at": payload.confirmed_at.isoformat(), "signal_available_at": payload.available_at.isoformat(),
            "effective_after": payload.available_at.isoformat(), "input_ref": decision.input_ref,
            "formula_versions": decision.formula_versions, "product_profiles": decision.profiles,
            "contract": self.contract, "trading_day": bar.trading_day.isoformat(),
        }
        if self.publication_signals:
            attempt["signal_execution_policy"] = PUBLISHED_EXECUTION_POLICY
            if opening is not None:
                attempt["execution_trading_day"] = self.packet.minutes[opening + MINUTE].session.day.isoformat()
        self.attempts.append(attempt)
        self.markers.append({"at": local(bar.bar_end).isoformat(), "kind": decision.main_action.value,
                             "price": text(bar.close), "label": decision.main_action.value,
                             "signal_id": decision.decision_id, "contract": self.contract})
        if self.publication_signals and self.awaiting_submission is not None:
            queued_action = self.awaiting_submission[0]
            opposing_position_action = (
                decision.main_action != queued_action and reason in {"NO_CONFIRMED_POSITION", "POSITION_ALREADY_LONG"}
            )
            if decision.execution_candidate or opposing_position_action:
                raise BacktestError("PLUS_SIGNAL_PUBLICATION_EXECUTION_CONFLICT")
        if not decision.execution_candidate:
            return
        if opening is None:
            attempt["reason"] = ("NO_VERIFIED_NATIVE_SESSION_CANDIDATE" if self.publication_signals
                                 else "NO_SAME_SESSION_CANDIDATE")
            return
        if not trading or at > opening or self.awaiting_submission is not None:
            raise BacktestError("PLUS_NATIVE_ORDER_CALLBACK_MISSING")
        self.awaiting_submission = (decision.main_action, payload, opening, attempt)

    def opening_fill_prefix(self) -> list[dict]:
        return self.fills

    def gross_opening_status(self, day: date) -> tuple[int | None, int]:
        if self.gross_opening_budget is None or day not in self.gross_opening_budget:
            raise BacktestError("PLUS_DAILY_OPENING_BUDGET_STATE_INVALID")
        _, limit = self.gross_opening_budget[day]
        opened = 0
        trading_day = day.isoformat()
        # Native callbacks append in trading-day order and settled restores
        # carry the reconciled prefix. Only today's suffix counts.
        for row in reversed(self.opening_fill_prefix()):
            if row["trading_day"] != trading_day:
                break
            if row["contract"] == self.contract and row["position_effect"] == "OPEN":
                opened += row["quantity"]
        return limit, opened

    def submit(self, action: ActionKind, payload: CompletedMarketPayload, opening: datetime, attempt: dict) -> None:
        reference = payload.bar.bar.close
        attempt.update(candidate_open_at=opening.isoformat(), candidate_bar_end=(opening + MINUTE).isoformat(),
                       modeled_order_at=opening.isoformat(), order_reference_price=text(reference))
        source_day = self.packet.days.get(payload.bar.bar.trading_day)
        if (source_day is not None and source_day.verified_carry_price == reference
                and not source_day.limit_down <= reference <= source_day.limit_up):
            attempt["reason"] = "OBSERVATION_ONLY_CARRY_REFERENCE"
            return
        from rqalpha import api

        arguments = {}
        freeze_price = reference
        day = self.env.trading_dt.date()
        buying = action is ActionKind.BUILD
        if self.ao_dated_orders and buying and ao_delivery.opening_prohibited(self.contract, day, opening):
            attempt["reason"] = "AO_DELIVERY_OPEN_BLOCKED"
            return
        quantity = 1 if buying else self.witness.open_fill["quantity"]
        if self.ao_dated_orders or (self.config.minimum_order_size and not self.limit_orders):
            buy_minimum, sell_minimum, maximum = self.costs.minimum_market_bounds[day]
            if buying:
                quantity = buy_minimum
            elif not sell_minimum <= quantity <= maximum:
                attempt["reason"] = "DATED_CLOSE_ORDER_QUANTITY_LIMIT"
                return
        if self.ao_dated_orders and not ao_delivery.order_quantity_valid(self.contract, day, quantity):
            attempt["reason"] = "AO_DELIVERY_ORDER_MULTIPLE_UNVERIFIED"
            return
        attempt["order_quantity"] = quantity
        if buying and self.gross_opening_budget is not None:
            if self.outstanding is not None:
                raise BacktestError("PLUS_DAILY_OPENING_BUDGET_STATE_INVALID")
            limit, opened = self.gross_opening_status(day)
            attempt.update(gross_daily_open_cap=limit, gross_opened_lots_at_submit=opened)
            if limit is not None and opened + quantity > limit:
                attempt["reason"] = "DATED_GROSS_DAILY_OPENING_LIMIT"
                return
        if self.limit_orders:
            from rqalpha.model.order import LimitOrder

            facts = self.packet.days[day]
            policy = self.costs.order_policy
            if self.ao_dated_orders:
                freeze_price = ao_execution.limit_price(day, facts, buy=buying)
            elif policy == ec_reviewed.POLICY:
                freeze_price = facts.limit_up if buying else facts.limit_down
            else:
                price_for_order = ao_listing.limit_price if policy == ao_listing.POLICY else ec_limit_price
                freeze_price = price_for_order(day, facts, buy=buying, policy=policy)
            arguments["style"] = LimitOrder(float(freeze_price))
            raw_money(ZERO, self.account.frozen_cash, account=True)
        with self.board.freeze(self.contract, reference):
            if buying:
                order = api.buy_open(self.contract, quantity, **arguments)
            else:
                position, = (p for p in self.account.get_positions() if p.quantity)
                order = api.sell_close(self.contract, quantity, close_today=position.today_quantity == quantity, **arguments)
        if not order:
            attempt["reason"] = "NATIVE_ORDER_REJECTED"
            return
        if (isinstance(order, list) or local(order.datetime) != opening or order.order_book_id != self.contract
                or order.quantity != quantity):
            raise BacktestError("PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
        attempt.update(native_order_id=str(order.order_id), native_order_at=local(order.datetime).isoformat(),
                       native_order_trading_at=local(order.trading_datetime).isoformat(),
                       native_frozen_price=raw_money(freeze_price, order.frozen_price))
        if self.limit_orders:
            if order.type.name != "LIMIT" or Decimal(str(order.price)) != freeze_price:
                raise BacktestError("PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
            reserve = ZERO
            if not order.is_final():
                reserve = finite(order.estimated_transaction_cost)
                if action is ActionKind.BUILD:
                    reserve += freeze_price * self.multiplier * quantity * self.rates[day]["margin"]
            attempt.update(order_type=order.type.name, order_limit_price=text(freeze_price),
                           native_order_status=order.status.name,
                           native_frozen_cash_after_submit=raw_money(reserve, self.account.frozen_cash, account=True))
        self.outstanding = order, attempt

    def cancel_candidate(self, order, attempt) -> None:
        self.env.broker.cancel_order(order)
        if self.limit_orders:
            if order.status.name != "CANCELLED":
                raise BacktestError("PLUS_NATIVE_ORDER_CANCELLATION_UNVERIFIED")
            attempt.update(native_order_status=order.status.name,
                           native_frozen_cash_after_cancel=raw_money(ZERO, self.account.frozen_cash, account=True))

    def guard_candidate(self, _) -> None:
        # In PRE_BAR the native candidate is available to the matcher. A
        # slippage-adjusted quote beyond the limit must be canceled before it
        # reaches the native BAR matcher, which checks the raw open first.
        if self.outstanding is None:
            return
        order, attempt = self.outstanding
        stamp = local(self.env.calendar_dt)
        if stamp.isoformat() != attempt["candidate_bar_end"]:
            raise BacktestError("PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
        candidate = self.packet.minutes.get(stamp)
        if candidate is None:
            raise BacktestError("PLUS_NATIVE_CANDIDATE_MINUTE_MISSING")
        _, reason = candidate_quote(
            candidate, self.packet.days[candidate.session.day],
            execution_tick(self.config.product, candidate.session.day), self.config.slippage_ticks,
            buying=attempt["action"] == ActionKind.BUILD.value,
        )
        if self.config.minimum_order_size and candidate.volume < order.quantity and reason is None:
            reason = "INSUFFICIENT_VOLUME_FOR_FULL_ORDER"
        if reason and not order.is_final():
            self.cancel_candidate(order, attempt)
            attempt["candidate_guard"] = reason

    def fill(self, event) -> None:
        trade = event.trade
        if self.outstanding is None:
            if getattr(event, "order", None) is None and self.witness.open_fill and self.env.trading_dt.date() == self.expiry:
                raise BacktestError("ROLLOVER_INTERRUPTED")
            raise BacktestError("PLUS_UNEXPECTED_NATIVE_FILL")
        order, attempt = self.outstanding
        stamp = local(trade.datetime)
        modeled = datetime.fromisoformat(attempt["candidate_open_at"])
        native_trading = local(trade.trading_datetime)
        candidate = self.packet.minutes.get(stamp)
        prior = self.witness.open_fill
        quantity = order.quantity
        effect = "OPEN" if attempt["action"] == "BUILD" else (
            "CLOSE_TODAY" if prior is not None and prior["day"] == native_trading.date() else "CLOSE"
        )
        if (
            trade.order_id != order.order_id or trade.order_book_id != self.contract
            or trade.last_quantity != quantity or trade.position_direction.name != "LONG"
            or trade.position_effect.name != effect or trade.side.name != ("BUY" if effect == "OPEN" else "SELL")
            or stamp != modeled + MINUTE or candidate is None or candidate.session.day != native_trading.date()
            or native_trading.date().isoformat() != attempt.get("execution_trading_day", attempt["trading_day"])
            or (effect != "OPEN" and trade.close_today_amount != quantity * int(effect == "CLOSE_TODAY"))
        ):
            raise BacktestError("PLUS_NATIVE_TRADE_IDENTITY_OR_TIME_MISMATCH")
        if effect == "OPEN" and self.gross_opening_budget is not None:
            limit, opened = self.gross_opening_status(native_trading.date())
            if ("gross_daily_open_cap" not in attempt or attempt["gross_daily_open_cap"] != limit
                    or attempt.get("gross_opened_lots_at_submit") != opened
                    or (limit is not None and opened + quantity > limit)):
                raise BacktestError("PLUS_NATIVE_DAILY_OPENING_BUDGET_MISMATCH")
        price, fee = trade_amounts(
            self.rates[candidate.session.day], effect, candidate, self.packet.days[candidate.session.day],
            execution_tick(self.config.product, candidate.session.day), self.multiplier,
            slippage=self.config.slippage_ticks,
            commission_multiplier=self.config.commission_multiplier,
        )
        fee *= quantity
        row = {
            "signal_id": attempt["signal_id"], "contract": self.contract, "position_effect": effect,
            "side": trade.side.name, "quantity": quantity, "direction": "LONG", "modeled_fill_at": modeled.isoformat(),
            "native_fill_at": stamp.isoformat(), "native_fill_trading_at": native_trading.isoformat(),
            "native_order_at": attempt["native_order_at"], "native_order_id": str(order.order_id),
            "native_trade_id": str(trade.exec_id), "trading_day": candidate.session.day.isoformat(),
            "native_close_today_amount": trade.close_today_amount, "price": text(price), "fee": text(money(fee)),
            "native_amounts": {"price": raw_money(price, trade.last_price), "fee": raw_money(fee, trade.transaction_cost),
                               "commission": raw_money(fee, trade.commission), "tax": raw_money(ZERO, trade.tax)},
        }
        self.fills.append(row)
        self.fills_hash = strategy_input_fingerprint({"prior": self.fills_hash, "fill": row})
        self.account_as_of = stamp
        self.witness.trade(row, candidate.session.day, price, fee)
        if self.limit_orders:
            attempt.update(native_order_status=order.status.name,
                           native_frozen_cash_after_fill=raw_money(ZERO, self.account.frozen_cash, account=True))
        self.markers.append({"at": modeled.isoformat(), "kind": "ENTRY" if effect == "OPEN" else "EXIT",
                             "price": text(price), "label": effect, "signal_id": attempt["signal_id"],
                             "native_trade_id": row["native_trade_id"], "contract": self.contract})

    def close_for_delivery(self, at: datetime, source: Minute) -> None:
        position = self.witness.open_fill
        day = source.session.day
        if (position is None or self.outstanding is not None or self.awaiting_submission is not None
                or not ao_delivery.opening_prohibited(self.contract, day, at)
                or not ao_delivery.adjustment_required(self.contract, day, position["quantity"])):
            return
        reference = self.packet.minutes.get(at - MINUTE)
        following = self.packet.minutes.get(at + MINUTE)
        if reference is None or following is None or reference.session != source.session or following.session != source.session:
            return
        payload = _bar_input([reference], self.packet.dataset_revision, self.config, self.owner)
        if payload.available_at >= at:
            raise BacktestError("PLUS_AO_DELIVERY_REFERENCE_UNVERIFIED")
        available_at = payload.available_at.isoformat()
        attempt = {
            "signal_id": digest({"run": self.execution_identity or self.run_id, "delivery_close_at": at.isoformat()}),
            "role": ao_delivery.CLOSE_ROLE, "action": ActionKind.CLEAR.value, "contract": self.contract,
            "trading_day": day.isoformat(), "signal_bar_end": reference.end.isoformat(),
            "signal_available_at": available_at, "effective_after": available_at,
            "order_reference_available_at": available_at,
        }
        self.attempts.append(attempt)
        self.submit(ActionKind.CLEAR, payload, at, attempt)

    def handle_bar(self, _, bars) -> None:
        env = self.env
        at = local(env.calendar_dt)
        if next(self.visited, None) != at:
            raise BacktestError("PLUS_NATIVE_CALLBACK_MINUTE_COVERAGE_MISMATCH")
        self.executed_minutes += 1
        source = self.packet.minutes[at]
        bar = bars[self.contract]
        if (
            env.trading_dt.date() != source.session.day or local(bar.datetime) != at
            or any(finite(getattr(bar, key), positive=True) != getattr(source, key)
                   for key in ("open", "high", "low", "close"))
            or finite(bar.volume) != (source.volume if source.native_volume is None else source.native_volume)
        ):
            raise BacktestError("PLUS_NATIVE_CALLBACK_BAR_MISMATCH")
        if self.outstanding is not None:
            order, attempt = self.outstanding
            if at.isoformat() != attempt["candidate_bar_end"]:
                raise BacktestError("PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            if not order.is_final():
                self.cancel_candidate(order, attempt)
                attempt["reason"] = "FIRST_CANDIDATE_EXPIRED"
            else:
                attempt["reason"] = attempt.get("candidate_guard", "NATIVE_" + order.status.name)
            self.outstanding = None
        if self.publication_signals:
            self.advance_publications(at)
        else:
            self.advance(at, trading=True)
        if self.awaiting_submission is not None:
            action, payload, opening, attempt = self.awaiting_submission
            if at > opening:
                raise BacktestError("PLUS_NATIVE_ORDER_CALLBACK_MISSING")
            if at == opening:
                self.awaiting_submission = None
                self.submit(action, payload, opening, attempt)
        if self.ao_dated_orders and self.contract == ao_delivery.CONTRACT and source.session.day == ao_delivery.ADJUSTMENT_DAY:
            self.close_for_delivery(at, source)
        revision = self.execution_identity or self.packet.dataset_revision
        if self.publication_signals:
            if at in self.signal_ends:
                self.pending_publications.append(
                    _published_payload(self.published[at], source.session, revision, self.config, self.owner)
                )
            return
        self.rows.append(source)
        if at in self.signal_ends:
            self.pending = _bar_input(self.rows, revision, self.config, self.owner)
            self.rows.clear()

    def settle_signal_clock(self, clock: datetime) -> None:
        # A published signal may queue only at a native trading callback.
        # Leave it pending through settlement for the next verified Session.
        if not self.publication_signals:
            self.advance(clock, trading=False)
        queued = self.awaiting_submission
        if self.outstanding is not None or (queued is not None and (not self.publication_signals or queued[2] <= clock)):
            raise BacktestError("PLUS_SETTLEMENT_WITH_LIVE_ORDER")
        if self.ao_dated_orders and self.witness.open_fill is not None and ao_delivery.adjustment_required(
            self.contract, self.env.trading_dt.date(), self.witness.open_fill["quantity"],
        ):
            raise BacktestError("PLUS_AO_DELIVERY_POSITION_UNADJUSTED")

    def pre_settlement(self, _) -> None:
        day = self.env.trading_dt.date()
        facts = self.packet.days[day]
        clock = local(self.env.calendar_dt)
        self.settle_signal_clock(clock)
        self.pre_settlement_account, _ = self.witness.account(self.account, day, facts.pre_settlement_close,
                                                              self.rates[day]["margin"], settled=False,
                                                              carried_margin_mark=facts.intraday_margin_reference)
        if day == self.expiry and self.witness.open_fill is not None:
            if clock.date() != day or clock.time() < time(15):
                raise BacktestError("PLUS_NATIVE_SETTLEMENT_CLOCK_MISMATCH")
            marked = self.witness.terminal(clock, facts.settlement, expired=True)
            # Plus would generate an expiry close during settlement outside the
            # strategy's versioned execution policy. Preserve only its old-contract mark.
            raise ExpiryInterrupted({
                key: marked[key] for key in (
                    "status", "contract", "marked_at", "mark_price", "quantity",
                    "direction", "entry_at", "entry_price", "unrealized_pnl",
                )
            } | {"trading_day": day.isoformat()})
        self.cost_data_source.begin_settlement(day, self.instrument)
        if self.ec_transition is not None:
            self.ec_transition.begin_settlement(day)

    def post_settlement(self, _) -> None:
        day = self.env.trading_dt.date()
        clock = local(self.env.calendar_dt)
        facts = self.packet.days[day]
        if (clock.date() != day or clock.time() < time(15)
                or self.pre_settlement_account is None):
            raise BacktestError("PLUS_NATIVE_SETTLEMENT_CLOCK_MISMATCH")
        settlement_margin = self.costs.settlement_long_margin(day)
        raw, equity = self.witness.account(self.account, day, facts.settlement, settlement_margin, settled=True)
        self.settlements.append({"at": clock.isoformat(), "trading_day": day.isoformat(),
                                 "settlement_price": text(facts.settlement), "settlement_long_margin": text(settlement_margin),
                                 "before": self.pre_settlement_account, "after": raw})
        self.pre_settlement_account = None
        if day >= self.config.start:
            self.peak = max(self.peak, equity)
            self.equity.append({"at": clock.isoformat(), "trading_day": day.isoformat(),
                                "equity": text(equity), "drawdown": text(1 - equity / self.peak)})

    def capture_boundary(self, event) -> None:
        if self.continuation is not None:
            # The executor has finished with the suffix window. The native
            # analyser restored its portfolio history but constructed the cash
            # benchmark during init using the suffix dates.
            self.env.config.base.start_date = next(iter(self.packet.days))
            self.env.mod_dict["sys_analyser"].generate_benchmark_daily_returns_and_portfolio(event)
        self.finish_signals()
        if not self.publication_signals and next(reversed(self.packet.days)) != self.expiry:
            self.native_checkpoint = capture_native(self)

    def result(self, native: dict) -> dict:
        if (
            not self.started or next(self.visited, None) is not None or self.rows or self.outstanding is not None
            or self.awaiting_submission is not None
            or [row["trading_day"] for row in self.equity] != self.evaluation_days
            or [row["trading_day"] for row in self.settlements] != [day.isoformat() for day in self.execution_days]
        ):
            raise BacktestError("PLUS_NATIVE_EXECUTION_TRACE_INCOMPLETE")
        self.finish_signals()
        analysis = native.get("sys_analyser") if isinstance(native, dict) else None
        if not isinstance(analysis, dict) or "portfolio" not in analysis or "trades" not in analysis:
            raise BacktestError("PLUS_NATIVE_ANALYSER_OUTPUT_MISSING")
        portfolio = analysis["portfolio"]
        if len(portfolio) != len(self.settlements) or len(analysis["trades"]) != len(self.fills):
            raise BacktestError("PLUS_NATIVE_ANALYSER_TRACE_MISMATCH")
        for (day, row), settlement in zip(portfolio.iterrows(), self.settlements, strict=True):
            # sys_analyser is a rounded reporting projection. Settlement callbacks
            # retain and independently reconcile the original binary amounts.
            if day.date().isoformat() != settlement["trading_day"] or float(row["total_value"]) != round(
                float(settlement["after"]["native_equity"]["repr"]), 4
            ):
                raise BacktestError("PLUS_NATIVE_ANALYSER_TRACE_MISMATCH")
        for (_, row), fill in zip(analysis["trades"].iterrows(), self.fills, strict=True):
            if (str(row["exec_id"]), str(row["order_id"]), row["order_book_id"], int(row["last_quantity"])) != (
                fill["native_trade_id"], fill["native_order_id"], self.contract, fill["quantity"],
            ):
                raise BacktestError("PLUS_NATIVE_ANALYSER_TRACE_MISMATCH")
        native_summary = {
            key: str(analysis["summary"][key])
            for key in ("total_value", "cash", "total_returns", "unit_net_value", "max_drawdown", "annualized_returns")
            if key in analysis.get("summary", {}) and isfinite(float(analysis["summary"][key]))
        }
        last_day = next(reversed(self.packet.days))
        terminal = self.witness.terminal(datetime.fromisoformat(self.equity[-1]["at"]),
                                         self.packet.days[last_day].settlement, expired=last_day == self.expiry)
        output = {
            "summary": {"metrics": metrics(self.equity, self.witness.trades, self.config.initial_capital),
                        "sample_type": self.config.sample_type, "qualification": "TRIAL",
                        "contract": self.contract, "currency": "CNY", "cost_basis": MONEY_POLICY},
            "equity": self.equity, "trades": self.witness.trades,
            "bars": self.bars, "markers": self.markers,
            "report": {
                "evaluation_trading_days": self.evaluation_days,
                "first_evaluation_session_open": self.initial_session.isoformat(),
                "evaluation_start_at": self.initial_session.isoformat(), "initial_position": "FLAT",
                "evaluation_initial_position": "FLAT", "evaluation_initial_equity": text(self.config.initial_capital),
                "terminal_position": terminal, "attempts": self.attempts, "native_fills": self.fills,
                "native_settlements": self.settlements, "benchmark": "cash",
                "native_analysis_source": "rqalpha-plus/sys_analyser", "native_analysis": native_summary,
                "native_analysis_scope": "configured_warmup_and_evaluation",
                "availability_policy": availability_policy(self.config.signal_frequency),
                "money_policy": MONEY_POLICY, "account_binary_tolerance_cny": text(ACCOUNT_BINARY_TOLERANCE),
                "input_minute_count": len(self.packet.minutes),
                "first_evaluation_state": self.first_evaluation_state,
                "dated_cost_profile": self.costs.snapshot(),
                "execution_delay_minutes": self.config.execution_delay_minutes,
                "decision_policy": self.strategy.decision_policy, "strategy_hints": self.hints,
            },
        }
        if self.publication_signals:
            output["report"].update(native_analysis_scope="evaluation_only",
                                    native_execution_minute_count=self.executed_minutes)
        if self.daily_signal_execution_proofs:
            output["report"]["daily_signal_execution_proofs"] = self.daily_signal_execution_proofs
        if self.weekly_maintenance_signal_proofs:
            output["report"]["weekly_maintenance_signal_proofs"] = self.weekly_maintenance_signal_proofs
        if self.legacy_daily_signal_proofs:
            output["report"]["legacy_daily_signal_proofs"] = self.legacy_daily_signal_proofs
        if self.legacy_weekly_signal_proofs:
            output["report"]["legacy_weekly_signal_proofs"] = self.legacy_weekly_signal_proofs
        if self.continuation is not None:
            increment = self.continuation.public(self.packet)
            if self.executed_minutes != increment["executed_minutes"]:
                raise BacktestError("BACKTEST_INCREMENTAL_ENGINE_COVERAGE_MISMATCH")
            output["report"]["incremental"] = increment
        return output


def execute(config: dict, run_id: str, bundle: Path, expected_snapshot: dict | None,
            admit: Callable[[dict], None], *, cost_profile: Path | None = None,
            source: dict | None = None, checkpoint_out: Callable[[dict], None] | None = None,
            signal_publications: tuple[dict, ...] = (), signal_through: date | None = None,
            sessions: dict | None = None) -> dict:
    """Authorize, freeze local inputs, and execute through the pinned Plus engine."""
    if config["strategy_id"] in ("luyao_mechanical", "bd_luyao"):
        raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
    strategy = strategy_for(config["strategy_id"])
    if config["formula_version"] != strategy.formula_version or config["profile_id"] != strategy.profile_id:
        raise BacktestError("STRATEGY_FORMULA_OR_PROFILE_UNVERIFIED")
    native = replace(NativeConfig.from_effective(config), signal_publications=tuple(signal_publications))
    packet = preflight(native, bundle, sessions=sessions)
    costs = DatedCosts.load(
        cost_profile, native.contract, execution_days(native, packet), signal_frequency=native.signal_frequency,
        minimum_order_size=native.minimum_order_size, verified_sessions=packet.sessions,
    )
    if expected_snapshot is not None and (
        expected_snapshot.get("data_revision") != packet.dataset_revision
        or expected_snapshot.get("input_sha256") != _input_identity(packet, costs, native.signal_publications)
        or expected_snapshot.get("cost_artifact_sha256") != costs.artifact_sha256
    ):
        raise BacktestError("PLUS_ORIGINAL_INPUT_UNREPRODUCIBLE")
    can_checkpoint = strategy.incremental_supported and native.signal_frequency == "5m"
    if source is not None and not can_checkpoint:
        raise BacktestError("BACKTEST_CHECKPOINT_UNAVAILABLE")
    identity = execution_identity(config, packet, costs) if can_checkpoint and native.sample_type == "historical" else None
    continuation = Continuation.verify(source, packet, costs, identity) if source is not None else None
    channel = LicenseChannel()
    run = NativeRun(packet, native, run_id, admit, channel, costs, identity, continuation, signal_through=signal_through)
    return run_engine(run, checkpoint_out if can_checkpoint else None)


def run_engine(run, checkpoint_out=None):
    packet, costs, channel = run.packet, run.costs, run.license_channel
    if not os.environ.get("RQSDK_LICENSE"):
        raise BacktestError("PLUS_LICENSE_NOT_CONFIGURED")

    # Importing Plus binds the installed Plus config and modules. No public user
    # config or alternate engine/backend is loaded.
    import rqalpha_plus
    from rqalpha import main
    from rqalpha.utils.functools import clear_all_cached_functions

    if rqalpha_plus.__version__ != packet.compatibility["rqalpha-plus"]:
        raise BacktestError("PLUS_ENGINE_VERSION_UNVERIFIED")
    cfg = _config(run.config, packet, run.engine_start)
    clear_all_cached_functions()
    try:
        with channel.guard():
            result = main.run(
                cfg, user_funcs={"init": run.checked(run.init), "handle_bar": run.checked(run.handle_bar)}
            )
    except ExpiryInterrupted:
        packet.verify_unchanged()
        costs.verify_unchanged()
        raise
    except BacktestError:
        raise
    except Exception:
        if run.interruption is not None:
            packet.verify_unchanged()
            costs.verify_unchanged()
            raise run.interruption from None
        if run.error or channel.error:
            raise BacktestError(run.error or channel.error) from None
        if channel.blocked:
            raise BacktestError("PLUS_OFFLINE_TRADING_FACTS_UNAVAILABLE") from None
        if not channel.granted_transport:
            raise BacktestError("PLUS_LICENSE_SERVICE_UNREACHABLE") from None
        if not run.started:
            raise BacktestError("PLUS_LICENSE_OR_NATIVE_ADMISSION_UNVERIFIED") from None
        raise BacktestError("PLUS_NATIVE_EXECUTION_FAILED") from None
    packet.verify_unchanged()
    costs.verify_unchanged()
    with localcontext(MONEY_CONTEXT):
        output = run.result(result)
        if checkpoint_out is not None and run.native_checkpoint is not None:
            checkpoint_out(checkpoint(run, run.native_checkpoint))
        return output
