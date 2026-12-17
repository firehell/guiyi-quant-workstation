"""Runtime 分层健康检查聚合服务。

健康检查分层说明：
- **真实探测**：``db``（SELECT 1）、``redis``（PING）
- **Market Runtime 只读状态**：Redis ``live:heartbeat`` 与本地盘后公开状态文件

安全与 fail-closed：
- 健康端点捕获异常并降级为 failed/degraded，不向 HTTP 层抛出原始 stack trace
- 公共 health 只返回稳定 ``error_type``，不返回原始异常正文
- 顶层 ``readonly=True`` 及 ``would_*`` 标志声明本响应不授权启动服务、入队或发通知
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta
import json
import os
from pathlib import Path
from time import perf_counter
from typing import Any

from redis import Redis
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.redis_connections import get_redis_connection
from app.core.env import PROJECT_ROOT
from app.runtime_bindings import RuntimeBindingError, resolve_service_binding
from app.market_data.after_market import public_after_market_status
from app.market_data.live_market import RedisLiveStore
from app.market_data.weekly_audit import weekly_audit_health
from app.runtime_identity import runtime_heartbeat_identity
from app.market_data.operational_universe import load_operational_products
from app.market_data.session_clock import SHANGHAI
from app.models import Instrument, TradingCalendar
from app.services.deployment_identity import deployment_identity_health

RUNTIME_STATUS_OK = "ok"
RUNTIME_STATUS_DEGRADED = "degraded"
RUNTIME_STATUS_FAILED = "failed"
RUNTIME_STATUS_UNKNOWN = "unknown"
RUNTIME_STATUS_DISABLED = "disabled"
RUNTIME_STATUS_PENDING = "pending"
DEFAULT_AFTER_MARKET_STATUS_PATH = PROJECT_ROOT / ".run" / "after-market-status.json"
MARKET_RUNTIME_ACTIVATION_MARKER_NAME = "market-runtime-enabled"
WEEKLY_AUDIT_ACTIVATION_MARKER_NAME = "weekly-audit-enabled"


def build_runtime_health(
    session: Session,
    *,
    redis_factory: Callable[[], Redis] | None = None,
    now: datetime | None = None,
    live_runtime_enabled: bool | None = None,
    live_freshness_seconds: int | None = None,
    after_market_automation_enabled: bool | None = None,
    weekly_audit_enabled: bool | None = None,
    after_market_status_path: Path | None = DEFAULT_AFTER_MARKET_STATUS_PATH,
    weekly_audit_status_path: Path | None = PROJECT_ROOT / ".run" / "weekly-audit-status.json",
    preparation_details: bool = False,
) -> dict[str, Any]:
    """构建 Runtime 健康快照字典（供 HTTP 与 CLI 共用）。

    真实探测 db/redis，读取 Market Runtime 的公开状态。可选注入 redis_factory 供测试替换。
    """
    current_time = now or datetime.now(UTC)
    try:
        after_binding = resolve_service_binding("after-market")
        use_formal_archive = (
            after_binding is not None and after_binding.enabled
            and after_market_status_path == DEFAULT_AFTER_MARKET_STATUS_PATH
        )
        weekly_binding = resolve_service_binding("weekly-audit")
        if after_binding is not None and after_market_status_path == DEFAULT_AFTER_MARKET_STATUS_PATH:
            after_market_status_path = Path(after_binding.root) / ".run/after-market-status.json"
        if weekly_binding is not None and weekly_audit_status_path == PROJECT_ROOT / ".run/weekly-audit-status.json":
            weekly_audit_status_path = Path(weekly_binding.root) / ".run/weekly-audit-status.json"
        weekly_identity = runtime_heartbeat_identity() if weekly_binding is None else {
            "runtime_root": weekly_binding.root, "runtime_commit": weekly_binding.commit,
            "runtime_generation": weekly_binding.generation, "runtime_tag": weekly_binding.tag}
        recovery_root = PROJECT_ROOT if after_binding is None else Path(after_binding.root)
    except RuntimeBindingError:
        # No authority can be established. Do not read another service's legacy files.
        after_market_status_path = weekly_audit_status_path = None
        weekly_identity = {}
        recovery_root = None
        use_formal_archive = False
    # live_runtime_enabled 保留为测试/本地装配可注入开关。
    # 真实启动状态来自项目固定 .run 标记，而非另一个 launchd job 的进程环境。
    freshness_seconds = live_freshness_seconds or _env_positive_int(
        "GUIYI_LIVE_FRESHNESS_SECONDS", 300
    )
    activation_enabled = _market_runtime_activation_enabled()
    live_enabled = (
        activation_enabled if live_runtime_enabled is None else live_runtime_enabled
    )
    after_market_enabled = (
        activation_enabled
        if after_market_automation_enabled is None
        else after_market_automation_enabled
    )
    weekly_enabled = (
        _weekly_audit_activation_enabled()
        if weekly_audit_enabled is None
        else weekly_audit_enabled
    )
    components: dict[str, Any] = {}
    components["db"] = _collect_db_health(session)
    redis_connection, redis_health = _collect_redis_health(
        redis_factory or get_redis_connection
    )
    components["redis"] = redis_health

    from app.market_data.market_foundation_scope import FormalMarketReadRedis, formal_minute_requested

    formal = formal_minute_requested()
    active_scope = frozenset(load_operational_products()) if formal else None
    live_connection = redis_connection
    if redis_connection is not None:
        from app.market_data.composition import canonical_root

        live_connection = FormalMarketReadRedis(
            redis_connection, session.get_bind().url, canonical_root(), formal=formal,
        )
    components["live_market"] = _collect_live_market_health(
        live_connection,
        now=current_time,
        configured_enabled=live_enabled,
        freshness_seconds=freshness_seconds,
        archived_gap_day=_archived_live_gap_lookup(session, current_time) if use_formal_archive else None,
        expected_products=active_scope,
    )
    components["after_market"] = _collect_after_market_health(
        session,
        after_market_status_path,
        now=current_time,
        configured_enabled=after_market_enabled,
        use_formal_archive=use_formal_archive,
    )
    # The top level describes service operation. Strategy input/readiness and
    # retained evaluation failures remain on their existing component fields.
    overall = _overall_status(
        {"status": _service_health_status(name, components[name])}
        for name in ("db", "redis", "live_market", "after_market")
    )
    # Historical audit is optional and does not redefine operational service health.
    components["weekly_audit"] = weekly_audit_health(weekly_audit_status_path,
        identity=weekly_identity, products=load_operational_products(), now=current_time,
        configured_enabled=weekly_enabled)
    from app.market_data.late_provider_recovery import recovery_health
    components["late_provider_recovery"] = (recovery_health(
        recovery_root / ".run" / "late-provider-recovery-status.json", current_time)
        if recovery_root is not None else {"status": "unknown", "error_type": "runtime_binding_registry_invalid"})
    recovery = components["late_provider_recovery"]
    if recovery["status"] == "degraded":
        recovery["error_type"] = recovery.get("error_code", "LATE_RECOVERY_ATTENTION_REQUIRED")
    runtime_identity = None
    declared_commit = os.environ.get("GUIYI_RUNTIME_COMMIT")
    if declared_commit:
        runtime_identity = deployment_identity_health(root=PROJECT_ROOT, commit=declared_commit)
        for name, identity in runtime_identity["services"].items():
            if name in components and identity["status"] not in {"matched", "disabled"}:
                # This API root cannot verify another deployment's files or marker.
                components[name] = {"status": "unknown", "configured_enabled": False,
                    "error_type": "runtime_identity_unavailable"}
        core_identity_unverified = any(
            runtime_identity["services"].get(name, {}).get("status") not in {"matched", "disabled"}
            for name in ("live_market", "after_market")
        )
        if core_identity_unverified and overall != RUNTIME_STATUS_FAILED:
            overall = RUNTIME_STATUS_DEGRADED
        feed_identity = runtime_identity["services"].get("market-feed")
        if feed_identity is not None:
            components["market_feed"] = _collect_market_feed_health(live_connection, feed_identity, current_time,
                                                                     expected_products=active_scope)
    _scope_preparation(components["live_market"], details=preparation_details)
    components["reference_worker"] = _collect_reference_owner_health(now, runtime_identity)
    observed_overall = _overall_status(
        {"status": _service_health_status(name, components[name])}
        for name in ("db", "redis", "live_market", "after_market", "reference_worker")
    )
    if observed_overall == RUNTIME_STATUS_FAILED or (observed_overall == RUNTIME_STATUS_DEGRADED and overall != RUNTIME_STATUS_FAILED):
        overall = observed_overall
    return {
        "runtime_identity": runtime_identity,
        "status": overall,
        "generated_at": _iso(current_time),
        "readonly": True,
        "would_start_services": False,
        "would_enqueue_jobs": False,
        "components": components,
    }


def _collect_market_feed_health(connection, identity, now, *, expected_products=None):
    """Project the existing short-lived Feed heartbeat for the verified service."""
    if identity["status"] == "disabled":
        return {"status": "disabled"}
    if identity["status"] != "matched" or identity.get("runtime_generation") is None:
        return {"status": "unknown", "error_type": "runtime_identity_unavailable"}
    if connection is None:
        return {"status": "unknown", "error_type": "market_feed_heartbeat_unavailable"}
    try:
        heartbeat = RedisLiveStore(connection).feed_heartbeat()
        if heartbeat is None:
            return {"status": "degraded", "error_type": "market_feed_heartbeat_missing"}
        at = _required_timestamp(heartbeat.get("generated_at"))
        available = heartbeat.get("available")
        if type(available) is not bool or type(heartbeat.get("runtime_generation")) is not int:
            raise ValueError
    except Exception:
        return {"status": "unknown", "error_type": "market_feed_heartbeat_unavailable"}
    if any(heartbeat.get(key) != identity.get(key) for key in (
        "runtime_root", "runtime_commit", "runtime_tag", "runtime_generation",
    )):
        return {"status": "unknown", "error_type": "market_feed_heartbeat_identity_mismatch"}
    if expected_products is not None:
        phases = heartbeat.get("phase_by_product")
        if not isinstance(phases, Mapping) or set(phases) != expected_products:
            return {"status": "unknown", "error_type": "market_feed_scope_mismatch"}
    if not timedelta(0) <= now - at <= timedelta(seconds=30):
        status, error_type = "degraded", "market_feed_heartbeat_stale"
    elif not available or heartbeat.get("input_failure") is not None:
        status, error_type = "degraded", "market_feed_input_unavailable"
    else:
        status, error_type = "ok", None
    return {"status": status, "last_heartbeat_at": _iso(at), "error_type": error_type}


def _service_health_status(name: str, component: Mapping[str, object]) -> str:
    """Project service liveness without rewriting strict business diagnostics.

    A short validated strategy prefix is waiting, never a computation success.
    Unknown data errors, quarantines and prior failures still block their
    component; they do not prove that its owning process has failed. Consumers
    needing calculation readiness must inspect the component/proof as before.
    """
    status = str(component.get("status", RUNTIME_STATUS_UNKNOWN))
    if status not in {RUNTIME_STATUS_OK, RUNTIME_STATUS_PENDING, RUNTIME_STATUS_DEGRADED,
                      RUNTIME_STATUS_FAILED, RUNTIME_STATUS_DISABLED}:
        # _overall_status historically ignores unknown; this new projection
        # must never turn missing/invalid service identity into operational ok.
        return RUNTIME_STATUS_DEGRADED
    if status not in {RUNTIME_STATUS_OK, RUNTIME_STATUS_PENDING, RUNTIME_STATUS_DEGRADED}:
        return status
    if name == "reference_worker":
        if component.get("error_type") in {None, "reference_routes_blocked"}:
            return RUNTIME_STATUS_OK
    return status


def _collect_reference_owner_health(now, runtime_identity):
    """Read the installed worker's proof without loading the archive files."""
    from app.market_data.market_foundation_scope import formal_minute_requested
    from app.runtime_handover import read_service_state
    formal = formal_minute_requested()
    unavailable = "newow_indicator_archive_proof_unavailable" if formal else "reference_owner_proof_unavailable"
    try:
        binding = resolve_service_binding("reference-worker")
        if binding is None:
            marker = PROJECT_ROOT / ".run/reference-worker-enabled"
            try:
                enabled = marker.read_text() == "enabled\n"
            except OSError:
                enabled = False
            return {"status": "degraded" if enabled else "disabled", "error_type": "reference_identity_unavailable" if enabled else None}
        if not binding.enabled:
            return {"status": "disabled", "error_type": None}
        if formal and runtime_identity is None:
            # Develop reads the installed archive owner without claiming its own deployment identity.
            runtime_identity = deployment_identity_health(
                root=Path(binding.root), commit=binding.commit, service_keys=frozenset({"reference_worker"}),
            )
        identity = (runtime_identity or {}).get("services", {}).get("reference_worker", {})
        state = read_service_state("reference-worker")
        return _reference_owner_health(binding, identity, state, now or datetime.now(UTC))
    except Exception:
        return {"status": "degraded", "error_type": unavailable}


