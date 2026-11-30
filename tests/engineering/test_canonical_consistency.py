"""Small executable contracts shared across the active repository surface."""

from __future__ import annotations

import ast
import importlib
import json
import re
import subprocess
import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]

PUBLIC_WEB_ROUTES = {"/market", "/market/chart"}
PUBLIC_OVERLAYS = {"none", "htdy"}
MARKET_TABLES = {
    "exchanges",
    "instruments",
    "contracts",
    "trading_calendars",
    "trading_sessions",
    "main_contract_map",
    "market_datasets",
    "market_partitions",
}
RETIRED_ENTRYPOINTS = (
    "services/quant-api/app/api/dashboard.py",
    "services/quant-api/app/api/signals.py",
    "services/quant-api/app/api/reviews.py",
    "services/quant-api/app/api/strategies.py",
    "services/quant-api/app/api/watchlists.py",
    "services/quant-api/app/api/futures_research.py",
    "services/quant-api/app/api/data_center.py",
    "services/quant-api/app/repositories/data_center.py",
    "services/quant-api/app/models/signal.py",
    "services/quant-api/app/models/review.py",
    "services/quant-api/app/models/watchlist.py",
    "services/quant-api/app/signal",
    "services/quant-api/app/review",
    "services/quant-api/app/strategy",
    "services/quant-api/app/backtest",
    "services/quant-api/app/execution_review",
    "services/quant-api/app/api/execution_review.py",
    "services/quant-api/app/schemas/execution_review.py",
    "apps/quant-web/src/pages/backtests",
    "apps/quant-web/src/pages/trade-records",
    "openspec/specs/rqalpha-research-backtest-workbench",
    "docs/EXECUTION_REVIEW.md",
    "services/quant-api/app/worker.py",
    "services/quant-api/app/queue.py",
    "services/quant-api/app/market_data/market_trend_focus.py",
    "services/quant-api/app/market_data/market_radar.py",
    "services/quant-api/app/research/main_force_mirror_v2_service.py",
    "services/quant-api/app/research",
    "services/quant-api/app/alerts/subing_strategy_runtime.py",
    "services/quant-api/app/alerts/strategy_payload.py",
    "services/quant-api/app/market_data/subing_strategy",
    "services/quant-api/app/market_data/subing_watch",
    "services/quant-api/app/guiyi_cli/research_parser.py",
    "services/quant-api/app/guiyi_cli/research_commands.py",
    "apps/quant-web/src/components/market/SubingPanel.vue",
    "apps/quant-web/src/composables/useSubingWorkbench.ts",
    "apps/quant-web/src/utils/subingDailyWatch.ts",
    "reports/research/candidate_dossier",
    "reports/research/candidate_relationships",
    "apps/quant-web/package-lock.json",
)
RETIRED_HTTP_404_PATHS = (
    "/api/dashboard/summary",
    "/api/signals/latest",
    "/api/signals/events",
    "/api/v1/strategies/registry",
    "/api/reviews",
    "/api/watchlists",
    "/api/v1/market/research/panels",
    "/api/v1/data/summary",
    "/api/v1/data/profiles",
    "/api/v1/data/coverage",
    "/api/v1/market/bars/canonical",
    "/api/v1/market/coverage/canonical",
    "/api/v1/market/research/main-force-mirror",
    "/api/v1/market/research/radar",
    "/api/v1/market/research/subing/history",
    "/api/v1/market/research/subing",
    "/api/v1/market/research/subing-daily-watch/current",
    "/api/v1/market/research/subing-strategy/historical",
    "/api/v1/market/research/subing-strategy/current",
    "/api/v1/market/research/subing-strategy/performance",
    "/api/alerts/strategy-actions/current",
    "/api/v1/research/newow-futures/runs",
    "/api/v1/research/new-subing/profiles",
    "/api/v1/research/subing-decision/runs",
    "/api/v1/market/newow/trend-detail",
    "/api/alerts/rules/htdy_original_15m/scope/jm/60m",
    "/api/v1/backtests/health",
    "/api/execution-review/items",
    "/api/symbols",
)
ACTIVE_PUBLIC_SOURCES = (
    "services/quant-api/app/market_data/market_data_service.py",
    "apps/quant-web/src/api/market.ts",
    "apps/quant-web/src/pages/market/index.vue",
)
RETIRED_SOURCE_NAMES = {
    "apps/quant-web/src/pages/market/index.vue": (
        "MarketAttentionList",
        "MarketFocusList",
        "radar.attention",
    ),
    "apps/quant-web/src/types/market.ts": (
        "attention_count",
        "SubingHistoricalSignal",
    ),
    "apps/quant-web/src/api/market.ts": (
        "getSubingHistoricalSignals",
        "/subing/history",
    ),
    "apps/quant-web/src/pages/market/chart.vue": (
        "useMainForceMirrorV2",
        "main_force_mirror_v2",
    ),
    "apps/quant-web/src/components/kline/KlineHoverLegend.vue": (
        "mainForceMirror",
    ),
    "apps/quant-web/src/utils/klineViewModel.ts": ("mainForceMirror",),
    "apps/quant-web/src/components/common/UiIcon.vue": (
        "name === 'dashboard'",
        "name === 'signal'",
        "name === 'strategy'",
        "name === 'data'",
        "name === 'runtime'",
        "name === 'arrow-up'",
        "name === 'arrow-down'",
    ),
}
RETIRED_MODULE_ATTRIBUTES = {
    "app.market_data.composition": (
        "build_main_force_mirror_v2_service",
        "build_member_rank_snapshot_builder",
        "build_subing_read_service",
        "build_subing_strategy_service",
    ),
}
ALERT_RULE_CODES = frozenset({"htdy_original_15m", "subing_ths_alert_15m_v1"})
SUBING_THS_FORMULA_VERSION = "subing_ths_15m_v3"
ACTIVE_MARKET_ROUTE_OWNERS = {
    ("GET", "/api/v1/market/indicators/dynamic-range", "app.api.market:dynamic_range_indicator"),
    ("GET", "/api/v1/market/newow/home-projection", "app.api.market_newow:newow_home_projection"),
    ("GET", "/api/v1/market/newow/experiments", "app.api.market_newow:newow_experiments"),
    (
        "WEBSOCKET",
        "/api/v1/market/research/home-live/ws",
        "app.api.market_live:market_home_live_websocket",
    ),
    ("GET", "/api/v1/market/{symbol}/subing/reference", "app.api.market_subing_reference:subing_reference"),
    ("GET", "/api/v1/market/{symbol}/htdy/reference", "app.api.market_subing_reference:htdy_historical_reference"),
    ("GET", "/api/v1/market/{symbol}/htdy/snapshot", "app.api.market_subing_reference:htdy_frozen_snapshot"),
    ("GET", "/api/v1/market/{symbol}/reference-signals", "app.api.market_subing_reference:historical_reference_signals"),
    ("GET", "/api/v1/market/bars/page", "app.api.market:canonical_market_bars_page"),
    ("GET", "/api/v1/market/minute-session", "app.api.market:market_minute_session"),
    ("GET", "/api/v1/market/chart-progress", "app.api.market_live:market_chart_progress"),
    ("GET", "/api/v1/market/indicators/chart-window", "app.api.market:market_chart_window_studies"),
    ("GET", "/api/v1/market/indicators/chart-tail", "app.api.market:market_chart_tail_studies"),
    ("GET", "/api/v1/market/newow/historical-chart", "app.api.market_newow:workstation_historical_chart"),
    ("GET", "/api/v1/market/dominants", "app.api.market:market_dominants"),
    ("GET", "/api/v1/market/product-directory", "app.api.market:market_product_directory"),
    (
        "GET",
        "/api/v1/market/newow/product-capabilities",
        "app.api.market_newow:newow_product_capabilities",
    ),
    (
        "GET",
        "/api/v1/market/newow/strategy-detail",
        "app.api.market_newow:newow_strategy_detail",
    ),
    ("GET", "/api/v1/market/newow/ai-analysis", "app.api.market_newow:newow_ai_analysis"),
    ("GET", "/api/v1/market/newow/daily-snapshot", "app.api.market_newow:newow_daily_snapshot"),
    ("GET", "/api/v1/market/newow/weekly-snapshot", "app.api.market_newow:newow_weekly_snapshot"),
    (
        "GET",
        "/api/v1/market/newow/historical-snapshot",
        "app.api.market_newow:newow_historical_snapshot",
    ),
    (
        "GET",
        "/api/v1/market/research/home-overview",
        "app.api.market:market_home_overview",
    ),
    (
        "GET",
        "/api/v1/market/research/product",
        "app.api.market:product_research",
    ),
    ("GET", "/api/v1/market/state", "app.api.market_live:market_state"),
    ("WEBSOCKET", "/api/v1/market/ws", "app.api.market_live:market_websocket"),
}
BACKEND_ALERT_RULE_LITERAL_EXPECTED = {
    "htdy_original_15m": {
        "services/quant-api/app/alerts/registry.py": 2,
        "services/quant-api/app/schemas/alerts.py": 1,
    },
    "subing_ths_alert_15m_v1": {
        "services/quant-api/app/alerts/registry.py": 2,
        "services/quant-api/app/schemas/alerts.py": 1,
    },
}

