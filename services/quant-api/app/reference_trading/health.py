"""Independent read-only forward health, using bounded set-based queries."""

from __future__ import annotations

from app.reference_trading.recording_scope import LIVE_FREQUENCIES, FREQUENCIES, calculation_scope_clause

from datetime import UTC, date, datetime
from concurrent.futures import ThreadPoolExecutor
import re

from sqlalchemy import and_, case, func, select, text
from sqlalchemy.orm import load_only
from types import SimpleNamespace

from app.db.readonly import readonly_transaction
from app.reference_trading.models import (
    ReferenceBatch, ReferenceCaptureReconciliation, ReferenceStream,
)
from app.reference_trading.presentation import require_envelope


def read_worker_health_summary(*, include_receipts=False):
    """Read the current binding's published diagnostics without scanning market data."""
    from app.runtime_bindings import resolve_service_binding
    from app.runtime_handover import read_service_state

    service = "reference-worker"
    binding = resolve_service_binding(service)
    if binding is None or not binding.enabled:
        value = {"status": "disabled"}
        if include_receipts:
            value["binding_status"] = "UNKNOWN" if binding is None else "DISABLED"
        return value
    binding_summary = {"generation": binding.generation}
    if include_receipts:
        binding_summary.update(binding_status="ENABLED", deployment=binding.tag, commit=binding.commit)
    state = read_service_state(service)
    if not state or state.get("generation") != binding.generation:
        return {"status": "unverified", **binding_summary}
    stamp = state.get("at")
    if not isinstance(stamp, str):
        return {"status": "unverified", **binding_summary}
    observed_at = datetime.fromisoformat(stamp)
    if observed_at.tzinfo is None:
        return {"status": "unverified", **binding_summary}
    age_seconds = (datetime.now(UTC) - observed_at).total_seconds()
    proof = state.get("proof", {})
    summary = {**binding_summary, "observed_at": observed_at.isoformat()}
    if include_receipts:
        summary.update({key: proof[key] for key in ("reference_receipts", "canonical_compute", "failure_code",
                                                       "indicator_archive", "indicator_archive_unavailable")
                        if key in proof})
    if state.get("phase") != "active" or not 0 <= age_seconds <= 60:
        if include_receipts:
            summary["heartbeat_stale"] = not 0 <= age_seconds <= 60
        return {**summary, "status": "unverified"}
    report = proof.get("reference_runtime", {})
    return {
        **summary,
        "status": "ready" if state.get("ready") is True else "not_ready",
        **{key: report[key] for key in (
            "stage", "enabled_count", "pending_keys", "blocked_count",
            "blocked_counts", "unavailable_weekly_count", "last_success",
        ) if key in report},
    }


def read_completed_canonical_endpoints(session, keys, at):
    """One bounded MDS read per product-period, shared across all strategy routes."""
    from app.market_data.composition import build_market_data_service
    from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
    from app.market_data.market_data_service import MarketDataError

    market = build_market_data_service(session)
    result = {}
    # One read-only transaction owns the mapping snapshot for all its periods.
    mapping_cache = {}
    for product, frequency in keys:
        value = {"expected_through": None, "expected_source": "canonical_completed",
                 "endpoint_status": "UNKNOWN", "endpoint_reason": None}
        try:
            page = market.query_page(SeriesPageQuery(
                SeriesKind.ACTUAL_DOMINANT, product, BarFrequency(frequency),
                # Catalog publication determines this historical endpoint;
                # prepared Session/MainMap metadata and Live time do not.
                before=None, limit=1,
            ), mapping_cache=mapping_cache)
            if not page.bars or page.bars[-1].bar_end > at:
                value["endpoint_reason"] = "COMPLETE_PERIOD_MISSING"
            else:
                value.update(expected_through=page.bars[-1].bar_end.isoformat(), endpoint_status="READY")
        except MarketDataError:
            value["endpoint_reason"] = "AUTHORITATIVE_ENDPOINT_UNAVAILABLE"
        result[(product, frequency)] = value
    return result