def _reference_owner_health(binding, identity, state, now):
    from app.market_data.market_foundation_scope import formal_minute_requested
    formal = formal_minute_requested()
    unavailable = {"status": "degraded", "error_type": (
        "newow_indicator_archive_proof_unavailable" if formal else "reference_owner_proof_unavailable"
    )}
    if (not isinstance(state, Mapping) or identity.get("status") != "matched"
            or type(identity.get("loaded_pid")) is not int
            or state.get("pid") != identity["loaded_pid"]
            or state.get("generation") != binding.generation or state.get("phase") != "active"):
        return unavailable
    stamp = _optional_timestamp(state.get("at"))
    if stamp is None or stamp > now or now - stamp > timedelta(seconds=300):
        return {**unavailable, "error_type": (
                    "newow_indicator_archive_proof_stale" if formal else "reference_owner_proof_stale"),
                "last_heartbeat_at": _iso(stamp) if stamp is not None and stamp <= now else None}
    outer_proof = state.get("proof")
    if not isinstance(outer_proof, Mapping):
        return unavailable
    if formal:
        if outer_proof.get("reference_retired") is not True:
            return unavailable
        stage = outer_proof.get("indicator_archive")
        status = {"waiting_archive": "pending", "calculating": "pending", "current": "ok",
                  "partial": "degraded", "unavailable": "degraded"}.get(stage) if isinstance(stage, str) else None
        count = outer_proof.get("indicator_archive_unavailable")
        if (status is None or count is not None and (type(count) is not int or count < 0)
                or stage == "partial" and not count or stage == "current" and count != 0):
            return unavailable
        return {
            "status": status, "last_heartbeat_at": _iso(stamp), "indicator_archive_stage": stage,
            "indicator_archive_unavailable": count,
            "error_type": {"partial": "newow_indicator_archive_partial",
                           "unavailable": "newow_indicator_archive_unavailable"}.get(stage),
        }

    proof = outer_proof.get("reference_runtime")
    if not isinstance(proof, Mapping):
        return unavailable
    blocked = proof.get("blocked_count", 0 if proof.get("stage") == "compose" else None)
    if type(blocked) is not int:
        return unavailable
    counts = proof.get("blocked_counts", {})
    if (blocked < 0 or not isinstance(counts, Mapping) or any(
            not isinstance(k, str) or type(v) is not int or v < 0 for k, v in counts.items())
            or sum(counts.values()) != blocked):
        return unavailable
    receiving = outer_proof.get("receiving")
    intake_failed = receiving is not None and (
        not isinstance(receiving, Mapping) or receiving.get("intake_error") is not None
    )
    worker_failed = (
        proof.get("failure_code") is not None
        # refresh may legitimately be deferred until foreground work is idle;
        # alive=False alone cannot prove it started and then died.
        or proof.get("historical_refresh_error") is not None
        or intake_failed
    )
    fault = blocked > 0 or worker_failed
    return {"status": "degraded" if fault else "ok" if state.get("ready") is True else "pending",
            "error_type": "reference_worker_failed" if worker_failed else "reference_routes_blocked" if fault else None,
            "last_heartbeat_at": _iso(stamp), "stage": proof.get("stage"),
            "blocked_count": blocked, "blocked_counts": dict(counts),
            "quarantined_route_count": counts.get("REFERENCE_CANONICAL_MISMATCH", 0)}


