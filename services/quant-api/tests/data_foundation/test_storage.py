from __future__ import annotations

from datetime import UTC, date, datetime
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from typing import cast

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app.market_data.domain import CanonicalBar, DatasetKey
from app.market_data.storage import CANONICAL_COLUMNS, CanonicalMonthlyStore, PublishRequest, StorageError


def _bar(minute: int) -> CanonicalBar:
    value = Decimal("100")
    return CanonicalBar(datetime(2025, 1, 2, 1, minute, tzinfo=UTC), date(2025, 1, 2), value, value, value, value, 1, 10, 20)


def _request(bars: tuple[CanonicalBar, ...], *, expected: tuple[datetime, ...] | None = None) -> PublishRequest:
    return PublishRequest(DatasetKey("continuous", "jm", "MAIN", "1m"), 2025, 1, bars, expected or tuple(bar.bar_end for bar in bars))


def test_publish_writes_only_one_validated_month_parquet(tmp_path) -> None:
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1), _bar(2))))

    assert result.parquet_path.parent.relative_to(tmp_path).as_posix() == "kind=continuous/symbol=jm/series=MAIN/frequency=1m/year=2025/month=01"
    assert result.row_count == 2
    assert pq.read_schema(result.parquet_path).names == list(CANONICAL_COLUMNS)
    assert store.read_catalog_partition(_partition(result)) == (_bar(1), _bar(2))
    assert not tuple(tmp_path.rglob("manifest.json"))
    assert not tuple(tmp_path.rglob("*.bak"))


def test_receipt_requires_exact_immutable_month_and_digest(tmp_path):
    store = CanonicalMonthlyStore(tmp_path)
    request = _request((_bar(1),))
    old = store.publish(request).parquet_path
    newer = store.publish(_request((_bar(1), _bar(2)))).parquet_path
    assert store.read_receipted_month(request.dataset, 2025, 1, old.name) == request.bars
    for name in ("part.parquet", "../" + old.name, old.name.upper(), str(old)):
        with pytest.raises(StorageError, match="PUBLICATION_PROVENANCE_INVALID"):
            store.read_receipted_month(request.dataset, 2025, 1, name)
    with pytest.raises(StorageError):
        store.read_receipted_month(request.dataset, 2025, 2, old.name)
    old.write_bytes(newer.read_bytes())
    with pytest.raises(StorageError, match="PARTITION_CONTENT_HASH_MISMATCH"):
        store.read_receipted_month(request.dataset, 2025, 1, old.name)


def test_bounded_catalog_reader_matches_tuple_reader(tmp_path) -> None:
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1), _bar(2))))
    partition = _partition(result)
    chunks = tuple(store.iter_catalog_partition_quality_chunks(partition, max_rows=1))
    assert chunks == ((_bar(1),), (_bar(2),))
    assert tuple(bar for chunk in chunks for bar in chunk) == store.read_catalog_partition(partition)


def test_physical_daily_price_limits_round_trip_in_both_readers(tmp_path) -> None:
    bar = replace(_bar(1), limit_up=Decimal("120"), limit_down=Decimal("80"))
    store = CanonicalMonthlyStore(tmp_path)
    request = PublishRequest(DatasetKey("contract", "jm", "JM2505", "1d"), 2025, 1, (bar,), (bar.bar_end,))
    partition = _partition(store.publish(request))
    assert store.read_catalog_partition(partition) == (bar,)
    assert tuple(store.iter_catalog_partition_quality_chunks(partition, max_rows=1)) == ((bar,),)
    with pytest.raises(StorageError, match="PRICE_LIMIT_OWNER_INVALID"):
        store.publish(_request((bar,)))