class ForwardReferenceHealth:
    def __init__(self, session_factory, *, endpoint_reader=None, now=lambda: datetime.now(UTC)):
        self._factory = session_factory
        self._endpoint_reader = endpoint_reader
        self._now = now

    def read(self, *, products=()) -> dict[str, object]:
        with self._factory() as session, readonly_transaction(session, timeout_seconds=15):
            streams = session.scalars(select(ReferenceStream).where(
                ReferenceStream.recording_mode == "forward_observation",
                calculation_scope_clause(ReferenceStream),
            ).order_by(ReferenceStream.stream_id)).all()
            keys = {(stream.product.lower(), stream.frequency) for stream in streams
                    if (stream.strategy_code.replace("-", "_").startswith("newow_")
                        or stream.strategy_code == "subing_reference")
                    and stream.frequency in FREQUENCIES}
            keys.update((product.lower(), frequency) for product in products
                        for frequency in FREQUENCIES)
            endpoints = self._endpoint_reader(session, tuple(sorted(keys)), self._now()) if self._endpoint_reader and keys else {}
            from app.reference_trading.independent_history import read_independent_history

            histories = read_independent_history(session, streams, endpoints) if streams else {}
            public_endpoints = [{"product": product, "frequency": frequency, **value}
                                for (product, frequency), value in sorted(endpoints.items())]
            if not streams:
                return {"enabled_count": 0, "streams": [], "source_endpoints": public_endpoints}
            ids = [stream.stream_id for stream in streams]
            b, s = ReferenceBatch, ReferenceStream
            active = and_(b.stream_id == s.stream_id, b.revision_id == s.active_revision_id)
            is_pending = and_(b.kind == "capture", b.consumed_by_batch_id.is_(None))
            is_quarantine = and_(b.kind == "diagnostic", b.batch_key.like("quarantine:%"))
            pending = {
                row[0]: row[1:] for row in session.execute(select(
                    b.stream_id, func.count(case((is_pending, b.batch_id))),
                    func.min(case((is_pending, b.observed_at))),
                    func.count(case((is_quarantine, b.batch_id))),
                    func.max(case((is_quarantine, b.processed_at))),
                ).join(s, active).where(
                    b.stream_id.in_(ids), is_pending | is_quarantine,
                ).group_by(b.stream_id))
            }
            observed = and_(b.kind == "calculation", b.observed_at.is_not(None),
                            b.observed_at >= s.recording_start)
            calculations = {
                row[0]: row[1:] for row in session.execute(select(
                    b.stream_id, func.max(case((observed, b.processed_at))), func.max(b.computed_through),
                    func.max(b.seq), func.max(case((b.observed_at.is_(None), b.computed_through))),
                    func.max(case((observed, b.computed_through))), func.max(case((observed, b.observed_at))),
                ).join(s, active).where(
                    b.stream_id.in_(ids), b.kind.in_(("seed_seal", "calculation")),
                    ~b.batch_key.like("forward:observation-gap:%"), b.seq <= s.latest_seq,
                ).group_by(b.stream_id))
            }
            gaps = dict(session.execute(select(
                b.stream_id, func.max(b.observed_at),
            ).join(s, active).where(
                b.stream_id.in_(ids), b.kind == "calculation",
                b.batch_key.like("forward:observation-gap:%"), b.seq <= s.latest_seq,
            ).group_by(b.stream_id)).all())
            r = ReferenceCaptureReconciliation
            comparison_rows = session.execute(select(r, b).options(load_only(
                b.batch_id, b.stream_id, b.revision_id, b.source_evidence, b.payload_hash, b.kind, b.processed_at,
            )).join(
                b, r.capture_batch_id == b.batch_id).join(s, active).where(
                b.stream_id.in_(ids), b.kind == "capture", r.status == "mismatch",
            )).all()
            from collections import Counter
            from app.reference_trading.source_revisions import resolved_mismatches

            revised = resolved_mismatches(session, comparison_rows)
            mismatches = Counter(capture.stream_id for comparison, capture in comparison_rows
                                 if comparison.reconciliation_id not in revised)
            source_revisions = {}
            for comparison, capture in comparison_rows:
                if comparison.reconciliation_id in revised:
                    source_revisions.setdefault(capture.stream_id, []).append(revised[comparison.reconciliation_id])
            conflict_groups = {(stream.product.lower(), stream.frequency) for stream in streams
                               if stream.enabled and (mismatches.get(stream.stream_id, 0)
                                  or pending.get(stream.stream_id, (0, None, 0, None))[2])}
            latest = select(b.stream_id, func.max(b.seq).label("seq")).join(s, active).where(
                b.stream_id.in_(ids), b.kind == "calculation", b.seq <= s.latest_seq,
                ~b.batch_key.like("forward:observation-gap:%"),
            ).group_by(b.stream_id).subquery()
            from app.reference_trading.scheduled_reconciliation import capture_reconciliation_statuses

            latest_capture = select(
                b.stream_id, b.batch_id,
                func.row_number().over(partition_by=b.stream_id,
                    order_by=(b.observed_at.desc(), b.batch_id.desc())).label("position"),
            ).join(s, active).where(b.stream_id.in_(ids), b.kind == "capture").subquery()
            capture_ids = dict(session.execute(select(
                latest_capture.c.stream_id, latest_capture.c.batch_id,
            ).where(latest_capture.c.position == 1)).all())
            reconciliation = capture_reconciliation_statuses(session, tuple(capture_ids.values()))
            states = {}
            state_sources = {}
            observed_days = {}
            starts = {stream.stream_id: stream.recording_start for stream in streams}
            from app.reference_trading.original_conflict import original_conflict_evidence, PENDING_MANIFEST, PREFIX
            typed_rows, pending_warmup_ids = [], set()
            # Project only health inputs in SQL. Replay checkpoints and full
            # historical evidence/manifests can be hundreds of MB per request.
            pending_key = (b.dependency_manifest.op("?")(PENDING_MANIFEST)
                           if session.get_bind().dialect.name == "postgresql"
                           else func.json_type(b.dependency_manifest,
                                               '$."' + PENDING_MANIFEST + '"').is_not(None))
            rows = session.execute(select(
                b.batch_id, b.stream_id, b.batch_key, b.kind, b.payload_hash, b.observed_at,
                case((b.kind == "seed_seal", pending_key), else_=False).label("pending_warmup"),
                case((b.kind == "diagnostic", b.source_evidence),
                     else_=None).label("diagnostic_evidence"),
                case((b.kind == "calculation", b.source_evidence["presentation_v1"]),
                     else_=None).label("presentation"),
            ).outerjoin(
                latest, (b.stream_id == latest.c.stream_id) & (b.seq == latest.c.seq),
            ).join(s, active).where(
                b.stream_id.in_(ids),
                latest.c.seq.is_not(None) | (b.kind == "seed_seal")
                | ((b.kind == "diagnostic") & b.batch_key.like(PREFIX + "%")),
            ))
            for row in rows.mappings():
                batch = SimpleNamespace(**row, source_evidence=row["diagnostic_evidence"])
                if batch.kind == "diagnostic":
                    typed_rows.append(batch)
                    continue
                if batch.kind == "seed_seal":
                    if batch.pending_warmup:
                        pending_warmup_ids.add(batch.stream_id)
                    continue
                presentation = batch.presentation
                if presentation is not None:
                    points = require_envelope(presentation)
                    state_point = next((
                        point for point in reversed(points)
                        if point.get("kind") == "indicator" and isinstance(point.get("value"), dict)
                        and point["value"].get("version") == "newow_bar_state_v1"
                    ), None)
                    states[batch.stream_id] = state_point["value"] if state_point else None
                    if state_point is not None:
                        state_sources[batch.stream_id] = "observed" if batch.observed_at is not None and stream_time_valid(batch.observed_at, starts[batch.stream_id]) else "historical_seed"
                        if state_sources[batch.stream_id] == "observed":
                            day = state_point.get("trading_day")
                            from app.reference_trading.presentation import PresentationUnavailable
                            try:
                                if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                                    raise ValueError
                            except ValueError as error:
                                raise PresentationUnavailable("PRESENTATION_CORRUPT") from error
                            observed_days[batch.stream_id] = day
            original_conflicts = original_conflict_evidence(session, ids, rows=typed_rows)
            original_conflict_counts: dict[str, int] = {}
            for conflict in original_conflicts:
                for binding in conflict["evidence"]["bindings"]:
                    route = binding["stream_id"]
                    original_conflict_counts[route] = original_conflict_counts.get(route, 0) + 1
            conflict_groups.update((stream.product.lower(), stream.frequency) for stream in streams
                                   if stream.enabled and original_conflict_counts.get(stream.stream_id, 0))
            items = []
            for stream in streams:
                count, oldest, quarantine_count, quarantine_processed = pending.get(stream.stream_id, (0, None, 0, None))
                success, computed, _seq, historical, observed_end, last_observed = calculations.get(stream.stream_id, (None,) * 6)
                gap = gaps.get(stream.stream_id)
                endpoint = endpoints.get((stream.product.lower(), stream.frequency), {
                    "expected_through": None, "expected_source": "canonical_completed",
                    "endpoint_status": "UNKNOWN", "endpoint_reason": "ENDPOINT_NOT_VERIFIED",
                })
                status = _recording_status(stream, endpoint, observed_end) if self._endpoint_reader else stream.health
                conflicted = bool(mismatches.get(stream.stream_id, 0) or quarantine_count
                    or original_conflict_counts.get(stream.stream_id, 0)
                    or (stream.enabled and (stream.product.lower(), stream.frequency) in conflict_groups))
                if stream.stream_id in pending_warmup_ids:
                    status = "PENDING_WARMUP"
                if conflicted:
                    status = "DATA_CONFLICT"
                items.append({
                    "stream_id": stream.stream_id, "enabled": stream.enabled,
                    "strategy_code": stream.strategy_code, "product": stream.product,
                    "frequency": stream.frequency, "active_revision_id": stream.active_revision_id,
                    "activation_generation": stream.activation_generation,
                    "recording_start": _iso(stream.recording_start),
                    "computed_through": _iso(computed),
                    "observation_boundary_at": _iso(gap),
                    "historical_computed_through": _iso(historical),
                    "observed_through": _iso(observed_end),
                    "last_observed_at": _iso(last_observed),
                    "latest_state_source": state_sources.get(stream.stream_id),
                    "latest_observed_trading_day": observed_days.get(stream.stream_id),
                    **endpoint,
                    "last_success": _iso(success),
                    "latest_reconciliation_status": reconciliation.get(capture_ids.get(stream.stream_id)),
                    "canonical_history": histories.get(stream.stream_id),
                    "pending_capture_count": count,
                    "oldest_pending_observed_at": _iso(oldest),
                    "reconciliation_mismatch_count": mismatches.get(stream.stream_id, 0),
                    "source_revision_count": len(source_revisions.get(stream.stream_id, ())),
                    "source_revisions": [{"capture_id": fact["capture_id"],
                                          "bar_end": fact["proof"]["observed_bar"]["bar_end"],
                                          "policy_version": fact["policy_version"],
                                          "differences": fact["proof"]["differences"],
                                          "impact_status": "INDEPENDENT_HISTORY_REQUIRED"}
                                         for fact in sorted(source_revisions.get(stream.stream_id, ()),
                                                            key=lambda x: x["proof"]["observed_bar"]["bar_end"],
                                                            reverse=True)[:20]],
                    "quarantined_observation_count": quarantine_count,
                    "original_conflict_terminal_count": original_conflict_counts.get(stream.stream_id, 0),
                    "last_quarantined_processed_at": _iso(quarantine_processed),
                    "unavailable_reason": ("ORIGINAL_OBSERVATION_CANONICAL_CONFLICT" if original_conflict_counts.get(stream.stream_id, 0)
                                           else "REFERENCE_CANONICAL_MISMATCH" if conflicted
                                           else "PENDING_WARMUP" if stream.stream_id in pending_warmup_ids else None),
                    "status": status, "latest_state": None if conflicted or stream.stream_id in pending_warmup_ids else states.get(stream.stream_id),
                })
            return {"enabled_count": sum(item["enabled"] is True for item in items), "streams": items,
                    "source_endpoints": public_endpoints}


