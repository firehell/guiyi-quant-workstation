from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.bd_account import BDWitness
from app.backtest_center.bd_luyao_native import AnchorBaseline, FusionLeg, FusionRun, select_run
from app.backtest_center.errors import BacktestError
from app.backtest_center.store import verify_fusion_messages
from guiyi_quant.bd_strategy import BDDecision

NOW = datetime.fromisoformat("2026-03-06T21:30:00+08:00")
STEP = timedelta(minutes=1)


def test_order_message_ceiling_groups_friday_night_and_monday_and_accounts_for_both_sleeves():
    sessions = {"2026-03-09": [["2026-03-06T13:00:00Z", "2026-03-06T15:00:00Z"],
                               ["2026-03-09T01:00:00Z", "2026-03-09T02:15:00Z"]]}
    orders = [{"candidate_open_at": NOW.isoformat()}] * 200 + [
        {"candidate_open_at": "2026-03-09T09:01:00+08:00"}] * 317
    report = {"attempts": [{"contract": "JM2605", "orders": orders}]}
    assert verify_fusion_messages(report, sessions) == 1034
    orders.append(orders[0])
    with pytest.raises(BacktestError, match="ORDER_REPORT_FEE"):
        verify_fusion_messages(report, sessions)
    orders[-1] = {"candidate_open_at": "2026-03-09T10:15:00+08:00"}
    with pytest.raises(BacktestError, match="ORDER_CLOCK"):
        verify_fusion_messages(report, sessions)


def test_study_is_not_an_ordinary_selection():
    snapshot = {}
    assert select_run(snapshot, None, NS(sample_type="historical")) is FusionRun
    assert (snapshot["fusion_stage"], snapshot["direction"]) == ("F", "BOTH")
    study = dict(stage="B", direction="BOTH")
    with pytest.raises(BacktestError, match="PROFILE_INVALID"):
        select_run({}, study, NS(sample_type="historical"))
    assert select_run({}, study, NS(sample_type="experiment")) is AnchorBaseline
    with pytest.raises(BacktestError, match="PROFILE_INVALID"):
        select_run({}, dict(stage="C", direction="LONG"), NS(sample_type="experiment"))


def test_exit_waits_until_available_then_closes_sleeves_by_actual_trading_day():
    leg = object.__new__(FusionLeg)
    day = NOW.date() + timedelta(days=3)
    leg.witness = BDWitness(Decimal(1_000_000), "JM2605", 60)
    for sleeve, opening, qty in (("core", NOW.date(), 4), ("tactical", day, 2)):
        leg.witness.open({"quantity": qty}, opening, Decimal(3), Decimal(1000), sleeve, -1)
    leg.strategy = NS(submission_snapshot=lambda: None)
    sent = []
    leg.submit_native = lambda minute, attempt, qty, side, effect, *, sleeve: sent.append((qty, side, effect, sleeve))
    leg.pending = ({"signal_available_at": (NOW + timedelta(seconds=2)).isoformat()},
                   BDDecision(0, 0, 0, "STRUCTURE_STOP"))
    minute = NS(end=NOW, session=NS(day=day, end=NOW + 15 * STEP))
    leg.dispatch(minute)
    assert not sent
    minute.end += STEP
    leg.dispatch(minute)
    assert sent == [(2, "SHORT", "CLOSE_TODAY", "tactical"), (4, "SHORT", "CLOSE", "core")]
    assert leg.pending and leg.witness.quantity() == 6
    # A real partial fill changes the quantity of the retry, submitting an order does not.
    leg.witness.lots[0].entry.update(native_trade_id="1", signal_id="entry", modeled_fill_at=NOW.isoformat())
    leg.witness.close(dict(quantity=1, position_effect="CLOSE", native_trade_id="2", signal_id="exit",
                           modeled_fill_at=minute.end.isoformat()), day, Decimal(1), Decimal(1005), "core")
    minute.end += STEP
    leg.dispatch(minute)
    assert sent[-1] == (3, "SHORT", "CLOSE", "core")


def test_no_new_protection_from_zero_volume_and_pending_exit_keeps_priority():
    leg = object.__new__(FusionLeg)
    leg.completed, leg.orders, leg.pending = {}, {}, None
    leg.witness = NS(quantity=lambda: 1)
    leg.account_at = lambda *_: NS(side=1)
    leg.strategy = NS(on_minute=lambda *_: pytest.fail("carried price cannot create a stop"))
    leg.drive(NS(end=NOW, session=NS(day=NOW.date()), close=Decimal(10), volume=0), True, False)
    assert leg.pending is None


def test_dated_terms_resolve_only_for_fusion_and_keep_explicit_index(tmp_path):
    from dataclasses import replace
    from app.backtest_center.worker import Settings

    root = tmp_path / "native"
    (root / "bundle").mkdir(parents=True)
    settings = Settings(tmp_path / "runs", None, root, cost_profile=tmp_path / "single.json")
    for contract in ("RB2601", "UR2409"):
        assert settings.costs_for(contract, "bd_luyao") == root / "historical-terms-2023-2026-v2/index.json"
        assert settings.costs_for(contract) != settings.costs_for(contract, "bd_luyao")
        path = tmp_path / "explicit/index.json"
        assert replace(settings, cost_profile=path).costs_for(contract, "bd_luyao") == path
    assert settings.costs_for("JM2601", "bd_luyao") == settings.costs_for("JM2601")