@pytest.mark.parametrize("extension", ["limit_down", "unknown_field"])
def test_both_readers_validate_price_limit_extension(tmp_path, extension):
    store = CanonicalMonthlyStore(tmp_path)
    expected = (_bar(1),)
    published = store.publish(
        PublishRequest(DatasetKey("contract", "jm", "JM2505", "1d"), 2025, 1,
                       expected, tuple(bar.bar_end for bar in expected))
    )
    bars = pq.ParquetFile(published.parquet_path).read()
    prices = pa.array([Decimal("110")], type=pa.decimal128(38, 18))
    bars = bars.append_column("limit_up", prices).append_column(extension, pa.array([Decimal("90")], type=prices.type))
    temporary = tmp_path / "extended.parquet"
    pq.write_table(bars, temporary)
    digest = sha256(temporary.read_bytes()).hexdigest()
    target = published.parquet_path.with_name(f"part.{digest}.parquet")
    temporary.rename(target)
    partition = _partition(replace(published, parquet_path=target))
    if extension == "limit_down":
        expected = (replace(expected[0], limit_up=Decimal("110"), limit_down=Decimal("90")),)
        assert store.read_catalog_partition(partition) == expected
        assert tuple(store.iter_catalog_partition_quality_chunks(partition, max_rows=1)) == (expected,)
    else:
        with pytest.raises(StorageError, match="PHYSICAL_CONSISTENCY_INVALID"):
            store.read_catalog_partition(partition)
        with pytest.raises(StorageError, match="PHYSICAL_CONSISTENCY_INVALID"):
            next(store.iter_catalog_partition_quality_chunks(partition, max_rows=1))


def test_bounded_catalog_reader_rejects_tampered_content_before_yield(tmp_path) -> None:
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1), _bar(2))))
    result.parquet_path.write_bytes(b"tampered")
    with pytest.raises(StorageError, match="PARTITION_CONTENT_HASH_MISMATCH"):
        next(store.iter_catalog_partition_quality_chunks(_partition(result), max_rows=1))


def test_publish_rejects_invalid_or_incomplete_month(tmp_path) -> None:
    store = CanonicalMonthlyStore(tmp_path)
    with pytest.raises(StorageError, match="BAR_END_NOT_STRICTLY_INCREASING"):
        store.publish(_request((_bar(1), _bar(1))))
    with pytest.raises(StorageError, match="TARGET_WINDOW_INCOMPLETE"):
        store.publish(_request((_bar(1),), expected=(_bar(1).bar_end, _bar(2).bar_end)))


def test_publish_rejects_naive_expected_bar_end(tmp_path) -> None:
    store = CanonicalMonthlyStore(tmp_path)

    with pytest.raises(StorageError, match="EXPECTED_BAR_END_INVALID"):
        store.publish(_request((_bar(1),), expected=(datetime(2025, 1, 2, 1, 1),)))

    with pytest.raises(StorageError, match="EXPECTED_BAR_END_INVALID"):
        store.publish(_request((_bar(1),), expected=(cast(datetime, "invalid"),)))


def _partition(result):
    from app.market_data.catalog import CatalogPartition
    return CatalogPartition(result.dataset, result.year, result.month, result.coverage_start, result.coverage_end, result.parquet_path, result.row_count)


def test_provenance_uses_one_verified_file_snapshot(tmp_path, monkeypatch):
    store = CanonicalMonthlyStore(tmp_path)
    published = store.publish(_request((_bar(1), _bar(2))))
    reads = []
    original = store._read_file_snapshot

    def read(fd):
        reads.append(fd)
        return original(fd)

    monkeypatch.setattr(CanonicalMonthlyStore, "_read_file_snapshot", staticmethod(read))
    assert store.read_publication_provenance(_partition(published)) is None
    assert len(reads) == 1


