"""Read-only evidence for retiring the exact v2.0.0 Alert predecessor."""

from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from sqlalchemy import text

from app.market_data.observation_stream import ObservationStream
from app.private_settings import literal_settings
from app.runtime_bindings import RETIRED_ALERT_SERVICE, _pairs
from app.runtime_cohort_errors import CohortError
from app.runtime_identity import file_snapshot, read_command

ALERT_MARKER = "alert-runtime-enabled"
_CONFIG_KEY = "GUIYI_ALERT_NOTIFICATION_CONFIG_PATH"
_REDISTATE_KEYS = (
    "alert:runtime-status",
    "alert:coverage-unresolved:v2",
    "alert:coverage-closeouts:v1",
    "alert:coverage-failure-history:v1",
)
_AUDIT_QUERIES = {
    "rules": "SELECT row_to_json(r)::text FROM alert_rules r ORDER BY r.id",
    "events": "SELECT row_to_json(e)::text FROM alert_events e ORDER BY e.id",
    "alignments": "SELECT row_to_json(a)::text FROM subing_signal_alignments a ORDER BY a.event_id",
    "policies": "SELECT row_to_json(p)::text FROM newow_notification_policies p ORDER BY p.policy_id",
    "deliveries": "SELECT row_to_json(d)::text FROM newow_notification_deliveries d ORDER BY d.delivery_id",
}


def require_predecessor_transport_idle(profile):
    """An exact old-side restore can restart the old process only in disabled mode."""
    try:
        contents = file_snapshot(profile, private=True)[0]
        path = Path(literal_settings(contents)[_CONFIG_KEY])
        raw = file_snapshot(path, private=True, limit=8192)[0]
        payload = json.loads(raw, object_pairs_hook=_pairs)
        if (
            not isinstance(payload, dict)
            or type(payload.get("schema_version")) is not int
            or payload != {"schema_version": 1, "transport": "disabled", "transport_config": {}}
            or file_snapshot(profile, private=True)[0] != contents
        ):
            raise ValueError
        return sha256(raw).hexdigest()
    except (KeyError, TypeError, ValueError, OSError, UnicodeError):
        raise CohortError("ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN") from None


def require_predecessor_launch_environment(installed, loaded):
    if _CONFIG_KEY in installed or any(_CONFIG_KEY in env for env in loaded):
        raise CohortError("ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN")


def require_no_predecessor_transport_override(root):
    if read_command(["/bin/launchctl", "getenv", _CONFIG_KEY], root=root):
        raise CohortError("ALERT_RETIREMENT_OLD_TRANSPORT_UNPROVEN")


def historical_database(session):
    """Hash exact rows in database key order within the caller's read-only transaction."""
    if session.execute(text(
        "SELECT 1 FROM alert_events WHERE notification_status = 'HANDOFF_PENDING' LIMIT 1"
    )).first() is not None:
        raise CohortError("ALERT_RETIREMENT_HANDOFF_PENDING")
    proof = {}
    for name, query in _AUDIT_QUERIES.items():
        content = sha256()
        count = 0
        for row in session.execute(text(query)).scalars():
            content.update(row.encode("utf-8"))
            content.update(b"\n")
            count += 1
        proof[name] = {"count": count, "sha256": content.hexdigest()}
    return proof


def _raw(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    raise CohortError("ALERT_RETIREMENT_REDIS_EVIDENCE_INVALID")


def historical_redis(redis, day):
    """Read and prove the old completed cursor at its existing journal frontier."""
    stream = ObservationStream(redis, kind="completed")
    register = stream.registration_key(RETIRED_ALERT_SERVICE)
    days = stream.days()
    if day not in days or len(days) > 8:
        raise CohortError("ALERT_RETIREMENT_REDIS_FRONTIER_UNPROVEN")
    keys = [register, *(stream.cursor_key(RETIRED_ALERT_SERVICE, d) for d in days)]
    values = redis.mget(*keys)
    expected = [
        day.isoformat().encode("ascii"),
        *(stream.tail(d).encode("ascii") for d in days),
    ]
    if (
        len(values) != len(expected) or any(value is None for value in values)
        or [_raw(value) for value in values] != expected
        or redis.mget(*keys) != values or stream.days() != days
    ):
        raise CohortError("ALERT_RETIREMENT_REDIS_FRONTIER_UNPROVEN")
    rows = redis.mget(*_REDISTATE_KEYS)
    try:
        unresolved = json.loads(rows[1]) if rows[1] is not None else {"schema_version": 2, "unresolved": {}}
        if type(unresolved.get("schema_version")) is not int or unresolved["schema_version"] != 2:
            raise ValueError
        if not isinstance(unresolved["unresolved"], dict):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        raise CohortError("ALERT_RETIREMENT_REDIS_EVIDENCE_INVALID") from None
    return {
        "unresolved_count": len(unresolved["unresolved"]),
        "cursor_hex": {key: _raw(value).hex() for key, value in zip(keys, values, strict=True)},
        "status_sha256": {
            key: sha256(_raw(value)).hexdigest() if value is not None else None
            for key, value in zip(_REDISTATE_KEYS, rows, strict=True)
        },
    }


def predecessor_heartbeat(redis, binding, now, day, *, not_before=None):
    """Check the live predecessor pulse once before requesting its cooperative drain."""
    try:
        value = json.loads(redis.get("alert:heartbeat") or "null")
        journal = value["observation_journal"]
        generated = datetime.fromisoformat(value["generated_at"])
        if (
            value.get("available") is not True
            or value.get("runtime_root") != binding.root
            or value.get("runtime_commit") != binding.commit
            or value.get("runtime_tag") != binding.tag
            or value.get("runtime_generation") != binding.generation
            or not 0 <= (now - generated).total_seconds() <= 90
            or (not_before is not None and generated < not_before)
            or journal["trading_day"] != day
            or journal["cursor"] != journal["tail"]
            or journal["tail"] != ObservationStream(redis, kind="completed").tail(date.fromisoformat(day))
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        raise CohortError("ALERT_RETIREMENT_OLD_HEARTBEAT_UNPROVEN") from None
    return generated


RETIREMENT_SCHEMA_HEAD = "20261128_0060"


def verify_retirement_schema_sources(old_root, new_root):
    """The retirement can change Alembic metadata registration while retaining every revision."""
    from app.runtime_schema_compatibility import tracked_db_contract

    old_files, old_heads = tracked_db_contract(old_root)
    new_files, new_heads = tracked_db_contract(new_root)
    metadata = {
        "services/quant-api/alembic/env.py",
        "services/quant-api/app/models/__init__.py",
    }
    if (
        tuple(old_heads) != (RETIREMENT_SCHEMA_HEAD,) or tuple(new_heads) != (RETIREMENT_SCHEMA_HEAD,)
        or old_files.keys() != new_files.keys()
        or any(old_files[name] != new_files[name] for name in old_files.keys() - metadata)
    ):
        raise CohortError("ALERT_RETIREMENT_SCHEMA_CHANGE_UNSUPPORTED")
