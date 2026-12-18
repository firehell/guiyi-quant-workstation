"""Single-account fixed-scope replay, cost and evidence projection checks."""

from datetime import date, timedelta
from decimal import Decimal as D, localcontext
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    import htdy_universe_audit

    return htdy_universe_audit


def test_final_projection_ignores_import_side_effects_and_checks_exact_cents(audit):
    days = [(date(2023, 12, 4) + timedelta(days=i)).isoformat() for i in range(725)] + [
        "2026-12-02"
    ]
    result = dict(
        equity=[dict(trading_day=d, equity="1050000.00000001") for d in days],
        trades=[
            dict(status="CLOSED", net_pnl="55000.00000001"),
            dict(status="OPEN", unrealized_pnl="-4990", fees="10"),
        ],
        report=dict(
            evaluation_initial_equity="1000000",
            evaluation_trading_days=days,
            native_settlements=[{} for _ in days],
            terminal_position={"status": "OPEN"},
            native_fills=[
                dict(
                    contract="AG2402",
                    trading_day=days[0],
                    quantity=1,
                    reference_open="6252",
                    price="6252",
                    commission="4.689",
                    execution_cost="15",
                    fee="19.689",
                )
            ],
        ),
    )
    with localcontext() as ctx:
        ctx.prec = 10
        row = audit.study.summary(result, 1)
        assert ctx.prec == 10
        assert row["net_pnl"] == D("50000.00000001")
        assert row["open"] == row["closed"] == 1
        assert row["commission"] == D("4.689")
        assert row["slippage"] == 15
        with pytest.raises(ValueError, match="INDEPENDENT_COST"):
            audit.study.summary(result, 2)
        result["equity"][-1]["equity"] = "1050000"
        with pytest.raises(ValueError, match="PNL_MISMATCH"):
            audit.study.summary(result, 1)


def test_only_unfilled_closes_may_retry_after_failure_is_known(audit):
    def order(minute, effect):
        return dict(
            position_effect=effect,
            filled=0,
            ready_after="2023-12-04T10:01:00+08:00",
            reference_known_at="2023-12-04T10:01:02+08:00",
            candidate_open_at=f"2023-12-04T10:{minute:02d}:00+08:00",
            candidate_bar_end=f"2023-12-04T10:{minute + 1:02d}:00+08:00",
        )

    orders = [order(2, "CLOSE"), order(4, "CLOSE")]
    report = dict(attempts=[dict(orders=orders)])
    assert audit.validate_attempts(report) == {}
    for candidate in (order(3, "CLOSE"), order(4, "OPEN")):
        orders[1] = candidate
        with pytest.raises(ValueError, match="RETRY_CLOCK"):
            audit.validate_attempts(report)
    orders[1] = order(4, "CLOSE")
    orders[1]["reference_known_at"] = orders[1]["candidate_open_at"]
    with pytest.raises(ValueError, match="ORDER_CLOCK"):
        audit.validate_attempts(report)


def test_reject_archive_drift_and_symlinks(audit, tmp_path):
    plain = tmp_path / "identity"
    plain.write_bytes(b"original")
    pin = audit.study.sha(plain.read_bytes())
    assert audit.study.read(plain, pin) == b"original"
    link = tmp_path / "alias"
    link.symlink_to(plain)
    with pytest.raises(ValueError, match="ARCHIVE_MISSING"):
        audit.study.read(link, pin)
    plain.write_bytes(b"replaced")
    with pytest.raises(ValueError, match="ARCHIVE_CHANGED"):
        audit.study.read(plain, pin)


def test_repeated_si_contract_must_have_distinct_days(audit):
    from types import SimpleNamespace as NS

    segments = [
        (NS(contract=c), None, None) for c in ("SI2506", "SI2507") for _ in range(2)
    ]
    with pytest.raises(ValueError, match="OWNERSHIP_OVERLAP"):
        audit.study.stitched(
            NS(execution_calendar=lambda *_: [date(2025, 5, 13)]), segments
        )


def test_partial_summary_does_not_replace_previous(audit, tmp_path, monkeypatch):
    monkeypatch.setattr(audit.study, "OUT", tmp_path)
    summary = tmp_path / "summary.csv"
    summary.write_text("previous")
    with pytest.raises(ValueError, match="INCOMPLETE_BATCH"):
        audit.study.publish([])
    assert summary.read_text() == "previous"