def test_publication_preserves_previous_bytes_and_catalog_pointer(tmp_path):
    import hashlib
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    old_bytes = old.parquet_path.read_bytes()
    new = store.publish(_request((_bar(1), _bar(2))))
    assert old.parquet_path != new.parquet_path
    assert old.parquet_path.read_bytes() == old_bytes
    assert new.parquet_path.name == f"part.{hashlib.sha256(new.parquet_path.read_bytes()).hexdigest()}.parquet"
    assert store.read_catalog_partition(_partition(old)) == (_bar(1),)
    assert store.read_catalog_partition(_partition(new)) == (_bar(1), _bar(2))
    assert store.publish(_request((_bar(1),))).parquet_path == old.parquet_path


def test_catalog_rejects_tampered_hash_and_symlink(tmp_path):
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1),)))
    result.parquet_path.write_bytes(b"corruption")
    with pytest.raises(StorageError):
        store.read_catalog_partition(_partition(result))
    result.parquet_path.unlink()
    other = tmp_path / "other.parquet"
    other.write_bytes(b"corruption")
    result.parquet_path.symlink_to(other)
    with pytest.raises(StorageError):
        store.read_catalog_partition(_partition(result))


def test_explicit_legacy_shadow_publish(tmp_path):
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish_legacy_shadow(_request((_bar(1),)))
    assert result.parquet_path.name == "part.parquet"
    assert store.read_month(result.dataset, 2025, 1) == (_bar(1),)
    assert store.read_catalog_partition(_partition(result)) == (_bar(1),)


def test_candidate_install_failure_preserves_old_partition(tmp_path, monkeypatch):
    import os
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    old_bytes = old.parquet_path.read_bytes()
    def fail(*args, **kwargs):
        raise OSError("injected install failure")
    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(StorageError, match="ATOMIC_PUBLISH_FAILED"):
        store.publish(_request((_bar(1), _bar(2))))
    assert old.parquet_path.read_bytes() == old_bytes
    assert store.read_catalog_partition(_partition(old)) == (_bar(1),)
    assert not list(tmp_path.rglob("*.tmp"))


def test_existing_content_address_is_never_overwritten(tmp_path):
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    old.parquet_path.write_bytes(b"damaged")
    with pytest.raises(StorageError, match="IMMUTABLE_PARTITION_CONFLICT"):
        store.publish(_request((_bar(1),)))
    assert old.parquet_path.read_bytes() == b"damaged"


def test_parent_symlink_rejected_on_read_and_publish(tmp_path):
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    directory = old.parquet_path.parent
    relocated = directory.with_name("relocated")
    directory.rename(relocated)
    directory.symlink_to(relocated, target_is_directory=True)
    with pytest.raises(StorageError):
        store.read_catalog_partition(_partition(old))
    with pytest.raises(StorageError):
        store.publish(_request((_bar(1), _bar(2))))


def test_catalog_uri_preserves_symlink_and_rejects_traversal(tmp_path):
    from app.market_data.catalog import CatalogError, MarketCatalog
    catalog = object.__new__(MarketCatalog)
    catalog.canonical_root = tmp_path
    (tmp_path / "target").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "target", target_is_directory=True)
    assert catalog._resolve_uri("alias/part.parquet") == tmp_path / "alias/part.parquet"
    with pytest.raises(CatalogError):
        catalog._resolve_uri("target/../target/part.parquet")


def test_catalog_rejects_wrong_directory_and_row_count(tmp_path):
    from dataclasses import replace
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    partition = _partition(old)
    with pytest.raises(StorageError, match="PARTITION_CATALOG_MISMATCH"):
        store.read_catalog_partition(replace(partition, month=2))
    with pytest.raises(StorageError, match="PARTITION_ROW_COUNT_MISMATCH"):
        store.read_catalog_partition(replace(partition, row_count=2))
    with pytest.raises(StorageError, match="PARTITION_COVERAGE_MISMATCH"):
        store.read_catalog_partition(replace(partition, coverage_end=_bar(2).bar_end))


