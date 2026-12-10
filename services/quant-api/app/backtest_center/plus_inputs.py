"""Read-only admission for the pinned Plus HDF5 futures bundle."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import file_digest, sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from zoneinfo import ZoneInfo

from .errors import BacktestError
from . import ec_transition, sc_weekly_warmup
from .execution_ticks import CHANGES, execution_tick
from .plus_costs import RESEARCH_PROFILE, uses_minimum_size
from .native_products import GUIDED_SIGNAL_PERIODS, physical_contract, registered_product, require_backtest_product, supported_history_window
from .native_strategy import strategy_for
from .verified_physical_close import (
    CARRY_SHA256, DELIVERY_SHA256, POST_SESSION_SHA256, confirmed_delivery_settlement, confirmed_physical_close,
    confirmed_post_session_report, confirmed_zero_carry,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
MINUTE = timedelta(minutes=1)
ENGINE_DEPENDENCIES = {"rqalpha-plus": "4.5.0", "rqalpha": "6.3.0", "rqalpha-mod-ricequant-data": "2.6.3"}
BASE_FILES = ("instruments.pk", "trading_dates.npy", "future_info.json", "futures.h5", "yield_curve.h5")
DAY_SESSIONS = ((time(9), time(10, 15)), (time(10, 30), time(11, 30)), (time(13, 30), time(15)))
NIGHT_AND_DAY_SESSIONS = ((time(21), time(23)), *DAY_SESSIONS)


def engine_versions() -> dict[str, str]:
    try:
        actual = {name: version(name) for name in ENGINE_DEPENDENCIES}
    except PackageNotFoundError:
        raise BacktestError("PLUS_ENGINE_NOT_INSTALLED") from None
    if actual != ENGINE_DEPENDENCIES:
        raise BacktestError("PLUS_ENGINE_VERSION_UNVERIFIED")
    return actual


def local(stamp: datetime) -> datetime:
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=SHANGHAI)
    return stamp.astimezone(SHANGHAI)


def finite(value, *, positive: bool = False) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite() or (result <= 0 if positive else result < 0):
        raise BacktestError("PLUS_INVALID_NATIVE_VALUE")
    return result


@dataclass(frozen=True, slots=True)
class NativeConfig:
    contract: str
    warmup_start: date
    start: date
    end: date
    initial_capital: Decimal
    commission_multiplier: Decimal
    slippage_ticks: int
    sample_type: str
    execution_delay_minutes: int = 0
    signal_frequency: str = "5m"
    strategy_id: str = "newow_trend"
    signal_publications: tuple[dict, ...] = ()
    minimum_order_size: bool = False

    @property
    def product(self) -> str:
        return self.contract[:-4].lower()

    @classmethod
    def from_effective(cls, raw: dict, *, logical: bool = False) -> NativeConfig:
        contract = raw["contract"]
        product = raw.get("product", contract[:-4].lower())
        require_backtest_product(product)
        dates = tuple(date.fromisoformat(raw[name]) for name in ("warmup_start", "start", "end"))
        parameters = raw["parameters"]
        delay = finite(parameters.get("execution_delay_minutes", 0))
        minimum_order_size = parameters.get("minimum_order_size")
        if (
            not physical_contract(product, contract)
            or not dates[0] < dates[1] <= dates[2]
            or (not logical and not supported_history_window(*dates, raw["signal_frequency"]))
            or raw["contract_selection"] != "physical" or raw["signal_frequency"] not in GUIDED_SIGNAL_PERIODS
            or not strategy_for(raw["strategy_id"]).selects(raw["signal_frequency"]) or raw["execution_frequency"] != "1m"
            or raw["rollover_policy"] != "interrupt" or raw["benchmark"] != "cash"
            or parameters.keys() - {"execution_delay_minutes", "minimum_order_size"} or delay > 3 or delay != int(delay)
            or ("minimum_order_size" in parameters and (
                finite(minimum_order_size) != 1
                or not uses_minimum_size(contract[:-4].lower(), raw["strategy_id"], raw["signal_frequency"])
            ))
        ):
            raise BacktestError("PLUS_NATIVE_CONFIG_NOT_ADMITTED")
        capital = finite(raw["initial_capital"], positive=True)
        commission = finite(raw["commission_multiplier"])
        slippage = raw["slippage_ticks"]
        if not 1 <= capital <= 1_000_000_000 or commission > 10 or type(slippage) is not int or not 0 <= slippage <= 20:
            raise BacktestError("PLUS_NATIVE_CONFIG_NOT_ADMITTED")
        return cls(contract, *dates, capital, commission, slippage, raw["sample_type"], int(delay),
                   raw["signal_frequency"], raw["strategy_id"], minimum_order_size=minimum_order_size is not None)


@dataclass(frozen=True, slots=True)
class Session:
    day: date
    start: datetime
    end: datetime

    def minute_ends(self):
        for i in range(1, (self.end - self.start) // MINUTE + 1):
            yield self.start + i * MINUTE


@dataclass(frozen=True, slots=True)
class Minute:
    end: datetime
    session: Session
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal
    open_interest: int | None
    native_volume: int | None = None


@dataclass(frozen=True, slots=True)
class Day:
    day: date
    limit_up: Decimal
    limit_down: Decimal
    settlement: Decimal
    previous_settlement: Decimal
    last_close: Decimal
    minute_close: Decimal | None = None
    intraday_margin_reference: Decimal | None = None
    verified_carry_price: Decimal | None = None
    delivery_settlement: bool = False
    weekly_warmup_prices: tuple[Decimal, Decimal, Decimal, Decimal] | None = None

    @property
    def pre_settlement_close(self) -> Decimal:
        return self.last_close if self.minute_close is None else self.minute_close


@dataclass(frozen=True, slots=True)
class InputSlice:
    root: Path
    paths: tuple[Path, ...]
    file_hashes: tuple[str, ...]
    stamps: tuple[tuple[int, ...], ...]
    minutes: dict[datetime, Minute]
    days: dict[date, Day]
    sessions: tuple[Session, ...]
    dataset_revision: str
    slice_hash: str
    compatibility: dict[str, str]
    prefix_by_day: dict[date, str]

    def snapshot(self) -> dict:
        value = {
            "data_revision": self.dataset_revision,
            "input_sha256": self.slice_hash,
            "engine": {"name": "rqalpha-plus", "version": self.compatibility["rqalpha-plus"],
                       "modules": self.compatibility},
            "qualification": "TRIAL",
            "research_profile_id": RESEARCH_PROFILE,
            "data_source": "rqalpha_plus_local_bundle",
            "data_files": dict(zip((*BASE_FILES, self.paths[-1].name), self.file_hashes, strict=True)),
        }
        if self.ec_transition_identity:
            value["ec_transition"] = self.ec_transition_identity
        return value

    @property
    def ec_transition_identity(self) -> list[dict]:
        contract = self.paths[-1].stem
        return [item for day in self.days if (item := ec_transition.identity(contract, day)) is not None]

    def verify_unchanged(self) -> None:
        hashes = tuple(_hash(path) for path in self.paths)
        if hashes != self.file_hashes or tuple(_stat(path) for path in self.paths) != self.stamps:
            raise BacktestError("PLUS_BUNDLE_CHANGED_DURING_RUN")


def _stat(path: Path) -> tuple[int, ...]:
    record = path.stat()
    return (record.st_dev, record.st_ino, record.st_size, record.st_mtime_ns, record.st_ctime_ns)


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _bundle_file(root: Path, relative: str, code: str) -> Path:
    path = root / relative
    if not path.is_file() or path.resolve() != path:
        raise BacktestError(code)
    return path


def _day(raw: int) -> date:
    value = str(int(raw))
    if len(value) != 8:
        raise BacktestError("PLUS_NATIVE_TRADING_DATE_INVALID")
    return date.fromisoformat(f"{value[:4]}-{value[4:6]}-{value[6:]}")


def _calendar_days(path: Path, start: date, end: date, np) -> tuple[tuple[date, date], ...]:
    calendar = tuple(map(_day, np.load(path, allow_pickle=False)))
    if len(calendar) < 2 or calendar != tuple(sorted(set(calendar))) or end > calendar[-1] or start <= calendar[0]:
        raise BacktestError("PLUS_TRADING_CALENDAR_COVERAGE_MISSING")
    return tuple((day, previous) for previous, day in zip(calendar, calendar[1:]) if start <= day <= end)


def session_windows(contract: str) -> tuple[tuple[time, time], ...]:
    product = contract.rstrip("0123456789")
    if spec := registered_product(product.lower()):
        if spec.exchange == "CFFEX":
            return ((time(9, 30), time(11, 30)), (time(13), time(15)))
        return DAY_SESSIONS if spec.night_close is None else ((time(21), spec.night_close), *DAY_SESSIONS)
    if product == "I":
        return NIGHT_AND_DAY_SESSIONS
    raise BacktestError("PLUS_NATIVE_INSTRUMENT_SESSIONS_UNVERIFIED")


def _sessions(day: date, previous: date, windows=NIGHT_AND_DAY_SESSIONS) -> tuple[Session, ...]:
    # A normal Friday night belongs to Monday. No night session is attached
    # across a statutory interruption with an intervening closed weekday.
    next_weekday = previous + timedelta(days=1)
    while next_weekday.weekday() > 4:
        next_weekday += timedelta(days=1)
    clock = SHANGHAI
    result = []
    for opening, closing in windows:
        calendar_day = day
        if opening >= time(21):
            if next_weekday != day:
                continue
            calendar_day = previous
        closing_day = calendar_day + timedelta(days=closing < opening)
        result.append(Session(day, datetime.combine(calendar_day, opening, clock),
                              datetime.combine(closing_day, closing, clock)))
    return tuple(result)


def native_trading_hours(contract: str) -> tuple[tuple[time, time], ...]:
    ranges = []
    for opening, closing in session_windows(contract):
        first_bar = time(opening.hour, opening.minute + 1)
        # RQAlpha exposes civil-day pieces for sessions that cross midnight.
        if closing < opening:
            ranges.extend(((first_bar, time(23, 59)), (time(0), closing)))
        else:
            ranges.append((first_bar, closing))
    return tuple(ranges)


def _cash_day(day: date, row, *, delivery=False) -> Day:
    result = Day(day, *(finite(row[key], positive=True)
                       for key in ("limit_up", "limit_down", "settlement", "prev_settlement", "close")),
                 delivery_settlement=delivery)
    if result.limit_down >= result.limit_up or (not delivery and (
        not result.limit_down <= result.settlement <= result.limit_up
        or not result.limit_down <= result.last_close <= result.limit_up
    )):
        raise BacktestError("PLUS_DAILY_TRADING_FACTS_INVALID")
    return result


def _volume(value) -> int:
    raw = finite(value)
    if raw != int(raw):
        raise BacktestError("PLUS_NATIVE_FRACTIONAL_VOLUME")
    return int(raw)


def _validate_minute_identity(expected: datetime, indexed_day: date, row) -> None:
    # SDK rows may omit the trading day as zero. The caller has already
    # selected the indexed day's rows and enumerated its exact session endpoints.
    if (row["datetime"] != int(expected.strftime("%Y%m%d%H%M%S"))
            or row["trading_date"] not in (0, int(indexed_day.strftime("%Y%m%d")))):
        raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")


def _verified_minute_prices(row, daily: Day, carry: Decimal | None) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    o, h, low, c = (finite(row[field], positive=True) for field in ("open", "high", "low", "close"))
    if not daily.limit_down <= low <= min(o, c) <= max(o, c) <= h <= daily.limit_up:
        if not (carry is not None and o == h == low == c == carry
                and _volume(row["volume"]) == 0 and finite(row["total_turnover"]) == 0):
            raise BacktestError("PLUS_MINUTE_PRICE_OR_LIMITS_INVALID")
    return o, h, low, c


def _minute(expected: datetime, session: Session, row, daily: Day, carry: Decimal | None = None,
            *, settlement_only: bool = False) -> Minute:
    _validate_minute_identity(expected, session.day, row)
    o, h, low, c = _verified_minute_prices(row, daily, carry)
    volume, turnover = _volume(row["volume"]), finite(row["total_turnover"])
    open_interest = _volume(row["open_interest"])
    return Minute(expected, session, o, h, low, c, 0 if settlement_only else volume,
                  Decimal(0) if settlement_only else turnover, None if settlement_only else open_interest,
                  native_volume=volume if settlement_only else None)


def _verify_dated_close(last_minute_close: Decimal, daily: Day, daily_row, minute_rows, *,
                        contract=None, carry: Decimal | None = None, delivery=None, post_session=None) -> str | None:
    if post_session is not None:
        if (delivery is not None or last_minute_close != Decimal(post_session["physical_mark"])
                or daily.last_close != daily.settlement or daily.settlement != Decimal(post_session["daily_settlement"])):
            raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
        return POST_SESSION_SHA256
    if delivery is not None:
        if last_minute_close != Decimal(delivery["physical_mark"]) or daily.settlement != Decimal(delivery["delivery_settlement"]):
            raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
        return DELIVERY_SHA256
    if contract is not None:
        certified = confirmed_physical_close(contract, daily, daily_row, minute_rows, last_minute_close)
        if certified is not None:
            return certified
    if last_minute_close == daily.last_close:
        return None
    previous_close = finite(daily_row["prev_close"], positive=True)
    # A no-trade day can carry the previous close in minutes and the previous
    # settlement in D1 close. The current settlement keeps its own value.
    expected_carry = previous_close if carry is None else carry
    close_reference = daily.previous_settlement if carry is None else daily.settlement
    if (daily.last_close != close_reference or last_minute_close != expected_carry
            or _volume(daily_row["volume"]) or finite(daily_row["total_turnover"])
            or any(_volume(row["volume"]) or finite(row["total_turnover"])
                   or any(finite(row[field], positive=True) != expected_carry
                          for field in ("open", "high", "low", "close")) for row in minute_rows)):
        raise BacktestError("PLUS_DAILY_MINUTE_CLOSE_MISMATCH")
    return None


def _sc_weekly_warmup_prices(daily: Day, row, minutes):
    volume = _volume(row["volume"])
    turnover = finite(row["total_turnover"])
    if (volume != sum(_volume(item["volume"]) for item in minutes)
            or turnover != sum(finite(item["total_turnover"]) for item in minutes)
            or _volume(row["open_interest"]) != _volume(minutes[-1]["open_interest"])):
        raise BacktestError("PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH")
    if not volume:
        # The physical minute close and any carry have already been verified.
        quote = finite(minutes[-1]["close"], positive=True)
        if (turnover or daily.last_close != daily.settlement
                or any(finite(item[key], positive=True) != quote
                       for item in minutes for key in ("open", "high", "low", "close"))):
            raise BacktestError("PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH")
        return (daily.settlement,) * 4
    prices = tuple(finite(row[key], positive=True) for key in ("open", "high", "low", "close"))
    trades = [item for item in minutes if _volume(item["volume"]) > 0]
    if prices != (finite(trades[0]["open"], positive=True), max(finite(item["high"]) for item in trades),
                  min(finite(item["low"]) for item in trades), finite(trades[-1]["close"], positive=True)):
        raise BacktestError("PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH")
    return prices


def _sc_weekly_warmup_days(config: NativeConfig, sessions: dict) -> frozenset[date]:
    if config.contract != sc_weekly_warmup.CONTRACT or config.signal_frequency != "1w":
        return frozenset()
    scoped = [item for item in config.signal_publications if item.get("proof_scope") == sc_weekly_warmup.SCOPE]
    if not scoped:
        return frozenset()
    observed, receipt, weeks, _ = sc_weekly_warmup.archive()
    try:
        first_open = next(windows[0].start for day, windows in sessions.items() if day >= config.start)
        if datetime.fromisoformat(observed) >= first_open:
            raise ValueError
        days = set()
        for item in scoped:
            week = item["bar"]["trading_day"]
            children = tuple(date.fromisoformat(value) for value in item["trading_days"])
            if (item["available_at"] != observed or item["receipt"] != receipt
                    or item["archive_sha256"] != sc_weekly_warmup.ARCHIVE_SHA256
                    or item["source_sha256"] != weeks[week]["bar_source_sha256"]
                    or not children or children[-1].isoformat() != week
                    or any(day >= config.start or day not in sessions for day in children)):
                raise ValueError
            days.update(children)
    except (IndexError, KeyError, StopIteration, TypeError, ValueError):
        raise BacktestError("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID") from None
    return frozenset(days)


def _input_sessions(config: NativeConfig, dates, authoritative: dict | None) -> dict[date, tuple[Session, ...]]:
    if authoritative is None:
        if config.minimum_order_size:
            raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
        windows = session_windows(config.contract)
        return {day: _sessions(day, previous, windows) for day, previous in dates}
    if authoritative.keys() != {day.isoformat() for day, _ in dates}:
        raise BacktestError("BACKTEST_PLUS_CALENDAR_SESSION_MISMATCH")
    result = {}
    previous_end = None
    for day, previous in dates:
        windows = []
        for opening, closing in authoritative[day.isoformat()]:
            start, end = datetime.fromisoformat(opening), datetime.fromisoformat(closing)
            if start.utcoffset() is None or end.utcoffset() is None:
                raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
            start, end = local(start), local(end)
            if (start.second or start.microsecond or end.second or end.microsecond
                    or not previous <= start.date() <= end.date() <= day or start >= end
                    or (windows and windows[-1].end > start)):
                raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
            windows.append(Session(day, start, end))
        if (not windows or windows[-1].end.date() != day
                or previous_end is not None and windows[0].start < previous_end):
            raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
        result[day] = tuple(windows)
        previous_end = windows[-1].end
    return result


def preflight(config: NativeConfig, bundle: Path, *, sessions: dict | None = None) -> InputSlice:
    compatibility = engine_versions()
    try:
        import h5py
        import numpy as np
    except ImportError:
        raise BacktestError("PLUS_BUNDLE_READER_UNAVAILABLE") from None
    try:
        root = bundle.resolve(strict=True)
    except OSError:
        raise BacktestError("PLUS_LOCAL_BUNDLE_MISSING") from None
    paths = tuple(_bundle_file(root, file, "PLUS_BASE_BUNDLE_INCOMPLETE") for file in BASE_FILES) + (
        _bundle_file(root, f"h5/future/{config.contract}.h5", "PLUS_EXECUTION_MINUTES_MISSING"),
    )
    try:
        stamps = tuple(_stat(path) for path in paths)
        hashes = tuple(_hash(path) for path in paths)
        dates = _calendar_days(paths[1], config.warmup_start, config.end, np)
        if not dates or not dates[0][0] < config.start <= dates[-1][0]:
            raise BacktestError("PLUS_WARMUP_OR_EVALUATION_COVERAGE_MISSING")
        authoritative_sessions = sessions is not None
        sessions_by_day = _input_sessions(config, dates, sessions)
        weekly_warmup_days = _sc_weekly_warmup_days(config, sessions_by_day)
        days = {}
        minutes = {}
        selection_hash = sha256()
        prefix = sha256()
        prefix_by_day = {}
        with h5py.File(paths[3], "r") as daily, h5py.File(paths[-1], "r") as intraday:
            if config.contract not in daily:
                raise BacktestError("PLUS_PHYSICAL_DAILY_FACTS_MISSING")
            if not {"data", "index"}.issubset(intraday):
                raise BacktestError("PLUS_EXECUTION_MINUTES_MISSING")
            index = intraday["index"][:]
            values = intraday["data"]
            daily_rows = daily[config.contract][:]
            daily_by_day = {_day(int(row["datetime"]) // 1_000_000): row for row in daily_rows}
            if len(daily_by_day) != len(daily_rows):
                raise BacktestError("PLUS_DAILY_TRADING_FACTS_INVALID")
            positions = {_day(row["date"]): i for i, row in enumerate(index)}
            if len(positions) != len(index) or list(positions) != sorted(positions):
                raise BacktestError("PLUS_NATIVE_MINUTE_INDEX_INVALID")
            launch_extension = (
                ec_transition.load_launch_extension(config.contract, sessions_by_day)
                if config.minimum_order_size else None
            )
            for day, sessions in sessions_by_day.items():
                if day not in daily_by_day:
                    raise BacktestError("PLUS_PHYSICAL_DAILY_FACTS_MISSING")
                if day not in positions:
                    raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")
                daily_record = daily_by_day[day]
                position = positions[day]
                opening = int(index[position]["line_no"])
                closing = int(index[position + 1]["line_no"]) if position + 1 < len(index) else len(values)
                if not 0 <= opening < closing <= len(values):
                    raise BacktestError("PLUS_NATIVE_MINUTE_INDEX_INVALID")
                rows = values[opening:closing]
                delivery = confirmed_delivery_settlement(config.contract, day, daily_record, rows)
                daily_fact = _cash_day(day, daily_record, delivery=delivery is not None)
                if config.product == "ec":
                    daily_fact = ec_transition.project_day(config.contract, daily_fact, launch_extension=launch_extension)
                if days and daily_fact.previous_settlement != days[next(reversed(days))].settlement:
                    raise BacktestError("PLUS_DAILY_SETTLEMENT_CHAIN_MISMATCH")
                coverage = tuple((session, stamp) for session in sessions for stamp in session.minute_ends())
                if len(coverage) != len(rows):
                    raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")
                carry = confirmed_zero_carry(config.contract, daily_fact, daily_record, rows)
                carry_sha256 = CARRY_SHA256
                if carry is None and day in weekly_warmup_days:
                    carry = sc_weekly_warmup.confirmed_carry(config.contract, day, daily_record, rows)
                    carry_sha256 = sc_weekly_warmup.ARCHIVE_SHA256
                post_session = confirmed_post_session_report(config.contract, day, daily_record, rows)
                settlement_rows = frozenset() if delivery is None else frozenset(delivery["excluded_settlement_rows"])
                if post_session is not None:
                    settlement_rows |= {post_session["last_minute"]}
                tick = execution_tick(config.product, day)
                for (session, stamp), row in zip(coverage, rows, strict=True):
                    minute = _minute(stamp, session, row, daily_fact, carry,
                                     settlement_only=int(row["datetime"]) in settlement_rows)
                    if any(price % tick for price in (minute.open, minute.high, minute.low, minute.close)):
                        raise BacktestError("PLUS_INPUT_PRICE_OFF_TICK_GRID")
                    minutes[stamp] = minute
                final_minute_close = minutes[sessions[-1].end].close
                physical_close = _verify_dated_close(
                    final_minute_close, daily_fact, daily_record, rows, contract=config.contract, carry=carry,
                    delivery=delivery, post_session=post_session,
                )
                weekly_prices = None
                if day in weekly_warmup_days:
                    weekly_prices = _sc_weekly_warmup_prices(daily_fact, daily_record, rows)
                days[day] = replace(daily_fact, minute_close=final_minute_close,
                                    verified_carry_price=carry, weekly_warmup_prices=weekly_prices)
                selection_hash.update(daily_record.tobytes())
                selection_hash.update(rows.tobytes())
                prefix.update(day.isoformat().encode())
                if physical_close is not None:
                    selection_hash.update(physical_close.encode())
                    prefix.update(physical_close.encode())
                if carry is not None:
                    selection_hash.update(carry_sha256.encode())
                    prefix.update(carry_sha256.encode())
                if bridge := ec_transition.identity(config.contract, day):
                    auxiliary = (bridge["policy"] + bridge["official_daily_sha256"]
                                 + bridge["observed_and_economic_values_sha256"]).encode()
                    selection_hash.update(auxiliary)
                    prefix.update(auxiliary)
                if config.product in CHANGES:
                    dated_tick = f"tick={tick}\n".encode()
                    selection_hash.update(dated_tick)
                    prefix.update(dated_tick)
                for session in sessions:
                    for stamp in (session.start, session.end):
                        identity = stamp.isoformat().encode()
                        prefix.update(identity)
                        if authoritative_sessions:
                            selection_hash.update(identity)
                prefix.update(daily_record.tobytes())
                prefix.update(rows.tobytes())
                prefix_by_day[day] = prefix.hexdigest()
        common_hash = sha256("\n".join(hashes[:-1]).encode()).hexdigest()
        selection_hash.update(
            f"{common_hash}\n{config.contract}\n{config.warmup_start}\n{config.start}\n{config.end}".encode()
        )
        if tuple(_stat(path) for path in paths) != stamps:
            raise BacktestError("PLUS_BUNDLE_CHANGED_DURING_RUN")
    except BacktestError:
        raise
    except (OSError, TypeError, ValueError, KeyError, OverflowError, ArithmeticError):
        raise BacktestError("PLUS_NATIVE_BUNDLE_READ_FAILED") from None
    return InputSlice(root, paths, hashes, stamps, minutes, days, tuple(
        session for sessions in sessions_by_day.values() for session in sessions
    ), common_hash, selection_hash.hexdigest(), compatibility, prefix_by_day)
