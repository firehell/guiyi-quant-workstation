from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.simulation_center import htdy_paper as view
from guiyi_quant.htdy_paper import FOUR, FOUR_CAPS, FOUR_MARGIN, frequencies
from guiyi_quant.htdy_paper.execution import INDEPENDENT
from guiyi_quant.htdy_paper.session import FourAccount, four_quantity
from scripts.research import htdy_forward as h, htdy_forward_terms as terms
from scripts.research.htdy_forward_feed import FourFeed
import test_forward_host as fixture


@pytest.mark.parametrize("symbol,eq,peak,lo,room,expected", [
    ("oi", 229999, 229999, 1, 99999, 1), ("oi", 230000, 230000, 1, 99999, 2),
    ("oi", 392001, 400000, 1, 99999, 6), ("oi", 392000, 400000, 1, 99999, 1),
    ("pk", 400000, 400000, 1, 99999, 4), ("ur", 400000, 400000, 1, 99999, 4),
    ("eb", 400000, 400000, 1, 99999, 1), ("eb", 400000, 400000, 8, 99999, 8),
    ("oi", 400000, 400000, 1, 29999, 2), ("pk", 400000, 400000, 3, 99999, 3),
])
def test_quantity(symbol, eq, peak, lo, room, expected):
    assert four_quantity(symbol, D(eq), D(peak), lo, 200, D(room), D(10000)) == expected


def test_dynamic_reservations_and_settlement():
    f = fixture.Fixture()
    now = fixture.T + fixture.ONE + 4 * fixture.SEC
    state = FourAccount(FOUR, fixture.T - fixture.ONE, FOUR_MARGIN, 1, balance=D(350000),
                        previous=D(350000), peak=D(350000), execution_policy=INDEPENDENT)
    for symbol, expected in (("oi", 6), ("pk", 4), ("ur", 4), ("eb", 0)):
        c = symbol.upper() + "2701"
        spec = f.load_terms(None, fixture.DAY, c, now)
        signal = fixture.Observation(FOUR, symbol, "c" * 64, c, "60m", fixture.DAY,
                                     fixture.T, now, now, ("buy",))
        state, d = state.plan(signal, spec, now=now, expected_end=fixture.T + 3 * fixture.ONE,
                              opening_quote=(fixture.T + fixture.ONE, D(20000), "minute"))
        assert d.delta == expected
    assert d.reason == "ESTIMATED_MARGIN_LIMIT"
    assert len(state.pending) == 3
    state = replace(state, pending=(), balance=D(340000))
    state, _ = state.mark(day=fixture.DAY, at=now, marks={}, source_id="close", settlement=True)
    assert state.peak == 350000 and state.previous == 340000


def test_eb_and_numeric_daily_cap(monkeypatch):
    day = date(2026, 12, 21)
    assert terms._bounds("EB2701", day, dict(min_order_quantity="8", max_order_quantity=None))[:2] == (8, 1000)
    raw = dict(parameters={"max_order_quantity": "35"}, opening_slots=6)
    monkeypatch.setattr(terms, "_load", lambda *args: raw)
    monkeypatch.setattr(terms, "_terms", lambda data: fixture.SimpleNamespace(minimum=1))
    with pytest.raises(ValueError, match="LIMIT_INSUFFICIENT"):
        terms.load_four_terms(None, day, "OI2705", fixture.T)
    raw["parameters"]["max_order_quantity"] = "36"
    assert terms.load_four_terms(None, day, "OI2705", fixture.T).minimum == 1