def test_hash_and_parse_use_same_snapshot(tmp_path, monkeypatch):
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    original = store._read_file_snapshot
    def read_then_change(fd):
        payload = original(fd)
        old.parquet_path.write_bytes(b"changed after reading")
        return payload
    monkeypatch.setattr(store, "_read_file_snapshot", read_then_change)
    assert store.read_catalog_partition(_partition(old)) == (_bar(1),)
    with pytest.raises(StorageError):
        store.read_catalog_partition(_partition(old))


def test_concurrent_candidates_do_not_replace_one_another(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store = CanonicalMonthlyStore(tmp_path)
    requests = [_request((_bar(1),)), _request((_bar(1), _bar(2)))] * 4
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(store.publish, requests))
    assert len({result.parquet_path for result in results}) == 2
    for result, request in zip(results, requests):
        assert store.read_catalog_partition(_partition(result)) == request.bars


def test_file_fsync_failure_keeps_previous_bytes(tmp_path, monkeypatch):
    import os
    store = CanonicalMonthlyStore(tmp_path)
    old = store.publish(_request((_bar(1),)))
    previous = old.parquet_path.read_bytes()
    def fail(fd):
        import stat
        if stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("injected fsync failure")
    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(StorageError, match="ATOMIC_PUBLISH_FAILED"):
        store.publish(_request((_bar(1), _bar(2))))
    assert old.parquet_path.read_bytes() == previous
    assert store.read_catalog_partition(_partition(old)) == (_bar(1),)


def test_legacy_read_validates_full_time_series(tmp_path):
    import pyarrow as pa
    from app.market_data.storage import CANONICAL_SCHEMA
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish_legacy_shadow(_request((_bar(1), _bar(2))))
    pq.write_table(pa.Table.from_pylist([_bar(2).as_record(), _bar(1).as_record()], schema=CANONICAL_SCHEMA), result.parquet_path)
    with pytest.raises(StorageError, match="BAR_END_NOT_STRICTLY_INCREASING"):
        store.read_catalog_partition(_partition(result))


def test_missing_root_syncs_each_parent_before_creating_descendant(tmp_path, monkeypatch):
    import os
    original_mkdir, original_fsync = os.mkdir, os.fsync
    pending = []
    synced = []
    def mkdir(path, mode=0o777, *, dir_fd=None):
        assert not pending, "parent must be fsynced before creating next directory"
        original_mkdir(path, mode, dir_fd=dir_fd)
        assert dir_fd is not None, "directory creation must use safe parent descriptor"
        pending.append(os.fstat(dir_fd).st_ino)
    def fsync(fd):
        inode = os.fstat(fd).st_ino
        original_fsync(fd)
        if pending:
            assert inode == pending.pop()
            synced.append(inode)
    monkeypatch.setattr(os, "mkdir", mkdir)
    monkeypatch.setattr(os, "fsync", fsync)
    root = tmp_path / "new-parent" / "canonical"
    result = CanonicalMonthlyStore(root).publish(_request((_bar(1),)))
    assert result.parquet_path.is_file()
    assert synced[:2] == [tmp_path.stat().st_ino, root.parent.stat().st_ino]


def test_missing_root_parent_fsync_failure_stops_before_candidate(tmp_path, monkeypatch):
    import os
    original_fsync = os.fsync
    def fsync(fd):
        if os.fstat(fd).st_ino == tmp_path.stat().st_ino:
            raise OSError("injected root parent sync failure")
        original_fsync(fd)
    monkeypatch.setattr(os, "fsync", fsync)
    root = tmp_path / "new-parent" / "canonical"
    with pytest.raises(StorageError):
        CanonicalMonthlyStore(root).publish(_request((_bar(1),)))
    assert not root.exists()
    assert not list(tmp_path.rglob("*.parquet"))