def stream_time_valid(observed, start):
    if start is None:
        return False
    return observed.replace(tzinfo=observed.tzinfo or UTC) >= start.replace(tzinfo=start.tzinfo or UTC)


def _iso(value):
    return value.replace(tzinfo=value.tzinfo or UTC).isoformat() if value is not None else None


def _recording_status(stream, endpoint, observed):
    # A durable queue can be empty because an eligible Bar was never captured.
    # Compare source completion with actual observations, never the seed watermark.
    if not stream.enabled or stream.health not in {"READY", "OBSERVATION_LAGGING"}:
        return stream.health
    if endpoint.get("endpoint_status") != "READY":
        return "SOURCE_UNAVAILABLE"
    try:
        raw = endpoint.get("expected_through")
        expected = datetime.fromisoformat(raw) if isinstance(raw, str) else None
        if expected is None or expected.tzinfo is None or stream.recording_start is None:
            return "SOURCE_UNAVAILABLE"
        start = stream.recording_start.replace(tzinfo=stream.recording_start.tzinfo or UTC)
        seen = observed.replace(tzinfo=observed.tzinfo or UTC) if observed else None
        if stream.health == "OBSERVATION_LAGGING" and (seen is None or seen < start):
            return "OBSERVATION_LAGGING"
        if expected >= start and (seen is None or seen < expected):
            return "OBSERVATION_LAGGING"
    except (TypeError, ValueError):
        return "SOURCE_UNAVAILABLE"
    return "READY"