def test_four_fresh_book_restart_and_settle(tmp_path, monkeypatch):
    f = fixture.Fixture()
    scope = {p: p.upper() + "2701" for p in FOUR_CAPS}
    monkeypatch.setattr(fixture, "CONTRACTS", scope)
    monkeypatch.setattr(fixture, "PRODUCTS", tuple(scope))
    monkeypatch.setattr(h, "utc", lambda: f.now)
    monkeypatch.setattr(view, "runtime_directory", lambda: tmp_path)
    f.refresh = lambda *args, **kwargs: {}
    f.load_four_terms = f.load_terms
    root = tmp_path / "htdy-four-forward" / "accounts"
    root.parent.mkdir(mode=0o700)
    profile = h.setup(root, "a" * 40, four=True)
    assert set(FourFeed.products) == set(scope)
    assert frequencies(FOUR) == dict.fromkeys(scope, "60m")
    assert profile["policy"]["auto_order"] is False
    with pytest.raises(ValueError, match="REVISION_MISMATCH"):
        h.check_run_binding(profile, "b"*40, (profile["id"], "a"*40, "b"*40))
    with pytest.raises(ValueError, match="ALREADY_EXISTS"):
        h.setup(root, four=True)
    with pytest.raises(ValueError, match="PROFILE_MISMATCH"):
        h.identity(root)
    host = h.FourForward(root, f, f, lambda: f.now)
    assert set(host.states) == {FOUR}
    f.event("eb", "60m")
    for i in range(4):
        for p in scope:
            f.event(p, "1m", fixture.T + i * fixture.ONE)
        f.now = fixture.T + i * fixture.ONE + 5 * fixture.SEC
        host.step()
        if i == 1:
            assert host.states[FOUR].pending[0].expected_end == fixture.T + 3 * fixture.ONE
            host.db.close()
            host = h.FourForward(root, f, f, lambda: f.now)
    assert host.states[FOUR].balance == D(200000) - 3 - 25
    f.now += timedelta(minutes=5)
    host.step()
    host.db.close()
    result = h.report(root, four=True)
    assert result["accounts"][FOUR]["fills"] == 1
    assert D(result["accounts"][FOUR]["previous_settlement"]) == 199972
    assert view.read_paper(FOUR)["run_id"] == profile["id"]
    from app.simulation_center.htdy_drawdown import journal_days, paper_minutes
    from contextlib import closing
    import json

    book = h.books(root, profile)[FOUR]
    days = journal_days(book.audit()[1])
    with closing(h.open_db(root, profile, readonly=True)) as db:
        sessions = json.loads(db.execute("SELECT scope FROM days").fetchone()[0])
        proof = paper_minutes(db, str(fixture.DAY), sessions, book.initial, D(200000), days[str(fixture.DAY)])
        assert "reason" not in proof, proof
        assert D(proof["low"]) == D("199972")
    from scripts.research.htdy_four_compare import compare

    expected = dict(result=dict(daily=[dict(day=str(fixture.DAY), after=dict(equity="199972", margin="12000"))],
                                fills=[dict(trading_day=str(fixture.DAY), contract="EB2701", quantity=1,
                                            position_effect="OPEN", side="BUY", price="20000", commission="3",
                                            execution_cost="25", native_fill_at=h.stamp(fixture.T + 3 * fixture.ONE))]))
    check = compare(root, expected)
    assert check["matched"] == 1 and not check["different_settlements"]
    expected["result"]["fills"][0]["quantity"] = 2
    assert compare(root, expected)["status"] == "DIFFERENCE"

    from app.simulation_center import htdy_daily as daily
    from scripts.research.htdy_four_compare import publish, digest
    monkeypatch.setattr(daily, "runtime_directory", lambda: tmp_path)
    day = str(fixture.DAY)
    assert daily.read_comparison()["days"][0]["status"] == "PENDING"
    inputs = {p: dict(product=p, frequency="60m", since=day, through=day,
                      history=[[h.stamp(fixture.T - fixture.ONE), "2020-01-01"]] * 31 + [[h.stamp(fixture.T), day]],
                      signals=[[31, c, ["buy"]]], rank1=[dict(contract=c, trading_day=day)])
              for p, c in scope.items()}
    expected.update(run_id="d"*64, snapshot=dict(since=day, through=day, max_positions=6,
                    overlay=dict(values=[6,4,0,3,1,2], policy="two_days_unit_positions_v1"),
                    inputs={p: digest(packet) for p, packet in inputs.items()}))
    expected["result"]["daily"][0]["after"].update(positions={"EB2701": 2}, prices={"eb": ["20000"]},
                                                  equity="199970")
    assert publish(root, expected, inputs, tmp_path / "test.json.gz") == publish(root, expected, inputs, tmp_path / "test.json.gz")
    row = daily.read_comparison()["days"][0]
    assert row["status"] == "DIFFERENCE" and row["delta"]["net"] == "2"
    assert row["signals"]["native"] == 4 and row["signals"]["paper"] == 1
    assert row["positions"]["native_only"] and row["fills"]["paper_only"]
    assert row["analysis"]["pending"] and row["analysis"]["findings"]
    immutable = daily.report_path(profile, day).read_bytes()
    proof = dict(high="200000", low="199970", drop=".00015", sha256="e"*64)
    monkeypatch.setattr("scripts.research.htdy_four_compare.native_minutes", lambda *_: proof)
    assert publish(root, expected, inputs, tmp_path / "test.json.gz")["minute"] == proof
    assert daily.report_path(profile, day).read_bytes() == immutable
    assert "reason" in daily.read_minutes(profile, day, {"run_id": "foreign"})
    assert publish(root, expected, inputs, tmp_path / "test.json.gz")["minute"] == proof
    expected["run_id"] = "b"*64
    with pytest.raises(ValueError, match="CONFLICT"):
        publish(root, expected, inputs, tmp_path / "test.json.gz")
    inputs["eb"]["signals"].clear()
    with pytest.raises(ValueError, match="SOURCE"):
        publish(root, expected, inputs, tmp_path / "test.json.gz")
    daily.report_path(profile, day).write_text("{}")
    assert daily.read_comparison()["days"][0]["status"] == "INVALID"
