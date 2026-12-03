"""Freeze dated physical Canonical signal bars backed by retained Market receipts."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from itertools import islice
import json
from math import ceil
from pathlib import Path
import re

from app.market_data.after_market import public_after_market_status
from app.market_data.after_market_history import _bytes
from app.market_data.domain import (
    BarFrequency,
    ContractTradingDayQuery,
    DatasetKey,
    DatasetKind,
    canonical_bar_source_sha256,
)
from app.market_data.market_archive import RECEIPT_DIRECTORY, archive_receipt, formal_archive_root
from app.market_data.market_data_service import MarketDataError
from app.market_data.storage import StorageError

from .native_signal_bars import PUBLISHED_FREQUENCIES, PublishedSignalBar, SignalPublicationBlocked


def _expected_periods(market, product: str, frequency: str, since: date, through: date):
    if frequency == "1d":
        calendar = market.calendar_day_facts(symbol=product, since=since, through=through)
        return {day: (day,) for day, trading in calendar if trading}
    monday = since - timedelta(days=since.weekday())
    periods = {}
    while monday <= through:
        calendar = market.calendar_week_facts(symbol=product, week_monday=monday)
        dates = tuple(day for day, trading in calendar if trading)
        if dates and since <= dates[0] and dates[-1] <= through:
            periods[dates[-1]] = dates
        monday += timedelta(days=7)
    return periods


def _verified_receipt(path: Path, *, now: datetime):
    before = path.lstat()
    raw = _bytes(path)
    after = path.lstat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns,
    ) or after.st_nlink != 1:
        raise ValueError("PLUS_SIGNAL_PUBLICATION_ARCHIVE_CHANGED")
    status = public_after_market_status(json.loads(raw))
    receipt = archive_receipt(status, now=now)
    # The logical receipt identifier omits wall-clock times. Bound observed
    # availability by the immutable byte snapshot and the file's latest change.
    latest = max(after.st_mtime_ns, after.st_ctime_ns, ceil(getattr(after, "st_birthtime", 0) * 10**9))
    seconds, nanoseconds = divmod(latest, 10**9)
    bound = datetime.fromtimestamp(seconds, UTC) + timedelta(microseconds=(nanoseconds + 999) // 1000)
    if receipt is None or path.name != f"{receipt.identity}.json" or not receipt.finished_at <= bound <= now:
        raise ValueError("PLUS_SIGNAL_PUBLICATION_ARCHIVE_CLOCK_INVALID")
    return receipt, status["last_run"]["historical_publications"], bound, sha256(raw).hexdigest()


def _received_periods(root: Path, product: str, expected, now: datetime):
    directory = root / RECEIPT_DIRECTORY
    if directory.resolve() != directory or not directory.is_dir():
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", next(iter(expected)))
    candidates = tuple(islice(directory.iterdir(), 4097))
    if len(candidates) > 4096:
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_ARCHIVES_LIMIT")
    receipts = defaultdict(list)
    for path in sorted(candidates):
        if not re.fullmatch(r"[a-f0-9]{64}\.json", path.name):
            continue
        try:
            receipt, retained, bound, digest = _verified_receipt(path, now=now)
        except (OSError, ValueError) as exc:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID") from exc
        if receipt.trading_day in expected and product in receipt.revisions:
            receipts[receipt.trading_day].append((receipt, retained, bound, digest))
    return receipts


def _partitions_for(publications, dataset: DatasetKey, day: date):
    key = dataset.as_tuple()
    for publication in publications:
        if (tuple(publication["dataset"]) == key and (publication["year"], publication["month"]) == (day.year, day.month)
                and publication["provenance"]["input_source"] in {"rqdata", "historical_provider"}):
            yield publication["file_name"]


def read_signal_publications(
    market, *, product: str, contract: str, frequency: str, since: date, through: date,
    archive_root: Path | None = None, now: datetime | None = None,
) -> tuple[dict, ...]:
    """Read each due D1/W1 bar and authenticate its content and availability time."""
    if frequency not in PUBLISHED_FREQUENCIES:
        return ()
    now = now or datetime.now(UTC)
    try:
        expected = _expected_periods(market, product, frequency, since, through)
        if not expected:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", since)
        root = archive_root or formal_archive_root()
        receipts = _received_periods(root, product, expected, now)
        if missing := next((day for day in expected if not receipts.get(day)), None):
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", missing)
        selected = BarFrequency(frequency)
        dataset = DatasetKey(DatasetKind.CONTRACT, product, contract, selected)
        page = market.query_contract_trading_days(
            ContractTradingDayQuery(product, contract, selected, since, through),
        )
        if page.requested_trading_day_window != (since, through):
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH", since)
    except SignalPublicationBlocked:
        raise
    except MarketDataError as exc:
        raise SignalPublicationBlocked(exc.code) from exc
    except (OSError, ValueError) as exc:
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID") from exc
    by_day = {bar.trading_day: bar for bar in page.bars}
    if tuple(by_day) != tuple(expected) or len(by_day) != len(page.bars):
        missing = next((day for day in expected if day not in by_day), None)
        raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH", missing)
    proofs = []
    for day, days in expected.items():
        bar = by_day[day]
        source = canonical_bar_source_sha256(bar)
        matched = None
        for receipt, publications, bound, archive in sorted(receipts[day], key=lambda entry: entry[2]):
            if bound <= bar.bar_end:
                continue
            for name in _partitions_for(publications, dataset, day):
                try:
                    archived = market.store.read_receipted_month(dataset, day.year, day.month, name)
                except StorageError:
                    continue
                matching = tuple(row for row in archived if row.trading_day == day and row.bar_end == bar.bar_end)
                if len(matching) == 1 and canonical_bar_source_sha256(matching[0]) == source:
                    matched = PublishedSignalBar(bar, bound, receipt.identity, archive, name.split(".")[1], source, days)
                    break
            if matched:
                break
        if not matched:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_RETAINED_BAR_MISMATCH", day)
        proofs.append(matched.proof())
    return tuple(proofs)
