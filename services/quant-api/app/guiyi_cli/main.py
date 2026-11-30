"""归一量化统一 CLI 入口（``uv run guiyi``）。

子域：``data``（历史数据 audit/update/refresh）与 ``runtime``（健康、前台
Live、Alert 与显式 canary）、``reference``（计划、构建和续接）及
``home``（首页派生投影构建）。
默认 JSON 输出至 stdout；参数错误与异常经 output 模块脱敏后写 stderr。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime
from pathlib import Path
import sys
from typing import Any, TextIO

from app.db.session import SessionLocal
from app.alerts.composition import (
    acknowledge_alert_notification_failure,
    build_alert_runtime,
)
from app.alerts.notification import ALERT_AUDIENCES
from app.alerts.readiness import build_subing_readiness
from app.alerts.notification_composition import build_notification_sender_from_env
from app.alerts.subing_scope_activation import (
    SubingScopeActivationResult,
    activate_subing_ths_scope,
)
from app.guiyi_cli.data_commands import (
    build_request,
    compact_readiness_payload,
    contract_warmup_payload,
    run_data_command,
    run_metadata_repair,
)
from app.guiyi_cli.data_parser import (
    CliUsageError,
    JsonArgumentParser,
    add_data_commands,
)
from app.guiyi_cli.captured_recovery import run_captured_recovery, validate_captured_arguments
from app.guiyi_cli.output import (
    argument_error_payload,
    exception_error_payload,
    print_json,
)
from app.market_data.composition import (
    build_historical_data_manager,
    build_live_market_service,
)
from app.market_data.session_anchor_repair import SessionAnchorRepairService
from app.market_data.after_market import build_after_market_updater
from app.market_data.historical_data_manager import HistoricalDataManager
from app.market_data.operational_universe import load_operational_products
from app.services.runtime_health import build_runtime_health
from app.runtime_entry import run_after_market, run_alert, run_live

SessionFactory = Callable[[], AbstractContextManager[Any]]
ManagerFactory = Callable[[Any], HistoricalDataManager]
AfterMarketFactory = Callable[..., Any]
LiveServiceFactory = Callable[[Any], Any]
AlertRuntimeFactory = Callable[[], Any]
AlertCanarySenderFactory = Callable[[], Any]
AlertNotificationAcknowledger = Callable[[str], dict[str, object]]
SubingScopeActivator = Callable[..., SubingScopeActivationResult]
OperationalProductsLoader = Callable[[], tuple[str, ...]]
SessionAnchorRepairFactory = Callable[[Any], SessionAnchorRepairService]

def _execution_is_readonly(args: argparse.Namespace) -> bool:
    if args.domain == "home":
        return False
    if args.domain == "reference":
        return args.reference_command == "plan" or not bool(getattr(args, "apply", False))
    if args.domain == "runtime":
        if args.runtime_command in {"status", "subing-readiness"}:
            return True
        if args.runtime_command in {"subing-ths-scope", "recover-live-captured"}:
            return not args.apply
        return False
    if args.data_command == "after-market":
        return False
    return not bool(getattr(args, "apply", False))


def _parse_error_is_readonly(raw: Sequence[str]) -> bool:
    if len(raw) >= 2 and raw[0] == "reference":
        return raw[1] == "plan" or "--apply" not in raw[2:]
    if len(raw) >= 2 and raw[0] == "runtime":
        if raw[1] in {"subing-ths-scope", "recover-live-captured"}:
            return "--apply" not in raw[2:]
        if raw[1] in {
            "live",
            "alert",
            "alert-canary",
            "acknowledge-alert-notification",
        }:
            return False
    return True


def build_parser() -> argparse.ArgumentParser:
    """构建 guiyi 根解析器：data 与 runtime。"""
    parser = JsonArgumentParser(prog="guiyi")
    domains = parser.add_subparsers(dest="domain", required=True)
    data = domains.add_parser("data")
    commands = data.add_subparsers(dest="data_command", required=True)
    add_data_commands(commands)
    runtime = domains.add_parser("runtime")
    runtime_commands = runtime.add_subparsers(dest="runtime_command", required=True)
    runtime_commands.add_parser("status")
    readiness = runtime_commands.add_parser("subing-readiness", allow_abbrev=False)
    readiness.add_argument("--trading-day", type=date.fromisoformat, required=True)
    readiness.add_argument("--as-of", required=True)
    captured = runtime_commands.add_parser("recover-live-captured", allow_abbrev=False)
    captured.add_argument("--trading-day", type=date.fromisoformat, required=True)
    captured.add_argument("--symbol", required=True)
    captured.add_argument("--contract", required=True)
    captured.add_argument("--source", required=True)
    captured.add_argument("--source-sha256", required=True)
    captured.add_argument("--apply", action="store_true")
    captured.add_argument("--plan")
    captured.add_argument("--plan-sha256")
    runtime_commands.add_parser("live")
    runtime_commands.add_parser("alert")
    subing_scope = runtime_commands.add_parser(
        "subing-ths-scope",
        allow_abbrev=False,
    )
    subing_scope.add_argument("--apply", action="store_true")
    alert_canary = runtime_commands.add_parser("alert-canary")
    alert_canary.add_argument(
        "--audience",
        required=True,
        choices=sorted(ALERT_AUDIENCES),
    )
    acknowledge_notification = runtime_commands.add_parser(
        "acknowledge-alert-notification"
    )
    acknowledge_notification.add_argument("--failure-at", required=True)
    reference = domains.add_parser("reference")
    reference_commands = reference.add_subparsers(dest="reference_command", required=True)
    reference_plan = reference_commands.add_parser("plan", allow_abbrev=False)
    reference_plan.add_argument("--request", required=True)
    reference_plan.add_argument("--output", required=True)
    for command in ("build", "advance", "rebuild"):
        current = reference_commands.add_parser(command, allow_abbrev=False)
        current.add_argument("--plan", required=True)
        current.add_argument("--expected-plan-hash", required=True)
        current.add_argument("--apply", action="store_true")
    reference_resume = reference_commands.add_parser("resume", allow_abbrev=False)
    reference_resume.add_argument("--plan", required=True)
    reference_resume.add_argument("--resume-token", required=True)
    reference_resume.add_argument("--expected-plan-hash", required=True)
    reference_resume.add_argument("--apply", action="store_true")
    home = domains.add_parser('home', allow_abbrev=False)
    home_commands = home.add_subparsers(dest='home_command', required=True)
    projection = home_commands.add_parser('build', allow_abbrev=False)
    projection.add_argument('--products', help='Comma separated operational products; default all')
    projection.add_argument('--output', help='Explicit derived projection file for isolated preview')
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    session_factory: SessionFactory = SessionLocal,
    manager_factory: ManagerFactory = build_historical_data_manager,
    after_market_factory: AfterMarketFactory = build_after_market_updater,
    live_service_factory: LiveServiceFactory = build_live_market_service,
    alert_runtime_factory: AlertRuntimeFactory = build_alert_runtime,
    alert_canary_sender_factory: AlertCanarySenderFactory = (
        build_notification_sender_from_env
    ),
    alert_notification_acknowledger: AlertNotificationAcknowledger = (
        acknowledge_alert_notification_failure
    ),
    subing_scope_activator: SubingScopeActivator = activate_subing_ths_scope,
    operational_products_loader: OperationalProductsLoader = load_operational_products,
    session_anchor_repair_factory: SessionAnchorRepairFactory | None = None,
    runtime_health_builder=build_runtime_health,
    subing_readiness_builder=build_subing_readiness,
    newow_readiness_builder=None,
    captured_recovery_runner=run_captured_recovery,
    daily_recovery_runner=None,
    current_day_metadata_recovery_runner=None,
    compatible_recovery_proof_runner=None,
    reference_command_runner=None,
    stdout: TextIO = sys.stdout,
    stderr: TextIO = sys.stderr,
) -> int:
    """CLI 主流程：解析 → 执行 → JSON 输出；返回进程退出码（0 成功，2 参数，1 执行错误）。"""
    raw = list(argv) if argv is not None else sys.argv[1:]
    command = ".".join(raw[:2]) if raw else "guiyi"
    try:
        args = build_parser().parse_args(raw)
        if args.domain == "data" and args.data_command != "update-plus-bundle":
            build_request(args)
        elif args.domain == "runtime" and args.runtime_command == "recover-live-captured":
            validate_captured_arguments(args)
        elif args.domain == "runtime" and args.runtime_command == "subing-readiness":
            args.as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
            if args.as_of.tzinfo is None or args.as_of.utcoffset() is None or args.as_of > datetime.now(UTC):
                raise ValueError("CLI_ARGUMENT_INVALID")
    except (CliUsageError, ValueError):
        # 参数/用法错误：固定 CLI_ARGUMENT_INVALID，不写 stack trace
        payload = argument_error_payload(command)
        payload["readonly"] = _parse_error_is_readonly(raw)
        print_json(payload, stderr)
        return 2

    try:
        if args.domain == 'home':
            from app.market_data.newow.home_recovery import run_home_build
            result = run_home_build(output_path=args.output, products=args.products.split(',') if args.products else None)
            counts = {state: sum(item['projection_status'] == state for item in result['items']) for state in ('ready', 'stale', 'failed', 'missing', 'updating')}
            selected = set(args.products.split(',')) if args.products else {item['product'] for item in result['items']}
            selected_ready = sum(item['projection_status'] == 'ready' for item in result['items'] if item['product'] in selected)
            payload = {'command': 'home.build', 'status': 'passed' if selected_ready == len(selected) and result['overview_status'] == 'ready' else 'partial', 'overview_status': result['overview_status'], 'counts': counts, 'selected_count': len(selected), 'readonly': result.get('build_request', {}).get('readonly', False)}
        elif args.domain == "reference":
            if reference_command_runner is None:
                from app.guiyi_cli.reference_commands import run_reference_command

                reference_command_runner = run_reference_command
            payload = reference_command_runner(args)
        elif args.domain == "data":
            if args.data_command == "update-plus-bundle":
                from app.backtest_center.plus_bundle_daily import run_daily_bundle

                payload = run_daily_bundle(
                    args.trading_day, session_factory=session_factory, manager_factory=manager_factory, apply=args.apply,
                )
            elif args.data_command == "daily-recovery":
                if daily_recovery_runner is None:
                    from app.guiyi_cli.daily_recovery import run_daily_recovery

                    daily_recovery_runner = run_daily_recovery
                payload = daily_recovery_runner(args, progress_stream=stderr)
            elif args.data_command == "current-day-metadata-recovery":
                if current_day_metadata_recovery_runner is None:
                    from app.guiyi_cli.current_day_metadata_recovery import (
                        run_current_day_metadata_recovery,
                    )

                    current_day_metadata_recovery_runner = (
                        run_current_day_metadata_recovery
                    )
                payload = current_day_metadata_recovery_runner(args)
            elif args.data_command == "compatible-recovery-proof":
                if compatible_recovery_proof_runner is None:
                    from app.guiyi_cli.compatible_recovery import (
                        run_compatible_recovery_proof,
                    )

                    compatible_recovery_proof_runner = run_compatible_recovery_proof
                payload = compatible_recovery_proof_runner(args)
            else:
                payload = _run_data(
                    args,
                    session_factory,
                    manager_factory,
                    after_market_factory,
                    stderr,
                    session_anchor_repair_factory,
                    newow_readiness_builder,
                )
        elif args.runtime_command == "recover-live-captured":
            payload = captured_recovery_runner(args, session_factory=session_factory)
        elif args.runtime_command == "subing-readiness":
            with session_factory() as session:
                payload = subing_readiness_builder(session, trading_day=args.trading_day, as_of=args.as_of)
        elif args.runtime_command == "status":
            # runtime status：只读聚合健康，与 HTTP /api/runtime/health 同源
            with session_factory() as session:
                health = runtime_health_builder(session)
                payload = {
                    "schema_version": 1,
                    "command": "runtime.status",
                    "status": health.get("status", "failed"),
                    "readonly": True,
                    "runtime": health,
                }
        elif args.runtime_command == "live":
            payload = run_live(
                session_factory=session_factory,
                live_service_factory=live_service_factory,
            )
        elif args.runtime_command == "alert":
            payload = run_alert(alert_runtime_factory=alert_runtime_factory)
        elif args.runtime_command == "subing-ths-scope":
            operational_products = operational_products_loader()
            with session_factory() as session:
                result = subing_scope_activator(
                    session,
                    operational_products=operational_products,
                    apply=args.apply,
                )
            payload = _subing_scope_payload(result)
        elif args.runtime_command == "alert-canary":
            acceptance = alert_canary_sender_factory().send_canary(args.audience)
            reference = acceptance.reference
            payload = {
                "schema_version": 1,
                "command": "runtime.alert-canary",
                "status": "accepted",
                "audience": args.audience,
                "provider_accepted": True,
                "provider_reference_suffix": (
                    reference[-6:] if isinstance(reference, str) else None
                ),
                "delivery_confirmed": False,
            }
        elif args.runtime_command == "acknowledge-alert-notification":
            acknowledged = alert_notification_acknowledger(args.failure_at)
            payload = {
                "schema_version": 1,
                "command": "runtime.acknowledge-alert-notification",
                "status": "acknowledged",
                "readonly": False,
                "last_notification_failure_at": acknowledged[
                    "last_notification_failure_at"
                ],
                "notification_acknowledged_at": acknowledged[
                    "notification_acknowledged_at"
                ],
                "notification_error_type": acknowledged[
                    "notification_error_type"
                ],
                "event_replayed": False,
                "notification_sent": False,
            }
        else:
            raise RuntimeError("CLI_RUNTIME_COMMAND_INVALID")
    except Exception as exc:  # noqa: BLE001 - safe CLI boundary
        # 执行期异常：error code 仅暴露公开码或 CLI_INTERNAL_ERROR
        print_json(
            exception_error_payload(
                command=command,
                exc=exc,
                readonly=_execution_is_readonly(args),
            ),
            stderr,
        )
        return 1
    print_json(payload, stdout)
    return (
        0
        if (
            payload.get("status")
            in {
                "passed",
                "planned",
                "prepared",
                "published",
                "noop",
                "ok",
                "ready",
                "skipped",
                "skipped_busy",
                "accepted",
                "acknowledged",
                "audited",
                "closed_interrupted",
                "captured",
                "applied",
                "completed",
                "dry_run",
            }
        )
        else 1
    )


def _run_data(
    args: argparse.Namespace,
    session_factory: SessionFactory,
    manager_factory: ManagerFactory,
    after_market_factory: AfterMarketFactory,
    stderr: TextIO,
    session_anchor_repair_factory: SessionAnchorRepairFactory | None = None,
    newow_readiness_builder=None,
) -> dict[str, object]:
    """在 DB 会话内执行 data 子命令并返回 as_payload 字典。"""
    if args.data_command == "au-calendar-correction":
        from app.market_data.au_calendar_correction import run_correction

        return run_correction(args, session_factory)
    if args.data_command == "metadata-repair":
        return run_metadata_repair(args, session_factory)
    if args.data_command == "newow-readiness":
        from app.db.readonly import readonly_transaction
        from app.market_data.newow.readiness_composition import build_newow_readiness

        request = build_request(args)
        with session_factory() as session:
            with readonly_transaction(session, timeout_seconds=request.timeout_seconds):
                report = (newow_readiness_builder or build_newow_readiness)(
                    session, request=request
                )
                return (
                    compact_readiness_payload(report)
                    if args.compact
                    else report
                )
    if args.data_command == "after-market":
        return run_after_market(
            session_factory=session_factory,
            manager_factory=manager_factory,
            after_market_factory=after_market_factory,
            failure_notification=False,
        )
    if args.data_command == "weekly-audit":
        from app.runtime_entry import run_weekly_audit_service
        return run_weekly_audit_service(session_factory=session_factory, manager_factory=manager_factory)
    if args.data_command == "close-interrupted-after-market":
        from app.guiyi_cli.after_market_closeout import run_closeout_command
        return run_closeout_command(args, session_factory=session_factory, manager_factory=manager_factory)
    if args.data_command == "session-anchor-repair":
        with session_factory() as session:
            factory = session_anchor_repair_factory
            if factory is None:
                from app.market_data.composition import build_session_anchor_repair_service

                factory = build_session_anchor_repair_service
            repair = factory(session)
            if args.phase == "plan":
                return repair.plan().as_payload()
            elif args.phase == "prepare":
                return repair.prepare(
                    shadow_root=Path(args.shadow_root),
                    manifest_path=Path(args.manifest),
                    apply=True,
                ).as_payload()
            return repair.publish(
                shadow_root=Path(args.shadow_root),
                manifest_path=Path(args.manifest),
                apply=True,
            ).as_payload()
    with session_factory() as session:
        manager = manager_factory(session)
        if args.data_command == "audit":
            from app.db.readonly import readonly_transaction
            lease = manager.catalog.acquire_maintenance_lock()
            if lease is None:
                return {"schema_version": 1, "action": "audit", "status": "skipped_busy", "readonly": True}
            try:
                with readonly_transaction(session):
                    return run_data_command(args, manager, progress_stream=stderr).as_payload()
            finally:
                lease.release()
        result = run_data_command(args, manager, progress_stream=stderr)
        if args.data_command == "contract-session-repair":
            return result
        if args.data_command == "contract-warmup":
            return contract_warmup_payload(result)
        return result.as_payload()


def _subing_scope_payload(
    result: SubingScopeActivationResult,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "command": "runtime.subing-ths-scope",
        "status": result.status,
        "readonly": result.readonly,
        "rule_code": result.rule_code,
        "symbol_count": result.symbol_count,
        "scope_sha256": result.scope_sha256,
        "enabled": result.enabled,
    }


def entrypoint() -> None:
    """setuptools/console_scripts 入口：将 main 退出码转为 SystemExit。"""
    raise SystemExit(main())


if __name__ == "__main__":
    entrypoint()
