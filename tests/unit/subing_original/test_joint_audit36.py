from copy import deepcopy
from decimal import Decimal as D
from hashlib import sha256
import json

import pytest

from scripts.research import subing_joint_audit36 as audit


def _report(folder, digest):
    path = audit.OUTPUT.parent.parent / folder / (digest + ".json")
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == digest
    return json.loads(raw)["accounts"]


@pytest.fixture(scope="module")
def market():
    return audit.center.checked_market()


@pytest.fixture(scope="module")
def joint():
    return _report("subing-original-evidence-36/joint", "8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd")


def test_fresh_joint_accounts_reconcile_without_summing_sides(market, joint):
    for mode, fills in (("base", 16), ("aligned", 18), ("candidate", 25)):
        result = audit.reconcile(joint[mode], market)
        assert result["reconciled"] and result["independent_score"] is None
        assert len(result["days"]) == 43 and len(result["legs"]) == fills
        assert {row["side"] for row in result["rounds"]} == {"SHORT", "LONG"}
        assert any(a["side"] != b["side"] for a, b in zip(result["rounds"], result["rounds"][1:]))
        assert D(result["final_equity"]) == D(joint[mode]["summary"]["final_equity"])
        assert all(row["settlement_margin"] is None for row in result["days"] if row["side"] == "SHORT")
        assert any(row["allowed"] for row in result["recoveries"])
        assert result["rejected_orders"] and all(row["quote_check"] == "VERIFIED" for row in result["rejected_orders"])
    candidate = audit.reconcile(joint["candidate"], market)
    assert any(row["action"] == "OPEN_LONG" and row["position_side"] == "SHORT"
               for row in candidate["withheld_entries"])


def test_batch35_independent_long_and_short_controls(market):
    runs = _report("subing-original-evidence-35/prefix", "0d240799b8ac933d0afecf34e62a06a46ea05455db55554fbd55fca04afe4460")
    for account in runs.values():
        for side, run in account.items():
            result = audit.reconcile(run, market)
            assert {row["side"] for row in result["rounds"]} == {side}
            assert D(result["fees"]) == D(run["summary"]["fees"])


def test_unowned_receipts_double_opens_and_premature_recovery_fail_closed(market, joint):
    for key, transform, error in (
        ("price", lambda value: str(D(value) + 1), "PRICE_FEE_OFFSET"),
        ("action", lambda _: "OPEN", "FILL_SCOPE_OR_INVENTORY"),
        ("bar_source", lambda _: "unverified", "FILL_SCOPE_OR_INVENTORY"),
    ):
        changed = deepcopy(joint["base"])
        changed["fills"][1][key] = transform(changed["fills"][1][key])
        changed["account"]["account"]["fills"] = changed["fills"]
        with pytest.raises(ValueError, match=error):
            audit.reconcile(changed, market)
    changed = deepcopy(joint["candidate"])
    recovery = changed["account"]["recoveries"][0]["evidence"]
    recovery["known_at"] = recovery["bar_end"]
    with pytest.raises(ValueError, match="P7_RECOVERY_CLOCK"):
        audit.reconcile(changed, market)


def test_terminal_open_lot_uses_exact_decimal_without_relaxing_identity():
    actual = dict(quantity=3, trading_day="2026-04-09", price="1107.000000000000000000")
    inventory = dict(quantity=3, day="2026-04-09", price=D("1107.0"))
    assert audit._terminal_lot_matches([actual], inventory)
    for changes in (dict(price="1107.000000000000000001"), dict(price="NaN"), dict(price="invalid"),
                    dict(price=1107.0), dict(quantity=2), dict(trading_day="2026-04-10"), dict(extra="field")):
        assert not audit._terminal_lot_matches([dict(actual, **changes)], inventory)
    assert not audit._terminal_lot_matches([actual, actual], inventory)
    assert not audit._terminal_lot_matches([], inventory)
