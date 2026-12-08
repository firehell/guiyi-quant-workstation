from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from subing_simnow import Ledger, PilotError, reconcile, verify_baseline

DAY = date(2026, 12, 8)
NOW = datetime(2026, 12, 8, 2, 0, tzinfo=UTC)


def sample(**changes):
    return {
        "trading_day": str(DAY),
        "observed_at": NOW.isoformat(),
        "generation": 1,
        "account": {
            "equity": "100000",
            "available": "100000",
            "margin": "0",
            "frozen_margin": "0",
            "frozen_fee": "0",
        },
        "positions": [],
        "orders": [],
        "fills": [],
        **changes,
    }


def claim(**changes):
    return {
        "decision_id": "pilot:1",
        "native_id": f"{DAY}:DCE:1:2:3",
        "contract": "JM2701",
        "side": "LONG",
        "kind": "OPEN",
        "offset": "OPEN",
        "price": "1234.5",
        "claimed_at": (NOW - timedelta(seconds=1)).isoformat(),
        **changes,
    }


def test_reset_requires_current_unencumbered_account():
    verify_baseline(sample(), DAY, Decimal("100000"))
    with pytest.raises(PilotError, match="SUBING_SIMNOW_BASELINE_UNPROVEN"):
        verify_baseline(sample(trading_day="2026-12-07"), DAY, Decimal("100000"))
    funds = {**sample()["account"], "frozen_margin": "1"}
    with pytest.raises(PilotError, match="SUBING_SIMNOW_BASELINE_UNPROVEN"):
        verify_baseline(sample(account=funds), DAY, Decimal("100000"))


def test_durable_claim_cannot_be_repeated_after_reopen(tmp_path):
    path = tmp_path / "execution.sqlite3"
    with Ledger(path) as ledger:
        ledger.append("claim", claim(), key="pilot:1")
    with Ledger(path) as ledger:
        assert list(ledger.events()) == [("claim", claim())]
        with pytest.raises(PilotError, match="SUBING_SIMNOW_DUPLICATE_CLAIM"):
            ledger.append("claim", claim(), key="pilot:1")
        assert reconcile(sample(), claim(), {}) is None


def test_only_correlated_cabinet_fill_changes_strategy_position():
    action = claim()
    order = dict(
        id=action["native_id"],
        exchange="DCE",
        contract=action["contract"],
        direction="LONG",
        offset="OPEN",
        quantity=1,
        filled=1,
        price=action["price"],
        status="0",
        system_id="cabinet-101",
    )
    fill = dict(
        id=f"{DAY}:DCE:fill-9",
        order_id=order["id"],
        exchange="DCE",
        contract=action["contract"],
        direction="LONG",
        offset="OPEN",
        price="1234",
        quantity=1,
        occurred_at=NOW.isoformat(),
        fee=None,
    )
    assert reconcile(sample(orders=[order], fills=[fill]), action, {}) == fill
    with pytest.raises(PilotError, match="SUBING_SIMNOW_ORDER_CONFLICT"):
        reconcile(sample(orders=[{**order, "quantity": 2}], fills=[fill]), action, {})
    assert reconcile(sample(orders=[order]), action, {}) is None
    assert (
        reconcile(sample(orders=[{**order, "status": "5", "filled": 0}]), action, {})
        is False
    )


