"""Select today's admitted physical contracts from the formal Market archive."""

from datetime import date, datetime
import os
from pathlib import Path

from app.core.env import PROJECT_ROOT
from app.db.readonly import readonly_transaction
from app.market_data.after_market import _evidence_hash, _formal_rank1
from app.market_data.aggregation import expected_intraday_ends
from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind
from app.market_data.market_archive import formal_archive_root, retained_cleanup_receipt
from app.market_data.operational_universe import load_operational_products
from app.market_data.session_clock import SHANGHAI

from .contracts import eligibility
from .errors import BacktestError
from .plus_bundle_update import update_bundle, update_failure
from .worker import Settings


def _targets(manager, archive_root: Path, day: date, now: datetime) -> dict[str, tuple[datetime, ...]]:
    operational = load_operational_products()
    products = tuple(sorted({
        item["product"] for item in eligibility() if item["daily_bundle_update"] and item["status"] in {"TRIAL", "QUALIFIED"}
    }))
    if not products or not set(products) <= set(operational):
        raise BacktestError("PLUS_BUNDLE_SCOPE_UNAVAILABLE")
    rank1 = _formal_rank1(manager, operational, day)
    if rank1 is None:
        raise BacktestError("PLUS_BUNDLE_RANK1_UNAVAILABLE")
    if retained_cleanup_receipt(
        archive_root, day=day, products=operational, now=now, formal_rank1_sha256=_evidence_hash(rank1),
    ) is None:
        raise BacktestError("PLUS_BUNDLE_ARCHIVE_UNAVAILABLE")
    targets = {}
    for product in products:
        contract = rank1[product]
        key = DatasetKey(DatasetKind.CONTRACT, product, contract, BarFrequency.M1)
        sessions = manager.coverage.contract_session_windows(key, day)
        ends = tuple(end.astimezone(SHANGHAI) for end in expected_intraday_ends(sessions, BarFrequency.M1))
        if not ends or ends[-1] > now:
            raise BacktestError("PLUS_BUNDLE_SESSION_UNAVAILABLE")
        targets[contract] = ends
    return targets



def _prove_api_store(api) -> Path:
    """Bind to the default store used by the V2 Tick cohort."""
    from app.private_settings import literal_settings, read_private_settings_content
    from app.runtime_handover import runtime_directory
    from app.runtime_identity import launchd_environments, read_command, read_launchd_service, verify_loaded_service

    root, home, directory = Path(api.root), Path.home(), runtime_directory()
    code = "PLUS_BUNDLE_STORE_UNPROVEN"
    try:
        output = read_launchd_service(api.label, root=root)
        if output is None:
            raise BacktestError(code)
        verify_loaded_service(output, root=root, commit=api.commit, working_directory=home)
        environments = launchd_environments(output)
        declared = {env["GUIYI_RUNTIME_ENV"] for env in environments if "GUIYI_RUNTIME_ENV" in env}
        if declared != {str(directory / "market-tick.env")}:
            raise BacktestError(code)
        if not any(env.get("GUIYI_RUNTIME_TAG") == api.tag
                   and env.get("GUIYI_RUNTIME_GENERATION") == str(api.generation) for env in environments):
            raise BacktestError(code)
        paths = (directory / "market-tick.env", root / ".env")
        contents = (read_private_settings_content(path) for path in paths if os.path.lexists(path))
        settings = tuple(literal_settings(raw) for raw in contents)
        if (not settings or any(
                env.get("HOME", str(home)) != str(home)
                or env.get("GUIYI_RUNTIME_DIR", str(directory)) != str(directory)
                or "GUIYI_BACKTEST_STORE" in env for env in (*settings, *environments))
                or read_command(["/bin/launchctl", "getenv", "GUIYI_BACKTEST_STORE"], root=root)):
            raise BacktestError(code)
    except (OSError, RuntimeError, ValueError):
        raise BacktestError(code) from None
    return (home / ".local/state/guiyi/backtest-center/research.sqlite3").resolve()