def _market_runtime_activation_enabled() -> bool:
    """仅接受本项目显式 activation 写入的固定本地标记，任何读取异常均保持关闭。"""
    try:
        binding = resolve_service_binding("live")
        if binding is not None:
            return binding.enabled
    except RuntimeBindingError:
        return False
    marker_path = PROJECT_ROOT / ".run" / MARKET_RUNTIME_ACTIVATION_MARKER_NAME
    try:
        return marker_path.read_text(encoding="utf-8") == "enabled\n"
    except (OSError, UnicodeDecodeError):
        return False


def _weekly_audit_activation_enabled() -> bool:
    """Weekly audit installation is explicit and independent of the Market feed."""
    try:
        binding = resolve_service_binding("weekly-audit")
        if binding is not None:
            return binding.enabled
    except RuntimeBindingError:
        return False
    marker_path = PROJECT_ROOT / ".run" / WEEKLY_AUDIT_ACTIVATION_MARKER_NAME
    try:
        return marker_path.read_text(encoding="utf-8") == "enabled\n"
    except (OSError, UnicodeDecodeError):
        return False


def _scope_preparation(live, *, details):
    """Validate the same scope for the compact and expanded views."""
    preparation = live.get("contract_preparation")
    if not preparation:
        return
    coverage = live.get("coverage", {})
    products = [row["product"] for row in preparation.get("rows", [])]
    products.extend(item["product"] for item in preparation.get("authority_waiting", []))
    if (not live.get("configured_enabled") or live.get("error_type")
            or not preparation["running"] or preparation.get("error")
            or not coverage or len(coverage) != live.get("operational_count")
            or len(set(products)) != len(products) or not set(products).issubset(coverage)):
        preparation.pop("current", None)
        preparation.pop("authority_waiting", None)
        preparation.pop("authority_waiting_truncated", None)
    if not details or "current" not in preparation:
        preparation.pop("rows", None)