ALERT_CANONICAL_REQUIREMENTS = (
    "subing_ths_alert_15m_v1",
    SUBING_THS_FORMULA_VERSION,
    "EMA(CLOSE, 21)",
    "G10",
    "G9",
)
ALERT_SHARED_CANONICAL_REQUIREMENTS = (
    "owner + 三位朋友",
    "0700",
    "0600",
    "market:state(reason=canonical_updated)",
    "schema v6",
    "failure timestamp",
    "精确 CAS",
)
AGENT_DOMAIN_ROUTES = (
    "docs/DATA_CENTER.md",
    "deploy/README.md",
    "openspec/specs/subing-ths-alert/spec.md",
)
REQUIRED_PROJECT_SKILL_PATHS = {
    ".agents/skills/futures-data/SKILL.md",
    ".agents/skills/release-agent/SKILL.md",
}
REMOVED_NAVIGATION_SKILL_PATHS = {
    ".agents/skills/quant-backend/SKILL.md",
    ".agents/skills/quant-frontend/SKILL.md",
}


def _mounted_routes(app: object) -> tuple[tuple[str, object], ...]:
    mounted: list[tuple[str, object]] = []

    def visit(routes: object, prefix: str = "") -> None:
        for route in routes:
            included_router = getattr(route, "original_router", None)
            if included_router is not None:
                context = getattr(route, "include_context", None)
                included_prefix = getattr(context, "prefix", "")
                assert isinstance(included_prefix, str)
                visit(included_router.routes, f"{prefix}{included_prefix}")
                continue
            path = getattr(route, "path", None)
            if isinstance(path, str):
                mounted.append((f"{prefix}{path}", route))

    visit(getattr(app, "routes", ()))
    return tuple(mounted)