def read_completed_recording_endpoints(session, keys, at, *, session_factory=None):
    """Historical publication and Session completion are separate authorities.

    The H1 expected endpoint comes from the shared recording seam even if Redis
    omitted a Bar; D1/W1 remain completed Canonical. No provider or write occurs.
    """
    from app.market_data.composition import build_market_read_service
    from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
    from app.redis_connections import get_redis_connection

    intraday = tuple(key for key in keys if key[1] in LIVE_FREQUENCIES)

    def completed_observations():
        if not intraday:
            return {}
        redis = None
        try:
            redis = get_redis_connection()
            reader = build_market_read_service(session, redis=redis)
            return reader.newow_completed_observation_endpoints(
                tuple(SeriesPageQuery(SeriesKind.ACTUAL_DOMINANT, product, BarFrequency(frequency))
                      for product, frequency in intraday), at,
            )
        except Exception:  # Failed Session authority cannot fall back to Canonical.
            return {}
        finally:
            if redis is not None:
                redis.close()

    if session_factory is not None and session.get_bind().dialect.name == "postgresql":
        # Keep every Canonical page on the detailed report's Catalog snapshot.
        # Group periods by product so each reader can share its mapping.
        snapshot = session.scalar(text("SELECT pg_export_snapshot()"))
        if not isinstance(snapshot, str) or re.fullmatch(r"[0-9A-F]{8}-[0-9A-F]{8}-[0-9]+", snapshot) is None:
            raise ValueError("REFERENCE_HEALTH_SNAPSHOT_INVALID")
        products = sorted({product for product, _ in keys})
        shards = [set(products[index::3]) for index in range(3)]

        def canonical_shard(products):
            with session_factory() as worker, worker.no_autoflush:
                worker.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                # The server-generated identifier must be a literal and must
                # be imported before any query in the reader transaction.
                worker.execute(text(f"SET TRANSACTION SNAPSHOT '{snapshot}'"))
                worker.execute(text("SET LOCAL statement_timeout = '15s'"))
                return read_completed_canonical_endpoints(
                    worker, tuple(key for key in keys if key[0] in products), at,
                )

        with ThreadPoolExecutor(max_workers=3) as executor:
            canonical = executor.map(canonical_shard, filter(None, shards))
            completed = completed_observations()
            result = {
                key: value
                for shard in canonical
                for key, value in shard.items()
            }
    else:
        result = read_completed_canonical_endpoints(session, keys, at)
        completed = completed_observations()
    for value in result.values():
        value["canonical_expected_through"] = value["expected_through"]
    for key in intraday:
        prior = result[key]
        try:
            value = completed[(key[0], BarFrequency(key[1]))]
            if value is None:
                raise ValueError("AUTHORITATIVE_ENDPOINT_UNAVAILABLE")
            end, _day, _contract = value
            if end is not None:
                if end.tzinfo is None or end > at:
                    raise ValueError("COMPLETE_PERIOD_INVALID")
                published = datetime.fromisoformat(prior["expected_through"]) if prior["expected_through"] else None
                if published is None or end > published:
                    result[key] = {"expected_through": end.isoformat(), "expected_source": "completed_live",
                        "endpoint_status": "READY", "endpoint_reason": None,
                        "canonical_expected_through": prior["canonical_expected_through"]}
        except Exception:  # No exception text or alternate source can prove a Session.
            result[key] = {"expected_through": None, "expected_source": "completed_live",
                "endpoint_status": "UNKNOWN", "endpoint_reason": "AUTHORITATIVE_ENDPOINT_UNAVAILABLE",
                "canonical_expected_through": prior["canonical_expected_through"]}
    return result