def test_cabinet_fill_is_replayed_and_next_completed_minute_is_kept(tmp_path):
    from app.subing_model.account import encode_execution
    from subing_simnow import Pilot, VERSION
    from tests.unit.subing_one_lot.test_policy import fixture

    executions, tech, schedule, structures = fixture(
        [100, 101, 80], {0: {"near_zero_golden": True}}
    )
    first, second, _ = (x.bar for x in executions)
    day = str(first.trading_day)
    identity = dict(
        version=VERSION,
        run_id="pilot",
        day=day,
        contract=first.physical_contract,
        balance="100000",
    )
    baseline = sample(
        trading_day=day, observed_at=(first.bar_end - timedelta(seconds=1)).isoformat()
    )
    baseline["account"].update(deposits="0", withdrawals="0")

    def observation(execution):
        at = execution.bar.bar_end
        cal = schedule[day]
        return dict(
            execution=encode_execution(execution),
            technical=tech[at],
            structure=structures[at.isoformat()],
            schedule=cal,
            sessions=[[cal["first_open"], cal["day_end"]]],
        )

    path = tmp_path / "execution.sqlite3"
    with Ledger(path) as ledger:
        pilot = Pilot(ledger, identity)
        pilot.start(baseline)
        sent = first.bar_end + timedelta(seconds=2)
        pilot.observe(observation(executions[0]), baseline, sent)
        action = pilot.prepare(baseline, sent)
        assert action["kind"] == "OPEN" and pilot.model.layers == []
        action["native_id"] = f"{day}:DCE:1:2:3"
        pilot.record("claim", action, key=f"claim:{action['decision_id']}")
    with Ledger(path) as ledger:
        pilot = Pilot(ledger, identity)
        assert pilot.prepare(baseline, sent) is None
        order = dict(
            id=action["native_id"],
            exchange="DCE",
            contract=first.physical_contract,
            direction="LONG",
            offset="OPEN",
            quantity=1,
            filled=1,
            price=action["price"],
            status="0",
            system_id="cabinet-42",
        )
        fill = dict(
            id=f"{day}:DCE:fill-42",
            order_id=order["id"],
            exchange="DCE",
            contract=first.physical_contract,
            direction="LONG",
            offset="OPEN",
            price="100",
            quantity=1,
            occurred_at=(first.bar_end + timedelta(seconds=4)).isoformat(),
            fee=None,
        )
        position = dict(
            exchange="DCE",
            contract=first.physical_contract,
            direction="LONG",
            hedge_flag="1",
            quantity=1,
            frozen=0,
        )
        fact = {
            **baseline,
            "orders": [order],
            "fills": [fill],
            "positions": [position],
            "observed_at": (second.bar_end + timedelta(seconds=2)).isoformat(),
        }
        assert pilot.cabinet(fact)
        assert pilot.model.layers[0]["price"] == Decimal("100")
        pilot.observe(
            observation(executions[1]), fact, second.bar_end + timedelta(seconds=3)
        )
        assert pilot.model.last_observation == second.bar_end
        third = executions[2].bar.bar_end
        pilot.observe(observation(executions[2]), fact, third + timedelta(seconds=50))
        assert pilot.model.pending["kind"] == "CLOSE"
        assert (
            pilot.prepare(
                {**fact, "observed_at": (third + timedelta(seconds=50)).isoformat()},
                third + timedelta(seconds=50),
            )
            is None
        )

    with Ledger(path) as ledger:
        restored = Pilot(ledger, identity)
        assert restored.model.pending["kind"] == "CLOSE"
        assert restored.model.last_observation == third
        assert fill["id"] in restored.known_fills
        with pytest.raises(PilotError, match="SUBING_SIMNOW_UNEXPECTED_WORKING_ORDER"):
            restored.cabinet(
                {**fact, "orders": [{**order, "status": "3", "filled": 0}]}
            )


