from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_discipline as rules
from scripts.research import subing_original_discipline as witness


ACCOUNT = "isolated-test-account"
DAY = date(2026, 3, 10)
NIGHT = datetime.fromisoformat("2026-03-09T21:00:00+08:00")
MIN = timedelta(minutes=1)


def event(*, offset=1, clock=NIGHT, day=DAY, equity=D(1000), quantity=0, pending=()):
    at = clock + offset * MIN
    session = rules.SessionProof(day, clock, clock + 60 * MIN, NIGHT - MIN, "verified-session")
    ledger = rules.LedgerReading(ACCOUNT, day, at, "projected-ledger", rules.EQUITY_NET, D(1000), equity, quantity, pending)
    budget = rules.DailyBudget(ACCOUNT, D(100), rules.EQUITY_NET, NIGHT - MIN, "given-offline-daily-risk")
    return rules.DisciplineEvent(ACCOUNT, "jm", at, f"{clock.isoformat()}:{offset}", session, ledger, budget)


def qualified(tick, *, trigger=False):
    plan = rules.original.plan_initial_stop(
        contract="JM2605", frequency="15m", side="LONG", entry_reference=D(100), stop_price=D(95),
        risk_budget=D(500), multiplier=D(60), confirmed_at=tick.at - (MIN / 2), opening_at=tick.at,
        source_identity="given-stop",
    )
    day = tick.ledger.trading_day
    return replace(tick, entry=rules.FreshEntry("jm", day, tick.at, "given-independent-entry",
                                               "JM2605", "15m", "LONG", "TREND", True, True, plan),
                   streak=rules.StreakReading("jm", day, tick.at, "given-certified-streak", trigger))


def test_inclusive_daily_limit_and_same_trading_day_across_natural_midnight():
    state = rules.initial_state(ACCOUNT)
    at_limit = qualified(event(equity=D(900), quantity=4, pending=("clear-4",)))
    halted = rules.advance(state, at_limit)
    assert halted.status == "EXIT_OBLIGATION_FIRST" and halted.daily_loss == D(100)
    assert halted.state.rules.daily_halt_on == DAY and halted.state.rules.account_clear_pending
    # The day session is later on the calendar but belongs to the same exchange trading day.
    morning = NIGHT + 12 * 60 * MIN
    resumed = qualified(event(clock=morning, equity=D(1020)))
    restored = rules.advance(halted.state, replace(resumed, ledger=replace(resumed.ledger, resolved_exits=("clear-4",))))
    assert restored.daily_loss == 0 and restored.status == "DAILY_NEW_ENTRY_BLOCKED"
    assert not restored.state.rules.account_clear_pending


def test_missing_execution_and_partial_exit_cannot_release_account_after_rollover():
    stop = rules.advance(rules.initial_state(ACCOUNT), event(equity=D(890), quantity=4, pending=("working-clear",)))
    after = qualified(event(clock=NIGHT + 1440 * MIN, day=DAY + timedelta(days=1), quantity=2, pending=("working-clear",)))
    assert rules.advance(stop.state, after).status == "EXIT_OBLIGATION_FIRST"
    unknown = replace(after, ledger=replace(after.ledger, quantity=None, pending_exits=None))
    remains = rules.advance(stop.state, unknown)
    assert remains.status == "EXIT_OBLIGATION_FIRST" and remains.state.pending_exits == ("working-clear",)
    # An empty working order list while a holding remains does not certify satisfaction of the account clear.
    canceled = replace(after, ledger=replace(after.ledger, pending_exits=()))
    assert rules.advance(stop.state, canceled).status == "EXIT_OBLIGATION_FIRST"
    proven_closed_order = replace(canceled, ledger=replace(canceled.ledger, resolved_exits=("working-clear",)))
    assert rules.advance(stop.state, proven_closed_order).status == "ACCOUNT_CLEAR_PENDING"
    verified_close = qualified(event(offset=2, clock=NIGHT + 1440 * MIN, day=DAY + timedelta(days=1)))
    verified_close = replace(verified_close, ledger=replace(verified_close.ledger, resolved_exits=("working-clear",)))
    assert rules.advance(remains.state, verified_close).status == "ENTRY_RECHECK_ALLOWED"


def test_exchange_session_or_eligibility_cannot_be_assumed_after_next_day():
    stop = rules.advance(rules.initial_state(ACCOUNT), event(equity=D(890)))
    clock, day = NIGHT + 1440 * MIN, DAY + timedelta(days=1)
    next_day = qualified(event(clock=clock, day=day))
    assert rules.advance(stop.state, replace(next_day, session=None)).status == "WAIT_SESSION_CLOCK"
    assert rules.advance(stop.state, replace(next_day, entry=None, streak=None)).status == "WAIT_RISK_FACTS"
    no_book = replace(next_day, ledger=replace(next_day.ledger, quantity=None, pending_exits=None))
    assert rules.advance(stop.state, no_book).status == "WAIT_LEDGER_RECONCILIATION"
    for offset in (0, 60):
        closed = rules.advance(stop.state, qualified(event(clock=clock, day=day, offset=offset)))
        assert closed.status == "SESSION_CLOSED_OR_AT_BOUNDARY"
    delayed_session = replace(next_day, session=replace(next_day.session, known_at=next_day.at + MIN))
    assert rules.advance(stop.state, delayed_session).status == "WAIT_SESSION_CLOCK"
    assert rules.advance(stop.state, next_day).status == "ENTRY_RECHECK_ALLOWED"