def _assert_backend_alert_rule_literal_ownership(
    sources: dict[str, str],
) -> None:
    actual: dict[str, dict[str, int]] = {code: {} for code in ALERT_RULE_CODES}
    for path, source in sources.items():
        values = tuple(
            node.value
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
        counts = {code: values.count(code) for code in ALERT_RULE_CODES}
        for code, count in counts.items():
            if count:
                actual[code][path] = count
    assert actual == BACKEND_ALERT_RULE_LITERAL_EXPECTED, (
        f"backend Alert Rule literal ownership/count mismatch: {actual}"
    )


def _active_backend_alert_rule_sources() -> dict[str, str]:
    return {
        relative.as_posix(): (ROOT / relative).read_text(encoding="utf-8")
        for path in (ROOT / "services/quant-api/app").rglob("*.py")
        if path.is_file()
        for relative in (path.relative_to(ROOT),)
    }


def test_public_entrypoints_are_exact() -> None:
    router_source = (ROOT / "apps/quant-web/src/app/router.ts").read_text(
        encoding="utf-8"
    )
    declared_paths = set(re.findall(r"^\s+path: '([^']+)'", router_source, re.MULTILINE))
    product_routes = {
        f"/{path}" for path in declared_paths if not path.startswith(('/', ':'))
    }
    assert product_routes == PUBLIC_WEB_ROUTES

    indicator_source = (
        ROOT / "apps/quant-web/src/utils/mainIndicators.ts"
    ).read_text(encoding="utf-8")
    overlay_block = indicator_source.split(
        "RESEARCH_OVERLAY_DEFINITIONS", maxsplit=1
    )[1].split("const overlayDefinitionsById", maxsplit=1)[0]
    overlay_ids = set(re.findall(r"^\s+id: '([^']+)'", overlay_block, re.MULTILINE))
    assert overlay_ids == PUBLIC_OVERLAYS

    main_module = importlib.import_module("app.guiyi_cli.main")
    parser = main_module.build_parser()
    domain_action = next(action for action in parser._actions if action.dest == "domain")
    assert set(domain_action.choices) == {"data", "runtime", "reference", "home"}


def test_retired_http_surfaces_return_404_and_are_not_mounted() -> None:
    main_module = importlib.import_module("app.main")
    route_paths = {path for path, _route in _mounted_routes(main_module.app)}
    client = TestClient(main_module.app)

    for path in RETIRED_HTTP_404_PATHS:
        assert path not in route_paths, path
        assert client.get(path).status_code == 404, path
    assert "/ws/signals" not in route_paths


def test_active_market_route_inventory_is_exact_and_uniquely_owned() -> None:
    main_module = importlib.import_module("app.main")
    mounted = _mounted_routes(main_module.app)
    actual = [
        (
            method,
            path,
            f"{route.endpoint.__module__}:{route.endpoint.__name__}",
        )
        for path, route in mounted
        if path.startswith("/api/v1/market")
        for method in (
            tuple(sorted(route.methods))
            if isinstance(getattr(route, "methods", None), (set, frozenset))
            else ("WEBSOCKET",)
        )
    ]

    assert len(actual) == len(ACTIVE_MARKET_ROUTE_OWNERS), actual
    assert len({(kind, path) for kind, path, _owner in actual}) == len(actual), actual
    assert set(actual) == ACTIVE_MARKET_ROUTE_OWNERS


def test_active_public_sources_do_not_name_retired_backtesting() -> None:
    forbidden_terms = ("回测", "backtest")
    for relative in ACTIVE_PUBLIC_SOURCES:
        source = (ROOT / relative).read_text(encoding="utf-8").lower()
        assert all(term not in source for term in forbidden_terms), relative


def test_retired_names_remain_absent_from_active_sources_and_registries() -> None:
    for relative, names in RETIRED_SOURCE_NAMES.items():
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert all(name not in source for name in names), relative

    for module_name, names in RETIRED_MODULE_ATTRIBUTES.items():
        module = importlib.import_module(module_name)
        assert all(not hasattr(module, name) for name in names), module_name

    indicators = importlib.import_module("guiyi_quant.indicators")
    assert not any(
        code.startswith("main_force_mirror")
        for code in indicators.indicator_registry
    )
    assert not any(
        policy.indicator_family.startswith("MAIN_FORCE_MIRROR")
        for policy in indicators.formal_policy_registry.values()
    )


def test_market_identity_and_no_order_contracts_are_executable() -> None:
    domain = importlib.import_module("app.market_data.domain")
    market_tables = importlib.import_module("app.models.market_tables")
    policy = importlib.import_module(
        "guiyi_quant.indicators.realtime_observation_policy"
    )

    assert set(domain.DatasetKey.__dataclass_fields__) == {
        "kind",
        "symbol",
        "series_or_contract",
        "frequency",
    }
    model_names = {
        name
        for name, value in vars(market_tables).items()
        if isinstance(value, type) and getattr(value, "__tablename__", None)
    }
    assert {
        getattr(market_tables, name).__tablename__ for name in model_names
    } == MARKET_TABLES
    assert policy.RealtimeRepaintingObservationPolicy().auto_order is False
    assert policy.ClosedBarRealtimeObservationPolicy().auto_order is False


def test_retired_entrypoints_remain_absent() -> None:
    for relative in RETIRED_ENTRYPOINTS:
        path = ROOT / relative
        if path.is_file():
            raise AssertionError(relative)
        if path.is_dir():
            active_files = [
                child
                for child in path.rglob("*")
                if child.is_file() and "__pycache__" not in child.parts
            ]
            assert not active_files, (relative, active_files)


def test_public_websocket_route_matches_nginx() -> None:
    healthcheck = (ROOT / "scripts/ops/network/public-healthcheck.sh").read_text(
        encoding="utf-8"
    )
    nginx = (ROOT / "deploy/nginx/guiyi-quant.conf").read_text(encoding="utf-8")
    assert "/api/v1/market/ws?" in healthcheck
    assert "/ws/signals" not in healthcheck
    assert "proxy_set_header Upgrade $http_upgrade;" in nginx
    assert 'proxy_set_header Connection "upgrade";' in nginx
    assert "location /ws/" not in nginx


def test_release_versions_are_consistent() -> None:
    pyproject = tomllib.loads(
        (ROOT / "services/quant-api/pyproject.toml").read_text(encoding="utf-8")
    )
    lock = tomllib.loads(
        (ROOT / "services/quant-api/uv.lock").read_text(encoding="utf-8")
    )
    api = (ROOT / "services/quant-api/app/main.py").read_text(encoding="utf-8")
    version_module = ast.parse(
        (ROOT / "services/quant-api/app/version.py").read_text(encoding="utf-8")
    )
    web = json.loads((ROOT / "apps/quant-web/package.json").read_text(encoding="utf-8"))

    lock_versions = {
        package.get("version")
        for package in lock["package"]
        if package["name"] == "quant-api" and package.get("source") == {"editable": "."}
    }
    app_versions = {
        node.value.value
        for node in version_module.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "APP_VERSION"
            for target in node.targets
        )
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }
    assert len(app_versions) == 1
    expected = next(iter(app_versions))
    assert re.fullmatch(r"\d+\.\d+\.\d+", expected)
    assert "version" not in pyproject["project"]
    assert pyproject["project"]["dynamic"] == ["version"]
    assert pyproject["tool"]["hatch"]["version"]["path"] == "app/version.py"
    assert "version" not in web
    frontend_version = subprocess.run(
        ["node", "--input-type=module", "-e",
         "import {readReleaseVersion} from './apps/quant-web/scripts/readReleaseVersion.mjs'; "
         "console.log(readReleaseVersion())"],
        cwd=ROOT, check=True, capture_output=True, text=True,
    )
    assert frontend_version.stdout.strip() == expected
    assert lock_versions == {None}  # uv resolves editable package metadata dynamically
    assert app_versions == {expected}
    assert "version=APP_VERSION" in api
    assert '"version": APP_VERSION' in api


