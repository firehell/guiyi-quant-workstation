"""Direct sizing must occur before checking the target against the daily limit."""

from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path

import pytest

from guiyi_quant import subing_original_risk22 as rules
from tests.unit.subing_original.test_original_risk24 import example


@pytest.fixture
def capital(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts/research")
    )
    import s9c_capital

    return s9c_capital


@pytest.mark.parametrize("lots", [1, 2, 3])
@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_direct_before_maximum(capital, lots, side):
    book, basis, _ = example(side)
    original = book.estimate(basis)
    estimate = capital.direct_estimate(lots)
    row = book.marks[basis.contract]
    book.marks[basis.contract] = replace(row, maximum_order=lots)
    assert book.estimate(basis).status == "REJECT_TARGET_ABOVE_MAXIMUM"
    plan = estimate(book, basis)
    assert plan.status == "P6_RISK_ESTIMATED"
    assert plan.target_lots == lots
    assert plan.formula_price == original.formula_price
    assert plan.target_loss == original.loss_per_lot * lots
    assert plan.required_margin * 4 == original.required_margin * lots
    if lots > 1:
        book.marks[basis.contract] = replace(row, maximum_order=lots - 1)
        assert estimate(book, basis).status == "REJECT_TARGET_ABOVE_MAXIMUM"
    assert rules.MINIMUM_MULTIPLE == 4
    book.marks[basis.contract] = row
    assert book.estimate(basis) == original


@pytest.mark.parametrize("bad", [True, 0, 4, D(1), 1.5])
def test_reject_invalid_target(capital, bad):
    with pytest.raises(ValueError, match="TARGET"):
        capital.direct_estimate(bad)


def test_rejection_requires_strict_overage_and_distinguishes_competition(capital):
    import s9c_audit

    row = dict(
        reason="ESTIMATED_MARGIN_LIMIT",
        orders=[],
        prior_equity="200000",
        committed="1",
        estimated_margin="60000",
    )
    assert s9c_audit.classify(row, 30)["cause"] == "competition"
    assert (
        s9c_audit.classify(dict(row, estimated_margin="60000.01"), 30)["cause"]
        == "standalone"
    )
    with pytest.raises(ValueError, match="BAD_MARGIN_REJECTION"):
        s9c_audit.classify(dict(row, committed="0"), 30)
    with pytest.raises(ValueError, match="BAD_MARGIN_REJECTION"):
        s9c_audit.classify(row, 100)


def test_stability_does_not_pool_windows(capital):
    import s9c_audit

    rows = [
        dict(
            axis="direct_vs_four",
            lots=n,
            cap=c,
            window=w,
            tick=t,
            net_delta=D(100000) if w == 561 else D(-1),
            dd_pct_delta=D(0),
            peak_margin_pct_delta=-1,
            jm_opens_delta=1,
        )
        for n in (1, 2, 3)
        for c in (30, 100)
        for w in (561, 165)
        for t in (1, 2)
    ]
    summary = list(s9c_audit.stability(rows))
    assert len(summary) == 6
    assert all(r["higher_net_nonworse_dd"] == 2 and r["lower_dd"] == 0 for r in summary)
    with pytest.raises(ValueError, match="MISSING_CELL"):
        list(s9c_audit.stability(rows[:-1]))