def test_root_symlink_is_not_resolved_before_safe_walk(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(target, target_is_directory=True)
    with pytest.raises(StorageError):
        CanonicalMonthlyStore(alias / "canonical").publish(_request((_bar(1),)))
    assert not list(target.iterdir())


def test_retry_syncs_existing_root_parent_after_previous_fsync_failure(tmp_path, monkeypatch):
    import os
    root = tmp_path / "new-root"
    parent_inode = tmp_path.stat().st_ino
    original_fsync = os.fsync
    attempts = []
    def fail_parent(fd):
        if os.fstat(fd).st_ino == parent_inode:
            attempts.append(parent_inode)
            raise OSError("parent remains unsynced")
        original_fsync(fd)
    monkeypatch.setattr(os, "fsync", fail_parent)
    for _ in range(2):
        with pytest.raises(StorageError):
            CanonicalMonthlyStore(root).publish(_request((_bar(1),)))
    assert attempts == [parent_inode, parent_inode]
    assert not list(root.rglob("*.parquet"))


def test_concurrent_publisher_syncs_visible_but_unsynced_directory(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread
    import os
    root = tmp_path / "new-root"
    visible, release = Event(), Event()
    original_mkdir, original_fsync = os.mkdir, os.fsync
    parent_inode = tmp_path.stat().st_ino
    second_synced = Event()
    def mkdir(path, mode=0o777, *, dir_fd=None):
        original_mkdir(path, mode, dir_fd=dir_fd)
        if path == "new-root":
            visible.set()
            assert release.wait(5)
    def fsync(fd):
        if current_thread().name.startswith("second") and os.fstat(fd).st_ino == parent_inode:
            second_synced.set()
        original_fsync(fd)
    monkeypatch.setattr(os, "mkdir", mkdir)
    monkeypatch.setattr(os, "fsync", fsync)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="first") as first, ThreadPoolExecutor(max_workers=1, thread_name_prefix="second") as second:
        pending = first.submit(CanonicalMonthlyStore(root).publish, _request((_bar(1),)))
        try:
            assert visible.wait(5)
            result = second.submit(CanonicalMonthlyStore(root).publish, _request((_bar(1),))).result(timeout=5)
            assert result.parquet_path.is_file()
            assert second_synced.is_set()
        finally:
            release.set()
        pending.result(timeout=5)


def test_parent_sync_failure_closes_both_directory_descriptors(tmp_path, monkeypatch):
    import os
    original_open, original_close = os.open, os.close
    opened = set()
    def open_fd(*args, **kwargs):
        fd = original_open(*args, **kwargs)
        opened.add(fd)
        return fd
    def close_fd(fd):
        original_close(fd)
        opened.remove(fd)
    def fail_sync(fd):
        raise OSError("sync failure with child already open")
    monkeypatch.setattr(os, "open", open_fd)
    monkeypatch.setattr(os, "close", close_fd)
    monkeypatch.setattr(os, "fsync", fail_sync)
    with pytest.raises(StorageError):
        CanonicalMonthlyStore(tmp_path).publish(_request((_bar(1),)))
    assert opened == set()


def test_partition_structure_is_rejected_before_boundary_metadata(tmp_path):
    from dataclasses import replace

    def unexpected_metadata_query(_key, _bars):
        raise AssertionError("Invalid partition structure must precede metadata validation")

    store = CanonicalMonthlyStore(tmp_path, boundary_validator=unexpected_metadata_query)
    first = _bar(1)
    wrong_month = replace(_bar(2), trading_day=date(2025, 2, 2))
    with pytest.raises(StorageError, match="PARTITION_MONTH_MISMATCH"):
        store.publish(_request((first, wrong_month)))
    with pytest.raises(StorageError, match="TARGET_WINDOW_INCOMPLETE"):
        store.publish(_request((first,), expected=(first.bar_end, _bar(2).bar_end)))
    with pytest.raises(StorageError, match="BAR_END_NOT_STRICTLY_INCREASING"):
        store.publish(_request((first, first)))
    with pytest.raises(StorageError, match="EMPTY_PARTITION"):
        store.publish(_request(()))


def test_verified_partition_fingerprint_checks_bytes_without_decoding(tmp_path, monkeypatch):
    import hashlib
    store = CanonicalMonthlyStore(tmp_path)
    published = store.publish(_request((_bar(1), _bar(2))))
    monkeypatch.setattr(pq, "ParquetFile", lambda *args, **kwargs: pytest.fail("proof decoded bars"))
    assert store.verified_partition_fingerprint(_partition(published)) == hashlib.sha256(published.parquet_path.read_bytes()).hexdigest()
    published.parquet_path.write_bytes(b"changed")
    with pytest.raises(StorageError, match="PARTITION_CONTENT_HASH_MISMATCH"):
        store.verified_partition_fingerprint(_partition(published))


def test_compact_fingerprint_rejects_unverified_quality_and_wrong_partition_scope(tmp_path):
    from dataclasses import replace
    store = CanonicalMonthlyStore(tmp_path)
    partition = _partition(store.publish(_request((_bar(1),))))
    with pytest.raises(StorageError, match='SOURCE_QUALITY_EVIDENCE_INVALID'):
        store.verified_partition_fingerprint(replace(partition, source_quality_sha256='a' * 64))
    with pytest.raises(StorageError, match='PARTITION_CATALOG_MISMATCH'):
        store.verified_partition_fingerprint(replace(partition, month=2))


@pytest.mark.parametrize("digest_mode", ("missing", "tampered", "valid"))
def test_compact_fingerprint_rejects_minute_source_quality_facts(tmp_path, digest_mode):
    from dataclasses import replace
    from app.market_data.source_quality import PriceUnavailableFact
    from app.market_data.storage import _quality_sha256
    store = CanonicalMonthlyStore(tmp_path)
    partition = _partition(store.publish(_request((_bar(1),))))
    at = _bar(1).bar_end
    fact = PriceUnavailableFact(
        at, _bar(1).trading_day, Decimal(0), Decimal(0), Decimal(0),
        Decimal(100), Decimal(1), Decimal(10), Decimal(20),
        "a" * 64, "b" * 64, at,
    )
    digest = _quality_sha256((fact,)) if digest_mode == "valid" else "c" * 64 if digest_mode == "tampered" else None
    expected = "SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED" if digest_mode == "valid" else "SOURCE_QUALITY_EVIDENCE_INVALID"
    with pytest.raises(StorageError, match=expected):
        store.verified_partition_fingerprint(
            replace(partition, source_quality=(fact,), source_quality_sha256=digest)
        )


def test_historical_provenance_is_bound_to_immutable_physical_bytes(tmp_path):
    from dataclasses import replace
    import json
    provenance = {"version": 1, "input_source": "canonical_1m", "input_sha256": "a" * 64}
    store = CanonicalMonthlyStore(tmp_path)
    request = replace(_request((_bar(1), _bar(2))), publication_provenance=provenance)
    published = store.publish(request)
    physical = json.loads(pq.read_schema(published.parquet_path).metadata[b"guiyi.historical_provenance"])
    assert physical == provenance
    assert published.publication_provenance == provenance
    assert store.read_publication_provenance(_partition(published)) == provenance
    assert store.read_catalog_partition(_partition(published)) == request.bars
    legacy = store.publish(_request(request.bars))
    assert b"guiyi.historical_provenance" not in (pq.read_schema(legacy.parquet_path).metadata or {})
    assert legacy.parquet_path != published.parquet_path
    assert store.read_publication_provenance(_partition(legacy)) is None


@pytest.mark.parametrize("provenance", [
    {"version": 1, "input_source": "live", "input_sha256": "a" * 64},
    {"version": 1, "input_source": "canonical_1m", "input_sha256": "bad"},
    {"version": 1, "input_source": "canonical_1m", "input_sha256": "a" * 64, "secret": "forbidden"},
])
def test_provenance_rejects_unbounded_or_live_sources(tmp_path, provenance):
    from dataclasses import replace
    with pytest.raises(StorageError, match="PUBLICATION_PROVENANCE_INVALID"):
        CanonicalMonthlyStore(tmp_path).publish(replace(_request((_bar(1),)), publication_provenance=provenance))


def test_immutable_decode_reuse_still_rechecks_file_and_catalog(tmp_path, monkeypatch):
    from dataclasses import replace
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1), _bar(2))))
    partition = _partition(result)
    first = store.read_catalog_partition(partition)
    def unexpected_decode(*_args, **_kwargs):
        raise AssertionError("verified immutable rows should be reused across readers")
    monkeypatch.setattr(pq, "ParquetFile", unexpected_decode)
    assert CanonicalMonthlyStore(tmp_path).read_catalog_partition(partition) == first
    with pytest.raises(StorageError, match="PARTITION_ROW_COUNT_MISMATCH"):
        store.read_catalog_partition(replace(partition, row_count=3))
    result.parquet_path.write_bytes(b"corruption")
    with pytest.raises(StorageError, match="PARTITION_CONTENT_HASH_MISMATCH"):
        store.read_catalog_partition(partition)


