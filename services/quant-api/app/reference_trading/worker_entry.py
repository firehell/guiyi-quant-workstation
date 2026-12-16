"""Run the four Newow indicator archives under the existing supervised identity."""

import os
import signal

from app.core.env import PROJECT_ROOT


ACTIVATION_MARKER = PROJECT_ROOT / ".run" / "reference-worker-enabled"


def require_worker_enabled() -> None:
    try:
        enabled = ACTIVATION_MARKER.read_text(encoding="utf-8") == "enabled\n"
    except (OSError, UnicodeDecodeError):
        enabled = False
    if not enabled:
        raise RuntimeError("REFERENCE_WORKER_NOT_ENABLED")


def main() -> int:
    from app.runtime_logging import install_runtime_diagnostics
    install_runtime_diagnostics("reference-worker")
    stopped = False

    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    from app.market_data.market_foundation_scope import formal_minute_requested
    from app.market_data.newow.market_reference_after_close import serve_formal_receipts
    from app.runtime_bindings import resolve_service_binding
    from app.runtime_handover import run_supervised

    if not formal_minute_requested():
        raise SystemExit("REFERENCE_STRATEGY_RETIRED")
    if resolve_service_binding("reference-worker") is None or os.getenv("GUIYI_RUNTIME_LEGACY_MODE") == "1":
        raise SystemExit("MARKET_MINUTE_SUPERVISOR_REQUIRED")
    require_worker_enabled()

    def run(ownership):
        serve_formal_receipts(ownership, stop_requested=lambda: stopped)

    run_supervised("reference-worker", run, stop_requested=lambda: stopped)
    return 0


def warmup_reference_worker(*, allow_classified_weekly_unavailable=False):
    """Check receipt authority only. Never resume historical strategy execution."""
    from app.market_data.market_foundation_scope import formal_minute_requested
    from app.market_data.newow.market_reference_after_close import warmup_formal_receipts

    if not formal_minute_requested():
        raise RuntimeError("REFERENCE_STRATEGY_RETIRED")
    return warmup_formal_receipts()


if __name__ == "__main__":
    raise SystemExit(main())
