"""Runtime 运维健康检查响应模型（Pydantic）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RuntimeServiceIdentity(BaseModel):
    status: Literal["matched", "mismatch", "unknown", "disabled"]
    runtime_root: str | None = None
    runtime_commit: str | None = None
    runtime_tag: str | None = None
    runtime_generation: int | None = None
    loaded_pid: int | None = None
    process_state: Literal["running", "idle", "unloaded"] | None = None
    error_type: str | None = None


class RuntimeDeploymentIdentity(BaseModel):
    status: Literal["matched", "mismatch", "unknown"]
    services: dict[str, RuntimeServiceIdentity]


class RuntimeComponentHealth(BaseModel):
    """通用组件健康（DB、Redis 等单点探测）。"""

    status: str
    latency_ms: float | None = None
    error_type: str | None = None
    error_message: str | None = None


class RuntimeServiceHealthSummary(BaseModel):
    status: str
    last_heartbeat_at: str | None = None
    error_type: str | None = None


class RuntimeReferenceWorkerHealth(RuntimeServiceHealthSummary):
    receipt_stage: Literal["waiting_archive", "calculating", "current", "pending", "unavailable"] | None = Field(
        default=None, exclude_if=lambda stage: stage is None,
    )


class RuntimeLiveMarketHealth(BaseModel):
    """Live V1 的短 TTL Redis heartbeat 快照。"""

    status: str
    configured_enabled: bool = False
    operational_count: int = 0
    subscribed_count: int = 0
    last_heartbeat_at: str | None = None
    last_bar_at: str | None = None
    phase_counts: dict[str, int] = Field(default_factory=dict)
    coverage_state: str = "unverified"
    coverage: dict[str, dict[str, object]] = Field(default_factory=dict)
    error_type: str | None = None
    error_message: str | None = None


class RuntimeAfterMarketFailureNotification(BaseModel):
    """Owner PushPlus 的一次 provider acceptance 尝试，不代表送达。"""

    attempted_at: str
    state: Literal["provider_accepted", "failed"]
    error_type: str | None = None


class RuntimeAfterMarketRun(BaseModel):
    """盘后一次运行的公开摘要。"""

    trading_day: str
    status: str
    attempts: int | None
    started_at: str
    finished_at: str
    products: list[str] = Field(default_factory=list)
    error_code: str | None = None
    failure_context: dict[str, str] | None = None
    failure_notification: RuntimeAfterMarketFailureNotification | None = None


class RuntimeAfterMarketCurrentRun(BaseModel):
    """当前盘后自然运行的 crash-visible 摘要。"""

    scheduled_date: str
    started_at: str
    products: list[str] = Field(default_factory=list)
    attempt: int | None = None
    stage: str | None = None
    updated_at: str | None = None
    stage_started_at: str | None = None
    elapsed_seconds: float | None = None
    current_symbol: str | None = None
    current_partition: dict[str, object] | None = None
    counters: dict[str, dict[str, int]] | None = None
    stage_durations: dict[str, float] | None = None
    retry_at: str | None = None


class RuntimeWeeklyAuditHealth(BaseModel):
    """Optional full-history observation; independent of operational service health."""

    status: Literal["disabled", "not_run", "missed", "running", "passed", "findings", "failed", "skipped_busy", "stuck", "stale", "invalid", "unknown"]
    configured_enabled: bool = False
    error_type: str | None = None
    scheduled_for: str | None = None
    readonly: bool = True
    scope: Literal["operational_full_history"] = "operational_full_history"
    through: str | None = None
    finding_count: int | None = None
    started_at: str | None = None
    updated_at: str | None = None
    finished_at: str | None = None
    completed: int | None = None
    total: int | None = None
    current_symbol: str | None = None

    findings_complete: bool | None = None
    partial_finding_count: int | None = None
    failed_symbol: str | None = None
    error_stage: Literal["maintenance_lock", "audit", "result_validation"] | None = None


class RuntimeAfterMarketInterruption(BaseModel):
    """Administrative closeout evidence at the recorded observation time only."""

    trading_day: str
    started_at: str
    closed_at: str
    snapshot_checked_at: str
    snapshot_classification: Literal["not_verified_missing", "verified_match"]
    reconciliation_verified: bool


class RuntimeNewowWarmupProposal(BaseModel):
    product: str
    contract: str
    frequency: Literal["1d", "1w"]
    through: str
    status: Literal["PROPOSED", "REVIEW_REQUIRED"]
    expected_bar_count: int | None = None
    provider_request_count: int | None = None
    plan_sha256: str | None = None


class RuntimeNewowConsumerCheck(BaseModel):
    status: Literal["not_verified", "audited", "incomplete", "input_changed"]
    frequency: Literal["1d", "1w"] | None = None
    trading_day: str
    checked_at: str
    case_count: int | None = None
    main_ready_count: int | None = None
    reference_ready_count: int | None = None
    auxiliary_ready_count: int | None = None
    budget_exhausted: bool | None = None
    failures: list[dict[str, str]] = Field(default_factory=list)
    warmup_proposals: list[RuntimeNewowWarmupProposal] = Field(default_factory=list)
    product_cutoffs: list[dict[str, str]] = Field(default_factory=list)
    unverified_products: list[str] = Field(default_factory=list)
    input_revision: str | None = None
    code_commit: str | None = None
    run_started_at: str | None = None


class RuntimeRetainedAfterMarketSuccess(BaseModel):
    trading_day: str
    source_commit: str
    source_status_sha256: str
    source_run_started_at: str
    source_run_finished_at: str
    source_run_status: str
    retained_at: str
    error_code: str | None = Field(default=None, exclude_if=lambda value: value is None)


class RuntimeAfterMarketHealth(BaseModel):
    """由本地公开状态文件派生的盘后维护摘要。"""

    status: str
    configured_enabled: bool = False
    run_state: str = "disabled"
    expected_trading_day: str | None = None
    current_run: RuntimeAfterMarketCurrentRun | None = None
    last_run: RuntimeAfterMarketRun | None = None
    retained_success: RuntimeRetainedAfterMarketSuccess | None = Field(default=None, exclude_if=lambda value: value is None)
    retained_failure: RuntimeRetainedAfterMarketSuccess | None = Field(default=None, exclude_if=lambda value: value is None)
    last_interruption: RuntimeAfterMarketInterruption | None = Field(default=None, exclude_if=lambda value: value is None)
    last_successful_trading_day: str | None = None
    last_failure: dict[str, str] | None = None
    consumer_checks: dict[str, RuntimeNewowConsumerCheck] = Field(
        default_factory=dict, exclude_if=lambda value: not value,
    )
    error_type: str | None = None
    error_message: str | None = None


class RuntimeAlertNotificationHealth(BaseModel):
    """Secret-safe structural notification audience readiness."""

    transport: str
    configured: bool = False
    audience_count: int = 0
    would_send: bool = False


class RuntimeAlertRuleStatus(BaseModel):
    """One fixed observation Rule's bounded, secret-safe v6 evaluation evidence."""

    last_evaluated_bar_at: str | None = None
    last_event_at: str | None = None
    last_failure_at: str | None = None
    error_type: Literal[
        "evaluation_input_invalid",
        "evaluation_warming_up",
        "evaluation_failed",
    ] | None = None


