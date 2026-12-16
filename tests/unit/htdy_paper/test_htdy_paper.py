"""Local HTDY policy, pricing, day journal, integrity and replay invariants."""
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
import sqlite3

import pytest

from guiyi_quant.htdy_paper import ExecutionMinute, Observation, local_fill, decide
from guiyi_quant.htdy_paper.journal import append, inspect, journal
from guiyi_quant.paper import FeeSchedule


END = datetime(2026, 12, 16, 13, 10, tzinfo=UTC)
DAY = date(2026, 12, 17)
SECOND = timedelta(seconds=1)
SIGNAL = Observation("B", "observed", "a" * 64, "ZN2701", "5m", DAY, END,
                     END + 3 * SECOND, END + 4 * SECOND, ("sell",))
RISK = dict(activation=END - SECOND, position=0, pending=False, minimum=1, maximum=25,
            equity=D(200000), available=D(120000), margin=D(80000), reserved=D(0),
            opening_margin=D(10000), opening_fee=D(3), margin_limit=D(".5"), as_of=END + 5 * SECOND)
BAR = ExecutionMinute("ZN2701", DAY, END + 180 * SECOND, END + 183 * SECOND,
                      D(20000), D(19995), D(20010), D(2), D(18000), D(22000), D(5), 1,
                      D(5), True, "one_minute", "spec")
FEES = FeeSchedule(D(0), D(3), D(0), D(4), D(0), D(5), "cost")
CLOCK = dict(intent_at=END + 60 * SECOND, ordered_at=END + 120 * SECOND,
             expected_end=BAR.bar_end, fees=FEES, entry_day=None)


def test_cutoff_activation_and_profile():
    with pytest.raises(ValueError, match="CLOCK"):
        replace(SIGNAL, seen=END + SECOND)
    with pytest.raises(ValueError, match="UNPROVEN"):
        replace(SIGNAL, group="A")
    with pytest.raises(ValueError, match="UNPROVEN"):
        replace(SIGNAL, directions=("buy", "sell"))
    with pytest.raises(ValueError, match="ACTIVATION"):
        decide(SIGNAL, **{**RISK, "activation": END})
    with pytest.raises(ValueError, match="ACTIVATION"):
        decide(SIGNAL, **{**RISK, "as_of": END + 2 * SECOND})


def test_minimum_reservations_and_exit_priority():
    assert decide(SIGNAL, **RISK).delta == -1
    assert decide(SIGNAL, **{**RISK, "minimum": 8}).delta == -8
    assert decide(SIGNAL, **{**RISK, "position": -1}).reason == "NO_STACK"
    assert decide(SIGNAL, **{**RISK, "pending": True}).reason == "PENDING"
    assert decide(SIGNAL, **{**RISK, "reserved": D(10000)}).reason == "MARGIN_CAP"
    assert decide(SIGNAL, **{**RISK, "available": D(10000)}).reason == "FREE_CASH"
    close = decide(SIGNAL, **{**RISK, "position": 8, "available": D(0)})
    assert (close.role, close.target, close.delta) == ("REVERSE_CLOSE", 0, -8)


def test_short_open_buy_to_close_minute_and_fee():
    opening = decide(SIGNAL, **RISK)
    fill = local_fill(opening, BAR, **CLOCK)
    assert fill["price"] == D(19995) and fill["fee"] == D(3) and fill["signed_quantity"] == -1
    close = decide(replace(SIGNAL, directions=("buy",)), **{**RISK, "position": -1})
    close_today = local_fill(close, BAR, **{**CLOCK, "entry_day": DAY})
    assert close_today["price"] == D(20005) and close_today["fee"] == D(5)
    prior = local_fill(close, BAR, **{**CLOCK, "entry_day": DAY - timedelta(days=1)})
    assert prior["fee"] == D(4)
    assert local_fill(opening, replace(BAR, slippage_ticks=2), **CLOCK) is None
    assert local_fill(opening, replace(BAR, volume=D(0)), **CLOCK) is None
    with pytest.raises(ValueError, match="CLOCK"):
        local_fill(opening, BAR, **{**CLOCK, "intent_at": END})
    with pytest.raises(ValueError, match="CLOCK"):
        local_fill(opening, BAR, **{**CLOCK, "expected_end": BAR.bar_end - 60 * SECOND})
    with pytest.raises(ValueError, match="UNBOUND"):
        local_fill(opening, replace(BAR, contract="ZN2702"), **CLOCK)


