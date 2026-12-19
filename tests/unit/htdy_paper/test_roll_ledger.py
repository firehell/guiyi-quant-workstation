"""Administrative close-only transition over an existing, settled HTDY journal."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
import json

import pytest

from app.simulation_center import htdy_paper as view
from app.simulation_center.htdy_forward_store import recent_value
from guiyi_quant.htdy_paper import ExecutionMinute, Observation
from guiyi_quant.htdy_paper.session import ROLL_SOURCE, Terms
from guiyi_quant.paper import FeeSchedule
from scripts.research import htdy_forward as host

START = datetime(2026, 12, 17, 2, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
SEC = timedelta(seconds=1)
NOW = START + timedelta(days=1)
END = NOW + 2 * MIN
OLD, NEW = "ZN2701", "ZN2702"
FEES = FeeSchedule(D(0), D(3), D(0), D(4), D(0), D(1), "fees")
TERMS = Terms(
    OLD,
    START.date(),
    START,
    "first",
    1,
    500,
    D(5),
    D(5),
    D(".11"),
    D(20500),
    D(26000),
    FEES,
)
ROLL = replace(TERMS, day=NOW.date(), known=NOW, source_id=ROLL_SOURCE + "a" * 64)
ORDER = dict(terms=ROLL, successor=NEW, now=NOW, expected_end=END)
SIGNAL = Observation(
    "B",
    "opening",
    "c" * 64,
    OLD,
    "5m",
    START.date(),
    START,
    START + SEC,
    START + 2 * SEC,
    ("sell",),
)


def minute(terms, end):
    return ExecutionMinute(
        terms.contract,
        terms.day,
        end,
        end + SEC,
        D(23600),
        D(23590),
        D(23610),
        D(2),
        terms.limit_down,
        terms.limit_up,
        terms.tick,
        1,
        terms.multiplier,
        True,
        ROLL_SOURCE + "b" * 64 if terms == ROLL else "open-bar",
        terms.source_id,
    )


@pytest.fixture
def opened(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "utc", lambda: START - MIN)
    monkeypatch.setattr(view, "runtime_directory", lambda: tmp_path)
    root = tmp_path / "htdy-forward" / "accounts"
    root.parent.mkdir()
    profile = host.setup(root)
    book = host.books(root, profile)["B"]
    book.commit(
        "open",
        "plan",
        signal=SIGNAL,
        terms=TERMS,
        now=SIGNAL.seen,
        expected_end=START + 2 * MIN,
    )
    state, _ = book.commit("filled", "execute", bar=minute(TERMS, START + 2 * MIN))
    assert state.positions[0].signed == -1
    return book


@pytest.fixture
def carried(opened):
    state, _ = opened.commit(
        "day1",
        "mark",
        settlement=True,
        source_id="first-day",
        day=START.date(),
        at=START + 5 * MIN,
        marks={OLD: (D(23390), D(".11"))},
    )
    assert state.balance == 200000 - 3 + (23595 - 23390) * 5
    return opened


def test_close_roll_restart_replay_and_old_contract_only(carried):
    prior, history = carried.audit()
    pending, effect = carried.commit("roll", "roll_close", **ORDER)
    assert effect[1]["role"] == "ROLL_CLOSE" and effect[1]["delta"] == 1
    assert pending.positions == prior.positions and not pending.frozen
    assert pending == carried.read()
    assert carried.commit("roll", "roll_close", **ORDER) == (pending, None)
    with pytest.raises(ValueError, match="ROLL_OCCUPIED"):
        pending.roll_close(**ORDER)
    with pytest.raises(ValueError, match="ORDER_MISSING"):
        pending.execute(replace(minute(ROLL, END), contract=NEW))
    with pytest.raises(ValueError, match="ROLL_UNBOUND"):
        pending.execute(replace(minute(ROLL, END), source_id="not-a-roll-minute"))
    with pytest.raises(ValueError, match="TERMS_DRIFT"):
        pending.execute(replace(minute(ROLL, END), terms_id="other"))
    with pytest.raises(ValueError, match="ORDER_CLOCK"):
        pending.execute(minute(ROLL, END + MIN))
    with pytest.raises(ValueError, match="ORDER_CLOCK"):
        pending.execute(minute(ROLL, END), now=END + 31 * SEC)
    flat, fill = carried.commit("roll-minute", "execute", bar=minute(ROLL, END))
    assert (
        fill["effect"] == "close"
        and fill["signed_quantity"] == 1
        and fill["contract"] == OLD
    )
    assert (
        fill["role"] == "ROLL_CLOSE"
        and fill["signal"] is None
        and fill["successor"] == NEW
    )
    assert flat.balance == prior.balance + (23390 - 23605) * 5 - 4
    assert flat.watermarks == prior.watermarks and not flat.pending and not flat.reverse
    assert not flat.positions and not flat.deferred and flat.margin == 0
    assert carried.commit("roll-minute", "execute", bar=minute(ROLL, END)) == (
        flat,
        None,
    )
    state, events = carried.audit()
    assert state == flat and events[: len(history)] == history
    assert host.summary(state, events)["fees"] == "7"
    assert host.summary(state, events)["closed"] == 1


@pytest.mark.parametrize(
    "invalid",
    [
        dict(successor=OLD),
        dict(successor="AL2701"),
        dict(expected_end=NOW + MIN),
        dict(terms=replace(ROLL, known=NOW + SEC)),
        dict(terms=replace(ROLL, source_id="raw")),
        dict(terms=replace(ROLL, multiplier=D(8))),
        dict(terms=replace(ROLL, contract=NEW)),
    ],
)
def test_roll_requires_a_dated_bound_lot(carried, invalid):
    with pytest.raises(ValueError):
        carried.read().roll_close(**(ORDER | invalid))
    fresh = replace(SIGNAL, end=NOW, confirmed=NOW, seen=NOW, day=NOW.date())
    with pytest.raises(ValueError, match="ROLL_CLOSE_ONLY"):
        carried.read().plan(fresh, ROLL, now=NOW, expected_end=END)


def test_no_fill_retains_old_lot_and_allows_old_settlement(carried):
    pending, _ = carried.commit("roll", "roll_close", **ORDER)
    retry = END + 2 * MIN
    state, fill = carried.commit(
        "unfilled",
        "execute",
        bar=replace(minute(ROLL, END), volume=D(0)),
        retry_end=retry,
    )
    assert (
        fill is None
        and state.positions == pending.positions
        and state.pending[0].expected_end == retry
    )
    close = dict(
        day=NOW.date(),
        at=retry + MIN,
        marks={OLD: (D(23400), D(".12"))},
        settlement=True,
        source_id="settle-old",
    )
    with pytest.raises(ValueError, match="MARK_INCOMPLETE"):
        state.mark(**close)
    state, fill = carried.commit(
        "unfilled-again", "execute", bar=replace(minute(ROLL, retry), volume=D(0))
    )
    assert fill is None and not state.pending and state.positions == pending.positions
    with pytest.raises(ValueError, match="MARK_INCOMPLETE"):
        state.mark(**(close | dict(marks={NEW: (D(23400), D(".12"))})))
    settled, _ = carried.commit("day2", "mark", **close)
    assert (
        settled.balance == pending.balance - 50 and settled.positions[0].contract == OLD
    )
    assert settled == carried.read()


def test_expire_preserves_position_and_releases_reservation(carried):
    pending, _ = carried.commit("roll", "roll_close", **ORDER)
    facts = dict(contract=OLD, day=NOW.date(), now=END, expected_end=END)
    for invalid in [
        dict(contract=NEW),
        dict(now=END - SEC),
        dict(source_id="other"),
        dict(expected_end=NOW),
    ]:
        with pytest.raises(ValueError):
            pending.expire(**(facts | invalid))
    expired, effect = carried.commit("expire", "expire", **facts)
    assert (
        effect["kind"] == "pending"
        and expired.positions == pending.positions
        and not expired.pending
    )
    assert carried.read() == expired and expired.balance == pending.balance
    new, _ = carried.commit(
        "retry", "roll_close", **(ORDER | dict(now=END, expected_end=END + 2 * MIN))
    )
    assert len(new.pending) == 1
    empty = carried.initial
    first, _ = empty.plan(SIGNAL, TERMS, now=SIGNAL.seen, expected_end=START + 2 * MIN)
    assert first.frozen > 0
    free, _ = first.expire(
        contract=OLD,
        day=START.date(),
        now=START + 3 * MIN,
        expected_end=START + 2 * MIN,
    )
    assert free.available == empty.balance and not free.pending and not free.positions


def test_expire_deferred_reverse_only_by_original_id(opened):
    held = opened.read()
    t = START + 5 * MIN
    opposite = replace(
        SIGNAL,
        source_id="opposite",
        end=t,
        confirmed=t + SEC,
        seen=t + 2 * SEC,
        directions=("buy",),
    )
    deferred, _ = held.defer(opposite, now=opposite.seen)
    pending, _ = held.plan(opposite, TERMS, now=opposite.seen, expected_end=t + 2 * MIN)
    reverse, _ = pending.execute(minute(TERMS, t + 2 * MIN))
    for state, kind in ((deferred, "deferred"), (reverse, "reverse")):
        with pytest.raises(ValueError, match="EXPIRY_UNBOUND"):
            state.expire(
                contract=OLD, day=START.date(), now=t + 3 * MIN, source_id="other"
            )
        free, effect = state.expire(
            contract=OLD, day=START.date(), now=t + 3 * MIN, source_id="opposite"
        )
        assert effect["kind"] == kind and not free.deferred and not free.reverse
        assert free.positions == state.positions and free.balance == state.balance


def test_api_never_marks_old_with_new_and_validates_roll_source(carried):
    root = carried.path.parent
    first = host.stamp(START + MIN * 2)
    later = host.stamp(END)
    pending, _ = carried.commit("roll", "roll_close", **ORDER)
    with closing(host.open_db(root, host.identity(root))) as db, db:
        for day, contract, end, settled, source in [
            (START.date(), OLD, first, 1, "open-bar"),
            (NOW.date(), NEW, later, 0, "new-bar"),
        ]:
            scope = json.dumps(dict(contracts={"zn": contract}, sessions={"zn": [end]}))
            db.execute(
                "INSERT INTO days VALUES(?,?,?,?,?,?,?)",
                (str(day), scope, end, end, "[]", settled, 0),
            )
            db.execute(
                "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)",
                (str(day), "zn", "1m", end, source, end, end, "25000"),
            )
        assert recent_value(db, pending) is None
    snapshot = view.read_paper("B")
    assert (
        snapshot["valuation"] == "MISSING" and snapshot["positions"][0]["mark"] is None
    )
    carried.commit("fill-roll", "execute", bar=minute(ROLL, END))
    snapshot = view.read_paper("B", include_example=True)
    assert (
        snapshot["valuation"] == "LEDGER"
        and not snapshot["positions"]
        and snapshot["fees"] == "7"
    )
    assert snapshot["fill_count"] == 2 and snapshot["closed"] == 1
    assert not snapshot["execution_transition_day"]
    with closing(host.open_db(root, host.identity(root))) as db, db:
        db.execute("UPDATE days SET issues=? WHERE day=?",
                   (json.dumps(["PARTIAL_EXECUTION_POLICY_DAY"]), str(NOW.date())))
    assert view.read_paper("B")["execution_transition_day"]
    assert snapshot["fills"][0]["contract"] == OLD and snapshot["example"] is None
    with closing(host.open_db(root, host.identity(root))) as db, db:
        db.execute(
            "UPDATE days SET scope=? WHERE day=?",
            (scope.replace(NEW, OLD), str(NOW.date())),
        )
    with pytest.raises(ValueError, match="FORWARD_SOURCE_PENDING"):
        view.read_paper("B")


def test_roll_flattens_full_long_and_never_reopens(carried):
    initial = carried.initial
    order, _ = initial.plan(
        replace(SIGNAL, directions=("buy",)),
        replace(TERMS, minimum=2),
        now=SIGNAL.seen,
        expected_end=START + 2 * MIN,
    )
    held, _ = order.execute(minute(TERMS, START + 2 * MIN))
    prior, _ = held.mark(
        day=START.date(),
        at=START + 5 * MIN,
        marks={OLD: (D(23390), D(".11"))},
        source_id="long-day",
        settlement=True,
    )
    pending, effect = prior.roll_close(**ORDER)
    assert effect.delta == -2
    flat, fill = pending.execute(minute(ROLL, END))
    assert fill["price"] == 23595 and fill["signed_quantity"] == -2 and fill["fee"] == 8
    assert flat.balance == prior.balance + (23595 - 23390) * 10 - 8
    assert not flat.positions and not flat.reverse and not flat.pending
    with pytest.raises(ValueError, match="ROLL_UNBOUND"):
        flat.roll_close(**(ORDER | dict(now=END + SEC, expected_end=END + 2 * MIN)))


def test_abandoned_reverse_is_not_an_automatic_reopen(opened):
    held = opened.read()
    t = START + 5 * MIN
    opposite = replace(
        SIGNAL,
        source_id="opposite",
        end=t,
        confirmed=t + SEC,
        seen=t + 2 * SEC,
        directions=("buy",),
    )
    close, _ = held.plan(opposite, TERMS, now=opposite.seen, expected_end=t + 2 * MIN)
    expired, _ = close.expire(
        contract=OLD, expected_end=t + 2 * MIN, now=t + 3 * MIN, day=START.date()
    )
    assert expired.positions == held.positions and expired.balance == held.balance
    assert not expired.pending and not expired.reverse and not expired.deferred


@pytest.mark.parametrize("fault", ["unavailable", "stale", "normal", "retry"])
def test_forward_roll_isolated_restart(carried, fault):
    from types import SimpleNamespace

    times = [NOW + i * MIN for i in range(7)]
    mapping = {p: p.upper() + "2702" for p in host.PRODUCTS}
    at = [NOW + 3 * SEC]
    if fault == "retry":
        host.execution_boundary(carried.path.parent, NOW, apply=True)
    feed = SimpleNamespace(
        schedule=lambda now: (NOW.date(), mapping, dict.fromkeys(mapping, times)),
        signal_ends=lambda *args: [times[-1]],
        refresh=lambda *args: dict.fromkeys(mapping, "READY"),
        load_terms=lambda root, day, c, now: replace(TERMS, contract=c, day=day),
        poll_isolated=lambda day, after, now, seen, *, resume_at: (
            [],
            ["ta:1m:STREAM_GAP"],
            now,
        ),
    )

    def ends(day, c):
        if fault == "unavailable":
            raise ValueError("PAPER_ROLL_EXECUTION_FACTS_UNAVAILABLE")
        assert c == OLD and day == NOW.date()
        return times

    roll = SimpleNamespace(
        ends=ends,
        load_terms=lambda *args: ROLL,
        minute=lambda root, terms, end, now, slip: replace(
            minute(terms, end), confirmed_at=now,
            volume=D(0) if fault == "retry" and end == END else D(2)
        ),
    )

    def resume():
        return host.Forward(carried.path.parent, feed, feed, lambda: at[0], roll=roll)

    engine = resume()
    engine.step()
    assert engine.since == at[0] and "ta:1m:STREAM_GAP" in engine.issues
    assert engine.status() == "RUNNING_ROLL_PENDING"
    assert not engine.states["A"].pending and not engine.states["B_SECTOR"].pending
    if fault == "unavailable":
        assert not engine.states["B"].pending
        assert engine.latest["roll_pending"] == {
            "B/ZN2701": "PAPER_ROLL_EXECUTION_FACTS_UNAVAILABLE"
        }
        engine.db.close()
        return
    assert engine.states["B"].pending[0].expected_end == END
    engine.db.close()
    at[0] = END + 6 * SEC if fault == "stale" else END - MIN
    engine = resume()
    at[0] = END + 7 * SEC
    engine.step()
    if fault == "retry":
        state = engine.states["B"]
        assert len(state.pending) == 1 and state.pending[0].expected_end == END + 2 * MIN
        assert state.positions[0].signed == -1 and not engine.roll_done
        assert "PARTIAL_EXECUTION_POLICY_DAY" in engine.issues
        engine.db.close()
        engine = resume()
        at[0] = END + 2 * MIN + 6 * SEC
        engine.step()
        assert engine.states["B"].balance == state.balance + (23390 - 23600) * 5 - 29
    if fault == "stale":
        assert engine.states["B"].positions[0].contract == OLD
        assert engine.states["B"].pending[0].expected_end == END + 2 * MIN
        assert "B:ZN2701:MISSED_EXECUTION" in engine.issues
    else:
        assert not engine.states["B"].positions and engine.status() == "RUNNING"
        assert engine.roll_done["B", "zn"] == at[0]
        signal = replace(
            SIGNAL,
            contract=NEW,
            end=END,
            confirmed=END + SEC,
            seen=END + 2 * SEC,
            day=NOW.date(),
        )
        with engine.db:
            assert engine.plan("B", signal, at[0], "signal") == "BLOCKED:ROLL_BARRIER"
    before = carried.audit()
    engine.db.close()
    engine = resume()
    engine.step()
    assert carried.audit() == before
    assert bool(engine.roll_done) == (fault in ("normal", "retry"))
    engine.db.close()


def test_cost_switch_is_append_only_and_recovers_between_books(carried, monkeypatch):
    from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY
    from guiyi_quant.htdy_paper.local import LocalPaper, _restore

    root = carried.path.parent
    old, entries = carried.audit()
    assert set(host.execution_boundary(root, NOW).values()) == {LEGACY}
    assert carried.audit() == (old, entries)
    actual_commit = LocalPaper.commit

    def interrupted(book, *args, **kwargs):
        if book.initial.group == "B":
            raise OSError("simulated interruption")
        return actual_commit(book, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(LocalPaper, "commit", interrupted)
        with pytest.raises(OSError):
            host.execution_boundary(root, NOW, apply=True)
    assert set(host.execution_boundary(root, NOW + SEC, apply=True).values()) == {INDEPENDENT}
    host.execution_boundary(root, NOW + SEC * 2, apply=True)
    for book in host.books(root, host.identity(root)).values():
        current, rows = book.audit()
        assert current.execution_policy == INDEPENDENT and current.last_event == NOW
        assert sum(r["operation"] == "switch_execution" for _, r in rows) == 1
    revised, history = carried.audit()
    assert revised == replace(old, last_event=NOW, execution_policy=INDEPENDENT)
    assert history[:-1] == entries
    carried.commit("roll", "roll_close", **ORDER)
    # One-sided range: the old buy-to-close price exceeded this high.
    bar = replace(minute(ROLL, END), high=D(23600))
    flat, event = carried.commit("fill", "execute", bar=bar)
    fill = _restore(event)
    assert fill["price"] == bar.open and fill["commission"] == 4
    assert fill["execution_cost"] == 25 and fill["fee"] == 29
    assert flat.balance == old.balance + (23390 - 23600) * 5 - 29
    assert not flat.positions and flat == carried.read()
    assert carried.commit("fill", "execute", bar=bar) == (flat, None)
    assert host.execution_boundary(root, END + 5 * SEC, apply=True)["B"] == INDEPENDENT


def test_no_partial_switch_when_there_is_a_pending_order(carried):
    root = carried.path.parent
    carried.commit("roll", "roll_close", **ORDER)
    books = host.books(root, host.identity(root))
    before = [book.audit() for book in books.values()]
    with pytest.raises(ValueError, match="EXECUTION_BOUNDARY_INVALID"):
        host.execution_boundary(root, NOW, apply=True)
    assert [book.audit() for book in books.values()] == before


def test_retry_first_future_callback_through_session_break():
    ends = (NOW, NOW + MIN, NOW + 2 * MIN, NOW + 18 * MIN, NOW + 19 * MIN)
    assert host.candidate(ends, NOW, retry=True) == NOW + 2 * MIN
    assert host.candidate(ends, NOW + 2 * MIN + 2 * SEC, retry=True) == NOW + 19 * MIN
    assert host.candidate(ends, NOW + 18 * MIN, retry=True) is None
