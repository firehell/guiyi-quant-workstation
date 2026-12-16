"""Local forward journals, same-sector reservations and deferred decisions."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
import sqlite3

import pytest

from guiyi_quant.htdy_paper import SECTOR, ExecutionMinute, Observation, frequencies
from guiyi_quant.htdy_paper.journal import journal
from guiyi_quant.htdy_paper.local import LocalPaper
from guiyi_quant.htdy_paper.session import Account, Terms
from guiyi_quant.paper import FeeSchedule


END = datetime(2026, 12, 17, 7, tzinfo=UTC)
DAY = END.date()
NEXT = date(2026, 12, 18)
SEC = timedelta(seconds=1)
NIGHT = END + timedelta(hours=6)
ACCOUNT = Account("B_SECTOR", END - SEC, D("1"), 1)
SIGNAL = Observation("B_SECTOR", "signal", "a" * 64, "ZN2701", "5m", DAY, END,
                     END + SEC, END + 2 * SEC, ("buy",))
FEES = FeeSchedule(D(0), D(3), D(0), D(4), D(0), D(5), "cost")
TERMS = Terms("ZN2701", DAY, END, "terms", 2, 25, D(5), D(5), D(".1"),
              D(18000), D(22000), FEES)


def minute(terms, end):
    return ExecutionMinute(terms.contract, terms.day, end, end + SEC, D(20000),
                           D(19995), D(20010), D(2), terms.limit_down, terms.limit_up,
                           terms.tick, 1, terms.multiplier, True, str(end), terms.source_id)


def order(signal, terms, now):
    return dict(signal=signal, terms=terms, now=now,
                expected_end=now.replace(second=0, microsecond=0) + 120 * SEC)


def test_initialize_binds_empty_identity_and_forbids_unmarked_files(tmp_path):
    path = tmp_path / "private" / "one.db"
    local = LocalPaper(path, ACCOUNT)
    with pytest.raises(FileNotFoundError):
        local.audit()
    assert not path.parent.exists()
    with ThreadPoolExecutor(max_workers=4) as executor:
        assert list(executor.map(lambda _: local.initialize(), range(12))) == [ACCOUNT] * 12
    timestamp = path.stat().st_mtime_ns
    assert local.audit() == (ACCOUNT, [])
    for initial in (replace(ACCOUNT, group="B"), replace(ACCOUNT, activated=END),
                    replace(ACCOUNT, slippage=2), replace(ACCOUNT, margin_limit=D(".7"))):
        with pytest.raises(ValueError, match="CHAIN_DIVERGED"):
            LocalPaper(path, initial).initialize()
    assert path.stat().st_mtime_ns == timestamp
    other = path.with_name("anonymous.db")
    with journal(other):
        pass
    before = other.read_bytes()
    with pytest.raises(ValueError, match="IDENTITY_MISSING"):
        LocalPaper(other, ACCOUNT).initialize()
    with pytest.raises(ValueError, match="IDENTITY_MISSING"):
        LocalPaper(other, ACCOUNT).commit("s", "defer", signal=SIGNAL, now=END + 3 * SEC)
    assert other.read_bytes() == before


def test_sector_contract_matches_backtest():
    from scripts.research.htdy_portfolio_risk import SECTOR as research

    assert SECTOR == research
    assert frequencies("B_SECTOR") == frequencies("B")


@pytest.mark.parametrize("pair", [("ZN", "AL"), ("TA", "UR"), ("OI", "PK")])
def test_sector_counts_pending_and_held_but_does_not_block_exit(pair):
    def proposal(symbol, at):
        c = symbol + "2701"
        return replace(SIGNAL, source_id=c + str(at), contract=c,
                       period=frequencies("B_SECTOR")[symbol.lower()],
                       end=at, confirmed=at + SEC, seen=at + 2 * SEC)
    first, second = [proposal(p, END) for p in pair]
    t1 = replace(TERMS, contract=first.contract)
    t2 = replace(TERMS, contract=second.contract)
    pending, _ = ACCOUNT.plan(**order(first, t1, first.seen))
    blocked, rejection = pending.plan(**order(second, t2, second.seen))
    assert rejection.reason == "SECTOR_ALREADY_RESERVED"
    assert blocked.pending == pending.pending and blocked.frozen == pending.frozen
    held, _ = pending.execute(minute(t1, pending.pending[0].expected_end))
    blocked, rejection = held.plan(**order(second, t2, held.last_event))
    assert rejection.reason == "SECTOR_ALREADY_RESERVED"
    assert not blocked.pending and blocked.positions == held.positions
    opposite = replace(proposal(pair[0], END + 300 * SEC), directions=("sell",))
    closing, exit_ = held.plan(**order(opposite, t1, opposite.seen))
    assert exit_.role == "REVERSE_CLOSE" and exit_.delta == -2
    flat, _ = closing.execute(minute(t1, closing.pending[0].expected_end))
    _, accepted = flat.plan(**order(second, t2, flat.last_event))
    assert accepted.role == "SIGNAL_OPEN"
    unfiltered = replace(ACCOUNT, group="B")
    first_pending, _ = unfiltered.plan(**order(replace(first, group="B"), t1, first.seen))
    both, _ = first_pending.plan(**order(replace(second, group="B"), t2, second.seen))
    assert len(both.pending) == 2


def test_deferred_resumption_replay_and_no_double_delivery(tmp_path):
    path = tmp_path / "private" / "sector.db"
    local = LocalPaper(path, ACCOUNT)
    assert local.initialize() == ACCOUNT
    facts = dict(signal=SIGNAL, now=SIGNAL.seen)
    early = replace(ACCOUNT, activated=END)
    with pytest.raises(ValueError, match="DEFER_UNBOUND"):
        early.defer(**facts)
    state, effect = local.commit("last", "defer", **facts)
    assert effect[1]["role"] == "DEFER" and not state.pending
    assert local.commit("last", "defer", **facts) == (state, None)
    assert state.deferred == (SIGNAL,) and local.initialize() == state
    with pytest.raises(ValueError, match="DEFER_SETTLEMENT"):
        state.plan(**order(SIGNAL, TERMS, SIGNAL.seen))
    settle = dict(day=DAY, at=END + 3600 * SEC, settlement=True, marks={}, source_id="settle")
    settled, _ = local.commit("s", "mark", **settle)
    terms = replace(TERMS, source_id="tomorrow", day=NEXT, known=NIGHT)
    later = replace(SIGNAL, source_id="next", day=NEXT, end=NIGHT, confirmed=NIGHT, seen=NIGHT)
    with pytest.raises(ValueError, match="DEFER_OCCUPIED"):
        settled.plan(**order(later, terms, NIGHT))
    with pytest.raises(ValueError, match="UNBOUND"):
        settled.plan(**order(SIGNAL, replace(terms, contract="ZN2702"), NIGHT))
    with pytest.raises(ValueError, match="UNBOUND"):
        settled.plan(**order(SIGNAL, replace(terms, known=NIGHT + SEC), NIGHT))
    with pytest.raises(ValueError, match="INTENT_UNRESOLVED"):
        settled.mark(**{**settle, "day": NEXT, "at": NIGHT})
    opened, _ = local.commit("o", "plan", **order(SIGNAL, terms, NIGHT))
    assert opened.open_day == NEXT and not opened.deferred
    bar = minute(terms, opened.pending[0].expected_end)
    with pytest.raises(ValueError, match="RECEIPT_BEFORE"):
        opened.execute(bar, now=bar.bar_end)
    received = bar.confirmed_at + 3 * SEC
    held, fill = local.commit("f", "execute", bar=bar, now=received)
    assert held.positions[0].entered == NEXT and held.last_event == received
    assert fill["fee"] == ["Decimal", "6"]
    snapshot, entries = LocalPaper(path, ACCOUNT).audit()
    assert snapshot == held and [k for k, _ in entries] == ["last", "s", "o", "f"]
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM events WHERE seq=4")
    with pytest.raises(ValueError, match="CHAIN_DIVERGED"):
        local.audit()


def test_deferred_flatten_and_reopen_uses_new_day_fees_and_terms():
    pending, _ = ACCOUNT.plan(**order(SIGNAL, TERMS, SIGNAL.seen))
    opposite = replace(SIGNAL, source_id="last", directions=("sell",), end=END + 300 * SEC,
                       confirmed=END + 301 * SEC, seen=END + 302 * SEC)
    with pytest.raises(ValueError, match="DEFER_OCCUPIED"):
        pending.defer(opposite, now=opposite.seen)
    held, _ = pending.execute(minute(TERMS, pending.pending[0].expected_end))
    deferred, _ = held.defer(opposite, now=opposite.seen)
    assert deferred.positions == held.positions and not deferred.pending
    settled, _ = deferred.mark(day=DAY, at=END + 1800 * SEC, settlement=True, source_id="s",
                               marks={TERMS.contract: (D(19990), D(".10"))})
    terms = replace(TERMS, day=NEXT, known=NIGHT, source_id="new", minimum=1)
    closing, decision = settled.plan(**order(opposite, terms, NIGHT))
    assert decision.role == "REVERSE_CLOSE" and decision.delta == -2
    bar = minute(terms, closing.pending[0].expected_end)
    with pytest.raises(ValueError, match="EXIT_REQUIRES"):
        closing.execute(replace(bar, volume=D(0)), now=bar.confirmed_at + 63 * SEC,
                        retry_end=bar.bar_end + 120 * SEC)
    flat, result = closing.execute(bar)
    assert flat.reverse == (opposite,) and result["effect"] == "close" and result["fee"] == 8
    with pytest.raises(ValueError, match="INTENT_UNRESOLVED"):
        flat.mark(day=NEXT, at=flat.last_event, settlement=True, marks={}, source_id="s2")
    reopening, decision = flat.plan(**order(opposite, terms, flat.last_event))
    assert decision.delta == -1 and not reopening.reverse


def test_strict_forward_commit_cannot_recreate_lost_book(tmp_path):
    path = tmp_path / "private" / "sector.db"
    local = LocalPaper(path, ACCOUNT, strict_existing=True)
    facts = dict(signal=SIGNAL, now=SIGNAL.seen)
    with pytest.raises(ValueError, match="LEDGER_MISSING"):
        local.commit("last", "defer", **facts)
    assert not path.parent.exists()
    assert local.initialize() == ACCOUNT
    state, _ = local.commit("last", "defer", **facts)
    backup = path.with_suffix(".saved")
    path.rename(backup)
    with pytest.raises(ValueError, match="LEDGER_MISSING"):
        local.commit("last", "defer", **facts)
    assert not path.exists()
    assert LocalPaper(backup, ACCOUNT, strict_existing=True).read() == state
    with sqlite3.connect(backup) as db:
        db.execute("DROP TABLE paper_binding")
    with pytest.raises(ValueError, match="IDENTITY_MISSING"):
        LocalPaper(backup, ACCOUNT, strict_existing=True).audit()
