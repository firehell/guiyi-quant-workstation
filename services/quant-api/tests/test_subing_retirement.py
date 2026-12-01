from __future__ import annotations

import argparse


def test_public_api_exposes_no_subing_routes() -> None:
    from app.main import app

    paths = set(app.openapi()["paths"])
    assert not {
        "/api/v1/market/research/subing",
        "/api/v1/market/research/subing-daily-watch/current",
        "/api/v1/market/research/subing-strategy/historical",
        "/api/v1/market/research/subing-strategy/current",
        "/api/v1/market/research/subing-strategy/performance",
        "/api/alerts/strategy-actions/current",
    } & paths


def test_cli_has_no_research_domain() -> None:
    from app.guiyi_cli.main import build_parser

    parser = build_parser()
    domain_action = next(
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    assert set(domain_action.choices) == {"data", "runtime", "reference", "home"}


def test_indicator_policies_expose_no_subing_atr_compatibility() -> None:
    from guiyi_quant.indicators import formal_policy_registry

    assert "fastapi_atr_wilder_first_tr_v1" not in formal_policy_registry
    assert all(
        consumer != "legacy_strategy_compatibility"
        for policy in formal_policy_registry.values()
        for consumer in policy.allowed_consumers
    )
