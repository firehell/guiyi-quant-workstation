"""Read-only persisted historical reference views.

No historical driver, provider, advance operation, or notification code is
imported here.  A request owns one fresh repeatable-read transaction.
"""

from __future__ import annotations

from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Iterator
from binascii import Error as Base64Error
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
import json

from sqlalchemy import and_, false, func, or_, select, text, tuple_
from sqlalchemy.orm import Session, aliased, defer

from app.db.readonly import readonly_transaction
from app.reference_trading.manifest_storage import resolve_manifest
from app.reference_trading.contracts import SnapshotIdentity, manifest_sha256
from app.reference_trading.models import (
    ReferenceActionRow, ReferenceBatch, ReferenceMarkRow, ReferenceRevision, ReferenceStream, ReferenceTradeRow,
)
from app.reference_trading.planning import _canonical_identity, _CAPABILITIES
from app.reference_trading.presentation import require_envelope, _wire
from app.reference_trading.repository import (
    ReferenceRepository, RepositoryConflict, _identity_from_row,
)
from guiyi_quant.newow.reference_pricing import has_gap_fill
from guiyi_quant.reference_trading import RecordingMode, StreamIdentity
from guiyi_quant.reference_trading.htdy import MODEL_VERSION as HTDY_MODEL_VERSION


POLICY_VERSION = "entry_in_window_v1"
MAX_TOKEN_CHARS = 2048