def _public_contract_preparation(raw):
    """Bounded non-secret background status; never reread preparation files here."""
    import re
    try:
        if not isinstance(raw, dict) or type(raw.get("running")) is not bool:
            raise ValueError
        def code(value):
            return value is None or isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,95}", value)
        counts = raw.get("counts", {})
        if not code(raw.get("error")) or not isinstance(counts, dict) or len(counts) > 16:
            raise ValueError
        if any(not code(k) or k is None or type(v) is not int or not 0 <= v <= 100_000 for k, v in counts.items()):
            raise ValueError
        active = raw.get("active", [])
        budgets = raw.get("budgets", {})
        if not isinstance(active, list) or len(active) > 16 or not isinstance(budgets, dict) or len(budgets) > 3:
            raise ValueError
        public = []
        for item in active:
            if (not isinstance(item, dict) or not re.fullmatch(r"[a-z]{1,4}", item.get("product", ""))
                    or not re.fullmatch(r"[A-Z]{1,4}[0-9]{3,4}", item.get("contract", ""))
                    or item.get("frequency") not in {"1m", "5m", "15m", "30m", "60m", "1d", "1w"}
                    or not code(item.get("status")) or not item.get("status") or not code(item.get("reason"))):
                raise ValueError
            date.fromisoformat(item["trading_day"])
            public.append({key:item.get(key) for key in ("product","contract","trading_day","frequency","status","reason")})
        public_budgets = {}
        for day, item in budgets.items():
            date.fromisoformat(day)
            if not isinstance(item, dict) or any(type(item.get(key)) is not int or item[key] < 0 for key in ("requests","bars")):
                raise ValueError
            public_budgets[day] = {key:item[key] for key in ("requests","bars")}
        result = {"running": raw["running"], "error": raw.get("error"), "counts": counts,
                  "active":public,"active_truncated":raw.get("active_truncated") is True,"budgets":public_budgets}
        if "rows" in raw:
            from app.market_data.preparation_status import public_rows, summarize
            result["rows"] = public_rows(raw["rows"])
            result["current"] = summarize(result["rows"])
        if "authority_waiting" in raw:
            waiting = raw["authority_waiting"]
            if not isinstance(waiting, list) or len(waiting) > 16:
                raise ValueError
            for item in waiting:
                if (not isinstance(item, dict) or set(item) != {"product", "status", "reason"}
                        or not re.fullmatch(r"[a-z]{1,4}", item.get("product", ""))
                        or item.get("status") != "WAITING_AUTHORITY"
                        or not isinstance(item.get("reason"), str) or not code(item["reason"])):
                    raise ValueError
            result["authority_waiting"] = waiting
            result["authority_waiting_truncated"] = raw.get("authority_waiting_truncated") is True
        return result
    except (ValueError, TypeError, KeyError):
        return {"running":False,"error":"CONTRACT_PREPARATION_STATUS_INVALID","counts":{},
                "active":[],"active_truncated":False,"budgets":{}}


def _archived_live_gap_lookup(session: Session, now: datetime) -> Callable[[str, datetime], date | None]:
    from app.market_data.composition import build_market_data_service
    from app.market_data.market_archive import formal_archive_root, retained_cleanup_receipt
    from app.market_data.market_data_service import MarketDataError
    from app.runtime_handover import HandoverError
    from sqlalchemy.exc import SQLAlchemyError

    archive_by_day: dict[date, Mapping[str, object] | None] = {}

    def lookup(symbol: str, endpoint: datetime) -> date | None:
        try:
            # A night endpoint's natural date can precede its exchange trading day.
            with session.begin_nested():
                windows = build_market_data_service(session).session_windows_overlapping_window(
                    symbol=symbol, start=endpoint - timedelta(minutes=1), end=endpoint,
                )
            days = [day for day, sessions in windows
                    if any(span.start < endpoint <= span.end for span in sessions)]
            if len(days) != 1:
                return None
            day = days[0]
            if day not in archive_by_day:
                archive_by_day[day] = retained_cleanup_receipt(
                    formal_archive_root(), day=day, now=now, products=load_operational_products(),
                )
            proof = archive_by_day[day]
            revisions = proof.get("canonical_readback") if proof else None
            return day if isinstance(revisions, Mapping) and symbol in revisions else None
        except (OSError, ValueError, HandoverError, MarketDataError, SQLAlchemyError):
            return None

    return lookup