def test_first_original_reconciles_if_available(audit):
    import json

    uid = "eae09c1eaa0e9ae52df518d0d0148a4bc19634d894eff8ee00cd28d74979c511"
    path = audit.study.OUT / f"ag-1-{uid}.json.gz"
    if not path.is_file():
        pytest.skip("local research archive unavailable")
    signal = json.loads(audit.study.read(audit.study.SOURCE / "ag.json"))
    row, _, counts = audit.read_run(
        "ag",
        1,
        dict(
            status="COMPLETED",
            artifact=str(path.relative_to(audit.study.ROOT)),
            run_id=uid,
            sha256=audit.study.sha(path.read_bytes()),
        ),
        signal,
    )
    assert row["status"] == "COMPLETED"
    assert counts["fills"] == row["closed"] * 2 + row["open"] == 401


def test_reversal_has_to_follow_original_observation_and_action(audit):
    source = dict(
        history=[["2023-12-04T02:00:00+00:00"]], signals=[[0, "AG2402", ["sell"]]]
    )
    attempt = dict(
        contract="AG2402",
        signal_bar_end="2023-12-04T10:00:00+08:00",
        signal_available_at="2023-12-04T10:00:02+08:00",
        intent_created_at="2023-12-04T10:01:00+08:00",
        role="REVERSE_CLOSE",
        orders=[dict(side="SELL")],
    )
    report = dict(attempts=[attempt])
    audit.validate_signals(report, source)
    for change in (
        dict(contract="AG2406"),
        dict(orders=[dict(side="BUY")]),
        dict(intent_created_at=attempt["signal_available_at"]),
    ):
        with pytest.raises(ValueError, match="SIGNAL_UNBOUND"):
            audit.validate_signals(dict(attempts=[dict(attempt, **change)]), source)


def test_pinned_native_adapter_dispatch_if_archive_available(
    audit, monkeypatch, tmp_path
):
    import sys

    study = audit.study
    if not (study.SOURCE / "archive_cost.py").is_file():
        pytest.skip("local research archive unavailable")
    for var in ("HTDY_API_LIB", "API_LIB", "GUIYI_BACKTEST_PLUS_BUNDLE"):
        monkeypatch.setenv(var, str(tmp_path))
    for name in ("phase1_donchian_native", "app.backtest_center.htdy_archive"):
        monkeypatch.setitem(sys.modules, name, None)
    v3, adapters = study.load_adapters()
    for adapter in adapters.values():
        run = study.account(adapter, v3)
        assert run.leg_type.submit is v3.Leg.submit
        assert run.leg_type.guard is v3.Leg.guard
        assert run.leg_type.drive is adapter.Leg.drive
        assert run.leg_type.advance_signals is v3.Leg.advance_signals
        assert run.delay == adapter.AVAILABILITY == timedelta(seconds=2)
        _assert_signal_parity(run, adapter)
        assert run.leg_type.record_native_fill is v3.Leg.record_native_fill
        assert adapter.archive is v3.archived_contract()
        assert adapter.bundle == tmp_path


def _assert_signal_parity(run, adapter):
    """v3 adds a direction filter. In both mode every decision must match."""
    from collections import deque
    from datetime import datetime
    from itertools import product
    from types import SimpleNamespace as NS

    end = datetime.fromisoformat("2023-12-04T10:00:00+08:00")
    for side, direction, seconds, index in product(
        (-1, 0, 1), ("buy", "sell"), (2, 60), (0, 1)
    ):

        def advance(leg_type):
            leg = NS(
                stream=deque([(end, [direction])]),
                pending=None,
                exit=None,
                index=index,
                witness=NS(side=side),
                manager=NS(
                    parent=NS(delay=run.delay),
                    direction="both",
                    rollovers=[dict(old_flat_at=end.isoformat())],
                ),
                attempt=lambda *args: args,
            )
            leg_type.advance_signals(leg, end + timedelta(seconds=seconds), True)
            return leg.stream, leg.pending, leg.exit

        assert advance(run.leg_type) == advance(adapter.Leg)