def test_verified_partition_reuses_validation_only_for_exact_catalog_identity(tmp_path, monkeypatch):
    from dataclasses import replace
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1), _bar(2))))
    partition = _partition(result)
    original = store._validate
    calls = []
    def validate(request):
        calls.append(request)
        return original(request)
    monkeypatch.setattr(store, "_validate", validate)
    assert store.read_catalog_partition(partition) == (_bar(1), _bar(2))
    assert store.read_catalog_partition(partition) == (_bar(1), _bar(2))
    assert len(calls) == 1
    with pytest.raises(StorageError, match="PARTITION_ROW_COUNT_MISMATCH"):
        store.read_catalog_partition(replace(partition, row_count=3))


def test_publication_validation_cache_never_bypasses_another_boundary_authority(tmp_path):
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1),)))
    partition = _partition(result)
    assert store.read_catalog_partition(partition) == (_bar(1),)
    rejecting = CanonicalMonthlyStore(tmp_path, boundary_validator=lambda *_args: False)
    with pytest.raises(StorageError, match="SESSION_BOUNDARY_INVALID"):
        rejecting.read_catalog_partition(partition)


def test_releasing_read_caches_preserves_pinned_facts_and_revalidates(tmp_path, monkeypatch):
    import app.market_data.storage as storage
    store = CanonicalMonthlyStore(tmp_path)
    result = store.publish(_request((_bar(1), _bar(2))))
    partition = _partition(result)
    pinned = store.read_catalog_partition(partition)
    assert storage._DECODE_CACHE and storage._PARTITION_VALIDATION_CACHE
    store.release_decoded_read_caches()
    assert not storage._DECODE_CACHE and not storage._PARTITION_VALIDATION_CACHE
    assert pinned == (_bar(1), _bar(2))
    validations = []
    original = store._validate
    def checked(request):
        validations.append(request)
        return original(request)
    monkeypatch.setattr(store, "_validate", checked)
    assert store.read_catalog_partition(partition) == pinned
    assert len(validations) == 1


def test_limits_require_matching_contract_and_unique_date():
    from types import SimpleNamespace
    from app.market_data.rqdata_adapter import InfrastructureError, RQDataClient

    day = date(2025, 1, 2)
    row = dict(date=day, order_book_id="JM2505", limit_up="110", limit_down="90")
    rows = [row]
    client = object.__new__(RQDataClient)
    client.api = SimpleNamespace(get_price=lambda *args, **kwargs: rows)
    assert client.daily_price_limits("JM2505", (day,)) == {day: (Decimal("110"), Decimal("90"))}
    for invalid in ([row, row], [dict(row, order_book_id="JM2509")], [dict(row, limit_down="111")]):
        rows[:] = invalid
        with pytest.raises(InfrastructureError):
            client.daily_price_limits("JM2505", (day,))