def _collect_live_market_health(
    connection: Redis | None,
    *,
    now: datetime,
    configured_enabled: bool,
    freshness_seconds: int,
    archived_gap_day: Callable[[str, datetime], date | None] | None = None,
    expected_products: frozenset[str] | None = None,
) -> dict[str, Any]:
    """从短 TTL Redis heartbeat 读取 Live V1 状态；不创建订阅或写 Redis。"""
    empty: dict[str, Any] = {
        "configured_enabled": configured_enabled,
        "operational_count": 0,
        "subscribed_count": 0,
        "last_heartbeat_at": None,
        "last_bar_at": None,
        "phase_counts": {},
        "phase_by_product": None,
        "coverage": {},
        "coverage_state": "unverified",
        "runtime_generation": None,
        "error_type": None,
        "error_message": None,
    }
    if connection is None:
        return {
            "status": RUNTIME_STATUS_DEGRADED
            if configured_enabled
            else RUNTIME_STATUS_DISABLED,
            **empty,
            "error_type": "redis_unavailable" if configured_enabled else None,
        }
    try:
        raw = connection.get("live:heartbeat")
    except Exception as exc:  # noqa: BLE001 - health reads must fail closed.
        error = _error_fields(exc)
        if isinstance(exc, ValueError) and str(exc) in {
            "MARKET_FORMAL_BINDING_INVALID", "MARKET_FORMAL_BINDING_UNPROVEN",
            "MARKET_BAR_WRITER_NAMESPACE_CONFLICT",
        }:
            error["error_type"] = "minute_source_unbound"
        return {
            "status": RUNTIME_STATUS_DEGRADED
            if configured_enabled
            else RUNTIME_STATUS_DISABLED,
            **empty,
            **(error if configured_enabled else {}),
        }
    try:
        heartbeat = _json_mapping(raw)
    except UnicodeDecodeError:
        return {
            "status": RUNTIME_STATUS_DEGRADED
            if configured_enabled
            else RUNTIME_STATUS_DISABLED,
            **empty,
            "error_type": "live_heartbeat_invalid" if configured_enabled else None,
        }
    if heartbeat is None:
        return {
            "status": RUNTIME_STATUS_DEGRADED
            if configured_enabled
            else RUNTIME_STATUS_DISABLED,
            **empty,
            "error_type": "live_heartbeat_missing" if configured_enabled else None,
        }
    try:
        heartbeat_at = _required_timestamp(heartbeat.get("generated_at"))
        operational_count = _nonnegative_int(heartbeat.get("operational_count"))
        subscribed_count = _nonnegative_int(heartbeat.get("subscribed_count"))
        last_bar_at = _optional_timestamp(heartbeat.get("last_bar_at"))
        phase_counts = _phase_counts(heartbeat.get("phase_counts"))
        available = heartbeat.get("available") is True
        coverage = _live_coverage(heartbeat, operational_count)
    except ValueError:
        return {
            "status": RUNTIME_STATUS_DEGRADED
            if configured_enabled
            else RUNTIME_STATUS_DISABLED,
            **empty,
            "error_type": "live_heartbeat_invalid" if configured_enabled else None,
        }
    from app.market_data.product_retirement import load_retired_products

    if (set(coverage) & load_retired_products()
            or expected_products is not None and set(coverage) != expected_products):
        return {
            **empty,
            "status": RUNTIME_STATUS_DEGRADED if configured_enabled else RUNTIME_STATUS_DISABLED,
            "error_type": "live_scope_mismatch" if configured_enabled else None,
        }
    if archived_gap_day is not None and timedelta(0) <= now - heartbeat_at <= timedelta(seconds=freshness_seconds):
        for symbol, item in coverage.items():
            if item["state"] != "lagging":
                continue
            raw_item = heartbeat["coverage"][symbol]
            try:
                carried = _optional_timestamp(raw_item.get("previous_unresolved"))
                first = _optional_timestamp(item["first_missing_bar_end"])
                expected = _optional_timestamp(item["expected_bar_end"])
                observed = _optional_timestamp(item["last_observed_bar_end"])
            except ValueError:
                continue
            if carried is None or carried > heartbeat_at:
                continue
            resolved_day = archived_gap_day(symbol, carried)
            if resolved_day is None:
                continue
            item["archived_first_missing_bar_end"] = _iso(carried)
            item["archived_gap_trading_day"] = resolved_day.isoformat()
            if first == carried:
                item["first_missing_bar_end"] = None
                item["state"] = "ok" if expected and observed and observed >= expected else "unverified"
    phase_unverified = (
        sum(phase_counts.values()) != operational_count
        or phase_counts.get("UNKNOWN", 0) > 0
    )
    raw_product_phases = heartbeat.get("phase_by_product")
    product_phases = raw_product_phases if (
        isinstance(raw_product_phases, Mapping)
        and set(raw_product_phases) == set(coverage)
        and all(isinstance(value, str) and value in {"TRADING", "BREAK", "CLOSED", "UNKNOWN"}
                for value in raw_product_phases.values())
        and all(
            sum(value == phase for value in raw_product_phases.values())
            == phase_counts.get(phase, 0)
            for phase in ("TRADING", "BREAK", "CLOSED", "UNKNOWN")
        )
        and set(phase_counts) <= {"TRADING", "BREAK", "CLOSED", "UNKNOWN"}
        and sum(phase_counts.values()) == operational_count
    ) else None
    if phase_unverified:
        # Older heartbeat writers may carry an ok coverage from a prior Session.
        # Without a per-symbol phase identity, none of those ok rows proves now.
        coverage = {
            symbol: {**item, "state": "unverified", "sessions": [],
                     "expected_bar_end": None, "expected_by_frequency": {}}
            if item["state"] != "lagging" and (
                product_phases is None or product_phases[symbol] == "UNKNOWN"
            ) else item
            for symbol, item in coverage.items()
        }
    payload = {
        **empty,
        **({"contract_preparation": _public_contract_preparation(heartbeat["contract_preparation"])}
           if "contract_preparation" in heartbeat else {}),
        "operational_count": operational_count,
        "subscribed_count": subscribed_count,
        "last_heartbeat_at": _iso(heartbeat_at),
        "last_bar_at": _iso(last_bar_at),
        "runtime_generation": (
            heartbeat.get("runtime_generation")
            if type(heartbeat.get("runtime_generation")) is int and heartbeat["runtime_generation"] > 0
            else None
        ),
        "phase_counts": phase_counts,
        "phase_by_product": dict(product_phases) if product_phases is not None else None,
        "coverage": coverage,
        "coverage_state": (
            "lagging" if any(item["state"] == "lagging" for item in coverage.values())
            else "unverified" if any(item["state"] == "unverified" for item in coverage.values())
            else "pending" if any(item["state"] == "pending" for item in coverage.values())
            else "not_due" if coverage and all(item["state"] == "not_due" for item in coverage.values())
            else "ok" if coverage else "unverified"
        ),
    }
    stale = (
        heartbeat_at > now or (now - heartbeat_at).total_seconds() > freshness_seconds
    )
    if not configured_enabled:
        return {"status": RUNTIME_STATUS_DISABLED, **payload}
    if stale:
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **payload,
            "error_type": "live_heartbeat_stale",
        }
    if not available:
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **payload,
            "error_type": "live_unavailable",
        }
    all_closed = (
        operational_count > 0
        and phase_counts.get("CLOSED", 0) == operational_count
        and sum(phase_counts.values()) == operational_count
    )
    # After cleanup or a closed-session restart, coverage remains unverified.
    # A known CLOSED product also needs no live coverage during mixed sessions.
    # Preserve actual lagging evidence and all heartbeat/availability failures.
    unverified_active = not coverage or any(
        item["state"] == "unverified"
        and (product_phases is None or product_phases[symbol] != "CLOSED")
        for symbol, item in coverage.items()
    )
    coverage_unhealthy = payload["coverage_state"] == "lagging" or (
        unverified_active and not all_closed
    )
    return {
        "status": RUNTIME_STATUS_DEGRADED
        if coverage_unhealthy
        else RUNTIME_STATUS_OK,
        **payload,
    }


def _live_coverage(
    heartbeat: Mapping[str, object], operational_count: int
) -> dict[str, dict[str, object]]:
    if heartbeat.get("coverage_schema_version") != 1:
        return {}
    raw = heartbeat.get("coverage")
    if not isinstance(raw, Mapping) or len(raw) != operational_count:
        raise ValueError("LIVE_COVERAGE_INVALID")
    result: dict[str, dict[str, object]] = {}
    for symbol, value in raw.items():
        if not isinstance(symbol, str) or not isinstance(value, Mapping):
            raise ValueError("LIVE_COVERAGE_INVALID")
        state = value.get("state")
        if state not in {"ok", "pending", "lagging", "not_due", "unverified"}:
            raise ValueError("LIVE_COVERAGE_INVALID")
        result[symbol] = {
            "state": state,
            "trading_day": value.get("trading_day"),
            "contract": value.get("contract"),
            "expected_bar_end": value.get("expected_bar_end"),
            "expected_by_frequency": value.get("expected_by_frequency", {}),
            "sessions": value.get("sessions", []),
            "last_observed_bar_end": value.get("last_observed_bar_end"),
            "first_missing_bar_end": value.get("first_missing_bar_end"),
        }
    return result