class RuntimeAlertHealth(BaseModel):
    """Alert activation、notification transport 与短 TTL heartbeat 摘要。"""

    status: str
    configured_enabled: bool = False
    notification: RuntimeAlertNotificationHealth
    last_heartbeat_at: str | None = None
    enabled_rule_count: int = 0
    scope_product_count: int = 0
    processing_state: str = "unobserved"
    notification_state: str = "unobserved"
    last_processed_bar_at: str | None = None
    last_processing_success_at: str | None = None
    last_processing_failure_at: str | None = None
    processing_error_type: str | None = None
    last_event_at: str | None = None
    last_transport_attempt_at: str | None = None
    last_provider_accepted_at: str | None = None
    last_notification_failure_at: str | None = None
    notification_acknowledged_at: str | None = None
    notification_error_type: str | None = None
    consecutive_notification_failures: int = 0
    rule_status: dict[str, RuntimeAlertRuleStatus] = Field(default_factory=dict)
    coverage_state: str = "unverified"
    coverage: dict[str, dict[str, object]] = Field(default_factory=dict)
    error_type: str | None = None


class RuntimeHealthComponents(BaseModel):
    """各子组件健康快照的容器。"""

    db: RuntimeComponentHealth
    redis: RuntimeComponentHealth
    live_market: RuntimeLiveMarketHealth
    after_market: RuntimeAfterMarketHealth
    weekly_audit: RuntimeWeeklyAuditHealth | None = None
    alert: RuntimeAlertHealth
    reference_worker: RuntimeReferenceWorkerHealth | None = None
    late_provider_recovery: RuntimeServiceHealthSummary | None = None
    market_feed: RuntimeServiceHealthSummary | None = None


class RuntimeHealthOut(BaseModel):
    """``/api/runtime/health`` 顶层响应；顶层 readonly 标志声明无写操作授权。"""

    status: str
    generated_at: str
    readonly: bool = True
    would_start_services: bool = False
    would_enqueue_jobs: bool = False
    would_send_notifications: bool = False
    runtime_identity: RuntimeDeploymentIdentity | None = None
    components: RuntimeHealthComponents
