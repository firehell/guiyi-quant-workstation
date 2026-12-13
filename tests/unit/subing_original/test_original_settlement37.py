from datetime import datetime
from decimal import Decimal as D

import pytest
from scripts.research import subing_original_settlement37 as stage


@pytest.fixture(scope="module")
def report():
    return stage.replay()


def test_two_short_marks_use_same_provider_settlement_terms(report):
    settlement = report["settlement"]
    assert settlement["lineage"]["independent_state"] == "INDEPENDENT_SHORT_SETTLEMENT_MARGIN_UNPROVEN"
    assert settlement["lineage"]["exact_jm2605_matches"] == 0
    assert [(x["day"], D(x["model_margin"]), x["independent_margin"], x["quantity"])
            for x in settlement["rows"]] == [
        ("2026-01-19", D("8474.40"), None, 1),
        ("2026-01-20", D("8280.00"), None, 1),
    ]
    assert [D(x["settlement_equity"]) for x in settlement["rows"]] == [D("983732.92"), D("985352.92")]


def test_revaluation_requires_the_short_column_and_matching_provenance():
    row = dict(contract="JM2605", provider_sha256="provider", rank1=True,
               settlement_margin=dict(long_margin_ratio="0.12", short_margin_ratio="0.14"))
    assert stage.completed_amount(1, 60, 1000, row, "provider")["model_margin"] == 8400
    with pytest.raises(ValueError, match="PROVIDER"):
        stage.completed_amount(1, 60, 1000, row, "unrelated")
    del row["settlement_margin"]["short_margin_ratio"]
    with pytest.raises(KeyError, match="short_margin_ratio"):
        stage.completed_amount(1, 60, 1000, row, "provider")


def test_p7_boundaries_are_not_reactivated_at_the_reopen(report):
    p7 = report["p7"]
    assert len(p7["physical"]) == 2
    for row in p7["physical"]:
        at = datetime.fromisoformat(row["endpoint"])
        checks = row["checks"]
        assert datetime.fromisoformat(row["signal_confirmed_at"]) - at == stage.TICK
        assert (datetime.fromisoformat(checks["next_physical_minute"]) - at).total_seconds() == 16 * 60
        assert not checks["confirmed_same_session"] and not checks["reusing_signal_after_reopen"]
    accounts = p7["accounts"]
    assert sum(len(row["decisions"]) for row in accounts.values()) == 5
    assert all(not decision["request_submitted"] for row in accounts.values() for decision in row["decisions"])
    assert accounts["base"]["decisions"][1]["later_recovery"] is None
    assert accounts["base"]["terminal_halted_products"] == [["jm", "2026-01-15"]]
