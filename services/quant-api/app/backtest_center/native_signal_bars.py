"""Completed signal bars and allowed order callbacks over verified native minutes."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re

from app.market_data.aggregation import AggregationError, SessionWindow, expected_intraday_ends
from app.market_data.domain import CanonicalBar, canonical_bar_source_sha256

from .codec import digest
from .errors import BacktestError
from . import sc_weekly_warmup
from .plus_inputs import MINUTE, InputSlice, Minute, NativeConfig, Session


def intraday_endpoints(sessions: tuple[Session, ...], frequency: str) -> frozenset[datetime]:
    """Use the same Session buckets as Market Foundation, including short tails."""
    try:
        return frozenset(expected_intraday_ends(
            tuple(SessionWindow(session.start, session.end) for session in sessions), frequency,
        ))
    except (AggregationError, ValueError) as exc:
        raise BacktestError("PLUS_SIGNAL_SESSION_UNVERIFIED") from exc


INTRADAY_AVAILABILITY = timedelta(seconds=2)


def next_intraday_open(available_at: datetime, session_end: datetime, delay: int = 0) -> datetime | None:
    # Submission and matching callbacks must both fit before the signal session closes.
    opening = available_at.replace(second=0, microsecond=0) + (delay + 1) * MINUTE
    return opening if opening + MINUTE <= session_end else None


def intraday_opening_slots(sessions: tuple[Session, ...], frequency: str) -> int:
    # Zero is the earliest supported additional delay and gives the upper bound.
    ordered = tuple(sorted(sessions, key=lambda session: session.start))
    if not ordered:
        raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
    endpoints = intraday_endpoints(ordered, frequency)
    return sum(
        next_intraday_open(end + INTRADAY_AVAILABILITY, session.end) is not None
        for session in ordered for end in endpoints if session.start < end <= session.end
    )


PUBLISHED_FREQUENCIES = frozenset(("1d", "1w"))
PUBLISHED_AVAILABILITY_POLICY = "historical_physical_archive_readback_v1"
PUBLISHED_WARMUP_POLICY = "pre_activation_canonical_archive_readback_v1"
PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY = "pre_activation_daily_trade_range_readback_v1"
PUBLISHED_JOINT_WARMUP_POLICY = "first_evaluation_partition_warmup_readback_v1"
PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY = "first_evaluation_maintained_weekly_prefix_v1"
PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY = "first_evaluation_maintained_weekly_trade_range_prefix_v1"
_JOINT_MAINTENANCE_SCOPES = (PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY, PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY)
WEEKLY_MAINTENANCE_READBACK = "reviewed_physical_weekly_maintenance_readback_v1"
LEGACY_DAILY_READBACK = "reviewed_legacy_daily_after_market_readback_v1"
LEGACY_WEEKLY_READBACK = "reviewed_legacy_weekly_after_market_readback_v1"
PUBLISHED_EXECUTION_POLICY = "next_verified_native_session_callback_v2"
PUBLISHED_ACCOUNT_SCOPE = "evaluation_trading_days_v1"
EXECUTION_MINUTE_PROOF = "same_receipt_physical_execution_minutes_v1"
_SHA = re.compile(r"[a-f0-9]{64}")
_DECIMAL_FIELDS = ("open", "high", "low", "close", "volume", "turnover", "open_interest")


def execution_days(config: NativeConfig, packet: InputSlice) -> tuple[date, ...]:
    from .bd_luyao_terms import dated_account

    if config.signal_frequency in PUBLISHED_FREQUENCIES or dated_account(config):
        # Archived physical bars warm the strategy. The flat native account
        # starts at evaluation, including an outgoing leg's close-only day.
        return tuple(day for day in packet.days if day >= config.start)
    return tuple(packet.days)


class SignalPublicationBlocked(BacktestError):
    def __init__(self, code: str, trading_day: date | None = None):
        super().__init__(code)
        self.trading_day = trading_day


def _week(day: date) -> tuple[int, int]:
    iso = day.isocalendar()
    return iso.year, iso.week


def execution_minute_digest(rows: Iterable[CanonicalBar | Minute]) -> str:
    # Exact rational values compare equally across Parquet decimal scale and native HDF5.
    return digest(tuple((
        (row.bar_end if isinstance(row, CanonicalBar) else row.end).astimezone(UTC).isoformat(),
        tuple(None if (value := getattr(row, name)) is None else Decimal(value).as_integer_ratio()
              for name in _DECIMAL_FIELDS),
    ) for row in rows))


def _first_native_trade_open(rows: list[Minute], published_open: Decimal) -> Decimal:
    first = rows[0]
    if first.open == published_open:
        return first.open
    for row in rows:
        if row.session.day != first.session.day:
            break
        if row.volume and row.turnover > 0:
            return row.open
        if row.volume or row.turnover or not row.open == row.high == row.low == row.close:
            break
    return first.open


def _published_range_matches(bar: CanonicalBar, rows: list[Minute], *, allow_flat_quotes: bool) -> bool:
    if (bar.high, bar.low) == (max(row.high for row in rows), min(row.low for row in rows)):
        return True
    if not allow_flat_quotes:
        return False
    # Outside the published range, a minute must be entirely a flat no-trade quote.
    if any((row.high > bar.high or row.low < bar.low)
           and (row.volume or row.turnover or not row.open == row.high == row.low == row.close) for row in rows):
        return False
    traded = [row for row in rows if row.volume > 0 and row.turnover > 0]
    return bool(traded) and (bar.high, bar.low) == (max(row.high for row in traded), min(row.low for row in traded))


@dataclass(frozen=True, slots=True)
class PublishedSignalBar:
    bar: CanonicalBar
    available_at: datetime
    receipt: str
    archive_sha256: str
    partition_sha256: str
    source_sha256: str
    trading_days: tuple[date, ...]
    proof_scope: str | None = None
    execution_minutes: tuple[str, str] | None = None
    maintenance_readback: bool = False
    legacy_daily_readback: bool = False
    legacy_weekly_readback: bool = False

    @property
    def warmup_only(self) -> bool:
        return self.proof_scope is not None

    @property
    def readback_identity(self) -> tuple[str, str, str, datetime]:
        return self.receipt, self.archive_sha256, self.partition_sha256, self.available_at

    @property
    def batch_readback_identity(self) -> tuple[str, str, datetime]:
        return self.receipt, self.archive_sha256, self.available_at

    @classmethod
    def from_proof(cls, proof: dict, frequency: str) -> "PublishedSignalBar":
        try:
            stamp = datetime.fromisoformat(proof["available_at"])
            raw = proof["bar"]
            bar = CanonicalBar(
                datetime.fromisoformat(raw["bar_end"]), date.fromisoformat(raw["trading_day"]),
                *(Decimal(raw[name]) if raw[name] is not None else None for name in _DECIMAL_FIELDS),
            )
            receipt, archive, partition, checksum = (proof[name] for name in (
                "receipt", "archive_sha256", "partition_sha256", "source_sha256",
            ))
            scope = proof.get("proof_scope")
            maintenance = proof.get("readback_kind") == WEEKLY_MAINTENANCE_READBACK and frequency == "1w"
            legacy_daily = proof.get("readback_kind") == LEGACY_DAILY_READBACK and frequency == "1d"
            legacy_weekly = proof.get("readback_kind") == LEGACY_WEEKLY_READBACK and frequency == "1w"
            if "readback_kind" in proof and not (maintenance or legacy_daily or legacy_weekly):
                raise ValueError
            execution_minutes = None
            if "execution_minutes" in proof:
                execution = proof["execution_minutes"]
                if frequency != "1d" or execution["policy"] != EXECUTION_MINUTE_PROOF:
                    raise ValueError
                execution_minutes = execution["partition_sha256"], execution["rows_sha256"]
                if not all(_SHA.fullmatch(value) for value in execution_minutes):
                    raise ValueError
            days = tuple(date.fromisoformat(day) for day in proof["trading_days"])
            if (
                stamp.utcoffset() is None or stamp <= bar.bar_end
                or ("proof_scope" in proof and scope not in (PUBLISHED_WARMUP_POLICY, PUBLISHED_JOINT_WARMUP_POLICY,
                                                             PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY,
                                                             sc_weekly_warmup.SCOPE,
                                                             *_JOINT_MAINTENANCE_SCOPES))
                or (scope == PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY and frequency != "1d")
                or (scope == sc_weekly_warmup.SCOPE and frequency != "1w")
                or (scope in _JOINT_MAINTENANCE_SCOPES and not maintenance)
                or any(not _SHA.fullmatch(value) for value in (receipt, archive, partition, checksum))
                or canonical_bar_source_sha256(bar) != checksum
                or not days or days != tuple(sorted(set(days))) or days[-1] != bar.trading_day
                or frequency == "1d" and len(days) != 1
                or frequency == "1w" and any(_week(day) != _week(days[-1]) for day in days)
                or bar.low <= 0 or int(bar.volume) != bar.volume
                or bar.open_interest is not None and int(bar.open_interest) != bar.open_interest
            ):
                raise ValueError
            return cls(bar, stamp, receipt, archive, partition, checksum, days, scope, execution_minutes,
                       maintenance, legacy_daily, legacy_weekly)
        except (KeyError, TypeError, ValueError, OverflowError, InvalidOperation) as exc:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID") from exc

    def proof(self) -> dict:
        proof = {
            "bar": {"bar_end": self.bar.bar_end.isoformat(), "trading_day": self.bar.trading_day.isoformat(),
                    **{key: str(value) if (value := getattr(self.bar, key)) is not None else None
                       for key in _DECIMAL_FIELDS}},
            "available_at": self.available_at.isoformat(), "receipt": self.receipt,
            "archive_sha256": self.archive_sha256,
            "partition_sha256": self.partition_sha256, "source_sha256": self.source_sha256,
            "trading_days": [day.isoformat() for day in self.trading_days],
        }
        if self.warmup_only:
            proof["proof_scope"] = self.proof_scope
        if self.execution_minutes is not None:
            partition, rows = self.execution_minutes
            proof["execution_minutes"] = {"policy": EXECUTION_MINUTE_PROOF, "partition_sha256": partition,
                                          "rows_sha256": rows}
        if self.maintenance_readback:
            proof["readback_kind"] = WEEKLY_MAINTENANCE_READBACK
        if self.legacy_daily_readback:
            proof["readback_kind"] = LEGACY_DAILY_READBACK
        if self.legacy_weekly_readback:
            proof["readback_kind"] = LEGACY_WEEKLY_READBACK
        return proof


def published_schedule(
    packet: InputSlice, frequency: str, proofs: tuple[dict, ...], through: date, *,
    activation_start: date | None = None,
) -> dict[datetime, PublishedSignalBar]:
    """Verify that a dated Canonical bar matches its complete physical execution prefix."""
    if frequency not in PUBLISHED_FREQUENCIES or not proofs:
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING")
    sessions = {session.day: session for session in packet.sessions if session.day <= through}
    first_open = next((session.start for session in packet.sessions if session.day == activation_start), None)
    minutes = defaultdict(list)
    for row in packet.minutes.values():
        if row.session.day <= through:
            minutes[row.session.day].append(row)
    result = {}
    previous = None
    joint_warmup = []
    first_evaluation = None
    covered_days = set()
    for proof in proofs:
        item = PublishedSignalBar.from_proof(proof, frequency)
        bar, days = item.bar, item.trading_days
        should_warmup = activation_start is not None and bar.trading_day < activation_start
        preactivation_scope = item.proof_scope in (
            PUBLISHED_WARMUP_POLICY, PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY, sc_weekly_warmup.SCOPE,
        )
        if item.warmup_only != should_warmup or (
            preactivation_scope and (first_open is None or item.available_at >= first_open)
        ):
            raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID", bar.trading_day)
        if item.proof_scope in (PUBLISHED_JOINT_WARMUP_POLICY, *_JOINT_MAINTENANCE_SCOPES):
            joint_warmup.append(item)
        elif not item.warmup_only and first_evaluation is None:
            first_evaluation = item
        if (any(day not in sessions or day in covered_days or not minutes[day] for day in days)
                or sessions[bar.trading_day].end != bar.bar_end
                or previous is not None and previous.bar.bar_end >= bar.bar_end):
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH", bar.trading_day)
        if previous is not None and not previous.warmup_only and previous.available_at >= item.available_at:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_ORDER_INVALID", bar.trading_day)
        expected = (bar.trading_day,) if frequency == "1d" else tuple(
            day for day in sessions if _week(day) == _week(bar.trading_day)
        )
        if days != expected:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH", bar.trading_day)
        rows = [minute for day in days for minute in minutes[day]]
        if item.proof_scope == sc_weekly_warmup.SCOPE:
            observed, receipt, archived, _ = sc_weekly_warmup.archive()
            readback = archived.get(bar.trading_day.isoformat())
            d1 = [packet.days[day].weekly_warmup_prices for day in days]
            prices_match = (
                readback is not None and readback["bar_source_sha256"] == item.source_sha256
                and item.receipt == receipt and item.archive_sha256 == sc_weekly_warmup.ARCHIVE_SHA256
                and item.available_at == datetime.fromisoformat(observed) and all(d1)
                and (bar.open, bar.high, bar.low, bar.close)
                == (d1[0][0], max(row[1] for row in d1), min(row[2] for row in d1), d1[-1][3])
            )
        else:
            prices_match = (
                (bar.open, bar.close) == (_first_native_trade_open(rows, bar.open), rows[-1].close)
                and _published_range_matches(bar, rows, allow_flat_quotes=item.proof_scope in (
                    PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY, PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY,
                ))
            )
        if not prices_match:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH", bar.trading_day)
        volume_matches = bar.volume == sum(row.volume for row in rows)
        interest_matches = bar.open_interest is None or bar.open_interest == rows[-1].open_interest
        if item.execution_minutes is not None:
            if execution_minute_digest(rows) != item.execution_minutes[1]:
                raise SignalPublicationBlocked("PLUS_SIGNAL_EXECUTION_MINUTE_EVIDENCE_MISMATCH", bar.trading_day)
        elif not volume_matches or not interest_matches:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH", bar.trading_day)
        result[bar.bar_end] = item
        previous = item
        covered_days.update(days)
    for item in joint_warmup:
        same_readback = first_evaluation is not None and (
            first_evaluation.maintenance_readback and item.batch_readback_identity == first_evaluation.batch_readback_identity
            if item.proof_scope in _JOINT_MAINTENANCE_SCOPES
            else item.readback_identity == first_evaluation.readback_identity
        )
        if not same_readback:
            raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID", item.bar.trading_day)
    if frequency == "1d" and covered_days != set(sessions):
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", min(set(sessions) - covered_days))
    if frequency == "1w":
        # Any later native trading week proves that the preceding one is over.
        # The Market Calendar resolves closure of a final short or clipped week.
        final_week = _week(next(reversed(sessions)))
        missing = next((day for day in sessions if _week(day) != final_week and day not in covered_days), None)
        if missing is not None:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", missing)
    return result


def next_published_open(
    sessions: tuple[Session, ...], available_at: datetime, delay: int,
) -> datetime | None:
    """Next 1m callback with both order submission and fill in a verified Session."""
    strict_next_minute = available_at.replace(second=0, microsecond=0) + MINUTE
    for session in sessions:
        opening = max(session.start + MINUTE, strict_next_minute) + delay * MINUTE
        if opening + MINUTE <= session.end:
            return opening
    return None