def test_pinned_veighna_fak_uses_native_session_identity_and_one_lot(tmp_path):
    from queue import Queue
    from threading import Event

    from simulation_observer import PilotUnsent, build_gateway, claim_workdir

    with claim_workdir(tmp_path.resolve(), "simnow-first"):
        pytest.importorskip("vnpy_ctp")
        from vnpy_ctp.api import THOST_FTDC_TC_IOC

        events = Queue()
        engine, gateway = build_gateway(events, Event(), subing_contract="JM2701")
        try:
            td = gateway.td_api
            td.userid, td.brokerid, td.front_open = "fixture-account", "9999", True
            td.reqid = 5
            td.onRspUserLogin(
                dict(
                    FrontID=1,
                    SessionID=2,
                    MaxOrderRef="2",
                    TradingDay="20261208",
                    BrokerID="9999",
                    UserID=td.userid,
                ),
                {},
                5,
                True,
            )
            assert events.get(timeout=2) == ("login", "20261208")
            gateway.settled = True
            native_id = gateway.pilot_identity(str(DAY))
            sent = []
            td.reqOrderInsert = (
                lambda request, reqid: sent.append((request, reqid)) or 0
            )
            with pytest.raises(PilotUnsent):
                gateway.submit_pilot(
                    claim(native_id=native_id), str(DAY), gateway.fence + 1
                )
            assert not sent
            gateway.submit_pilot(claim(native_id=native_id), str(DAY), gateway.fence)
            request, reqid = sent[0]
            assert (
                request["ExchangeID"],
                request["InstrumentID"],
                request["OrderRef"],
            ) == ("DCE", "jm2701", "3")
            assert (
                request["VolumeTotalOriginal"] == 1
                and request["TimeCondition"] == THOST_FTDC_TC_IOC
            )
            td.onRspOrderInsert(request, {"ErrorID": 17}, reqid, True)
            assert events.get(timeout=2) == ("order_rejected", native_id, 17)
        finally:
            engine.close()


def test_verify_only_archives_two_rounds_and_never_settles():
    from types import SimpleNamespace
    from subing_simnow_host import run_session

    first, second = (
        sample(),
        sample(observed_at=(NOW + timedelta(seconds=2)).isoformat()),
    )
    calls = []
    cabinet = SimpleNamespace(
        login=lambda: calls.append("login"), stable_sample=lambda: (first, second)
    )
    writer = SimpleNamespace(publish=lambda *values: calls.extend(values))
    run_session(
        cabinet, writer, None, SimpleNamespace(day=DAY), None, Decimal("100000")
    )
    assert calls == ["login", first, second]


def test_later_trade_day_can_form_initial_confirmed_baseline(tmp_path):
    from subing_simnow import Pilot, VERSION

    identity = dict(
        version=VERSION,
        run_id="later",
        day="2026-12-08",
        contract="JM2701",
        balance="100000",
    )
    sample_later = sample(trading_day="2026-12-09")
    with Ledger(tmp_path / "later.sqlite3") as ledger:
        pilot = Pilot(ledger, identity)
        pilot.start(sample_later)
        assert pilot.baseline["trading_day"] == "2026-12-09"
        assert pilot.day_equity == {"2026-12-09": Decimal("100000")}
        assert Pilot(ledger, identity).day_equity == pilot.day_equity


