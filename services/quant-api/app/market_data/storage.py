"""Canonical month storage with immutable content-addressed candidates.

Catalog alone selects the active URI. Legacy fixed-path writes are restricted to
an explicitly selected offline repair shadow; normal publication never replaces.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
import re
import stat
from threading import Lock
from pathlib import Path
from typing import Protocol
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

from app.market_data.domain import BarFrequency, CanonicalBar, ContractError, DatasetKey, DatasetKind
from app.read_timings import phase, timed
from app.market_data.approved_ohlc_correction import approved_policy_for_partition
from app.market_data.approved_turnover import partition_policy
from app.market_data.source_quality import (
    NonpositiveCloseFact,
    PriceUnavailableFact,
    SourceQualityFact,
)


CANONICAL_COLUMNS = ("bar_end", "trading_day", "open", "high", "low", "close", "volume", "turnover", "open_interest")
CANONICAL_SCHEMA = pa.schema([
    pa.field("bar_end", pa.timestamp("us", tz="UTC"), nullable=False), pa.field("trading_day", pa.date32(), nullable=False),
    *[pa.field(name, pa.decimal128(38, 18), nullable=name in {"turnover", "open_interest"}) for name in CANONICAL_COLUMNS[2:]],
])
# Only physical daily bars may carry the paired, nullable exchange limits.
_CANONICAL_LIMIT_SCHEMA = CANONICAL_SCHEMA.append(
    pa.field("limit_up", pa.decimal128(38, 18))
).append(pa.field("limit_down", pa.decimal128(38, 18)))


def _validate_bar_schema(schema: pa.Schema, dataset: DatasetKey) -> None:
    if schema.equals(CANONICAL_SCHEMA, check_metadata=False):
        return
    if (dataset.kind is not DatasetKind.CONTRACT or dataset.frequency is not BarFrequency.D1
            or not schema.equals(_CANONICAL_LIMIT_SCHEMA, check_metadata=False)):
        raise StorageError("PHYSICAL_CONSISTENCY_INVALID")


# Immutable decoded facts only; active selection and Catalog quality are always
# rechecked by the caller. Bounded across short-lived request/service instances.
_DECODE_CACHE: OrderedDict[tuple[object, ...], tuple[CanonicalBar, ...]] = OrderedDict()
_DECODE_CACHE_LOCK = Lock()
_DECODE_CACHE_BARS = 200_000
_DECODE_CACHE_ENTRIES = 128
_PARTITION_VALIDATION_CACHE: OrderedDict[tuple[object, ...], tuple[tuple[CanonicalBar, ...], tuple[SourceQualityFact, ...]]] = OrderedDict()


def _file_identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class StorageError(RuntimeError):
    """存储层失败：发布校验、路径逃逸、文件不可读或物理一致性错误。"""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class PublishRequest:
    """单月分区发布请求：须携带完整 ``expected_bar_ends`` 以证明目标窗口无缺口。"""

    dataset: DatasetKey
    year: int
    month: int
    bars: tuple[CanonicalBar, ...]
    expected_bar_ends: tuple[datetime, ...]
    price_unavailable: tuple[PriceUnavailableFact, ...] = ()
    nonpositive_close: tuple[NonpositiveCloseFact, ...] = ()
    publication_provenance: Mapping[str, object] | None = None

    @property
    def source_quality(self) -> tuple[SourceQualityFact, ...]:
        return (*self.price_unavailable, *self.nonpositive_close)


@dataclass(frozen=True, slots=True)
class PublishedPartition:
    """发布成功后的分区描述，供 ``MarketCatalog.register_partition`` 登记。"""

    dataset: DatasetKey
    year: int
    month: int
    parquet_path: Path
    coverage_start: datetime | None
    coverage_end: datetime | None
    row_count: int
    source_coverage_start: datetime | None = None
    source_coverage_end: datetime | None = None
    source_quality: tuple[SourceQualityFact, ...] = ()
    source_quality_sha256: str | None = None
    publication_provenance: Mapping[str, object] | None = None


PartitionBoundaryValidator = Callable[[DatasetKey, tuple[CanonicalBar | SourceQualityFact, ...]], bool]


class CatalogPartitionLike(Protocol):
    """Catalog partition fields required by the physical integrity boundary."""

    @property
    def dataset(self) -> DatasetKey: ...

    @property
    def year(self) -> int: ...

    @property
    def month(self) -> int: ...

    @property
    def coverage_start(self) -> datetime | None: ...

    @property
    def coverage_end(self) -> datetime | None: ...

    @property
    def file_path(self) -> Path: ...

    @property
    def row_count(self) -> int: ...

    @property
    def source_quality(self) -> tuple[SourceQualityFact, ...]: ...

    @property
    def source_quality_sha256(self) -> str | None: ...

    @property
    def source_coverage_start(self) -> datetime | None: ...

    @property
    def source_coverage_end(self) -> datetime | None: ...


class CanonicalMonthlyStore:
    """Canonical 月分区 Parquet 存储：原子发布与严格 schema 读取。"""

    def __init__(self, root: Path, *, boundary_validator: PartitionBoundaryValidator | None = None) -> None:
        self.root = root.absolute()
        if ".." in self.root.parts:
            raise StorageError("CANONICAL_ROOT_ESCAPE")
        # 可选：按交易 session 边界拒绝越界 bar（维护管道注入）
        self.boundary_validator = boundary_validator

    @staticmethod
    def release_decoded_read_caches() -> None:
        """Drop reclaimable read reuse; already returned immutable facts stay valid."""
        with _DECODE_CACHE_LOCK:
            _PARTITION_VALIDATION_CACHE.clear()
            _DECODE_CACHE.clear()

    def publish(self, request: PublishRequest) -> PublishedPartition:
        """Install a validated immutable candidate without changing any Catalog pointer."""
        return self._publish(request, legacy_shadow=False)

    def publish_legacy_shadow(self, request: PublishRequest) -> PublishedPartition:
        """Only for the offline 0045 shadow; caller must validate its authorized root."""
        return self._publish(request, legacy_shadow=True)

    def _publish(self, request: PublishRequest, *, legacy_shadow: bool) -> PublishedPartition:
        self._validate(request)
        provenance = _validated_publication_provenance(request.publication_provenance)
        directory = self._month_directory(request.dataset, request.year, request.month)
        temporary = f"part.{uuid.uuid4().hex}.tmp"
        directory_fd = self._directory_fd(directory, create=True)
        try:
            schema = _CANONICAL_LIMIT_SCHEMA if any(bar.limit_up is not None for bar in request.bars) else CANONICAL_SCHEMA
            expected = pa.Table.from_pylist([bar.as_record() for bar in request.bars], schema=schema)
            policy = approved_policy_for_partition(request.dataset, request.bars)
            if policy is not None:
                expected = expected.replace_schema_metadata({b"guiyi.approved_local_ohlc_policy": json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()})
            turnover_policy = partition_policy(request.dataset, request.bars)
            if turnover_policy:
                expected = expected.replace_schema_metadata({
                    **(expected.schema.metadata or {}),
                    b"guiyi.approved_turnover_policy": json.dumps(turnover_policy, sort_keys=True).encode(),
                })
            if provenance is not None:
                # Adding metadata cannot bypass an existing corrupted immutable
                # candidate containing the exact same unannotated market values.
                legacy_buffer = pa.BufferOutputStream()
                pq.write_table(expected, legacy_buffer, compression="zstd", use_dictionary=False, version="2.6")
                legacy_payload = legacy_buffer.getvalue().to_pybytes()
                legacy_name = f"part.{hashlib.sha256(legacy_payload).hexdigest()}.parquet"
                try:
                    existing_candidate = self._read_bytes(directory_fd, legacy_name)
                except FileNotFoundError:
                    existing_candidate = None
                if existing_candidate is not None and existing_candidate != legacy_payload:
                    raise StorageError("IMMUTABLE_PARTITION_CONFLICT")
                metadata = dict(expected.schema.metadata or {})
                metadata[b"guiyi.historical_provenance"] = json.dumps(
                    provenance, sort_keys=True, separators=(",", ":")
                ).encode("ascii")
                expected = expected.replace_schema_metadata(metadata)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
            with os.fdopen(fd, "wb") as stream:
                pq.write_table(expected, stream, compression="zstd", use_dictionary=False, version="2.6")
                stream.flush()
                os.fsync(stream.fileno())
            payload = self._read_bytes(directory_fd, temporary)
            physical = pq.ParquetFile(pa.BufferReader(payload)).read()
            if not physical.equals(expected, check_metadata=True):
                raise StorageError("PHYSICAL_CONSISTENCY_INVALID")
            name = "part.parquet" if legacy_shadow else f"part.{hashlib.sha256(payload).hexdigest()}.parquet"
            if legacy_shadow:
                os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            else:
                try:
                    os.link(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)
                except FileExistsError:
                    if self._read_bytes(directory_fd, name) != payload:
                        raise StorageError("IMMUTABLE_PARTITION_CONFLICT") from None
            if self._read_bytes(directory_fd, name) != payload:
                raise StorageError("PHYSICAL_CONSISTENCY_INVALID")
            os.fsync(directory_fd)
            exceptions = tuple(request.source_quality)
            return PublishedPartition(
                request.dataset, request.year, request.month, directory / name,
                (request.bars[0].bar_end - _frequency_delta(request.dataset.frequency)) if request.bars else None,
                request.bars[-1].bar_end if request.bars else None,
                len(request.bars),
                _utc(request.expected_bar_ends[0]) - _frequency_delta(request.dataset.frequency),
                _utc(request.expected_bar_ends[-1]),
                exceptions,
                _quality_sha256(exceptions) if exceptions else None,
                provenance,
            )
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError("ATOMIC_PUBLISH_FAILED") from exc
        finally:
            try:
                os.unlink(temporary, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            finally:
                os.close(directory_fd)

    def _directory_fd(self, directory: Path, *, create: bool = False) -> int:
        """Walk every component without following links; sync each created entry.

        Missing root ancestors belong to the explicitly requested root path. Open
        existing ancestors read-only and create only missing path components,
        syncing every parent before proceeding, including existing entries from
        an interrupted or concurrent creation. Read-only access never fsyncs.
        """
        try:
            parts = directory.relative_to(self.root).parts
            if ".." in parts:
                raise StorageError("CANONICAL_ROOT_ESCAPE")
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(self.root.anchor, flags)
            try:
                for part in (*self.root.parts[1:], *parts):
                    try:
                        child = os.open(part, flags, dir_fd=fd)
                    except FileNotFoundError:
                        if not create:
                            raise
                        try:
                            os.mkdir(part, dir_fd=fd)
                        except FileExistsError:
                            # A concurrent publisher may have created this entry.
                            pass
                        child = os.open(part, flags, dir_fd=fd)
                    if create:
                        try:
                            # Existing entries may come from an interrupted or
                            # concurrent mkdir whose parent was never synced.
                            os.fsync(fd)
                        except BaseException:
                            os.close(child)
                            raise
                    os.close(fd)
                    fd = child
                return fd
            except BaseException:
                os.close(fd)
                raise
        except (ValueError, OSError) as exc:
            raise StorageError("PARTITION_UNREADABLE") from exc

    @staticmethod
    def _read_bytes(directory_fd: int, name: str) -> bytes:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        try:
            return CanonicalMonthlyStore._read_file_snapshot(fd)
        finally:
            os.close(fd)

    @staticmethod
    @timed("file_read")
    def _read_file_snapshot(fd: int) -> bytes:
        fd = os.dup(fd)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise StorageError("PARTITION_UNREADABLE")
            return stream.read()

    def read_publication_provenance(self, partition: CatalogPartitionLike) -> dict[str, object] | None:
        """Independently read provenance from verified Catalog-selected immutable bytes.

        Missing metadata means unknown legacy provenance; it is never synthesized.
        """
        payload, _fingerprint = self._verified_partition_payload(partition)
        metadata = pq.ParquetFile(pa.BufferReader(payload)).schema_arrow.metadata or {}
        raw = metadata.get(b"guiyi.historical_provenance")
        if raw is None:
            return None
        try:
            return _validated_publication_provenance(json.loads(raw))
        except (ValueError, TypeError, UnicodeError):
            raise StorageError("PUBLICATION_PROVENANCE_INVALID") from None

    def verified_partition_fingerprint(self, partition: CatalogPartitionLike) -> str:
        """Verify immutable Canonical bytes and Catalog quality without decoding Bars."""
        return self._verified_partition_payload(partition)[1]

    def _verified_partition_payload(self, partition: CatalogPartitionLike) -> tuple[bytes, str]:
        """One verified snapshot per invocation; never memoize authority checks."""
        directory = self._month_directory(partition.dataset, partition.year, partition.month)
        path = partition.file_path
        if path.parent != directory or not re.fullmatch(r"part(?:\.[0-9a-f]{64})?\.parquet", path.name):
            raise StorageError("PARTITION_CATALOG_MISMATCH")
        exceptions = tuple(partition.source_quality)
        if partition.source_quality_sha256 != (_quality_sha256(exceptions) if exceptions else None):
            raise StorageError("SOURCE_QUALITY_EVIDENCE_INVALID")
        if exceptions and partition.dataset.frequency is not BarFrequency.D1:
            raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
        try:
            fd = self._directory_fd(path.parent)
            try:
                payload = self._read_bytes(fd, path.name)
            finally:
                os.close(fd)
            with phase("integrity"):
                digest = hashlib.sha256(payload).hexdigest()
            if path.name != "part.parquet" and path.name != f"part.{digest}.parquet":
                raise StorageError("PARTITION_CONTENT_HASH_MISMATCH")
            return payload, digest
        except OSError as exc:
            raise StorageError("PARTITION_UNREADABLE") from exc

    def _read_path(self, path: Path, dataset: DatasetKey) -> tuple[CanonicalBar, ...]:
        try:
            fd = self._directory_fd(path.parent)
            try:
                file_fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(file_fd, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode):
                        raise StorageError("PARTITION_UNREADABLE")
                    # Legacy mutable paths are deliberately never reused.
                    cache_key = (str(path), *_file_identity(info)) if re.fullmatch(
                        r"part\.[0-9a-f]{64}\.parquet", path.name
                    ) else None
                    if cache_key is not None:
                        with _DECODE_CACHE_LOCK:
                            cached = _DECODE_CACHE.get(cache_key)
                            if cached is not None:
                                _DECODE_CACHE.move_to_end(cache_key)
                                return cached
                    payload = self._read_file_snapshot(stream.fileno())
                    if _file_identity(os.fstat(stream.fileno())) != _file_identity(info):
                        # The returned byte snapshot still undergoes hash/schema
                        # validation, but a concurrent change cannot be cached.
                        cache_key = None
            finally:
                os.close(fd)
            if path.name != "part.parquet":
                if path.name != f"part.{hashlib.sha256(payload).hexdigest()}.parquet":
                    raise StorageError("PARTITION_CONTENT_HASH_MISMATCH")
            with phase("parquet"):
                table = pq.ParquetFile(pa.BufferReader(payload)).read()
            _validate_bar_schema(table.schema, dataset)
            # Arrow's timezone-aware scalar conversion repeatedly resolves the
            # same timezone module for every row.  The schema above already
            # proves UTC; decode the identical microsecond values as naive and
            # attach UTC once per Python value instead.
            with phase("assemble"):
                bar_ends = table.column("bar_end").cast(pa.timestamp("us")).to_pylist()
                records = table.drop(["bar_end"]).to_pylist()
                values = tuple(
                    CanonicalBar(bar_end=bar_end.replace(tzinfo=UTC), **record)
                    for bar_end, record in zip(bar_ends, records, strict=True)
                )
            if cache_key is not None and len(values) <= _DECODE_CACHE_BARS:
                with _DECODE_CACHE_LOCK:
                    _DECODE_CACHE[cache_key] = values
                    _DECODE_CACHE.move_to_end(cache_key)
                    while (len(_DECODE_CACHE) > _DECODE_CACHE_ENTRIES or
                           sum(len(item) for item in _DECODE_CACHE.values()) > _DECODE_CACHE_BARS):
                        _DECODE_CACHE.popitem(last=False)
            return values
        except (OSError, pa.ArrowException, ContractError, TypeError, ValueError) as exc:
            raise StorageError("PARTITION_UNREADABLE") from exc

    def read_month(self, dataset: DatasetKey, year: int, month: int) -> tuple[CanonicalBar, ...]:
        """读取指定月 ``part.parquet``；schema 不符或 IO 失败映射为 ``StorageError``。"""
        return self._read_path(self.month_path(dataset, year, month), dataset)

    def read_receipted_month(
        self, dataset: DatasetKey, year: int, month: int, file_name: str,
    ) -> tuple[CanonicalBar, ...]:
        """Read only the immutable partition named by a verified publication receipt."""
        if not isinstance(file_name, str) or not re.fullmatch(r"part\.[a-f0-9]{64}\.parquet", file_name):
            raise StorageError("PUBLICATION_PROVENANCE_INVALID")
        return self._read_path(self._month_directory(dataset, year, month) / file_name, dataset)

    def read_catalog_partition(
        self,
        partition: CatalogPartitionLike,
    ) -> tuple[CanonicalBar, ...]:
        """Read one Catalog partition only when URI, rows and coverage match disk."""
        bars, exceptions = self.read_catalog_partition_quality(partition)
        if exceptions:
            raise StorageError("PARTITION_PRICE_UNAVAILABLE")
        return bars

    def read_catalog_partition_quality(
        self, partition: CatalogPartitionLike,
    ) -> tuple[tuple[CanonicalBar, ...], tuple[SourceQualityFact, ...]]:
        """Read a Catalog-pinned month with exact, source-backed date exceptions."""
        directory = self._month_directory(partition.dataset, partition.year, partition.month)
        path = partition.file_path
        if path.parent != directory or not re.fullmatch(r"part(?:\.[0-9a-f]{64})?\.parquet", path.name):
            raise StorageError("PARTITION_CATALOG_MISMATCH")
        values = self._read_path(path, partition.dataset)
        exceptions = self._catalog_source_quality(partition)
        # The file snapshot was verified above. Reuse its already completed
        # publication validation only for exactly the same Catalog contract.
        # Holding values in the entry prevents id reuse while this key exists.
        validation_key = (
            partition.dataset, partition.year, partition.month, str(path), id(values),
            partition.row_count, partition.coverage_start, partition.coverage_end,
            partition.source_coverage_start, partition.source_coverage_end,
            exceptions, partition.source_quality_sha256,
        )
        with _DECODE_CACHE_LOCK:
            verified = (_PARTITION_VALIDATION_CACHE.get(validation_key)
                        if self.boundary_validator is None and path.name != "part.parquet" else None)
            if verified is not None and verified[0] is values:
                _PARTITION_VALIDATION_CACHE.move_to_end(validation_key)
                return verified
        if not values and not exceptions:
            raise StorageError("PARTITION_EMPTY")
        if exceptions and (
            partition.source_quality_sha256 != _quality_sha256(exceptions)
        ):
            raise StorageError("SOURCE_QUALITY_EVIDENCE_INVALID")
        if not exceptions and partition.source_quality_sha256 is not None:
            raise StorageError("SOURCE_QUALITY_EVIDENCE_INVALID")
        expected_ends = tuple(sorted((bar.bar_end for bar in values), key=lambda end: end))
        expected_ends = tuple(sorted((*expected_ends, *(item.bar_end for item in exceptions))))
        if exceptions and (
            partition.source_coverage_start != expected_ends[0] - _frequency_delta(partition.dataset.frequency)
            or partition.source_coverage_end != expected_ends[-1]
        ):
            raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
        self._validate(PublishRequest(
            partition.dataset, partition.year, partition.month, values,
            expected_ends,
            tuple(item for item in exceptions if isinstance(item, PriceUnavailableFact)),
            tuple(item for item in exceptions if isinstance(item, NonpositiveCloseFact)),
        ))
        if partition.row_count != len(values):
            raise StorageError("PARTITION_ROW_COUNT_MISMATCH")
        if (partition.coverage_start != (
            values[0].bar_end - _frequency_delta(partition.dataset.frequency)
            if values else None
        ) or partition.coverage_end != (values[-1].bar_end if values else None)):
            raise StorageError("PARTITION_COVERAGE_MISMATCH")
        if self.boundary_validator is None and path.name != "part.parquet":
            with _DECODE_CACHE_LOCK:
                _PARTITION_VALIDATION_CACHE[validation_key] = (values, exceptions)
                _PARTITION_VALIDATION_CACHE.move_to_end(validation_key)
                while (len(_PARTITION_VALIDATION_CACHE) > _DECODE_CACHE_ENTRIES or
                       sum(len(item[0]) for item in _PARTITION_VALIDATION_CACHE.values()) > _DECODE_CACHE_BARS):
                    _PARTITION_VALIDATION_CACHE.popitem(last=False)
        return values, exceptions

    @staticmethod
    def _catalog_source_quality(partition: CatalogPartitionLike) -> tuple[SourceQualityFact, ...]:
        """The same Catalog quality contract for tuple and bounded readers."""
        exceptions = tuple(partition.source_quality)
        if exceptions and (partition.dataset.frequency is not BarFrequency.D1
                           or partition.dataset.kind is not DatasetKind.CONTRACT):
            raise StorageError("SOURCE_QUALITY_FREQUENCY_INVALID")
        if any(not isinstance(item, (PriceUnavailableFact, NonpositiveCloseFact)) for item in exceptions):
            raise StorageError("SOURCE_QUALITY_EVIDENCE_INVALID")
        if partition.source_quality_sha256 != (_quality_sha256(exceptions) if exceptions else None):
            raise StorageError("SOURCE_QUALITY_EVIDENCE_INVALID")
        return exceptions

    def iter_catalog_partition_quality_chunks(
        self, partition: CatalogPartitionLike, *, max_rows: int = 2000,
    ) -> Iterator[tuple[CanonicalBar, ...]]:
        """Verify a Catalog-selected month before yielding bounded decoded batches.

        The caller must treat yielded batches as provisional until exhaustion:
        a concurrent change to the opened file is checked after every batch.
        The ordinary tuple reader remains available for short queries.
        """
        if type(max_rows) is not int or not 1 <= max_rows <= 2000:
            raise StorageError("PARTITION_READ_BATCH_INVALID")
        directory = self._month_directory(partition.dataset, partition.year, partition.month)
        path = partition.file_path
        if path.parent != directory or not re.fullmatch(r"part(?:\.[0-9a-f]{64})?\.parquet", path.name):
            raise StorageError("PARTITION_CATALOG_MISMATCH")
        exceptions = self._catalog_source_quality(partition)

        directory_fd = self._directory_fd(directory)
        try:
            file_fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                              dir_fd=directory_fd)
        except OSError as exc:
            raise StorageError("PARTITION_UNREADABLE") from exc
        finally:
            os.close(directory_fd)
        try:
            with os.fdopen(file_fd, "rb") as stream:
                initial = os.fstat(stream.fileno())
                if not stat.S_ISREG(initial.st_mode):
                    raise StorageError("PARTITION_UNREADABLE")
                digest = hashlib.sha256()
                while data := stream.read(1024 * 1024):
                    digest.update(data)
                if path.name != "part.parquet" and path.name != f"part.{digest.hexdigest()}.parquet":
                    raise StorageError("PARTITION_CONTENT_HASH_MISMATCH")
                if _file_identity(os.fstat(stream.fileno())) != _file_identity(initial):
                    raise StorageError("PARTITION_UNREADABLE")

                def batches() -> Iterator[tuple[CanonicalBar, ...]]:
                    stream.seek(0)
                    parquet = pq.ParquetFile(stream)
                    _validate_bar_schema(parquet.schema_arrow, partition.dataset)
                    for batch in parquet.iter_batches(batch_size=max_rows):
                        table = pa.Table.from_batches([batch])
                        ends = table.column("bar_end").cast(pa.timestamp("us")).to_pylist()
                        records = table.drop(["bar_end"]).to_pylist()
                        yield tuple(CanonicalBar(bar_end=end.replace(tzinfo=UTC), **record)
                                    for end, record in zip(ends, records, strict=True))

                count = 0
                first: datetime | None = None
                last: datetime | None = None
                source_ends = [fact.bar_end for fact in exceptions]
                for rows in batches():
                    # DatabaseCoverageSource.valid_boundaries checks each fact's
                    # lifecycle, Calendar and Session endpoint membership. Those
                    # predicates are conjunctive, so checking every bounded batch
                    # and the typed quality facts is equivalent to the month tuple.
                    if rows and self.boundary_validator is not None and not self.boundary_validator(partition.dataset, rows):
                        raise StorageError("SESSION_BOUNDARY_INVALID")
                    for bar in rows:
                        if bar.trading_day.year != partition.year or bar.trading_day.month != partition.month:
                            raise StorageError("PARTITION_MONTH_MISMATCH")
                        if last is not None and bar.bar_end <= last:
                            raise StorageError("BAR_END_NOT_STRICTLY_INCREASING")
                        first = first or bar.bar_end
                        last = bar.bar_end
                        if exceptions:
                            source_ends.append(bar.bar_end)
                        count += 1
                if not count and not exceptions:
                    raise StorageError("PARTITION_EMPTY")
                if count != partition.row_count:
                    raise StorageError("PARTITION_ROW_COUNT_MISMATCH")
                delta = _frequency_delta(partition.dataset.frequency)
                if partition.coverage_start != (first - delta if first else None) or partition.coverage_end != last:
                    raise StorageError("PARTITION_COVERAGE_MISMATCH")
                for fact in exceptions:
                    if fact.trading_day.year != partition.year or fact.trading_day.month != partition.month:
                        raise StorageError("PARTITION_MONTH_MISMATCH")
                if exceptions and self.boundary_validator is not None and not self.boundary_validator(partition.dataset, exceptions):
                    raise StorageError("SESSION_BOUNDARY_INVALID")
                if exceptions:
                    source_ends.sort()
                    if any(left >= right for left, right in zip(source_ends, source_ends[1:])):
                        raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
                source_first = min((item for item in (first, *(fact.bar_end for fact in exceptions)) if item is not None), default=None)
                source_last = max((item for item in (last, *(fact.bar_end for fact in exceptions)) if item is not None), default=None)
                if exceptions and (source_first is None or partition.source_coverage_start != source_first - delta
                                   or partition.source_coverage_end != source_last):
                    raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
                if _file_identity(os.fstat(stream.fileno())) != _file_identity(initial):
                    raise StorageError("PARTITION_UNREADABLE")
                for rows in batches():
                    if _file_identity(os.fstat(stream.fileno())) != _file_identity(initial):
                        raise StorageError("PARTITION_UNREADABLE")
                    yield rows
                if _file_identity(os.fstat(stream.fileno())) != _file_identity(initial):
                    raise StorageError("PARTITION_UNREADABLE")
        except (OSError, pa.ArrowException, ContractError, TypeError, ValueError) as exc:
            raise StorageError("PARTITION_UNREADABLE") from exc

    def month_path(self, dataset: DatasetKey, year: int, month: int) -> Path:
        """Return only the legacy fixed path; active readers must use the Catalog URI."""
        return self._month_directory(dataset, year, month) / "part.parquet"

    def _month_directory(self, dataset: DatasetKey, year: int, month: int) -> Path:
        """拼接月分区目录并校验仍在 ``canonical_root`` 内（防路径注入）。"""
        path = self.root.joinpath(*dataset.relative_root.parts, f"year={year:04d}", f"month={month:02d}")
        if path != self.root and self.root not in path.parents:
            raise StorageError("CANONICAL_ROOT_ESCAPE")
        return path

    def validate(self, request: PublishRequest) -> None:
        """Read-only publication validation, without creating a candidate file."""
        self._validate(request)

    def _validate(self, request: PublishRequest) -> None:
        """发布前完整性校验：非空、bar_end 严格递增、与 expected 完全一致、归属正确月份。"""
        if (not request.bars and not request.source_quality) or not request.expected_bar_ends or not 1 <= request.month <= 12:
            raise StorageError("EMPTY_PARTITION")
        ends = tuple(bar.bar_end for bar in request.bars)
        if any(left >= right for left, right in zip(ends, ends[1:])):
            raise StorageError("BAR_END_NOT_STRICTLY_INCREASING")
        expected_ends = tuple(_utc(item) for item in request.expected_bar_ends)
        # 与维护层计算的期望 bar_end 序列必须逐根相等，禁止缺 bar 或多余 bar
        exceptions = tuple(request.source_quality)
        if exceptions and (
            request.dataset.frequency is not BarFrequency.D1
            or request.dataset.kind is not DatasetKind.CONTRACT
        ):
            raise StorageError("SOURCE_QUALITY_FREQUENCY_INVALID")
        if any(not isinstance(item, (PriceUnavailableFact, NonpositiveCloseFact)) for item in exceptions):
            raise StorageError("SOURCE_QUALITY_EVIDENCE_INVALID")
        combined = tuple(sorted((*ends, *(item.bar_end for item in exceptions))))
        if combined != expected_ends or any(left >= right for left, right in zip(expected_ends, expected_ends[1:])):
            if exceptions:
                raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
            raise StorageError("TARGET_WINDOW_INCOMPLETE")
        for bar in request.bars:
            if bar.trading_day.year != request.year or bar.trading_day.month != request.month:
                raise StorageError("PARTITION_MONTH_MISMATCH")
            if bar.limit_up is not None and (
                request.dataset.frequency is not BarFrequency.D1 or request.dataset.kind is not DatasetKind.CONTRACT
            ):
                raise StorageError("PRICE_LIMIT_OWNER_INVALID")
        for item in exceptions:
            if item.trading_day.year != request.year or item.trading_day.month != request.month:
                raise StorageError("PARTITION_MONTH_MISMATCH")
        # The authority must validate both kinds of source endpoint. In particular,
        # an all-exception month cannot bypass Calendar/Session/lifecycle checks.
        boundary_facts: tuple[CanonicalBar | SourceQualityFact, ...] = (*request.bars, *exceptions)
        if self.boundary_validator is not None and not self.boundary_validator(request.dataset, boundary_facts):
            raise StorageError("SESSION_BOUNDARY_INVALID")


def _frequency_delta(frequency: BarFrequency) -> timedelta:
    """单根 bar 的时间宽度，用于由首根 ``bar_end`` 反推 ``coverage_start``。"""
    return {BarFrequency.M1: timedelta(minutes=1), BarFrequency.M5: timedelta(minutes=5), BarFrequency.M15: timedelta(minutes=15), BarFrequency.M30: timedelta(minutes=30), BarFrequency.H1: timedelta(hours=1), BarFrequency.D1: timedelta(days=1), BarFrequency.W1: timedelta(days=7)}[frequency]


def _quality_sha256(exceptions: tuple[SourceQualityFact, ...]) -> str:
    payload = [item.to_record() for item in exceptions]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _utc(value: object) -> datetime:
    """将期望 bar_end 规范为 UTC；非法输入视为 ``EXPECTED_BAR_END_INVALID``。"""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StorageError("EXPECTED_BAR_END_INVALID")
    return value.astimezone(UTC)


def _validated_publication_provenance(value: Mapping[str, object] | None) -> dict[str, object] | None:
    if value is None:
        return None
    if (not isinstance(value, Mapping) or set(value) != {"version", "input_source", "input_sha256"}
            or type(value["version"]) is not int or value["version"] != 1
            or not isinstance(value["input_source"], str)
            or value["input_source"] not in {"rqdata", "historical_provider", "canonical_1m"}
            or not isinstance(value["input_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", value["input_sha256"]) is None):
        raise StorageError("PUBLICATION_PROVENANCE_INVALID")
    return dict(value)