def test_alert_rule_codes_have_one_production_registry_per_language() -> None:
    backend_registry = importlib.import_module("app.alerts.registry")
    assert {
        definition.rule_code for definition in backend_registry.alert_rule_definitions()
    } == ALERT_RULE_CODES

    _assert_backend_alert_rule_literal_ownership(
        _active_backend_alert_rule_sources()
    )
    frontend = subprocess.run(
        ["pnpm", "--dir", "apps/quant-web", "run", "check:alert-rules"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert frontend.stdout.strip().splitlines()[-1] == "[alert-rule-ownership] passed"


def test_active_alert_canonical_matches_the_two_rule_code_contract() -> None:
    registry = importlib.import_module("app.alerts.registry")
    kernel_module = importlib.import_module("guiyi_quant.indicators.subing_ths")

    definitions = {
        definition.rule_code: definition
        for definition in registry.alert_rule_definitions()
    }
    assert frozenset(definitions) == ALERT_RULE_CODES
    assert definitions["htdy_original_15m"].event_mode.value == "first_seen"
    subing = definitions["subing_ths_alert_15m_v1"]
    assert subing.display_name == "苏冰预警"
    assert subing.kind.value == "indicator_observation"
    assert subing.event_mode.value == "exact"
    assert subing.input_frequencies == ("5m", "15m", "30m", "60m", "1d", "1w")
    assert subing.series_kind == "actual_dominant"

    kernel = kernel_module.SubingThs15mKernel
    assert kernel.formula_version == SUBING_THS_FORMULA_VERSION
    assert (kernel.fast, kernel.slow, kernel.signal) == (12, 26, 9)
    assert kernel.ema_period == 21
    assert kernel.ema_seed_policy == "sma_window"
    assert kernel.histogram_scale == 2
    assert kernel.round_digits == 6
    kernel_source = (ROOT / "packages/quant-core/guiyi_quant/indicators/subing_ths.py").read_text(
        encoding="utf-8"
    )
    assert "step_ema(state.ema21, close" in kernel_source

    migration_source = (
        ROOT
        / "services/quant-api/alembic/versions/20260902_0044_subing_ths_alert.py"
    ).read_text(encoding="utf-8")
    assert "enabled=False" in migration_source
    assert "scope_product_frequencies={}" in migration_source

    session_migration_source = (
        ROOT
        / "services/quant-api/alembic/versions/20260903_0045_normalize_rqdata_session_anchor.py"
    ).read_text(encoding="utf-8")
    assert '"20260902_0044"' in session_migration_source
    assert "RQDATA_SESSION_ANCHOR_DOWNGRADE_UNSUPPORTED" in session_migration_source

    service_source = (
        ROOT / "services/quant-api/app/alerts/service.py"
    ).read_text(encoding="utf-8")
    assert "def set_product_frequency_enabled" not in service_source

    activation_source = (
        ROOT / "services/quant-api/app/alerts/subing_scope_activation.py"
    ).read_text(encoding="utf-8")
    assert "def activate_subing_ths_scope(" in activation_source
    assert "with_for_update()" in activation_source
    assert "session.commit()" in activation_source
    assert "session.expire_all()" in activation_source
    assert '20260903_0045' in activation_source

    runtime_source = (
        ROOT / "services/quant-api/app/alerts/runtime.py"
    ).read_text(encoding="utf-8")
    prepare_event = runtime_source.split(
        "def _persist_candidate_and_prepare_notification", maxsplit=1
    )[1].split("class AlertRuntime", maxsplit=1)[0]
    assert prepare_event.index("service.create") < prepare_event.index(
        "AlertNotificationMessage("
    )
    send_once = runtime_source.split("def _send_messages_once", maxsplit=1)[1].split(
        "def _record_notification_failure", maxsplit=1
    )[0]
    assert send_once.count("self._sender.send(message)") == 1
    assert "retry" not in send_once.lower()


def test_root_agent_guidance_routes_domain_contracts_without_copying_them() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for relative in AGENT_DOMAIN_ROUTES:
        assert f"`{relative}`" in agents, relative
        assert (ROOT / relative).is_file(), relative

    for domain_literal in ("subing_ths_alert_15m_v1", "schema v6", "G10", "G9"):
        assert domain_literal not in agents


def test_project_skill_inventory_frontmatter_and_active_references_are_narrow() -> None:
    actual = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.glob(".agents/skills/*/SKILL.md")
    }
    assert REQUIRED_PROJECT_SKILL_PATHS <= actual
    assert REMOVED_NAVIGATION_SKILL_PATHS.isdisjoint(actual)

    for skill_name in ("quant-" + "backend", "quant-" + "frontend"):
        active_references = subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "grep",
                "-n",
                "-I",
                skill_name,
                "--",
                ".",
                ":!tests/engineering/test_canonical_consistency.py",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        assert active_references.returncode == 1, active_references.stdout

    for relative in sorted(actual):
        source = (ROOT / relative).read_text(encoding="utf-8")
        match = re.match(r"\A---\n(?P<frontmatter>.*?)\n---\n", source, re.DOTALL)
        assert match is not None, relative
        fields = dict(
            line.split(":", maxsplit=1)
            for line in match.group("frontmatter").splitlines()
            if ":" in line
        )
        skill_name = Path(relative).parent.name
        assert fields.get("name", "").strip() == skill_name
        assert fields.get("description", "").strip().startswith("Use when ")


def test_project_codex_permission_mode_is_preserved() -> None:
    config = tomllib.loads((ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    assert config["sandbox_mode"] == "danger-full-access"
    assert config["approval_policy"] == "on-request"
    assert config["approvals_reviewer"] == "auto_review"
    assert "model" not in config
    assert "model_reasoning_effort" not in config
    assert config["sandbox_workspace_write"] == {
        "network_access": True,
        "exclude_slash_tmp": True,
        "exclude_tmpdir_env_var": True,
    }


def test_project_codex_new_thread_model_default_is_preserved() -> None:
    config = tomllib.loads((ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    new_thread = config["models"]["new_thread"]
    assert new_thread["model"] == "gpt-6-sol"
    assert new_thread["model_reasoning_effort"] == "medium"


def test_alert_domain_canonical_documents_rule_identity_and_formula_gates() -> None:
    subing_spec = (
        ROOT / "openspec/specs/subing-ths-alert/spec.md"
    ).read_text(encoding="utf-8")
    for term in ALERT_CANONICAL_REQUIREMENTS:
        assert term in subing_spec
    for term in ALERT_SHARED_CANONICAL_REQUIREMENTS:
        assert term in subing_spec
    assert subing_spec.index("G10") < subing_spec.index("G9")


def test_market_home_canonical_documents_current_alert_events() -> None:
    market_home = (
        ROOT / "openspec/specs/market-home-overview/spec.md"
    ).read_text(encoding="utf-8")
    assert "current Alert Events" in market_home
    assert "Current Alert Events endpoint" in market_home


def test_release_candidate_excludes_private_sources() -> None:
    tracked = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "ls-files", "private_sources"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert tracked == ""