def test_streak_needs_certified_trigger_and_strictly_later_fresh_entry():
    paused = rules.advance(rules.initial_state(ACCOUNT), qualified(event(), trigger=True))
    blocked = "PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK"
    assert paused.status == blocked
    assert rules.advance(paused.state, qualified(event(offset=5))).status == blocked
    next_day = qualified(event(clock=NIGHT + 1440 * MIN, day=DAY + timedelta(days=1)))
    old = replace(next_day, entry=replace(next_day.entry, known_at=NIGHT + MIN))
    assert rules.advance(paused.state, old).status == blocked
    recent_same_session = replace(next_day, entry=replace(next_day.entry, known_at=next_day.at - MIN / 2))
    assert rules.advance(paused.state, recent_same_session).status == blocked
    unclear = replace(next_day, entry=replace(next_day.entry, independently_qualified=None))
    assert rules.advance(paused.state, unclear).status == blocked
    reviewed = rules.advance(paused.state, next_day)
    assert reviewed.status == "ENTRY_RECHECK_ALLOWED"
    assert reviewed.state.rules.product_halts == (("jm", DAY),)


def test_budget_metric_and_clock_proof_cannot_be_replaced_by_other_values():
    tick = qualified(event(equity=D(900)))
    original = rules.initial_state(ACCOUNT)
    for changed in (replace(tick, budget=replace(tick.budget, approved_at=tick.at + MIN)),
                    replace(tick, ledger=replace(tick.ledger, basis="EXIT_RECEIPT_NET")),
                    replace(tick, ledger=replace(tick.ledger, known_at=tick.at - MIN)),
                    replace(tick, ledger=replace(tick.ledger, equity=None))):
        result = rules.advance(original, changed)
        assert result.status == "WAIT_RISK_FACTS" and result.daily_loss is None
    conflict = replace(tick, ledger=replace(tick.ledger, trading_day=DAY + timedelta(days=1)))
    with pytest.raises(ValueError, match="ORIGINAL_LEDGER_DISCIPLINE_DAY_CONFLICT"):
        rules.advance(original, conflict)


def test_duplicate_receipt_is_idempotent_and_identity_conflicts_fail_closed():
    tick = event(equity=D(880), quantity=3, pending=("exit-rest",))
    first = rules.advance(rules.initial_state(ACCOUNT), tick)
    assert first == rules.advance(first.state, tick)
    with pytest.raises(ValueError, match="ORIGINAL_LEDGER_DISCIPLINE_EVENT_IDENTITY"):
        rules.advance(first.state, replace(tick, ledger=replace(tick.ledger, equity=D(1000))))
    with pytest.raises(ValueError, match="ORIGINAL_LEDGER_DISCIPLINE_EVENT_IDENTITY"):
        rules.advance(first.state, replace(tick, at=tick.at + MIN))


def test_technical_exit_requires_its_journal_resolution_not_an_empty_working_list():
    outstanding = rules.advance(rules.initial_state(ACCOUNT), event(quantity=4, pending=("technical-reduce",)))
    missing = qualified(event(offset=2, quantity=4))
    waiting = rules.advance(outstanding.state, missing)
    assert waiting.status == "EXIT_OBLIGATION_FIRST" and waiting.state.pending_exits == ("technical-reduce",)
    solved = qualified(event(offset=3, quantity=3))
    solved = replace(solved, ledger=replace(solved.ledger, resolved_exits=("technical-reduce",)))
    observed = rules.advance(waiting.state, solved)
    assert observed.status == "ENTRY_RECHECK_ALLOWED" and not observed.state.pending_exits


@pytest.mark.skipif(not (witness.CLOCK_REPORTS / "development-daily_cap.json").exists(),
                    reason="Already opened Clock 08 archive unavailable")
def test_replays_preexisting_real_market_ledgers_without_new_orders():
    found = witness.replay()
    pressure = found["pressure"]
    assert pressure["pressure_policy"]["day_loss_limit"] == "500"
    assert pressure["base_policy"]["day_loss_limit"] == "20000"
    assert "RESEARCH_DAY_LOSS_LIMIT" in pressure["pressure_close"]["decision_id"]
    assert pressure["base_close"]["fill_at"] != pressure["pressure_close"]["fill_at"]
    checkpoints = found["checkpoints"]
    assert [row["status"] for row in checkpoints["actual_pressure_checkpoints"]] == [
        "EXIT_OBLIGATION_FIRST", "DAILY_NEW_ENTRY_BLOCKED", "DAILY_NEW_ENTRY_BLOCKED", "WAIT_RISK_FACTS",
    ]
    assert checkpoints["if_missing_execution_reconciliation"][2]["status"] == "EXIT_OBLIGATION_FIRST"
    assert checkpoints["if_fresh_independent_entry_facts_provided"][-1]["status"] == "ENTRY_RECHECK_ALLOWED"
    assert checkpoints["if_certified_streak_trigger_provided"][1]["status"] == "PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK"
    assert found["training"]["loss_diagnostics"]["closed_rounds"] == 9
    assert found["training"]["loss_diagnostics"]["exit_receipts"] == 13
    assert found["training"]["loss_diagnostics"]["trigger_under_original_streak_method"] is None
    assert found["new_simulated_orders"] == found["real_fills"] == 0