def test_restart_idempotence_and_atomicity(tmp_path):
    path = tmp_path / "ledger" / "events.db"
    header = {"group": "B"}
    events = [("1", {"a": 1}), ("2", {"b": 2})]
    with journal(path) as db:
        append(db, header, events[:1])
    with journal(path) as db:
        tip = append(db, header, events)
        assert tip == append(db, header, events)
        with pytest.raises(sqlite3.IntegrityError):
            append(db, header, events + [("3", {}), ("3", {})])
        assert inspect(db, header) == (events, tip)
        with pytest.raises(ValueError, match="TRUNCATED"):
            append(db, header, events[:1])
        with pytest.raises(ValueError, match="CONFLICT"):
            append(db, header, [events[0], ("2", {})])
        with pytest.raises(ValueError, match="DIVERGED"):
            inspect(db, {"group": "A"})
        db.execute("UPDATE events SET body='{}' WHERE seq=1")
        with pytest.raises(ValueError, match="DIVERGED"):
            inspect(db, header)


def test_never_follow_ledger_symlink(tmp_path):
    target = tmp_path / "source"
    target.write_bytes(b"unchanged")
    path = tmp_path / "link"
    path.symlink_to(target)
    with pytest.raises(ValueError, match="PRIVATE_PATH"):
        with journal(path):
            pass
    assert target.read_bytes() == b"unchanged"


def test_session_open_mark_close_retry_then_recheck_and_settle():
    from guiyi_quant.htdy_paper.session import Account, Terms

    account = Account("B", END - SECOND, D(".5"), 1)
    terms = Terms("ZN2701", DAY, END, "spec", 1, 25, D(5), D(5), D(".1"),
                  D(18000), D(22000), FEES)
    state, d = account.plan(SIGNAL, terms, now=CLOCK["intent_at"], expected_end=BAR.bar_end)
    assert d.delta == -1 and state.frozen == D(11003)
    with pytest.raises(ValueError, match="DUPLICATE"):
        state.plan(SIGNAL, terms, now=CLOCK["intent_at"], expected_end=BAR.bar_end)
    held, fill = state.execute(BAR)
    assert fill["signed_quantity"] == -1 and held.equity == D(199997) and held.frozen == 0
    marked, report = held.mark(day=DAY, at=END + 200 * SECOND,
                               marks={"ZN2701": (D(19900), D(".1"))}, source_id="mtm", settlement=False)
    assert report["equity"] == D(200472) and marked.margin == D(9950) and marked.available == D(190047)
    long = replace(SIGNAL, source_id="opposite", end=END + 300 * SECOND, confirmed=END + 303 * SECOND,
                   seen=END + 304 * SECOND, directions=("buy",))
    bar2 = replace(BAR, source_id="bar2", bar_end=END + 480 * SECOND, confirmed_at=END + 483 * SECOND,
                   volume=D(0))
    state, close = marked.plan(long, terms, now=END + 360 * SECOND, expected_end=bar2.bar_end)
    assert close.target == 0
    with pytest.raises(ValueError, match="MARK_INCOMPLETE"):
        state.mark(day=DAY, at=END + 420 * SECOND,
                   marks={"ZN2701": (D(19900), D(".1"))}, source_id="bad", settlement=True)
    with pytest.raises(ValueError, match="EXIT_REQUIRES"):
        state.execute(bar2)
    retry = replace(BAR, source_id="bar3", bar_end=END + 600 * SECOND, confirmed_at=END + 603 * SECOND)
    state, miss = state.execute(bar2, retry_end=retry.bar_end)
    assert miss is None and state.positions and state.pending
    flat, close_fill = state.execute(retry)
    assert close_fill["fee"] == 5 and flat.equity == D(199942) and not flat.positions
    next_bar = replace(BAR, source_id="bar4", bar_end=END + 720 * SECOND, confirmed_at=END + 723 * SECOND)
    state, reopen = flat.plan(long, terms, now=END + 604 * SECOND, expected_end=next_bar.bar_end)
    assert reopen.delta == 1 and state.frozen == 11003
    holding, _ = state.execute(next_bar)
    settled, result = holding.mark(day=DAY, at=END + 800 * SECOND, marks={"ZN2701": (D(20105), D(".1"))},
                                   source_id="s", settlement=True)
    assert result["equity"] == D(200439) and settled.balance == settled.equity and settled.unrealized == 0
    with pytest.raises(ValueError, match="SETTLEMENT_GAP"):
        settled.mark(day=DAY, at=END + 900 * SECOND, marks={"ZN2701": (D(20105), D(".1"))},
                     source_id="s", settlement=True)