def _collect_after_market_health(
    session: Session,
    status_path: Path | None,
    *,
    now: datetime,
    configured_enabled: bool,
    use_formal_archive: bool = False,
) -> dict[str, Any]:
    """Keep current failures authoritative and expose retained evidence separately."""
    result = _collect_current_after_market_health(
        session, status_path, now=now, configured_enabled=configured_enabled,
    )
    if (not configured_enabled or status_path is None
            or result.get("last_successful_trading_day") is not None):
        return result
    from app.market_data.after_market_history import NAME, read_history

    try:
        history = read_history(status_path.with_name(NAME),
                               products=load_operational_products(), now=now)
    except Exception:
        # A broken retained proof is never interpreted as a historical success.
        if result.get("run_state") in {"running", "stuck", "failed", "interrupted"}:
            return result
        return {**result, "status": RUNTIME_STATUS_DEGRADED, "run_state": "degraded",
                "error_type": "after_market_history_invalid"}
    if (result.get("current_run") is not None
            or result.get("run_state") not in {"pending", "missed", "completed"}
            or result.get("last_failure") is not None
            or (result.get("last_run") or {}).get("status") in {"failed", "interrupted"}):
        return result
    if history is None:
        return _with_retained_archive(result, now=now) if use_formal_archive else result
    day = history["status"]["last_successful_trading_day"]
    last = history["status"]["last_run"]
    negative = history["status"].get("last_failure")
    if negative is not None or last["status"] in {"failed", "interrupted"}:
        return {**result, "status": RUNTIME_STATUS_DEGRADED,
                "run_state": "interrupted" if last["status"] == "interrupted" else "failed",
                "error_type": "after_market_retained_failure",
                "retained_failure": {"trading_day": negative["trading_day"] if negative else last["trading_day"],
                    "error_code": negative["error_code"] if negative else last["error_code"],
                    "source_commit": history["source_commit"],
                    "source_status_sha256": history["source_status_sha256"],
                    "source_run_started_at": last["started_at"],
                    "source_run_finished_at": last["finished_at"],
                    "source_run_status": last["status"], "retained_at": history["retained_at"]}}
    result = {**result, "last_successful_trading_day": day,
              "retained_success": {"trading_day": day, "source_commit": history["source_commit"],
                  "source_status_sha256": history["source_status_sha256"],
                  "source_run_started_at": last["started_at"],
                  "source_run_finished_at": last["finished_at"],
                  "source_run_status": last["status"], "retained_at": history["retained_at"]}}
    expected = result.get("expected_trading_day")
    if expected is not None and day < expected:
        result = {**result, "status": RUNTIME_STATUS_DEGRADED, "run_state": "missed",
                  "error_type": "after_market_run_missed"}
        return _with_retained_archive(result, now=now) if use_formal_archive else result
    return {**result, "status": RUNTIME_STATUS_OK,
            "run_state": "retained" if result.get("last_run") is None else "completed",
            "error_type": None, "error_message": None}