def test_shared_lot_only_owner_can_close_and_inflight_blocks_both(tmp_path):
    from app.subing_model.account import encode_execution
    from subing_simnow import HTDY, Pilot, VERSION
    from tests.unit.subing_one_lot.test_policy import fixture

    executions, tech, schedule, structures = fixture(
        [100, 100, 101], {0: {"near_zero_golden": True}}
    )
    day = str(executions[0].bar.trading_day)
    contract = executions[0].bar.physical_contract
    identity = dict(
        version=VERSION, run_id="shared", day=day, contract=contract, balance="100000"
    )
    first = executions[0].bar.bar_end
    flat = sample(
        trading_day=day, observed_at=(first - timedelta(seconds=1)).isoformat()
    )
    flat["account"].update(deposits="0", withdrawals="0")
    cal = schedule[day]

    def observation(index, directions):
        execution = executions[index]
        at = execution.bar.bar_end
        # The H1 signal and completed minute are processed as one batch.
        observed = at + timedelta(seconds=1)
        return (
            dict(
                execution=encode_execution(execution),
                technical=tech[at],
                structure=structures[at.isoformat()],
                schedule=cal,
                sessions=[[cal["first_open"], cal["day_end"]]],
                htdy=dict(
                    source_id=f"htdy-{index}",
                    bar_end=at.isoformat(),
                    observed_at=observed.isoformat(),
                    directions=directions,
                    contract=contract,
                    previous_bar_end=None,
                    input_hash="a" * 64,
                ),
            ),
            at + timedelta(seconds=3),
        )

    path = tmp_path / "shared.sqlite3"
    with Ledger(path) as ledger:
        pilot = Pilot(ledger, identity)
        pilot.start(flat)
        payload, now = observation(0, ["sell"])
        pilot.observe(payload, flat, now)
        assert pilot.prepare(flat, now)["strategy"] != HTDY  # SuBing completed first.
        # Force the other owner's opening through the same durable shared gate.
        action = pilot.prepare_htdy(flat, now)
        assert action["kind"] == "OPEN" and action["side"] == "SHORT"
        action["native_id"] = f"{day}:DCE:1:2:31"
        pilot.claim_order(action, now)
        assert pilot.model.pending is None
        assert pilot.prepare(flat, now) is None
        assert not pilot.cabinet(
            flat
        )  # Unproven submission keeps the only slot reserved.

    with Ledger(path) as ledger:
        pilot = Pilot(ledger, identity)
        order = dict(
            id=action["native_id"],
            exchange="DCE",
            contract=contract,
            direction="SHORT",
            offset="OPEN",
            quantity=1,
            filled=1,
            price=action["price"],
            status="0",
            system_id="cabinet-31",
        )
        fill = dict(
            id=f"{day}:DCE:fill-31",
            order_id=order["id"],
            exchange="DCE",
            contract=contract,
            direction="SHORT",
            offset="OPEN",
            price="100",
            quantity=1,
            occurred_at=(first + timedelta(seconds=5)).isoformat(),
            fee=None,
        )
        position = dict(
            exchange="DCE",
            contract=contract,
            direction="SHORT",
            hedge_flag="1",
            quantity=1,
            frozen=0,
        )
        held = {
            **flat,
            "orders": [order],
            "fills": [fill],
            "positions": [position],
            "observed_at": (first + timedelta(seconds=6)).isoformat(),
        }
        assert pilot.cabinet(held)
        assert pilot.position_owner == HTDY and pilot.position_side == "SHORT"
        assert pilot.model.side is None
        payload, now = observation(1, ["buy"])
        held["observed_at"] = (now - timedelta(seconds=1)).isoformat()
        pilot.observe(payload, held, now)
        closing = pilot.prepare(held, now)
        assert (closing["strategy"], closing["kind"], closing["side"]) == (
            HTDY,
            "CLOSE",
            "SHORT",
        )
        with pytest.raises(PilotError, match="SIMNOW_SHARED_CLAIM_CONFLICT"):
            pilot.claim_order(
                {**closing, "kind": "OPEN", "native_id": f"{day}:DCE:1:2:32"}, now
            )


def test_new_local_cabinet_book_keeps_two_rounds_atomically(tmp_path):
    from app.simulation_center.readback import ReadbackError

    path = tmp_path / "cabinet.sqlite3"
    first, second = (
        sample(),
        sample(observed_at=(NOW + timedelta(seconds=2)).isoformat()),
    )
    with Ledger(path) as ledger:
        ledger.publish(first, second)
        assert ledger.db.execute("SELECT count(*) FROM cabinet_samples").fetchone() == (
            2,
        )
        newer = sample(observed_at=(NOW + timedelta(seconds=4)).isoformat())
        with pytest.raises(ReadbackError, match="READBACK_REGRESSION"):
            ledger.publish(newer, second)
    with Ledger(path) as ledger:
        times = ledger.db.execute(
            "SELECT observed_at FROM cabinet_samples ORDER BY sequence"
        ).fetchall()
        assert times == [(first["observed_at"],), (second["observed_at"],)]