class QueryConflict(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _encode(value: dict[str, object]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > 1536:
        raise QueryConflict("TOKEN_INVALID")
    return urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(value: str, *, kind: str) -> dict[str, object]:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_TOKEN_CHARS:
        raise QueryConflict("TOKEN_INVALID")
    try:
        raw = urlsafe_b64decode(value + "=" * (-len(value) % 4))
        parsed = json.loads(raw)
    except (ValueError, UnicodeError, Base64Error):
        raise QueryConflict("TOKEN_INVALID") from None
    if (
        not isinstance(parsed, dict)
        or parsed.get("kind") != kind
        or _encode(parsed) != value
    ):
        raise QueryConflict("TOKEN_INVALID")
    return parsed


def _day(value: object) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise QueryConflict("TOKEN_INVALID")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise QueryConflict("TOKEN_INVALID") from None


def _instant(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise QueryConflict("TOKEN_INVALID")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise QueryConflict("TOKEN_INVALID") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise QueryConflict("TOKEN_INVALID")
    return result


def _presentation_snapshot_window(snapshot_token: str, through: date, cutoff: datetime | None) -> tuple[date, date]:
    """Verify the read bound while retaining the signed window for snapshot identity."""
    saved = _decode(snapshot_token, kind="snapshot")
    saved_since, saved_through = _day(saved.get("since")), _day(saved.get("through"))
    if through > saved_through or cutoff != _instant(saved.get("cutoff")):
        raise QueryConflict("SNAPSHOT_CONFLICT")
    return saved_since, saved_through

class HistoricalReferenceQuery:
    def __init__(self, session_factory, *, market_scope: bool = False) -> None:
        self._factory = session_factory
        self._repository = ReferenceRepository(session_factory)
        self._market_scope = market_scope

    def _require_market_product(self, product: str) -> None:
        if self._market_scope:
            from app.market_data.product_retirement import assert_not_retired

            assert_not_retired(product)

    @staticmethod
    def capabilities() -> dict[str, object]:
        return {
            "code_support": {
                key: sorted(value) for key, value in _CAPABILITIES.items()
                if "-" in key
            },
            "readable_modes": ["historical_replay", "forward_observation"],
            "snapshot_scope": "immutable_audit_snapshot",
            "current_canonical_source_proven": False,
            "forward_observation": "requires_exact_activation",
            "page_opening": "separate_product_capability",
        }

    @staticmethod
    def _registered(row: ReferenceStream) -> bool:
        identity = _identity_from_row(row)
        if row.recording_mode == "historical_replay":
            return (
                row.frequency in _CAPABILITIES.get(row.strategy_code, ())
                and _canonical_identity(identity, allow_gap_fill=True)
            )
        if (
            row.recording_mode != "forward_observation"
            or not identity.observation_policy_version
            or has_gap_fill(identity.formula_versions)
        ):
            return False
        if row.strategy_code == "htdy":
            return (
                identity.reference_model_version == HTDY_MODEL_VERSION
                and row.series_kind == "actual_dominant"
                and row.frequency in {"15m", "30m", "60m"}
            )
        return (
            row.frequency in _CAPABILITIES.get(row.strategy_code, ())
            and _canonical_identity(replace(
                identity, recording_mode=RecordingMode.HISTORICAL_REPLAY,
                observation_policy_version=None,
            ))
        )

    def streams(
        self, *, strategy: str, product: str, frequency: str,
        mode: str = "historical_replay",
    ) -> list[dict[str, object]]:
        self._require_market_product(product)
        if mode not in {"historical_replay", "forward_observation"}:
            raise QueryConflict("MODE_NOT_AVAILABLE")
        if (
            (strategy not in _CAPABILITIES and not (mode == "forward_observation" and strategy == "htdy"))
            or (strategy == "htdy" and frequency not in {"15m", "30m", "60m"})
            or (strategy in _CAPABILITIES and frequency not in _CAPABILITIES[strategy])
            or not product.isascii() or not product.isalpha()
            or not 1 <= len(product) <= 8
            or (strategy.replace("-", "_") == "subing_reference" and product != product.upper())
            or (strategy.replace("-", "_").startswith("newow_") and product != product.lower())
        ):
            raise QueryConflict("QUERY_INVALID")
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            def matching(code: str) -> list[ReferenceStream]:
                rows = session.execute(select(ReferenceStream).where(
                    ReferenceStream.strategy_code == code,
                    ReferenceStream.product == product,
                    ReferenceStream.frequency == frequency,
                    ReferenceStream.recording_mode == mode,
                ).order_by(ReferenceStream.stream_id).limit(20)).scalars().all()
                return [row for row in rows if self._registered(row)]

            exact = matching(strategy)
            fallback_code = strategy.replace("-", "_")
            fallback = matching(fallback_code) if fallback_code != strategy else []
            def readable(rows: list[ReferenceStream]) -> list[ReferenceStream]:
                return [
                    row for row in rows
                    if row.active_revision_id is not None
                    and (mode == "historical_replay" or row.enabled)
                ]
            selected = readable(exact) or readable(fallback) or exact or fallback
            return [self._stream_info(row) for row in selected]

    def stream_for(self, identity: StreamIdentity) -> dict[str, object] | None:
        """Look up the exact registered identity without enumerating sibling versions."""
        self._require_market_product(identity.product)
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            row = session.get(ReferenceStream, identity.stream_id)
            if row is None:
                return None
            if _identity_from_row(row) != identity or not self._registered(row):
                raise QueryConflict("STREAM_NOT_FOUND")
            return self._stream_info(row)

    def journal_streams(self, product: str) -> list[dict[str, object]]:
        """Available Newow stream identities for the journal's source picker."""
        self._require_market_product(product)
        strategies = [code for code in _CAPABILITIES if code.startswith(("newow_", "newow-"))]
        with self._factory() as session, readonly_transaction(session, timeout_seconds=5):
            rows = session.execute(
                select(ReferenceStream).where(
                    ReferenceStream.strategy_code.in_(strategies),
                    ReferenceStream.product == product,
                    ReferenceStream.active_revision_id.is_not(None),
                ).order_by(
                    ReferenceStream.strategy_code, ReferenceStream.frequency, ReferenceStream.stream_id
                ).limit(100)
            ).scalars()
            return [
                self._stream_info(row) for row in rows if self._registered(row)
                and (row.recording_mode == "historical_replay" or row.enabled)
            ]

    @staticmethod
    def _stream_info(row: ReferenceStream) -> dict[str, object]:
        return {
            "stream_id": row.stream_id, "strategy_code": row.strategy_code,
            "product": row.product, "frequency": row.frequency,
            "recording_mode": row.recording_mode,
            "formula_versions": row.formula_versions, "profile_id": row.profile_id,
            "reference_model_version": row.reference_model_version,
            "futures_adaptation_version": row.futures_adaptation_version,
            "active_revision_id": row.active_revision_id,
            "latest_seq": row.latest_seq, "health": row.health,
            "enabled": row.enabled,
            "activation_generation": row.activation_generation,
            "recording_start": row.recording_start.isoformat() if row.recording_start else None,
            "readable": row.active_revision_id is not None and (
                row.recording_mode == "historical_replay" or row.enabled
            ),
        }

    def _resolve(self, session: Session, stream_id: str) -> ReferenceStream:
        if (
            not isinstance(stream_id, str) or len(stream_id) != 81
            or not stream_id.startswith("reference-stream:")
            or any(char not in "0123456789abcdef" for char in stream_id[17:])
        ):
            raise QueryConflict("STREAM_NOT_FOUND")
        row = session.get(ReferenceStream, stream_id)
        if row is None:
            raise QueryConflict("STREAM_NOT_FOUND")
        self._require_market_product(row.product)
        if not self._registered(row):
            from app.reference_trading.formula_transition import retired_proof
            if retired_proof(session, row) is None:
                raise QueryConflict("STREAM_NOT_FOUND")
        return row

    def _snapshot(
        self, session: Session, row: ReferenceStream, *,
        since: date, through: date, cutoff: datetime | None, encoded: str | None,
    ) -> tuple[SnapshotIdentity, str, str]:
        from app.reference_trading.formula_transition import retired_proof
        retirement = retired_proof(session, row)
        if encoded is None:
            if row.active_revision_id is None or row.latest_seq < 1:
                raise QueryConflict("NOT_BUILT")
            if row.recording_mode == "forward_observation" and not row.enabled and retirement is None:
                raise QueryConflict("NOT_ENABLED")
            revision_id, seq = row.active_revision_id, row.latest_seq
            revision = session.get(ReferenceRevision, (row.stream_id, revision_id))
            if revision is None or revision.status != "active":
                raise QueryConflict("STALE_INVALID")
            digest = self._manifest_digest(session, row.stream_id, revision_id, seq)
            payload = {
                "kind": "snapshot", "stream": row.stream_id,
                "revision": revision_id, "seq": seq,
                "since": since.isoformat(), "through": through.isoformat(),
                "cutoff": cutoff.isoformat() if cutoff else None,
                "policy": POLICY_VERSION, "dependency": digest,
            }
            if row.recording_mode == "forward_observation":
                payload.update({
                    "mode": row.recording_mode, "generation": row.activation_generation,
                    "recording_start": row.recording_start.isoformat() if row.recording_start else None,
                })
            encoded = _encode(payload)
        else:
            token = _decode(encoded, kind="snapshot")
            expected_keys = {"kind", "stream", "revision", "seq", "since", "through", "cutoff", "policy", "dependency"}
            if row.recording_mode == "forward_observation":
                expected_keys |= {"mode", "generation", "recording_start"}
            if (
                set(token) != expected_keys
                or token["stream"] != row.stream_id
                or _day(token["since"]) != since or _day(token["through"]) != through
                or _instant(token["cutoff"]) != cutoff
                or token["policy"] != POLICY_VERSION
                or type(token["seq"]) is not int or token["seq"] < 1
                or not isinstance(token["revision"], str)
                or not isinstance(token["dependency"], str)
                or row.recording_mode == "forward_observation" and (
                    token.get("mode") != row.recording_mode
                    or token.get("generation") not in (
                        {row.activation_generation, retirement['old_generation']}
                        if retirement is not None and token.get('seq', 0) < retirement['retired_seq']
                        else {row.activation_generation})
                    or token.get("recording_start") != (
                        row.recording_start.isoformat() if row.recording_start else None
                    )
                )
            ):
                raise QueryConflict("SNAPSHOT_CONFLICT")
            revision_id, seq, digest = token["revision"], token["seq"], token["dependency"]
            revision = session.get(ReferenceRevision, (row.stream_id, revision_id))
            if revision is None or self._manifest_digest(
                session, row.stream_id, revision_id, seq,
            ) != digest:
                raise QueryConflict("SNAPSHOT_CONFLICT")
        snapshot = SnapshotIdentity(row.stream_id, revision_id, seq)
        try:
            self._repository._validate_snapshot(session, snapshot)
        except RepositoryConflict as exc:
            raise QueryConflict(str(exc)) from None
        return snapshot, encoded, digest

    def observed_history_token(self, stream_id, revision, seq, *, end, cutoff):
        """Resolve retained history by its witnessed identity, including superseded revisions."""
        self._window(end, end, cutoff)
        with self._factory() as session, readonly_transaction(session, timeout_seconds=15):
            stream = self._resolve(session, stream_id)
            if stream.recording_mode != "historical_replay":
                raise QueryConflict("QUERY_INVALID")
            token = _encode({"kind": "snapshot", "stream": stream_id, "revision": revision, "seq": seq,
                             "since": end.isoformat(), "through": end.isoformat(), "cutoff": cutoff.isoformat(),
                             "policy": POLICY_VERSION, "dependency": self._manifest_digest(session, stream_id, revision, seq)})
            self._snapshot(session, stream, since=end, through=end, cutoff=cutoff, encoded=token)
            return token

    @staticmethod
    def _manifest_digest(session: Session, stream_id: str, revision_id: str, seq: int) -> str:
        batch = session.scalar(select(ReferenceBatch).options(defer(ReferenceBatch.dependency_manifest)).where(
            ReferenceBatch.stream_id == stream_id,
            ReferenceBatch.revision_id == revision_id,
            ReferenceBatch.seq <= seq,
            ReferenceBatch.kind.in_(("seed_seal", "calculation")),
        ).order_by(ReferenceBatch.seq.desc()).limit(1))
        if batch is None:
            raise QueryConflict("SNAPSHOT_CONFLICT")
        return manifest_sha256(resolve_manifest(session, batch))

    @staticmethod
    def _window(since: date, through: date, cutoff: datetime | None) -> None:
        if type(since) is not date or type(through) is not date or since > through:
            raise QueryConflict("QUERY_INVALID")
        if cutoff is not None and (cutoff.tzinfo is None or cutoff.utcoffset() is None):
            raise QueryConflict("QUERY_INVALID")

    @staticmethod
    def _coverage(session: Session, snapshot: SnapshotIdentity, cutoff=None) -> dict[str, object]:
        first, last = session.execute(select(
            func.min(ReferenceBatch.computed_through),
            func.max(ReferenceBatch.computed_through),
        ).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.kind == "calculation",
            ~ReferenceBatch.batch_key.like("forward:observation-gap:%"),
            ~ReferenceBatch.batch_key.like("formula-transition:%"),
            ~ReferenceBatch.batch_key.like("h1-interval-retirement:%"),
            ReferenceBatch.seq <= snapshot.seq,
        )).one()
        gap = session.scalar(select(ReferenceBatch).options(defer(ReferenceBatch.dependency_manifest)).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.kind == "calculation",
            ReferenceBatch.batch_key.like("forward:observation-gap:%"),
            ReferenceBatch.seq <= snapshot.seq,
        ).order_by(ReferenceBatch.seq.desc()).limit(1))
        gap_at = None
        if gap is not None:
            gap_at = gap.source_evidence.get("observation_gap_v1", {}).get("interruption_end")
            if gap_at is None and gap.observed_at is not None:
                gap_at = gap.observed_at.isoformat()
        interval = session.scalar(select(ReferenceBatch).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.batch_key.like('h1-interval-retirement:%'),
            *(() if cutoff is None else (ReferenceBatch.processed_at <= cutoff,)),
            ReferenceBatch.seq <= snapshot.seq))
        if interval is not None:
            from app.reference_trading.formula_transition import INTERVAL_VERSION
            gap_at = interval.source_evidence[INTERVAL_VERSION]['boundary_at']
        terminal = session.scalar(select(ReferenceBatch).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.batch_key.like('formula-transition:%'),
            ReferenceBatch.seq <= snapshot.seq))
        return {
            "formula_boundary_at": terminal.source_evidence['newow_formula_transition_v1']['boundary_at'] if terminal else None,
            "first_computed_through": first.isoformat() if first else None,
            "computed_through": last.isoformat() if last else None,
            "observation_boundary_at": gap_at,
            "complete_window_proven": False,
        }

    @staticmethod
    def _assert_presentations(session: Session, snapshot: SnapshotIdentity) -> None:
        missing = session.scalar(select(ReferenceBatch.batch_id).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.kind == "calculation",
            ReferenceBatch.seq <= snapshot.seq,
            ReferenceBatch.source_evidence["presentation_v1"]["version"].as_string().is_(None),
        ).limit(1))
        if missing is not None:
            raise QueryConflict("PRESENTATION_NOT_MATERIALIZED")

    def trades(
        self, stream_id: str, *, since: date, through: date,
        cutoff: datetime | None = None, limit: int = 50,
        snapshot_token: str | None = None, cursor: str | None = None,
        entry_since_only: bool = False,
        expected_product: str | None = None,
        _complete_budget: int | None = None,
    ) -> dict[str, object]:
        self._window(since, through, cutoff)
        if type(entry_since_only) is not bool:
            raise QueryConflict("QUERY_INVALID")
        cursor_kind = "record_trades" if entry_since_only else "trades"
        if type(limit) is not int or not 1 <= limit <= (_complete_budget or 200):
            raise QueryConflict("QUERY_INVALID")
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            row = self._resolve(session, stream_id)
            if expected_product is not None and (
                row.product != expected_product or row.recording_mode != "historical_replay"
            ):
                raise QueryConflict("REFERENCE_TRADE_ENDPOINT_UNAVAILABLE")
            snapshot, token, digest = self._snapshot(
                session, row, since=since, through=through, cutoff=cutoff,
                encoded=snapshot_token,
            )
            self._assert_presentations(session, snapshot)
            if _complete_budget is not None and (
                type(_complete_budget) is not int or not 1 <= _complete_budget <= 100_000
                or limit != _complete_budget or cursor is not None or not entry_since_only
                or row.recording_mode != "historical_replay"
            ):
                raise QueryConflict("QUERY_INVALID")
            after = None
            if cursor is not None:
                value = _decode(cursor, kind=cursor_kind)
                if set(value) != {"kind", "snapshot", "bar_end", "trade_id"} or value["snapshot"] != token:
                    raise QueryConflict("CURSOR_CONFLICT")
                instant = _instant(value["bar_end"])
                if instant is None or not isinstance(value["trade_id"], str):
                    raise QueryConflict("CURSOR_CONFLICT")
                after = (instant, value["trade_id"])
            if row.recording_mode == "forward_observation":
                page = self._repository.query_historical_trades(
                    session, snapshot, since=since, through=through,
                    cutoff=cutoff, limit=limit, after_key=after, forward=True, entry_since_only=entry_since_only,
                )
                next_cursor = None if page.next_key is None else _encode({
                    "kind": cursor_kind, "snapshot": token,
                    "bar_end": page.next_key[0].isoformat(),
                    "trade_id": page.next_key[1],
                })
                return {
                    "items": [{
                        **_wire(item), "public_reference_trade_id": item.reference_trade_id,
                        "stream_id": snapshot.stream_id,
                    } for item in page.items],
                    "snapshot": token, "next_cursor": next_cursor,
                    "stream": self._stream_info(row), "revision_id": snapshot.revision_id,
                    "seq": snapshot.seq, "dependency_digest": digest,
                    "cutoff": cutoff.isoformat() if cutoff else None,
                    "window": {"since": since.isoformat(), "through": through.isoformat()},
                    "statistics_policy": POLICY_VERSION,
                    "coverage": self._coverage(session, snapshot, cutoff), "status": row.health,
                    "expected_through": None, "freshness": "unknown",
                }
            interruption_keys = (
                self._boundary_keys(session, snapshot, since, through, cutoff)
                if row.recording_mode == "historical_replay"
                and row.strategy_code.replace("-", "_") == "subing_reference"
                else frozenset()
            )
            page = self._repository.query_historical_trades(
                session, snapshot, since=since, through=through,
                cutoff=cutoff, limit=limit, after_key=after,
                initial_interruptions=interruption_keys, entry_since_only=entry_since_only,
                complete_budget=_complete_budget,
            )
            next_cursor = None if page.next_key is None else _encode({
                "kind": cursor_kind, "snapshot": token,
                "bar_end": page.next_key[0].isoformat(),
                "trade_id": page.next_key[1],
            })
            public_ids = self._public_trade_ids(session, snapshot, page.items)
            interrupted = self._interruption_details(session, snapshot, page.items, cutoff)
            return {
                "items": [
                    {
                        **_wire(item),
                        "public_reference_trade_id": public_ids[item.entry_action_id][0],
                        "entry_sequence": public_ids[item.entry_action_id][1],
                        "exit_sequence": public_ids[item.entry_action_id][2],
                        "stream_id": snapshot.stream_id,
                        **interrupted.get(item.reference_trade_id, {}),
                    }
                    for item in page.items
                ],
                "snapshot": token, "next_cursor": next_cursor,
                "stream": self._stream_info(row),
                "revision_id": snapshot.revision_id, "seq": snapshot.seq,
                "dependency_digest": digest, "cutoff": cutoff.isoformat() if cutoff else None,
                "window": {"since": since.isoformat(), "through": through.isoformat()},
                "statistics_policy": POLICY_VERSION,
                "coverage": self._coverage(session, snapshot, cutoff),
                "status": row.health,
                "expected_through": None, "freshness": "unknown",
            }

    def closed_trades_for_chart(self, stream_id, *, since, through, cutoff, snapshot_token, exit_ids):
        """Read only the matched clear actions of a persisted Newow chart snapshot."""
        self._window(since, through, cutoff)
        if not exit_ids or len(exit_ids) > 8_000:
            return []
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            stream = self._resolve(session, stream_id)
            strategy = stream.strategy_code.replace("-", "_").removeprefix("newow_")
            if stream.recording_mode != "historical_replay" or strategy not in {"trend", "oscillation", "main_rise"}:
                return []
            saved_since, saved_through = _presentation_snapshot_window(snapshot_token, through, cutoff)
            snapshot, _, _ = self._snapshot(
                session, stream, since=saved_since, through=saved_through,
                cutoff=cutoff, encoded=snapshot_token,
            )
            action, trade = ReferenceActionRow, ReferenceTradeRow
            matches = session.execute(select(
                action.source_action_id.label("exit_signal_id"), trade.exit_bar_end, trade.physical_contract,
                trade.calculation_segment_id, trade.exit_reference_price, trade.reference_return.label("reference_return_pct"),
                trade.status,
            ).select_from(action).join(trade, and_(trade.stream_id == action.stream_id, trade.exit_action_pk == action.action_pk)).where(
                action.stream_id == stream_id, action.origin_revision_id == snapshot.revision_id,
                action.source_action_id.in_(exit_ids), action.kind == "CLOSE",
                trade.revision_id == snapshot.revision_id, trade.valid_from_seq <= snapshot.seq,
                or_(trade.valid_to_seq.is_(None), trade.valid_to_seq > snapshot.seq),
                trade.status == "CLOSED", trade.exit_bar_end <= cutoff,
                trade.exit_trading_day.between(since, through),
            )).mappings()
            return [{
                **_wire(dict(record)),
                "strategy_code": strategy,
                "exit_bar_end": (record.exit_bar_end if record.exit_bar_end.tzinfo else record.exit_bar_end.replace(tzinfo=UTC)).isoformat(),
                "exit_reference_price": format(record.exit_reference_price, "f"),
                "reference_return_pct": format(record.reference_return_pct, "f"),
            } for record in matches]

    def complete_trades(self, stream_id, *, since, through, cutoff, snapshot_token, budget=100_000):
        page = self.trades(stream_id, since=since, through=through, cutoff=cutoff,
            snapshot_token=snapshot_token, limit=budget, entry_since_only=True, _complete_budget=budget)
        if page["next_cursor"] is not None:
            raise QueryConflict("PRESENTATION_BUDGET_EXCEEDED")
        return page["items"]

    def curve_marks(self, stream_id, *, since, through, cutoff, snapshot_token, budget=200_000):
        """Complete saved valuations at the exact trade snapshot, without replay."""
        self._window(since, through, cutoff)
        if type(budget) is not int or not 1 <= budget <= 200_000:
            raise QueryConflict("QUERY_INVALID")
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            stream = self._resolve(session, stream_id)
            snapshot, _, _ = self._snapshot(session, stream, since=since, through=through,
                cutoff=cutoff, encoded=snapshot_token)
            mark = ReferenceMarkRow
            conditions = [mark.stream_id == stream_id, mark.revision_id == snapshot.revision_id,
                mark.batch_seq <= snapshot.seq, mark.trading_day >= since, mark.trading_day <= through]
            if cutoff is not None:
                conditions.append(mark.bar_end <= cutoff)
                if stream.recording_mode == "forward_observation":
                    conditions.append(mark.observed_at <= cutoff)
            rows = session.execute(select(mark).where(*conditions).order_by(
                mark.bar_end, mark.trade_id, mark.batch_seq).limit(budget + 1)).scalars().all()
            if len(rows) > budget:
                raise QueryConflict("PRESENTATION_BUDGET_EXCEEDED")
            return [{"trade_id": row.trade_id, "bar_end": row.bar_end.isoformat(),
                "trading_day": row.trading_day.isoformat(), "holding_bars": row.holding_bars,
                "reference_return": str(row.reference_return)} for row in rows]

    @staticmethod
    def _assert_forward_presentations(session: Session, snapshot: SnapshotIdentity) -> None:
        # Observation boundaries have no historical segment identity. Still validate
        # every retained envelope; omitting the historical lookup must not hide corruption.
        proofs = session.execute(select(ReferenceBatch.source_evidence["presentation_v1"]).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.kind == "calculation",
            ReferenceBatch.seq <= snapshot.seq,
        ).execution_options(yield_per=32)).scalars()
        for proof in proofs:
            for point in require_envelope(proof):
                if point.get("kind") != "boundary":
                    continue
                value = point.get("value")
                if not isinstance(value, dict) or _instant(value.get("bar_end")) is None:
                    raise QueryConflict("PRESENTATION_CORRUPT")
                _day(point.get("trading_day"))

    @staticmethod
    def _boundary_keys(
        session: Session, snapshot: SnapshotIdentity,
        since: date, through: date, cutoff: datetime | None,
    ) -> frozenset[tuple[str, str, str]]:
        batches = session.execute(select(ReferenceBatch).options(defer(ReferenceBatch.dependency_manifest)).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.kind == "calculation",
            ReferenceBatch.seq <= snapshot.seq,
            ReferenceBatch.source_evidence["presentation_v1"]["last_day"].as_string() >= since.isoformat(),
            ReferenceBatch.source_evidence["presentation_v1"]["first_day"].as_string() <= through.isoformat(),
        ).order_by(ReferenceBatch.seq).execution_options(yield_per=32)).scalars()
        keys: set[tuple[str, str, str]] = set()
        for batch in batches:
            for point in require_envelope(batch.source_evidence.get("presentation_v1")):
                if point.get("kind") != "boundary":
                    continue
                day = _day(point.get("trading_day"))
                value = point.get("value")
                if not isinstance(value, dict):
                    raise QueryConflict("PRESENTATION_CORRUPT")
                instant = _instant(value.get("bar_end"))
                if instant is None:
                    raise QueryConflict("PRESENTATION_CORRUPT")
                if not since <= day <= through or cutoff is not None and instant > cutoff:
                    continue
                key = (
                    value.get("physical_contract"), value.get("owner_segment_id"),
                    value.get("calculation_segment_id"),
                )
                if not all(isinstance(part, str) for part in key):
                    raise QueryConflict("PRESENTATION_CORRUPT")
                keys.add(key)
        return frozenset(keys)

    @staticmethod
    def _public_trade_ids(session: Session, snapshot: SnapshotIdentity, trades) -> dict[str, tuple[str, int, int | None]]:
        if not trades:
            return {}
        requested = {item.entry_action_id for item in trades}
        exits = {item.exit_action_id for item in trades if item.exit_action_id is not None}
        actions = []
        keys = sorted(requested | exits)
        if len(keys) > 1000 and session.get_bind().dialect.name == "postgresql":
            # Repeated large IN queries can switch to a generic prepared plan
            # which scans the entire stream instead of the action-key index.
            # The caller's read-only transaction always rolls back, so this
            # choice cannot escape to another request on the pooled connection.
            session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
        for start in range(0, len(keys), 1000):
            actions.extend(session.execute(select(ReferenceActionRow).where(
                ReferenceActionRow.stream_id == snapshot.stream_id,
                ReferenceActionRow.origin_revision_id == snapshot.revision_id,
                ReferenceActionRow.source_action_id.in_(keys[start:start + 1000]),
            )).scalars().all())
        if {action.source_action_id for action in actions} != requested | exits:
            raise QueryConflict("TRADE_ACTION_CORRUPT")
        batches = session.execute(select(ReferenceBatch).options(defer(ReferenceBatch.dependency_manifest)).where(
            ReferenceBatch.stream_id == snapshot.stream_id,
            ReferenceBatch.revision_id == snapshot.revision_id,
            ReferenceBatch.batch_id.in_({
                action.batch_id for action in actions
                if action.source_action_id in requested
            }),
            ReferenceBatch.seq <= snapshot.seq,
        ).execution_options(yield_per=32)).scalars()
        sequences = {action.source_action_id: action.sequence for action in actions}
        exit_by_entry = {item.entry_action_id: item.exit_action_id for item in trades}
        public: dict[str, tuple[str, int, int | None]] = {}
        for batch in batches:
            for point in require_envelope(batch.source_evidence.get("presentation_v1")):
                value = point.get("value")
                if not isinstance(value, dict):
                    continue
                if point.get("kind") == "trade_identity":
                    action_id = value.get("source_action_id")
                    trade_id = value.get("public_trade_id")
                elif point.get("kind") == "signal":
                    action_id = f"{value.get('signal_id')}:open"
                    trade_id = value.get("entry_trade_id")
                else:
                    continue
                if action_id in requested and isinstance(trade_id, str) and trade_id:
                    exit_id = exit_by_entry[action_id]
                    public[action_id] = (
                        trade_id, sequences[action_id],
                        None if exit_id is None else sequences[exit_id],
                    )
        if set(public) != requested:
            raise QueryConflict("PRESENTATION_CORRUPT")
        return public

    @staticmethod
    def _interruption_details(
        session: Session, snapshot: SnapshotIdentity, trades, cutoff: datetime | None,
    ) -> dict[str, dict[str, object]]:
        ids = [item.reference_trade_id for item in trades if item.status.value not in ("OPEN", "CLOSED")]
        if not ids:
            return {}
        row = ReferenceTradeRow
        def eligible(candidate):
            conditions = [
                candidate.stream_id == snapshot.stream_id,
                candidate.revision_id == snapshot.revision_id,
                candidate.valid_from_seq <= snapshot.seq,
            ]
            if cutoff is not None:
                conditions.append(candidate.effective_bar_end <= cutoff)
            return conditions

        newer = aliased(ReferenceTradeRow)
        latest_seq = select(newer.valid_from_seq).where(
            *eligible(newer),
            newer.stream_id == row.stream_id,
            newer.revision_id == row.revision_id,
            newer.trade_id == row.trade_id,
        ).order_by(newer.valid_from_seq.desc()).limit(1).correlate(row).scalar_subquery()
        versions = session.execute(select(row).where(
            *eligible(row),
            row.trade_id.in_(ids),
            row.valid_from_seq == latest_seq,
        )).scalars().all()
        details = {
            item.trade_id: {"interrupted_at": item.effective_bar_end.isoformat()}
            for item in versions if item.status not in ("OPEN", "CLOSED")
        }
        if set(details) != set(ids):
            raise QueryConflict("TRADE_VERSION_CONFLICT")
        mark = ReferenceMarkRow
        eligible = [
            mark.stream_id == snapshot.stream_id,
            mark.revision_id == snapshot.revision_id,
            mark.trade_id.in_(ids),
            mark.batch_seq <= snapshot.seq,
        ]
        if cutoff is not None:
            eligible.append(mark.bar_end <= cutoff)
        latest = select(
            mark,
            func.row_number().over(
                partition_by=mark.trade_id,
                order_by=(mark.bar_end.desc(), mark.batch_seq.desc()),
            ).label("rank"),
        ).where(*eligible).subquery()
        latest_mark = aliased(ReferenceMarkRow, latest)
        marks = session.execute(select(latest_mark).where(
            latest.c.rank == 1,
        )).scalars().all()
        for item in marks:
            if item.trade_id in details:
                details[item.trade_id].update({
                    "prior_mark_bar_end": item.bar_end.isoformat(),
                    "prior_mark_reference_price": str(item.reference_price),
                    "prior_mark_change_pct": str(item.reference_return),
                })
        return details

    def historical_actions(
        self, stream_id: str, *, snapshot_token: str, since: date, through: date,
        cutoff: datetime | None, input_count: int,
        check_cancelled=None,
    ) -> Iterator[dict[str, object]]:
        """Stream complete saved actions for historical construction, not Web.

        The exact snapshot's verified input count bounds two strategy actions per
        input bar. Presentation envelopes remain bounded individually; the Web
        collector's 200k ceiling is unchanged. Closing the iterator releases its
        read-only transaction even when the consumer rejects a decoded action.
        """
        self._window(since, through, cutoff)
        if type(input_count) is not int or input_count <= 0:
            raise QueryConflict("QUERY_INVALID")
        saved_since, saved_through = _presentation_snapshot_window(snapshot_token, through, cutoff)
        count = 0

        def check():
            if check_cancelled is not None:
                check_cancelled()

        check()
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            row = self._resolve(session, stream_id)
            if row.recording_mode != "historical_replay":
                raise QueryConflict("QUERY_INVALID")
            snapshot, _, _ = self._snapshot(
                session, row, since=saved_since, through=saved_through,
                cutoff=cutoff, encoded=snapshot_token,
            )
            manifest_batch = session.scalar(select(ReferenceBatch).options(defer(ReferenceBatch.dependency_manifest)).where(
                ReferenceBatch.stream_id == stream_id,
                ReferenceBatch.revision_id == snapshot.revision_id,
                ReferenceBatch.seq <= snapshot.seq,
                ReferenceBatch.kind.in_(("seed_seal", "calculation")),
            ).order_by(ReferenceBatch.seq.desc()).limit(1))
            manifest = None if manifest_batch is None else resolve_manifest(session, manifest_batch)
            saved_count = manifest.get("input_count") if isinstance(manifest, dict) else None
            if saved_count is None and isinstance(manifest, dict) and manifest.get("reader") in {"newow_product_reader_v2", "newow_product_reader_prefix_v4", "newow_product_reader_prefix_v5"}:
                fingerprints = manifest.get("input_fingerprints")
                if manifest.get("reader") == "newow_product_reader_prefix_v5":
                    from app.reference_trading.packed_fingerprints import PackedFingerprints
                    try:
                        saved_count = len(PackedFingerprints(fingerprints))
                    except (TypeError, ValueError) as error:
                        raise QueryConflict("SOURCE_IDENTITY_UNVERIFIED") from error
                elif isinstance(fingerprints, list) and fingerprints and all(
                    isinstance(value, str) and len(value) == 64
                    and all(char in "0123456789abcdef" for char in value)
                    for value in fingerprints
                ):
                    saved_count = len(fingerprints)
            if type(saved_count) is not int or saved_count != input_count:
                raise QueryConflict("SOURCE_IDENTITY_UNVERIFIED")
            if isinstance(manifest, dict) and manifest.get("reader") == "newow_product_reader_prefix_v5":
                # A full semantic manifest is fixed at the first committed
                # advance batch. Its action rows can still be only a prefix.
                # Fusion construction may consume them only at a final page
                # material for this exact calculation seq and cutoff.
                from app.reference_trading.page_material_query import PageMaterialSnapshot
                from app.reference_trading.repository import _identity_from_row
                if (manifest_batch.kind != "calculation" or manifest_batch.seq != snapshot.seq
                        or manifest_batch.outcome != "committed" or cutoff is None):
                    raise QueryConflict("REFERENCE_FUSION_SOURCE_NOT_READY")
                computed = manifest_batch.computed_through
                if computed is not None and computed.tzinfo is None:
                    computed = computed.replace(tzinfo=UTC)
                if computed != cutoff:
                    raise QueryConflict("REFERENCE_FUSION_SOURCE_NOT_READY")
                evidence = manifest_batch.source_evidence
                field = evidence.get("page_material_v1") if isinstance(evidence, dict) else None
                if not isinstance(field, dict):
                    raise QueryConflict("REFERENCE_FUSION_SOURCE_NOT_READY")
                try:
                    binding = field["binding"]
                    material = PageMaterialSnapshot(
                        stream_id, snapshot.revision_id, snapshot.seq,
                        datetime.fromisoformat(binding["cutoff"]),
                        date.fromisoformat(binding["result_trading_day"]), field,
                    )
                    if (material.cutoff != cutoff
                            or binding["end_input_index"] != saved_count):
                        raise ValueError("incomplete source material")
                    material.envelope(manifest, _identity_from_row(row))
                except (KeyError, TypeError, ValueError) as error:
                    raise QueryConflict("REFERENCE_FUSION_SOURCE_NOT_READY") from error
            self._assert_presentations(session, snapshot)
            batches = session.execute(select(ReferenceBatch.source_evidence).where(
                ReferenceBatch.stream_id == stream_id,
                ReferenceBatch.revision_id == snapshot.revision_id,
                ReferenceBatch.kind == "calculation", ReferenceBatch.seq <= snapshot.seq,
                ReferenceBatch.source_evidence["presentation_v1"]["last_day"].as_string() >= since.isoformat(),
                ReferenceBatch.source_evidence["presentation_v1"]["first_day"].as_string() <= through.isoformat(),
            ).order_by(ReferenceBatch.seq).execution_options(yield_per=1)).scalars()
            try:
                for evidence in batches:
                    check()
                    for index, point in enumerate(require_envelope(
                        evidence.get("presentation_v1"),
                    )):
                        if index % 128 == 0:
                            check()
                        if point.get("kind") != "action":
                            continue
                        value = point.get("value")
                        if not isinstance(value, dict):
                            raise QueryConflict("PRESENTATION_CORRUPT")
                        at = _instant(value.get("bar_end"))
                        day = _day(point.get("trading_day"))
                        if at is None:
                            raise QueryConflict("PRESENTATION_CORRUPT")
                        if not since <= day <= through or cutoff is not None and at > cutoff:
                            continue
                        count += 1
                        if count > 2 * input_count:
                            raise QueryConflict("REFERENCE_BUDGET_EXCEEDED")
                        yield point
                check()
            finally:
                batches.close()

    def presentation_facts(
        self, stream_id: str, *, snapshot_token: str, since: date, through: date,
        cutoff: datetime | None, kinds: tuple[str, ...], max_points: int = 100_000,
        check_cancelled=None,
        bar_from: datetime | None = None, bar_through: datetime | None = None,
    ) -> dict[str, list[dict[str, object]]]:
        """One bounded scan of saved facts, with daily availability aggregation.

        Initial holdings may need facts before the record window. The snapshot
        retains its original window identity; this scan never extends its cutoff
        or through day and does not recalculate any strategy.
        """
        self._window(since, through, cutoff)
        if not kinds or not set(kinds) <= {"availability", "boundary", "hint", "action", "indicator"}:
            raise QueryConflict("QUERY_INVALID")
        if type(max_points) is not int or not 1 <= max_points <= 200_000:
            raise QueryConflict("QUERY_INVALID")
        if (bar_from is None) != (bar_through is None) or bar_from is not None and (
                bar_from.utcoffset() is None or bar_through.utcoffset() is None
                or bar_from > bar_through
        ):
            raise QueryConflict("QUERY_INVALID")
        saved_since, saved_through = _presentation_snapshot_window(snapshot_token, through, cutoff)
        result = {kind: [] for kind in kinds}
        daily = {}
        count = 0
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            row = self._resolve(session, stream_id)
            if "indicator" in kinds and row.recording_mode != "historical_replay":
                raise QueryConflict("QUERY_INVALID")
            snapshot, _, _ = self._snapshot(
                session, row, since=saved_since, through=saved_through,
                cutoff=cutoff, encoded=snapshot_token,
            )
            self._assert_presentations(session, snapshot)
            batches = session.execute(select(ReferenceBatch.source_evidence).where(
                ReferenceBatch.stream_id == stream_id,
                ReferenceBatch.revision_id == snapshot.revision_id,
                ReferenceBatch.kind == "calculation", ReferenceBatch.seq <= snapshot.seq,
                ReferenceBatch.source_evidence["presentation_v1"]["last_day"].as_string() >= since.isoformat(),
                ReferenceBatch.source_evidence["presentation_v1"]["first_day"].as_string() <= through.isoformat(),
            ).order_by(ReferenceBatch.seq).execution_options(yield_per=32)).scalars()
            for evidence in batches:
                if check_cancelled is not None:
                    check_cancelled()
                for point in require_envelope(evidence.get("presentation_v1")):
                    kind = point.get("kind")
                    if kind not in result:
                        continue
                    value = point.get("value")
                    if not isinstance(value, dict):
                        raise QueryConflict("PRESENTATION_CORRUPT")
                    instant = _instant(value.get("bar_end"))
                    if instant is None:
                        raise QueryConflict("PRESENTATION_CORRUPT")
                    day = _day(point.get("trading_day"))
                    if (not since <= day <= through or cutoff is not None and instant > cutoff
                            or bar_from is not None and not bar_from <= instant <= bar_through):
                        continue
                    if kind == "hint":
                        known = _instant(value.get("known_at"))
                        if known is None:
                            raise QueryConflict("PRESENTATION_CORRUPT")
                        if cutoff is not None and known > cutoff:
                            continue
                    if kind == "availability":
                        key = (day, value.get("physical_contract"), value.get("segment_id"), value.get("calculation_segment_id"))
                        if any(not isinstance(item, str) or not item for item in key[1:]):
                            raise QueryConflict("PRESENTATION_CORRUPT")
                        prior = daily.get(key)
                        status = value["status"] if prior is None or prior["value"]["status"] == "ready" else prior["value"]["status"]
                        daily[key] = {**point, "value": {**value, "status": status, "last_status": value["status"]}}
                    else:
                        result[kind].append(point)
                        count += 1
                    if count + len(daily) > max_points:
                        raise QueryConflict("PRESENTATION_BUDGET_EXCEEDED")
        if "availability" in result:
            result["availability"] = sorted(daily.values(), key=lambda point: point["value"]["bar_end"])
        return result

    def signals(
        self, stream_id: str, *, since: date, through: date,
        cutoff: datetime | None = None, limit: int = 50,
        snapshot_token: str | None = None, cursor: str | None = None,
        point_kind: str = "signal",
    ) -> dict[str, object]:
        self._window(since, through, cutoff)
        if point_kind not in {"display_signal", "signal", "indicator", "hint", "diagnostic", "boundary", "trade_identity", "action", "availability"}:
            raise QueryConflict("QUERY_INVALID")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise QueryConflict("QUERY_INVALID")
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            row = self._resolve(session, stream_id)
            visible_kinds = (
                {"action", "hint", "diagnostic"}
                if point_kind == "display_signal" and row.strategy_code.replace("-", "_").startswith("newow_")
                else {"signal"} if point_kind == "display_signal" else {point_kind}
            )
            snapshot, token, _ = self._snapshot(
                session, row, since=since, through=through,
                cutoff=cutoff, encoded=snapshot_token,
            )
            after_seq, after_index = 0, -1
            if cursor is not None:
                value = _decode(cursor, kind=point_kind)
                if (
                    set(value) != {"kind", "snapshot", "seq", "index"}
                    or value["snapshot"] != token
                    or type(value["seq"]) is not int or type(value["index"]) is not int
                    or value["seq"] < 1 or value["index"] < 0
                ):
                    raise QueryConflict("CURSOR_CONFLICT")
                after_seq, after_index = value["seq"], value["index"]
            self._assert_presentations(session, snapshot)
            batches = session.execute(select(ReferenceBatch).options(defer(ReferenceBatch.dependency_manifest)).where(
                ReferenceBatch.stream_id == stream_id,
                ReferenceBatch.revision_id == snapshot.revision_id,
                ReferenceBatch.kind == "calculation",
                ReferenceBatch.seq <= snapshot.seq,
                ReferenceBatch.seq >= max(1, after_seq),
                ReferenceBatch.source_evidence["presentation_v1"]["last_day"].as_string() >= since.isoformat(),
                ReferenceBatch.source_evidence["presentation_v1"]["first_day"].as_string() <= through.isoformat(),
                *(() if cutoff is None or row.recording_mode != "forward_observation" else (
                    or_(ReferenceBatch.observed_at <= cutoff, and_(
                        ReferenceBatch.batch_key.like('h1-interval-retirement:%'),
                        ReferenceBatch.processed_at <= cutoff,
                    )),
                )),
            ).order_by(ReferenceBatch.seq).execution_options(yield_per=32)).scalars()
            selected: list[tuple[int, int, dict[str, object]]] = []
            for batch in batches:
                for index, point in enumerate(require_envelope(
                    batch.source_evidence.get("presentation_v1"),
                )):
                    if (batch.seq, index) <= (after_seq, after_index):
                        continue
                    if point.get("kind") not in visible_kinds:
                        continue
                    day = _day(point.get("trading_day"))
                    value = point.get("value")
                    if not since <= day <= through or not isinstance(value, dict):
                        continue
                    instant = _instant(value.get("bar_end"))
                    if instant is None:
                        raise QueryConflict("PRESENTATION_CORRUPT")
                    if cutoff is not None and instant > cutoff:
                        continue
                    if point.get("kind") == "hint" and "known_at" not in value:
                        raise QueryConflict("PRESENTATION_CORRUPT")
                    if "known_at" in value:
                        known_at = _instant(value["known_at"])
                        if known_at is None:
                            raise QueryConflict("PRESENTATION_CORRUPT")
                        if cutoff is not None and known_at > cutoff:
                            continue
                    selected.append((batch.seq, index, point))
                    if len(selected) > limit:
                        break
                if len(selected) > limit:
                    break
            more = len(selected) > limit
            selected = selected[:limit]
            next_cursor = None
            if more and selected:
                seq, index, _ = selected[-1]
                next_cursor = _encode({
                    "kind": point_kind, "snapshot": token, "seq": seq, "index": index,
                })
            return {
                "items": [point for _seq, _index, point in selected],
                "snapshot": token, "next_cursor": next_cursor,
                "revision_id": snapshot.revision_id, "seq": snapshot.seq,
                "cutoff": cutoff.isoformat() if cutoff else None,
                "window": {"since": since.isoformat(), "through": through.isoformat()},
                "coverage": self._coverage(session, snapshot, cutoff),
                "status": row.health,
            }

    def summary(
        self, stream_id: str, *, since: date, through: date,
        cutoff: datetime | None = None, snapshot_token: str | None = None,
    ) -> dict[str, object]:
        self._window(since, through, cutoff)
        with self._factory() as session, readonly_transaction(session, timeout_seconds=30):
            row = self._resolve(session, stream_id)
            snapshot, token, _ = self._snapshot(
                session, row, since=since, through=through,
                cutoff=cutoff, encoded=snapshot_token,
            )
            self._assert_presentations(session, snapshot)
            if row.recording_mode == "forward_observation" and row.strategy_code.replace("-", "_") == "subing_reference":
                self._assert_forward_presentations(session, snapshot)
            boundary_keys = (
                self._boundary_keys(session, snapshot, since, through, cutoff)
                if row.recording_mode == "historical_replay"
                and row.strategy_code.replace("-", "_") == "subing_reference"
                else frozenset()
            )
            trade = ReferenceTradeRow
            newer = aliased(ReferenceTradeRow)

            def eligible(candidate):
                clauses = [
                    candidate.stream_id == stream_id,
                    candidate.revision_id == snapshot.revision_id,
                    candidate.valid_from_seq <= snapshot.seq,
                    candidate.entry_trading_day <= through,
                ]
                if cutoff is not None:
                    clauses.extend((
                        candidate.entry_bar_end <= cutoff,
                        candidate.effective_bar_end <= cutoff,
                        or_(candidate.exit_bar_end.is_(None), candidate.exit_bar_end <= cutoff),
                    ))
                    if row.recording_mode == "forward_observation":
                        clauses.append(candidate.observed_at <= cutoff)
                return clauses

            latest_seq = select(newer.valid_from_seq).where(
                newer.stream_id == trade.stream_id,
                newer.revision_id == trade.revision_id,
                newer.trade_id == trade.trade_id,
                newer.valid_from_seq <= snapshot.seq,
                newer.entry_trading_day <= through,
            )
            if cutoff is not None:
                latest_seq = latest_seq.where(
                    newer.entry_bar_end <= cutoff,
                    newer.effective_bar_end <= cutoff,
                    or_(newer.exit_bar_end.is_(None), newer.exit_bar_end <= cutoff),
                )
                if row.recording_mode == "forward_observation":
                    latest_seq = latest_seq.where(newer.observed_at <= cutoff)
            latest_seq = latest_seq.order_by(newer.valid_from_seq.desc()).limit(1).correlate(trade).scalar_subquery()
            initial = trade.entry_trading_day < since
            current = trade.entry_trading_day >= since
            if row.recording_mode == "forward_observation":
                initial_member = and_(initial, or_(
                    trade.status == "OPEN",
                    and_(trade.status == "CLOSED", trade.exit_trading_day >= since),
                ))
            elif row.strategy_code.replace("-", "_") == "subing_reference":
                interrupted_boundary = (
                    tuple_(trade.physical_contract, trade.owner_segment_id,
                           trade.calculation_segment_id).in_(tuple(boundary_keys))
                    if boundary_keys else false()
                )
                initial_member = and_(initial, or_(
                    trade.status == "OPEN",
                    and_(trade.status == "CLOSED", trade.exit_trading_day >= since),
                    and_(trade.status.notin_(("OPEN", "CLOSED")), interrupted_boundary),
                ))
            else:
                initial_member = initial
            closed_member = and_(current, trade.status == "CLOSED")
            open_member = and_(current, trade.status == "OPEN")
            interrupted_member = and_(current, trade.status.notin_(("OPEN", "CLOSED")))
            values = session.execute(select(
                func.count().filter(initial_member),
                func.count().filter(closed_member),
                func.count().filter(and_(closed_member, trade.reference_return > 0)),
                func.count().filter(and_(closed_member, trade.reference_return < 0)),
                func.count().filter(and_(closed_member, trade.reference_return == 0)),
                func.count().filter(open_member),
                func.count().filter(interrupted_member),
                func.count().filter(and_(interrupted_member, trade.status == "ROLLOVER_INTERRUPTED")),
                func.count().filter(and_(interrupted_member, trade.status == "DATA_INTERRUPTED")),
                func.count().filter(and_(closed_member, trade.reference_return.is_(None))),
                func.sum(trade.reference_return).filter(closed_member),
            ).select_from(trade).where(
                *eligible(trade), trade.valid_from_seq == latest_seq,
            )).one()
            (initial_count, closed, wins, losses, flats, opened,
             interrupted, rollovers, data_interruptions, missing_return, summed) = values
            if missing_return:
                raise QueryConflict("SUMMARY_DATA_CONFLICT")
            counts = {
                "closed_count": closed, "win_count": wins, "loss_count": losses,
                "flat_count": flats, "open_count": opened,
                "interrupted_count": interrupted,
                "rollover_interrupted_count": rollovers,
                "data_interrupted_count": data_interruptions,
            }
            total = summed if summed is not None else Decimal("0")
            with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
                mean = total / Decimal(closed) if closed else None
                rate = Decimal(wins) / Decimal(closed) * 100 if closed else None
            return {
                **counts, "initial_count": initial_count,
                "win_rate_pct": str(rate) if rate is not None else None,
                "mean_return_pct": str(mean) if mean is not None else None,
                "sum_return_percentage_points": str(total) if closed or row.strategy_code.replace("-", "_") == "subing_reference" else None,
                "statistics_policy": POLICY_VERSION, "snapshot": token,
                "revision_id": snapshot.revision_id, "seq": snapshot.seq,
                "window": {"since": since.isoformat(), "through": through.isoformat()},
                "coverage": self._coverage(session, snapshot, cutoff),
                "status": row.health,
            }