def _with_retained_archive(result: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    from app.market_data.market_archive import current_retained_receipt, formal_archive_root
    from app.market_data.product_retirement import retained_predecessor_market_scopes
    from app.runtime_handover import HandoverError

    expected = result.get("expected_trading_day")
    if expected is None or result["run_state"] not in {"pending", "missed"}:
        return result
    try:
        receipt = current_retained_receipt(formal_archive_root(), now=now)
        if receipt is None or receipt.trading_day.isoformat() != expected:
            return result
        products = load_operational_products()
        receipt_products = set(receipt.revisions)
        if receipt_products in retained_predecessor_market_scopes(products):
            return {**result, "status": RUNTIME_STATUS_DEGRADED, "run_state": "degraded",
                    "error_type": "after_market_predecessor_scope_archived"}
        if receipt_products != set(products):
            return {**result, "status": RUNTIME_STATUS_DEGRADED, "run_state": "degraded",
                    "error_type": "after_market_archive_scope_mismatch"}
    except (OSError, ValueError, HandoverError):
        return {**result, "status": RUNTIME_STATUS_DEGRADED, "run_state": "degraded",
                "error_type": "after_market_archive_receipt_invalid"}
    return {**result, "status": RUNTIME_STATUS_OK, "run_state": "retained",
            "last_successful_trading_day": expected,
            "retained_archive": {"trading_day": expected, "finished_at": receipt.finished_at.isoformat(),
                                 "product_count": len(receipt.revisions)},
            "error_type": None, "error_message": None}


def _collect_current_after_market_health(
    session: Session,
    status_path: Path | None,
    *,
    now: datetime,
    configured_enabled: bool,
) -> dict[str, Any]:
    """读取盘后运行的公开状态文件；不恢复任何 scheduler/checkpoint 模型。"""
    empty = {
        "configured_enabled": configured_enabled,
        "run_state": "disabled" if not configured_enabled else "pending",
        "expected_trading_day": None,
        "current_run": None,
        "last_run": None,
        "last_successful_trading_day": None,
        "last_failure": None,
        "error_type": None,
        "error_message": None,
    }
    if not configured_enabled:
        return {"status": RUNTIME_STATUS_DISABLED, **empty}
    if status_path is None:
        return {"status": RUNTIME_STATUS_DISABLED, **empty}
    expected_day: date | None = None
    due_today = False
    expected_day_error = False
    if configured_enabled:
        try:
            expected_day, due_today = _expected_after_market_day(
                session,
                now=now,
                products=load_operational_products(),
            )
        except Exception:  # noqa: BLE001 - calendar/catalog errors are public-safe degraded state
            expected_day_error = True
    expected_text = expected_day.isoformat() if expected_day is not None else None
    base: dict[str, object] = {**empty, "expected_trading_day": expected_text}
    if expected_day_error:
        base.update(run_state="degraded", error_type="after_market_expected_day_invalid")
    no_current_status = {"status": RUNTIME_STATUS_PENDING, **base}
    if expected_day_error:
        no_current_status = {"status": RUNTIME_STATUS_DEGRADED, **base}
    elif due_today:
        no_current_status = {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "missed",
            "error_type": "after_market_run_missed",
        }
    if not os.path.lexists(status_path):
        return no_current_status
    try:
        from app.market_data.after_market_history import _bytes
        raw = json.loads(_bytes(status_path))
    except (OSError, ValueError, TypeError):
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "degraded",
            "error_type": "after_market_expected_day_invalid" if expected_day_error else "after_market_status_invalid",
        }
    if not isinstance(raw, Mapping):
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "degraded",
            "error_type": "after_market_expected_day_invalid" if expected_day_error else "after_market_status_invalid",
        }
    public = public_after_market_status(raw)
    if not public:
        error_type = (
            "after_market_current_run_invalid"
            if _raw_current_run_is_invalid(raw)
            else "after_market_status_invalid"
        )
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "degraded",
            "error_type": "after_market_expected_day_invalid" if expected_day_error else error_type,
        }
    if not _finalized_after_market_chronology_valid(
        public,
        now=now,
    ):
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "degraded",
            "error_type": "after_market_expected_day_invalid" if expected_day_error else "after_market_status_invalid",
        }
    consumer_checks = public.get("consumer_checks")
    if isinstance(consumer_checks, Mapping):
        # A natural receipt describes its frozen input revision. Health does
        # not rerun the consumer or hash the entire Catalog on every GET.
        # Preserve the receipt outcome and explicitly withhold current validity.
        base["consumer_checks"] = {
            key: {**check, "freshness": "unverified",
                  "freshness_reason": "INPUT_REVISION_NOT_RECHECKED"}
            for key, check in consumer_checks.items()
            if isinstance(check, Mapping)
        }
    if "last_interruption" in public:
        base["last_interruption"] = public["last_interruption"]
    from app.market_data.product_retirement import load_retired_products

    retired = load_retired_products()

    def retired_scope(key: str) -> bool:
        entry = public.get(key)
        return isinstance(entry, Mapping) and not retired.isdisjoint(entry.get("products") or ())

    def scope_mismatch() -> dict[str, Any]:
        return {**base, "status": RUNTIME_STATUS_DEGRADED, "run_state": "degraded",
                "error_type": "after_market_archive_scope_mismatch"}

    if retired_scope("current_run"):
        return scope_mismatch()
    if expected_day_error:
        if retired_scope("last_run"):
            return scope_mismatch()
        if public.get("schema_version") != 5:
            return {"status": RUNTIME_STATUS_DEGRADED, **base}
        return {"status": RUNTIME_STATUS_DEGRADED, **base,
                "last_run": public["last_run"], "last_successful_trading_day": public["last_successful_trading_day"],
                "last_failure": public["last_failure"]}
    current_run = public.get("current_run")
    if isinstance(current_run, Mapping):
        try:
            started_at = _required_timestamp(current_run.get("started_at"))
            updated_at = _required_timestamp(current_run.get("updated_at", current_run.get("started_at")))
            scheduled_date = date.fromisoformat(str(current_run.get("scheduled_date")))
            products = current_run.get("products")
            expected_products = load_operational_products()
            if (
                not isinstance(products, list)
                or tuple(products) != expected_products
                or scheduled_date > now.astimezone(SHANGHAI).date()
                or started_at > now
                or not started_at <= updated_at <= now
            ):
                raise ValueError
        except (TypeError, ValueError):
            return {
                "status": RUNTIME_STATUS_DEGRADED,
                **base,
                "run_state": "degraded",
                "current_run": current_run,
                "error_type": "after_market_current_run_invalid",
            }
        age_seconds = (now - updated_at).total_seconds()
        if age_seconds <= 7200:
            return {
                # A persisted running snapshot is unverified, not proof the
                # writer is alive or its next/terminal state write succeeded.
                "status": RUNTIME_STATUS_DEGRADED,
                **base,
                "run_state": "running",
                "current_run": current_run,
            }
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "stuck",
            "current_run": current_run,
            "error_type": "after_market_run_stuck",
        }
    last_run = public["last_run"]
    if retired_scope("last_run"):
        from app.market_data.product_retirement import retained_predecessor_market_scopes

        if (last_run["status"] == "passed" and set(last_run["products"])
                in retained_predecessor_market_scopes(load_operational_products())):
            return no_current_status
        return scope_mismatch()
    last_successful_day = public["last_successful_trading_day"]
    if isinstance(last_run, Mapping) and last_run.get("status") == "interrupted":
        return {"status": RUNTIME_STATUS_DEGRADED, **base, "run_state": "interrupted",
                "last_run": last_run, "last_successful_trading_day": last_successful_day,
                "last_failure": public["last_failure"], "error_type": "after_market_interrupted"}
    if (
        configured_enabled
        and expected_day is not None
        and isinstance(last_run, Mapping)
        and last_run.get("status") == "failed"
        and last_run.get("trading_day") == expected_text
    ):
        return {
            "status": RUNTIME_STATUS_FAILED,
            **base,
            "run_state": "failed",
            "last_run": last_run,
            "last_successful_trading_day": last_successful_day,
            "last_failure": public["last_failure"],
        }
    if (
        configured_enabled
        and expected_day is not None
        and (
            last_successful_day is None
            or date.fromisoformat(str(last_successful_day)) < expected_day
        )
    ):
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "missed",
            "last_run": last_run,
            "last_successful_trading_day": last_successful_day,
            "last_failure": public["last_failure"],
            "error_type": "after_market_run_missed",
        }
    if not isinstance(last_run, Mapping):
        return {
            "status": RUNTIME_STATUS_DEGRADED,
            **base,
            "run_state": "degraded",
            "last_successful_trading_day": last_successful_day,
            "last_failure": public["last_failure"],
            "error_type": "after_market_status_invalid",
        }
    status = (
        RUNTIME_STATUS_FAILED if last_run["status"] == "failed" else RUNTIME_STATUS_OK
    )
    run_state = "failed" if last_run["status"] == "failed" else "completed"
    return {
        "status": status,
        **base,
        "run_state": run_state,
        "last_run": last_run,
        "last_successful_trading_day": last_successful_day,
        "last_failure": public["last_failure"],
        "error_type": None,
        "error_message": None,
    }


def _raw_current_run_is_invalid(raw: Mapping[str, object]) -> bool:
    schema_version = raw.get("schema_version")
    if schema_version not in {2, 3, 4, 5} or raw.get("current_run") is None:
        return False
    current_only = public_after_market_status(
        {
            "schema_version": schema_version,
            "current_run": raw.get("current_run"),
            "last_run": None,
            "last_successful_trading_day": None,
            "last_failure": None,
            **({"last_interruption": raw.get("last_interruption")} if schema_version == 5 else {}),
        }
    )
    return not current_only