def test_new_local_book_rejects_identity_changes_and_unbound_prior_evidence(tmp_path):
    path = tmp_path / "cabinet.sqlite3"
    with Ledger(path, account_key="1" * 64) as ledger:
        ledger.publish(sample())
    with Ledger(path, account_key="1" * 64):
        pass
    with pytest.raises(PilotError, match="SIMNOW_SHARED_CABINET_IDENTITY_CHANGED"):
        Ledger(path, account_key="2" * 64)
    unowned = tmp_path / "unbound.sqlite3"
    with Ledger(unowned) as ledger:
        ledger.publish(sample())
    with pytest.raises(PilotError, match="SIMNOW_SHARED_CABINET_IDENTITY_UNPROVEN"):
        Ledger(unowned, account_key="1" * 64)


def test_confirmed_native_fill_cannot_change_without_a_new_trade_id(tmp_path):
    first_fill = dict(id="DCE:known-trade", order_id="DCE:order", price="120")
    first = sample(fills=[first_fill])
    later = sample(
        observed_at=(NOW + timedelta(seconds=2)).isoformat(),
        fills=[{**first_fill, "price": "121"}],
    )
    with Ledger(tmp_path / "cabinet.sqlite3") as ledger:
        ledger.publish(first)
        with pytest.raises(PilotError, match="SIMNOW_SHARED_RETAINED_FILL_CONFLICT"):
            ledger.publish(later)
        assert ledger.db.execute("SELECT count(*) FROM cabinet_samples").fetchone() == (
            1,
        )


def test_preopen_watch_waits_for_formal_input_but_propagates_fatal_failure(monkeypatch):
    from types import SimpleNamespace

    import subing_simnow_host as host

    checked = []
    opened = SimpleNamespace(
        active=lambda now: True, close=lambda: checked.append("closed")
    )
    candidates = iter((ValueError("PORTFOLIO_OWNER_MAPPING_MISSING"), opened))

    def market_for(day):
        current = next(candidates)
        if isinstance(current, Exception):
            raise current
        return current

    monkeypatch.setattr(host, "MarketDay", market_for)
    monkeypatch.setattr(host, "sleep", lambda seconds: checked.append("waited"))
    monkeypatch.setattr(
        host, "verify_live_prefix", lambda market: checked.append(market)
    )
    expiry = datetime.now(UTC) + timedelta(seconds=3)
    assert host.wait_for_market(DAY, expiry) is opened
    assert checked == ["waited", opened]

    def bad_input(market):
        raise PilotError("SUBING_SIMNOW_FORMAL_TICK_BINDING_UNPROVEN")

    monkeypatch.setattr(host, "MarketDay", lambda day: opened)
    monkeypatch.setattr(host, "verify_live_prefix", bad_input)
    with pytest.raises(PilotError, match="SUBING_SIMNOW_FORMAL_TICK_BINDING_UNPROVEN"):
        host.wait_for_market(DAY, expiry)
    assert checked[-1] == "closed"


def test_startup_rejects_hole_inside_completed_grace_even_with_later_bar(monkeypatch):
    from types import SimpleNamespace

    import subing_simnow_host as host

    now = datetime.now(UTC)
    first = now - timedelta(seconds=85)
    second = now - timedelta(seconds=25)
    event = SimpleNamespace(confirmed_at=second + timedelta(seconds=3))
    market = SimpleNamespace(
        day=DAY,
        contexts={},
        stream=object(),
        ends={"1m": {first, second}},
        active=lambda now: True,
    )
    rows = {(second, "jm", "1m"): event}
    monkeypatch.setattr(host, "preflight_prefix", lambda *args: rows)
    with pytest.raises(PilotError, match="SIMNOW_SHARED_COMPLETED_PREFIX_PENDING"):
        host.verify_live_prefix(market)
    rows[first, "jm", "1m"] = SimpleNamespace(confirmed_at=first + timedelta(seconds=3))
    host.verify_live_prefix(market)