@pytest.mark.parametrize("code,day,minimum,maximum,cap", [
    ("RB2601", "2025-11-03", 1, 500, 32000),
    ("UR2405", "2024-01-02", 4, 200, 2000),
    ("UR2409", "2024-04-23", 1, 200, None),
    ("UR2409", "2024-04-24", 1, 200, 2000),
    ("UR2601", "2025-11-03", 1, 200, None),
])
def test_dated_quantity_rules_require_both_reviewed_scope_and_provider(code, day, minimum, maximum, cap):
    from datetime import date
    from app.backtest_center.bd_luyao_terms import RB_LIMIT, UR_MARKET, reviewed_terms
    from app.backtest_center.historical_plus_costs import COMBINED_COST_INDEX_SHA256
    from app.backtest_center.plus_costs import DatedCosts

    d = date.fromisoformat(day)
    values = dict(contract=code, trading_date=day, min_order_quantity=str(minimum),
                  max_order_quantity=str(cap) if cap else None)
    archived = NS(index_sha256=COMBINED_COST_INDEX_SHA256, rows={d: values})
    source = DatedCosts(None, "a", "b", {d: {}}, {}, code, "id", (), {}, historical_costs=archived)
    costs = reviewed_terms(source, "30m")
    assert costs.order_policy == (RB_LIMIT if code.startswith("RB") else UR_MARKET)
    snapshot = costs.snapshot()
    assert ("limit_order_trading_days" in snapshot) == code.startswith("RB")
    assert costs.order_quantity_admitted(d, minimum, opening=True, opened_today=0)
    assert not costs.order_quantity_admitted(d, minimum - 1, opening=True, opened_today=0)
    assert costs.order_quantity_admitted(d, maximum, opening=True, opened_today=0)
    assert not costs.order_quantity_admitted(d, maximum + 1, opening=False, opened_today=0)
    assert costs.order_quantity_admitted(d, 1, opening=False, opened_today=cap or 0)
    if cap:
        assert not costs.order_quantity_admitted(d, minimum, opening=True, opened_today=cap - minimum + 1)
    with pytest.raises(BacktestError, match="ORDER_RULES_UNVERIFIED"):
        reviewed_terms(source, "60m")
    values["max_order_quantity"] = "1000"
    with pytest.raises(BacktestError, match="ORDER_RULES_UNVERIFIED"):
        reviewed_terms(source, "30m")


def test_dated_warmup_is_signal_only_but_includes_outgoing_close_costs():
    from app.backtest_center.native_signal_bars import execution_days

    days = tuple((NOW + timedelta(days=i)).date() for i in range(4))
    packet = NS(days=dict.fromkeys(days))
    for product in ("rb", "ur"):
        config = NS(strategy_id="bd_luyao", product=product, start=days[2], signal_frequency="30m")
        assert execution_days(config, packet) == days[2:]
        config.strategy_id = "newow_trend"
        assert execution_days(config, packet) == days


def test_czce_null_alone_does_not_prove_no_cap(monkeypatch, tmp_path):
    import json
    from hashlib import sha256
    from datetime import date

    from app.backtest_center import bd_luyao_terms as rules
    from app.backtest_center.historical_plus_costs import COMBINED_COST_INDEX_SHA256
    from app.backtest_center.plus_costs import DatedCosts

    contract, d = "UR2601", date(2025, 11, 3)
    values = dict(contract=contract, trading_date=d.isoformat(), min_order_quantity="1", max_order_quantity=None)
    archived = NS(index_sha256=COMBINED_COST_INDEX_SHA256, rows={d: values}, verify_unchanged=lambda: None)
    source = DatedCosts(None, "a", "b", {d: {}}, {}, contract, "id", (), {}, historical_costs=archived)
    p = tmp_path / "reviewed.json"
    p.write_bytes(rules.limit_file(contract).read_bytes())
    monkeypatch.setattr(rules, "limit_file", lambda _: p)
    valid = rules.reviewed_terms(source, "30m")
    valid.verify_unchanged()
    data = json.loads(p.read_bytes())
    data["trading_days"][d.isoformat()]["reference_limit"] = "2000"
    p.write_text(json.dumps(data))
    with pytest.raises(BacktestError, match="COST_PROFILE_CHANGED_DURING_RUN"):
        valid.verify_unchanged()
    with pytest.raises(BacktestError, match="DAILY_OPENING_LIMIT_UNVERIFIED"):
        rules.reviewed_terms(source, "30m")
    # Even a new digest cannot admit contradictory exchange tables.
    monkeypatch.setitem(rules.UR, contract, sha256(p.read_bytes()).hexdigest())
    with pytest.raises(BacktestError, match="DAILY_OPENING_LIMIT_UNVERIFIED"):
        rules.reviewed_terms(source, "30m")


def test_entire_czce_rule_archive_is_readable_and_verifiable():
    import json
    from datetime import date
    from app.backtest_center import bd_luyao_terms as rules
    from app.backtest_center.historical_plus_costs import COMBINED_COST_INDEX_SHA256
    from app.backtest_center.plus_costs import DatedCosts

    dates = 0
    for contract in rules.UR:
        proof = json.loads(rules.limit_file(contract).read_bytes())
        rows = {
            date.fromisoformat(day): dict(
                contract=contract, trading_date=day, min_order_quantity="4" if contract == "UR2405" else "1",
                max_order_quantity=facts["clearing_limit"].replace(",", "") or None,
            ) for day, facts in proof["trading_days"].items()
        }
        archive = NS(index_sha256=COMBINED_COST_INDEX_SHA256, rows=rows)
        profile = DatedCosts(None, "a", "b", rows, {}, contract, "id", (), {}, historical_costs=archive)
        checked = rules.reviewed_terms(profile, "30m")
        assert checked.order_terms_sha256 == rules.UR[contract] and checked.quantity_limits.keys() == rows.keys()
        dates += len(rows)
    assert dates == 714