def _finalized_after_market_chronology_valid(
    public: Mapping[str, object],
    *,
    now: datetime,
) -> bool:
    latest_allowed_day = now.astimezone(SHANGHAI).date()
    last_run = public.get("last_run")
    try:
        interruption = public.get("last_interruption")
        if isinstance(interruption, Mapping) and _required_timestamp(interruption.get("closed_at")) > now:
            return False
        if isinstance(last_run, Mapping):
            started_at = _required_timestamp(last_run.get("started_at"))
            finished_at = _required_timestamp(last_run.get("finished_at"))
            trading_day = date.fromisoformat(str(last_run.get("trading_day")))
            if (
                started_at > finished_at
                or finished_at > now
                or trading_day > latest_allowed_day
            ):
                return False
        last_successful_day = public.get("last_successful_trading_day")
        if (
            last_successful_day is not None
            and date.fromisoformat(str(last_successful_day)) > latest_allowed_day
        ):
            return False
        last_failure = public.get("last_failure")
        if (
            isinstance(last_failure, Mapping)
            and date.fromisoformat(str(last_failure.get("trading_day")))
            > latest_allowed_day
        ):
            return False
    except (TypeError, ValueError):
        return False
    return True


def _expected_after_market_day(
    session: Session,
    *,
    now: datetime,
    products: tuple[str, ...],
) -> tuple[date, bool]:
    if not products or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError
    normalized = tuple(product.strip().lower() for product in products)
    if len(set(normalized)) != len(normalized) or any(
        not product for product in normalized
    ):
        raise ValueError
    rows = session.execute(
        select(Instrument.symbol, Instrument.exchange_code).where(
            Instrument.symbol.in_(normalized)
        )
    ).all()
    product_exchanges = {
        str(symbol).strip().lower(): str(exchange).strip().upper()
        for symbol, exchange in rows
    }
    if set(product_exchanges) != set(normalized) or any(
        not exchange for exchange in product_exchanges.values()
    ):
        raise ValueError
    exchanges = tuple(sorted(set(product_exchanges.values())))
    local_now = now.astimezone(SHANGHAI)
    today = local_now.date()
    cutoff_reached = local_now.timetz().replace(tzinfo=None) >= time(18, 20)
    if cutoff_reached:
        today_exchanges = {
            str(exchange).strip().upper()
            for exchange in session.execute(
                select(TradingCalendar.exchange_code).where(
                    TradingCalendar.exchange_code.in_(exchanges),
                    TradingCalendar.trade_date == today,
                )
            ).scalars()
        }
        if today_exchanges != set(exchanges):
            raise ValueError
    ceiling = today if cutoff_reached else today - timedelta(days=1)
    latest_days: list[date] = []
    for exchange in exchanges:
        latest = session.execute(
            select(func.max(TradingCalendar.trade_date)).where(
                TradingCalendar.exchange_code == exchange,
                TradingCalendar.trade_date <= ceiling,
                TradingCalendar.is_trading_day.is_(True),
            )
        ).scalar_one_or_none()
        if not isinstance(latest, date):
            raise ValueError
        latest_days.append(latest)
    if len(set(latest_days)) != 1:
        raise ValueError
    expected = latest_days[0]
    return expected, cutoff_reached and expected == today


def _collect_db_health(session: Session) -> dict[str, Any]:
    """真实探测：执行 SELECT 1 并记录延迟；异常时 status=failed 并脱敏 error_message。"""
    started = perf_counter()
    try:
        session.execute(text("select 1")).scalar_one()
    except Exception as exc:  # noqa: BLE001 - health endpoints must degrade instead of raising.
        return {
            "status": RUNTIME_STATUS_FAILED,
            "latency_ms": _elapsed_ms(started),
            **_error_fields(exc),
        }
    return {
        "status": RUNTIME_STATUS_OK,
        "latency_ms": _elapsed_ms(started),
        "error_type": None,
        "error_message": None,
    }


def _collect_redis_health(
    redis_factory: Callable[[], Redis],
) -> tuple[Redis | None, dict[str, Any]]:
    """真实探测：PING Redis；失败时返回 (None, failed_health) 供上层跳过 Live 读取。"""
    started = perf_counter()
    try:
        connection = redis_factory()
        connection.ping()
    except Exception as exc:  # noqa: BLE001 - health endpoints must degrade instead of raising.
        return None, {
            "status": RUNTIME_STATUS_FAILED,
            "latency_ms": _elapsed_ms(started),
            **_error_fields(exc),
        }
    return connection, {
        "status": RUNTIME_STATUS_OK,
        "latency_ms": _elapsed_ms(started),
        "error_type": None,
        "error_message": None,
    }


def _overall_status(component_values: Any) -> str:
    """聚合子组件 status：任一 failed → failed；否则任一 degraded → degraded；否则 ok。"""
    has_failed = False
    has_degraded = False
    for component in component_values:
        status = component.get("status")
        if status == RUNTIME_STATUS_FAILED:
            has_failed = True
        elif status == RUNTIME_STATUS_DEGRADED:
            has_degraded = True
    if has_failed:
        return RUNTIME_STATUS_FAILED
    if has_degraded:
        return RUNTIME_STATUS_DEGRADED
    return RUNTIME_STATUS_OK


def _env_positive_int(name: str, default: int) -> int:
    """从环境变量读取正整数；无效或非正时回退 default。"""
    try:
        value = int(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _json_mapping(value: object) -> Mapping[str, Any] | None:
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="strict")
    if not isinstance(value, str):
        return None
    try:
        payload = json.loads(value)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, Mapping) else None


def _required_timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp required")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timezone required")
    return parsed.astimezone(UTC)


def _optional_timestamp(value: object) -> datetime | None:
    return None if value is None else _required_timestamp(value)


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("nonnegative integer required")
    return value


def _phase_counts(value: object) -> dict[str, int]:
    if not isinstance(value, Mapping):
        raise ValueError("phase counts required")
    result: dict[str, int] = {}
    for phase, count in value.items():
        if (
            not isinstance(phase, str)
            or not phase
            or isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
        ):
            raise ValueError("invalid phase count")
        result[phase] = count
    return result


def _elapsed_ms(started: float) -> float:
    """perf_counter 起点至今的毫秒数（保留两位小数）。"""
    return round((perf_counter() - started) * 1000, 2)


def _error_fields(exc: Exception) -> dict[str, str | None]:
    """构造 error_type + 经脱敏的 error_message。"""
    return {
        "error_type": exc.__class__.__name__,
        "error_message": _safe_error_message(exc),
    }


def _safe_error_message(exc: Exception) -> str | None:
    """Public health never returns provider, path, address, SQL, or exception text."""
    del exc
    return None


def _iso(value: datetime | None) -> str | None:
    """datetime 转 ISO 字符串；naive 时假定 UTC。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()
