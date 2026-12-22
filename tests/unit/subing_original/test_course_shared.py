"""Small contract tests for pre-trade risk and one-account receipt reconciliation."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from app.backtest_center.signed_account import SignedWitness
from scripts.research.subing_course_shared import (
    SharedBoard, SharedLeg, SharedRun, _admission, _breach, _rank,
)

NOW = datetime.fromisoformat("2025-07-01T09:02:00+08:00")
DAY = NOW.date()
RANK = {str(DAY): {"ap": 2, "jm": 1, "cj": 2, "cf": None}}
LIMITS = {"max_positions": 5, "max_margin": "0.70", "rank": RANK}


def test_same_clock_order_ties_and_no_rank_are_deterministic():
    assert sorted(("cf", "cj", "ap", "jm"), key=lambda p: _rank(RANK, DAY, p)) == ["jm", "ap", "cj", "cf"]
    with pytest.raises(ValueError, match="PORTFOLIO_RANK"):
        _rank({str(DAY): {"jm": 0}}, DAY, "jm")


def test_pretrade_limit_includes_reservations_and_costs():
    cap = D(1_000_000)
    assert _admission(LIMITS, cap, D(650_000), set(), "jm", D(50_000), D(0)) is None
    assert _admission(LIMITS, cap, D(650_000), set(), "jm", D(50_000), D("0.1")) == "PORTFOLIO_MARGIN_LIMIT"
    assert _admission(LIMITS, cap, D(0), {"jm"}, "jm", D(1), D(0)) == "PORTFOLIO_ALREADY_HELD"
    assert _admission(LIMITS, cap, D(0), set("abcde"), "jm", D(1), D(0)) == "PORTFOLIO_POSITION_LIMIT"


def test_dispatch_reserves_first_success_and_does_not_release_pending_exits():
    run = object.__new__(SharedRun)
    run.snapshot, run.queue = LIMITS, []
    run.equity, run.margin, run.frozen = D(1_000_000), D(400_000), D(10_000)
    run.held, run.reserved = {"a", "b", "c"}, {"d"}
    run.protected, run.halt_day = {}, None
    sent, rejected = [], []

    def enqueue(p):
        def dispatch(*args):
            sent.append(p)
            leg.orders[1] = "accepted"

        leg = Obj(config=Obj(product=p), reserve=lambda *args: (D(20_000), D(100)),
                  dispatch=dispatch, orders={}, cancel_entry=lambda at, reason: rejected.append((p, reason)))
        attempt = dict(signal_available_at="2025-07-01T09:01:02+08:00", order_reference_price="1250")
        run.queue.append((leg, Obj(end=NOW), attempt, 4, "SHORT"))

    for p in ("ap", "cj", "jm"):
        enqueue(p)
    run._send(DAY, NOW)
    assert sent == ["jm"]
    assert rejected == [("ap", "PORTFOLIO_POSITION_LIMIT"), ("cj", "PORTFOLIO_POSITION_LIMIT")]
    assert run.queue[0][2]["committed"] == "430000"


def test_shared_submission_keeps_other_positions_on_the_native_price_board():
    board = SharedBoard(Obj(get_last_price=lambda contract: 77))
    with board.freeze("JM2509", D(99)):
        assert board.get_last_price("JM2509") == 99
        assert board.get_last_price("AP2510") == 77
    assert board.get_last_price("JM2509") == 77


def test_day_loss_includes_realized_losses_even_if_already_flat():
    run = object.__new__(SharedRun)
    run.previous = D(1_000_000)
    run.snapshot, run.fraction = LIMITS, D(".70")
    run.held, run.stops, run.protected = set(), [], {}
    run.positions = lambda: {}
    run.halt_day = None
    run.peak_positions, run.peak_margin = 0, D(0)
    run._observe_risk(DAY, NOW, D(950_000), D(0))
    assert run.halt_day == DAY and run.stops[0]["reason"] == "PORTFOLIO_DAY_LOSS"
    run._observe_risk(DAY, NOW, D(1_000_000), D(0))
    assert run.halt_day == DAY and len(run.stops) == 1
    assert _breach(D(1_000_000), D(1_000_000), D(700_001), D(".70")) == "PORTFOLIO_MARGIN_BREACH"


def test_open_guard_rechecks_gap_against_combined_margin_and_preserves_other_guards():
    run = object.__new__(SharedRun)
    cancelled = []
    run.env = Obj(calendar_dt=NOW, trading_dt=NOW, broker=Obj(cancel_order=cancelled.append))
    run.priority, run.snapshot = {DAY: ["jm", "cj"]}, LIMITS
    run.held, run.margin, run.equity = set(), D(690000), D(1000000)
    run.halt_day, run.protected = None, {}
    run.books = {}
    for p in ("jm", "cj"):
        order = Obj(is_final=lambda: False, product=p)
        child = dict(position_effect="OPEN", direction="LONG", quantity=4)
        if p == "cj":
            child["candidate_guard"] = "FIRST_CANDIDATE_ZERO_VOLUME"
        leg = Obj(config=Obj(product=p), orders={0: (order, child, {})}, guard=lambda at: None,
                  reserve=lambda d, price, side, qty: (price * qty, D(3)),
                  packet=Obj(minutes={NOW: Obj(open=D(3000))}))
        run.books[p] = Obj(active=0, legs=[leg])
    run.before_bar(None)
    assert [order.product for order in cancelled] == ["jm"]
    assert run.books["jm"].legs[0].orders[0][1]["candidate_guard"] == "PORTFOLIO_MARGIN_LIMIT"


def test_two_open_legs_have_one_capital_and_settle_against_actual_native_account():
    run = object.__new__(SharedRun)
    run.books, run.capital, run.config = {}, D(1_000_000), Obj(contract="X")
    facts = Obj(settlement=D(110), pre_settlement_close=D(108))
    for name, side in (("X", 1), ("Y", -1)):
        witness = SignedWitness(run.capital, name, 10)
        witness.open({"quantity": 2}, DAY, D(3), D(100 if side > 0 else 120), "anchor", side)
        terms = Obj(margin_at_settlement={DAY: dict(long_margin_ratio=".10", short_margin_ratio=".20")})
        leg = Obj(contract=name, multiplier=10, witness=witness, packet=Obj(days={DAY: facts}), costs=terms)
        run.books[name] = Obj(active=0, legs=[leg])
    run.positions = lambda: {"X": 2, "Y": -2}
    account = Obj(total_value=1_000_394, margin=660, cash=999_734, frozen_cash=0)
    run.env = Obj(get_account=lambda key: account)
    assert D(run._reconcile(DAY, True)["equity"]) == account.total_value
    account.total_value += 1
    with pytest.raises(ValueError, match="PLUS_DECIMAL_RECONCILIATION_FAILED"):
        run._reconcile(DAY, True)


def test_reserve_never_applies_negative_slippage_cost_to_a_short():
    leg = object.__new__(SharedLeg)
    leg.config = Obj(product="jm", slippage_ticks=2, commission_multiplier=D(1))
    leg.multiplier = 60
    leg.rates = {DAY: dict(scheme="BY_VOLUME", OPEN=D(3), short_margin=D(".1"))}
    margin, costs = leg.reserve(DAY, D(1000), "SHORT", 4)
    assert margin == 24000 and costs == 252


def test_compact_risk_minutes_preserve_verified_fields_and_reject_price_drift():
    from guiyi_quant.subing_inputs import ExecutionBar, StrategyBar
    from guiyi_quant.subing_original.account import ExecutionMinute
    from scripts.research.subing_dynamic_portfolio import RiskMinutes
    from scripts.research.subing_v5_batch import native_facts

    key = "JM2509"
    start = NOW - timedelta(minutes=2)
    packet = Obj(slice_hash="packet", minutes={},
                 days={DAY: Obj(previous_settlement=D(900), limit_up=D(1100), limit_down=D(800))})
    costs = Obj(contract=key, rows_sha256="costs",
                rows={DAY: dict(commission_type="by_volume", open_commission="1", close_commission="2",
                                close_commission_today="2", long_margin_ratio=".10", short_margin_ratio=".12")})
    facts = native_facts("jm", DAY, packet, costs)
    inputs, marks = [(Obj(contract=key), packet, costs)], {}
    for i in (1, 2):
        at, px = (start + timedelta(minutes=i)).astimezone(timezone.utc), D(900 + i)
        bar = StrategyBar("jm", key, "1m", at, DAY, px, px, px, px, D(i), None, "packet:" + at.isoformat(),
                          at, session_open_at=start, session_close_at=NOW)
        marks[key, at] = ExecutionMinute(ExecutionBar(bar, facts), at, start, True, 1, 10)
        packet.minutes[at] = Obj(end=at, open=px, high=px, low=px, close=px, volume=i, open_interest=None,
                                 session=Obj(start=start))
    packed = RiskMinutes(inputs, marks)
    assert packed[key, NOW] == marks[key, NOW]
    packet.minutes[NOW].volume = 0
    with pytest.raises(ValueError, match="PORTFOLIO_MINUTE_DRIFT"):
        RiskMinutes(inputs, marks)


def test_loss_revokes_unsent_close_signal_and_new_openings_across_the_day_boundary():
    run = object.__new__(SharedRun)
    revoked = []
    pending = dict(role="OPEN", signal_available_at=(NOW + timedelta(seconds=2)).isoformat())
    leg = Obj(pending=pending, orders={}, cancel_entry=lambda at, reason: revoked.append((at, reason)))
    run.queue, run.books = [leg], {"jm": Obj(legs=[leg], active=0)}
    run.halt_day, run.protected = DAY, {}
    run._cancel_halted(DAY, NOW)
    assert not run.queue and revoked == [(NOW + timedelta(seconds=2), "PORTFOLIO_HALTED")]
    leg.pending["role"] = "CLEAR"
    run._cancel_halted(DAY, NOW)
    assert len(revoked) == 1


def test_native_guard_uses_shared_balance_without_changing_witness_cash(monkeypatch):
    from scripts.research.subing_course_receipts import DatedLeg

    leg = object.__new__(SharedLeg)
    book = Obj(cash=D(120000))
    leg.orders = {}
    leg.manager = Obj(policy=Obj(book=book, staged=False), parent=Obj(equity=D(910000)))
    observed = []
    monkeypatch.setattr(DatedLeg, "guard", lambda self, at: observed.append(book.cash))
    leg.guard(NOW)
    assert observed == [D(910000)] and book.cash == D(120000)


def test_top_up_needs_existing_held_product_and_margin_but_no_sixth_slot():
    occupied = {"jm", "i", "v", "sa", "ap"}
    assert _admission(LIMITS, D(1000000), D(500000), occupied, "jm", D(50000), D(20), adding=True) is None
    assert _admission(LIMITS, D(1000000), D(690000), occupied, "jm", D(50000), D(20),
                      adding=True) == "PORTFOLIO_MARGIN_LIMIT"
    assert _admission(LIMITS, D(1000000), D(500000), occupied, "ma", D(50000), D(20),
                      adding=True) == "PORTFOLIO_NO_BASE"


def test_superseded_unsubmitted_add_preserves_account_clear():
    run = object.__new__(SharedRun)
    manager = Obj(queued_add="top-up")
    book = Obj(pending_exits={"key": "exit"}, pending_opens={"key": "top-up"})
    policy = Obj(book=book, managers={"key": manager})
    leg = Obj(manager=Obj(policy=policy), pending={"role": "CLEAR"}, contract="key")
    attempt = dict(add_to="position", decision="top-up")
    run.queue = [(leg, None, attempt, 2, "SHORT")]
    run._revoke_adds()
    assert not run.queue and not book.pending_opens and not manager.queued_add
    assert book.pending_exits == {"key": "exit"} and attempt["reason"] == "ADD_REVOKED"


def test_mark_before_admission_releases_only_the_already_closed_sleeve():
    run = object.__new__(SharedRun)
    run.snapshot, run.previous, run.equity = LIMITS, D(1000000), D(1000000)
    run.halt_day, run.protected, run.fraction, run.last_at = None, {}, D(".70"), None
    run.held, run.reserved, run.queue = set("abcde"), {"x"}, []
    run.peak_margin, run.cash_min, run.peak_positions, run.steps = D(0), D(1000000), 0, 0
    run.stream = None
    run.config = Obj(contract="X")
    account = Obj(cash=740000, margin=235000, frozen_cash=0, total_value=975000)
    run.env = Obj(calendar_dt=NOW, trading_dt=NOW, get_account=lambda key: account)
    run.schedules = {DAY: {}}
    run.books = {p: Obj(active=0, legs=[Obj(witness=Obj(side=int(p in "abcd")), orders={})])
                 for p in "abcdex"}
    observed = []
    run._send = lambda day, at: observed.append((run.held, run.reserved, run.margin, run.equity))
    run.handle_bar(None, {})
    assert observed == [(set("abcd"), set(), D(235000), D(975000))]


def test_daily_audit_reconstructs_expense_margin_positions_and_rejects_orphans():
    from copy import deepcopy
    from scripts.research.subing_dynamic_portfolio import _inventory

    key, day = "JM2509", str(DAY)
    facts = Obj(previous_settlement=D(900), pre_settlement_close=D(1020), settlement=D(1010))
    margin = {DAY: {"long_margin_ratio": ".10"}}
    leg = Obj(contract=key, packet=Obj(days={DAY: facts}), execution_days=(DAY,),
              costs=Obj(rows=margin, margin_at_settlement=margin))
    books = {"jm": Obj(legs=[leg], days={DAY: leg})}
    fill = dict(contract=key, trading_day=day, side="BUY", position_effect="OPEN", price="1000",
                native_fill_at=NOW.isoformat(), quantity=1, fee="3")
    mark = dict(contract=key, previous_settlement="900", settlement="1010", gross="600", fees="3",
                previous_quantity=0, quantity=1, net="597")

    def account(equity, required, cash):
        return dict(equity=equity, margin=required, positions={key: 1},
                    native=dict(total_value=equity, margin=required, cash=cash, frozen_cash="0"))

    daily = dict(day=day, marks={"jm": [mark]}, changes={"jm": "597"},
                 pre=account("1001197", "6120", "993877"), after=account("1000597", "6060", "994537"))
    snapshot = dict(capital=1000000, max_positions=5)
    result = dict(attempts=[], fills=[fill], trades=[], daily=[daily], min_cash="993877",
                  peak_positions=1, peak_margin_pct="0.62")
    _inventory(result, books, snapshot)
    for change in (
        lambda r: r["daily"][0]["after"].update(positions={"JM9999": -500}),
        lambda r: r["daily"][0]["marks"].clear(),
        lambda r: r["daily"][0]["marks"]["jm"][0].update(fees="2"),
        lambda r: r["daily"][0]["pre"]["native"].update(cash="1001197"),
        lambda r: r["daily"][0]["changes"].update(jm="100"),
        lambda r: r["trades"].append(dict(contract="JM9999")),
        lambda r: r.update(min_cash="-1000"),
        lambda r: r.update(peak_positions=99),
    ):
        invalid = deepcopy(result)
        change(invalid)
        with pytest.raises(ValueError, match="PORTFOLIO_"):
            _inventory(invalid, books, snapshot)


def test_staged_candidate_binds_half_percent_to_actual_shared_start(monkeypatch):
    from scripts.research.subing_dynamic_management import Leg

    leg = object.__new__(SharedLeg)
    leg.packet = Obj(minutes={NOW: Obj(session=Obj(day=DAY))})
    book = Obj(cash=D(1500000), day_start=D(975000), day=DAY)
    parent = Obj(previous=D(975000), equity=D(980000))
    leg.manager = Obj(policy=Obj(book=book, staged=True), parent=parent)
    attempt = {"add_to": "earlier-open"}
    leg.orders = {"topup": (None, {"position_effect": "OPEN"}, attempt)}
    observed = []
    monkeypatch.setattr(Leg, "guard", lambda self, at: observed.append(book.cash))
    leg.guard(NOW)
    assert observed == [parent.equity] and book.cash == D(1500000)
    assert D(attempt["budget_start"]) == 975000 and D(attempt["risk_budget"]) == D("4875")
    book.day_start = D(1000000)
    with pytest.raises(ValueError, match="PORTFOLIO_BUDGET_DAY"):
        leg.guard(NOW)
    assert book.cash == D(1500000)