def _profile(*, apply: bool) -> tuple[Settings, str]:
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_bindings import resolve_service_binding
    from app.runtime_handover import runtime_directory

    path = runtime_directory() / PROFILE
    if not os.path.lexists(path):
        raise BacktestError("PLUS_BUNDLE_NOT_CONFIGURED")
    values, signature = profile(path)
    if not PLUS <= values.keys():
        raise BacktestError("PLUS_BUNDLE_NOT_CONFIGURED")
    settings = Settings.local()
    store = settings.path
    if apply:
        api = resolve_service_binding("api")
        if api is None or not api.enabled:
            raise BacktestError("PLUS_BUNDLE_API_OWNER_UNPROVEN")
        installed = Path(api.root) / "services/quant-api/app"
        local = Path(__file__).resolve().parents[1]
        # The existing API and worker must participate before a writer can be enabled.
        if not all((installed / name).is_file() and (installed / name).read_bytes() == (local / name).read_bytes()
                   for name in ("api/backtest_center.py", "backtest_center/plus_bundle_access.py",
                                "backtest_center/worker.py", "backtest_center/store.py")):
            raise BacktestError("PLUS_BUNDLE_API_LOCK_UNAVAILABLE")
        store = _prove_api_store(api)
        if settings.path.resolve() != store:
            raise BacktestError("PLUS_BUNDLE_STORE_UNPROVEN")
    return Settings(
        Path(store), Path(values["GUIYI_BACKTEST_PLUS_PYTHON"]), Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]),
    ), signature


def run_daily_bundle(day: date, *, session_factory, manager_factory, apply: bool) -> dict:
    from app.api.workstation_settings import PROFILE, profile
    from app.market_data.market_foundation_scope import require_formal_tick_binding
    from app.redis_connections import get_redis_connection
    from app.runtime_bindings import resolve_service_binding
    from app.runtime_handover import runtime_directory

    now = datetime.now(SHANGHAI)
    payload = {"schema_version": 1, "command": "data.update-plus-bundle",
               "trading_day": day.isoformat(), "readonly": not apply}
    if day > now.date():
        return {**payload, "status": "failed", "error_code": "PLUS_BUNDLE_TARGET_IN_FUTURE"}
    try:
        archive_root = formal_archive_root()
        owner = resolve_service_binding("after-market")
        if owner is None or (apply and Path(owner.root) != PROJECT_ROOT):
            raise BacktestError("PLUS_BUNDLE_ARCHIVE_OWNER_UNPROVEN")
        settings, signature = _profile(apply=apply)

        def read_targets():
            with session_factory() as session, readonly_transaction(session, timeout_seconds=10):
                manager = manager_factory(session)
                require_formal_tick_binding(
                    get_redis_connection(), session.get_bind().url, manager.catalog.canonical_root,
                )
                return _targets(manager, archive_root, day, datetime.now(SHANGHAI))

        targets = read_targets()
        payload["contracts"] = sorted(targets)
        if not apply:
            return {**payload, "status": "planned",
                    "minute_counts": {contract: len(ends) for contract, ends in targets.items()}}

        values, current_signature = profile(runtime_directory() / PROFILE)
        if signature != current_signature:
            raise BacktestError("PLUS_BUNDLE_CONFIGURATION_CHANGED")

        def recheck_targets():
            if (resolve_service_binding("after-market") != owner or formal_archive_root() != archive_root
                    or _profile(apply=True) != (settings, signature)
                    or read_targets() != targets):
                raise BacktestError("PLUS_BUNDLE_TARGETS_CHANGED")

        result = update_bundle(
            settings, day, targets, license_value=values["RQSDK_LICENSE"], recheck_targets=recheck_targets,
        )
        return {**payload, "status": "passed", **result}
    except Exception as exc:  # isolated from the Market archive result
        return {**payload, "status": "failed", "error_code": update_failure(exc)}
