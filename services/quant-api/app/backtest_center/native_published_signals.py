"""Freeze physical Canonical warmup and dated Market publication evidence."""

from collections import defaultdict
from dataclasses import replace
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

from .native_signal_bars import (
    PUBLISHED_FREQUENCIES,
    PUBLISHED_JOINT_WARMUP_POLICY,
    PUBLISHED_WARMUP_POLICY,
    PublishedSignalBar,
    SignalPublicationBlocked,
    execution_minute_digest,
)


def expected_signal_periods(market, product: str, frequency: str, since: date, through: date):
    if frequency == "1d":
        calendar = _exact_calendar(market.calendar_day_facts(symbol=product, since=since, through=through),
                                   since, through)
        return {day: (day,) for day, trading in calendar if trading}
    monday = since - timedelta(days=since.weekday())
    periods = {}
    while monday <= through:
        calendar = _exact_calendar(market.calendar_week_facts(symbol=product, week_monday=monday),
                                   monday, monday + timedelta(days=6))
        dates = tuple(day for day, trading in calendar if trading)
        if dates and since <= dates[0] and dates[-1] <= through:
            periods[dates[-1]] = dates
        monday += timedelta(days=7)
    return periods


def _exact_calendar(calendar, since, through):
    rows = tuple(calendar)
    expected = tuple(since + timedelta(days=offset) for offset in range((through - since).days + 1))
    if tuple(day for day, _ in rows) != expected:
        present = dict(rows)
        raise SignalPublicationBlocked("TRADING_CALENDAR_MISSING", next((day for day in expected if day not in present), since))
    return rows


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


def _received_periods(root: Path, product: str, now: datetime):
    directory = root / RECEIPT_DIRECTORY
    if directory.resolve() != directory or not directory.is_dir():
        return {}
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
        if product in receipt.revisions:
            receipts[receipt.trading_day].append((receipt, retained, bound, digest))
    return receipts


def _partitions_for(publications, dataset: DatasetKey, day: date):
    key = dataset.as_tuple()
    # The archive readback checks the final registered pointer for each month.
    for publication in reversed(publications):
        if tuple(publication["dataset"]) == key and (publication["year"], publication["month"]) == (day.year, day.month):
            if publication["provenance"]["input_source"] in {"rqdata", "historical_provider"}:
                yield publication["file_name"]
            return


def _with_dated_execution_minutes(market, dataset, proofs, receipts):
    minute_dataset = replace(dataset, frequency=BarFrequency.M1)
    publications_by_receipt = {(receipt.identity, archive): publications
                               for records in receipts.values() for receipt, publications, _, archive in records}
    months = {}
    for day, proof in proofs.items():
        publications = publications_by_receipt[proof.receipt, proof.archive_sha256]
        for name in _partitions_for(publications, minute_dataset, day):
            month = day.year, day.month, name
            if month not in months:
                grouped = defaultdict(list)
                try:
                    for row in market.store.read_receipted_month(minute_dataset, *month):
                        grouped[row.trading_day].append(row)
                except StorageError:
                    pass
                months[month] = grouped
            rows = months[month].get(day)
            if not rows or rows[-1].bar_end != proof.bar.bar_end or rows[-1].bar_end >= proof.available_at:
                continue
            volume_matches = sum(row.volume for row in rows) == proof.bar.volume
            interest_matches = proof.bar.open_interest is None or rows[-1].open_interest == proof.bar.open_interest
            if not volume_matches or not interest_matches:
                proofs[day] = replace(proof, execution_minutes=(name.split(".")[1], execution_minute_digest(rows)))


def _warmup_proofs(market, dataset, periods, bars, before, receipts, joint):
    # Content-addressed candidates can exist before commit. Only archived Catalog
    # readback naming the exact bytes establishes official prior availability.
    candidates = sorted(
        ((record, PUBLISHED_WARMUP_POLICY, None)
         for entries in receipts.values() for record in entries if record[2] < before),
        key=lambda candidate: candidate[0][2],
    )
    if joint is not None:
        record, partition = joint
        candidates.append((record, PUBLISHED_JOINT_WARMUP_POLICY, partition))
    months = defaultdict(dict)
    for day, days in periods.items():
        bar = bars[day]
        months[day.year, day.month][day] = (bar, days, canonical_bar_source_sha256(bar))
    proofs = {}
    for (year, month), unmatched in months.items():
        month_key = date(year, month, 1)
        for (receipt, publications, bound, archive), scope, required_partition in candidates:
            for name in _partitions_for(publications, dataset, month_key):
                partition = name.split(".")[1]
                if required_partition is not None and partition != required_partition:
                    continue
                try:
                    retained = market.store.read_receipted_month(dataset, year, month, name)
                except StorageError:
                    continue
                for row in retained:
                    item = unmatched.get(row.trading_day)
                    if item is None or not row.bar_end < bound:
                        continue
                    bar, days, source = item
                    if canonical_bar_source_sha256(row) == source:
                        proofs[row.trading_day] = PublishedSignalBar(
                            bar, bound, receipt.identity, archive, partition, source, days, proof_scope=scope,
                        )
                        del unmatched[row.trading_day]
            if not unmatched:
                break
        if unmatched:
            raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING", next(iter(unmatched)))
    return proofs


def read_signal_publications(
    market, *, product: str, contract: str, frequency: str, since: date, through: date,
    archive_root: Path | None = None, now: datetime | None = None, activation_start: date | None = None,
) -> tuple[dict, ...]:
    """Read each due D1/W1 bar and authenticate its content and availability time."""
    if frequency not in PUBLISHED_FREQUENCIES:
        return ()
    now = now or datetime.now(UTC)
    try:
        expected = expected_signal_periods(market, product, frequency, since, through)
        if not expected:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING", since)
        evaluation = {day: days for day, days in expected.items() if activation_start is None or day >= activation_start}
        first_open = None
        if activation_start is not None:
            if not since <= activation_start <= through:
                raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID", activation_start)
            first_open = min(window.start for window in market.session_windows(
                symbol=product, trading_day=activation_start,
            ))
            if first_open.utcoffset() is None or first_open >= now:
                raise SignalPublicationBlocked("PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID", activation_start)
        receipts = _received_periods(archive_root or formal_archive_root(), product, now)
        if missing := next((day for day in evaluation if not receipts.get(day)), None):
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
    proofs = {}
    joint = None
    for day, days in evaluation.items():
        bar = by_day[day]
        source = canonical_bar_source_sha256(bar)
        matched = None
        for record in sorted(receipts[day], key=lambda entry: entry[2]):
            receipt, publications, bound, archive = record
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
                if joint is None:
                    joint = (record, matched.partition_sha256)
                break
        if not matched:
            raise SignalPublicationBlocked("PLUS_SIGNAL_PUBLICATION_RETAINED_BAR_MISMATCH", day)
        proofs[day] = matched
    if first_open is not None:
        warmup = {day: days for day, days in expected.items() if day not in evaluation}
        proofs.update(_warmup_proofs(market, dataset, warmup, by_day, first_open, receipts, joint))
    if selected is BarFrequency.D1:
        _with_dated_execution_minutes(market, dataset, proofs, receipts)
    return tuple(proofs[day].proof() for day in expected)