def test_concurrent_products_share_opening_budget():
    from guiyi_quant.htdy_paper.session import Account, Terms

    account = Account("B", END - SECOND, D(".10"), 1)
    terms = Terms("ZN2701", DAY, END, "spec", 1, 25, D(5), D(5), D(".1"),
                  D(18000), D(22000), FEES)
    state, _ = account.plan(SIGNAL, terms, now=CLOCK["intent_at"], expected_end=BAR.bar_end)
    al = replace(SIGNAL, contract="AL2701", period="60m", source_id="al")
    state, rejection = state.plan(al, replace(terms, contract="AL2701"),
                                  now=CLOCK["intent_at"], expected_end=BAR.bar_end)
    assert rejection.reason == "MARGIN_CAP" and state.frozen == 11003 and len(state.pending) == 1
    with pytest.raises(ValueError, match="DRIFT"):
        state.execute(replace(BAR, terms_id="different"))


def test_durable_paper_rebuild_pending_fill_and_daily_mark(tmp_path):
    from guiyi_quant.htdy_paper.session import Account, Terms
    from guiyi_quant.htdy_paper.local import LocalPaper

    path = tmp_path / "paper" / "b.db"
    initial = Account("B", END - SECOND, D(".5"), 1)
    terms = Terms("ZN2701", DAY, END, "spec", 1, 25, D(5), D(5), D(".1"),
                  D(18000), D(22000), FEES)
    facts = dict(signal=SIGNAL, terms=terms, now=CLOCK["intent_at"], expected_end=BAR.bar_end)
    state, _ = LocalPaper(path, initial).commit("s", "plan", **facts)
    assert LocalPaper(path, initial).read() == state and state.frozen == 11003
    held, fill = LocalPaper(path, initial).commit("m", "execute", bar=BAR)
    assert fill and held.positions
    assert LocalPaper(path, initial).commit("m", "execute", bar=BAR) == (held, None)
    with pytest.raises(ValueError, match="CONFLICT"):
        LocalPaper(path, initial).commit("m", "execute", bar=replace(BAR, volume=D(1)))
    closed, _ = LocalPaper(path, initial).commit(
        "d", "mark", day=DAY, at=END + 200 * SECOND,
        marks={"ZN2701": (D(19900), D(".1"))}, source_id="settlement", settlement=True)
    assert closed.equity == D(200472) and LocalPaper(path, initial).read() == closed
    with pytest.raises(ValueError, match="DIVERGED"):
        LocalPaper(path, replace(initial, group="A")).read()


def test_pending_order_cannot_cross_contract_switch():
    from guiyi_quant.htdy_paper.session import Account, Terms

    state = Account("B", END - SECOND, D(".5"), 1)
    terms = Terms("ZN2701", DAY, END, "spec", 1, 25, D(5), D(5), D(".1"),
                  D(18000), D(22000), FEES)
    state, _ = state.plan(SIGNAL, terms, now=CLOCK["intent_at"], expected_end=BAR.bar_end)
    later = replace(SIGNAL, contract="ZN2702", end=END + 300 * SECOND, confirmed=END + 303 * SECOND,
                    seen=END + 304 * SECOND)
    with pytest.raises(ValueError, match="OLD_CONTRACT_ORDER_PENDING"):
        state.plan(later, replace(terms, contract="ZN2702"),
                   now=END + 360 * SECOND, expected_end=END + 480 * SECOND)
