"""Isolated command contract and risk policy checks, no native activation."""

from datetime import datetime, timedelta
from decimal import Decimal as D
import json

import pytest

from scripts.research.htdy_portfolio import (
    PRODUCTS,
    configurations,
    open_risk,
    submitted_at,
)


def test_control_and_selected_have_identical_clock_but_different_sides():
    control, selected = (
        configurations(["--group", letter])[0][1] for letter in ("B", "D")
    )
    assert (
        control["frequencies"]
        == selected["frequencies"]
        == {p: "5m" if p == "zn" else "60m" for p in PRODUCTS}
    )
    assert set(control["modes"].values()) == {"both"}
    assert selected["modes"] == dict(
        zn="both",
        ta="both",
        al="long_only",
        oi="long_only",
        ur="short_only",
        pk="short_only",
    )


def test_config_has_no_external_path_or_engine_option():
    request = dict(
        capital=200000,
        slip=2,
        frequencies=dict.fromkeys(PRODUCTS, "30m"),
        modes=dict.fromkeys(PRODUCTS, "both"),
    )
    [(group, cfg)] = configurations(["--config", json.dumps(request)])
    assert group == "U"
    assert cfg == dict(
        request,
        commission="1",
        delay=2,
        max_margin="1",
        max_positions=6,
        max_lots=100,
        risk_policy="none",
    )
    for patch in [
        {"base": "/tmp"},
        {"capital": True},
        {"slip": 1.0},
        {"modes": {}},
        {"frequencies": dict(request["frequencies"], zn="1d")},
        {"modes": dict(request["modes"], ta="unknown")},
        {"modes": dict(request["modes"], jm="both")},
    ]:
        with pytest.raises(ValueError):
            configurations(["--config", json.dumps(request | patch)])


@pytest.mark.parametrize(
    "args",
    [
        ["--ticks", "2", "2"],
        ["--ticks", "4"],
        ["--max-margin", "NaN"],
        ["--max-margin", "0"],
        ["--commission", "0.99"],
        ["--delay", "1"],
        ["--max-positions", "7"],
        ["--max-lots", "0"],
        ["--period", "zn=5m", "--period", "zn=60m"],
        ["--direction", "j=both"],
    ],
)
def test_reject_invalid_input(args):
    with pytest.raises(ValueError):
        configurations(args)


def test_margin_budget_counts_prior_reservations_and_rejects_without_resizing():
    limit = configurations(
        ["--max-positions", "4", "--max-margin", "0.25", "--max-lots", "4"]
    )[0][1]
    params = dict(
        qty=4,
        exposure=3,
        limit=limit,
        rate=D("0.1"),
        price=D("5000"),
        units=5,
        capital=D("200000"),
        committed=D("40000"),
    )
    assert open_risk(**params) is None
    assert (
        open_risk(**(params | dict(committed=D("40000.01"))))
        == "ESTIMATED_MARGIN_LIMIT"
    )
    assert open_risk(**(params | dict(exposure=4))) == "POSITION_LIMIT"
    assert open_risk(**(params | dict(qty=8))) == "MINIMUM_LOT_OVER_BUDGET"


def test_stress_configuration_is_explicit():
    cases = configurations(
        [
            "--group",
            "C",
            "--ticks",
            "1",
            "2",
            "3",
            "--period",
            "al=15m",
            "--direction",
            "zn=short_only",
            "--commission",
            "1.5",
            "--delay",
            "62",
        ]
    )
    assert [v["slip"] for _, v in cases] == [1, 2, 3]
    for group, v in cases:
        assert (
            group == "C"
            and v["frequencies"]["al"] == "15m"
            and v["frequencies"]["ta"] == "30m"
        )
        assert (
            v["modes"]["zn"] == "short_only"
            and v["commission"] == "1.5"
            and v["delay"] == 62
        )


def test_only_accepted_current_native_order_consumes_same_minute_opening_budget():
    at = datetime.fromisoformat("2025-01-02T09:05:00+08:00")
    assert not submitted_at({"orders": [], "reason": "OPEN_LIMIT"}, at)
    rejected = {"status": "NATIVE_ORDER_REJECTED", "candidate_open_at": at.isoformat()}
    assert not submitted_at({"orders": [rejected]}, at)
    accepted = {"native_order_id": "101", "native_order_at": at.isoformat()}
    assert submitted_at({"orders": [rejected, accepted]}, at)
    assert not submitted_at({"orders": [accepted]}, at + timedelta(minutes=1))
    assert not submitted_at({"orders": [accepted, rejected]}, at)

def test_native_rollover_identity_matches_reviewed_research_inputs():
    """Any change needs verification against all archived contracts before research."""
    import ast
    from pathlib import Path
    from app.backtest_center.codec import digest
    from app.backtest_center.rollover_identity import rollover_code_digest

    path = Path(__file__).resolve().parents[3] / "scripts/research/htdy_portfolio_native.py"
    pins, = (ast.literal_eval(node.value) for node in ast.parse(path.read_text()).body
             if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
             and node.targets[0].id == "PINS")
    assert set(pins) == {f"{symbol}.{freq}" for symbol in ("al", "oi", "pk", "ta", "ur", "zn")
                          for freq in ("5m", "15m", "30m", "60m")}
    assert rollover_code_digest() == "065a28d101e598856cb483762be008a3d4d38e13dbac24a86686d09fcf4d0367"
    assert digest(pins) == "346a67fe5cf0e33e2ff3f639799c232adb59ece9ecd1d088a192997447d24268"
