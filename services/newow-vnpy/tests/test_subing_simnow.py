from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from subing_simnow import (
    EXECUTION_PROFILE,
    InstrumentVolume,
    Ledger,
    PilotError,
    reconcile,
    verify_baseline,
)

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
        "quantity": 1,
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


@pytest.mark.parametrize("quantity", [1, 4])
@pytest.mark.parametrize("outage", ["none", "before_fill", "after_fill"])
def test_cabinet_fill_is_replayed_and_next_completed_minute_is_kept(tmp_path, quantity, outage):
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
        execution_profile=EXECUTION_PROFILE,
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
        pilot.bind_volume(day, InstrumentVolume(quantity, 1000))
        sent = first.bar_end + timedelta(seconds=2)
        pilot.observe(observation(executions[0]), baseline, sent)
        action = pilot.prepare(baseline, sent)
        assert (
            action["kind"] == "OPEN"
            and action["quantity"] == quantity
            and pilot.model.layers == []
        )
        action["native_id"] = f"{day}:DCE:1:2:3"
        assert action["attribution"]["reasons"] == ["ENTRY_MET"]
        assert action["attribution"]["signal_known_at"] == action["signal_known_at"]
        assert action["attribution"]["strategy_version"] == pilot.model.version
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
            quantity=quantity,
            filled=quantity,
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
            quantity=quantity,
            occurred_at=(first.bar_end + timedelta(seconds=4)).isoformat(),
            fee=None,
        )
        position = dict(
            exchange="DCE",
            contract=first.physical_contract,
            direction="LONG",
            hedge_flag="1",
            quantity=quantity,
            frozen=0,
        )
        fills = [fill]
        if quantity > 1:
            fills = [
                {**fill, "quantity": 1, "price": "99.5"},
                {**fill, "quantity": quantity - 1, "id": f"{day}:DCE:fill-43"},
            ]
        fact = {
            **baseline,
            "orders": [order],
            "fills": fills,
            "positions": [position],
            "observed_at": (second.bar_end + timedelta(seconds=2)).isoformat(),
        }
        if outage != "none":
            pilot.observe_offline(observation(executions[1]), second.bar_end + timedelta(seconds=1))
            assert pilot.deferred and pilot.claim
            pilot = Pilot(ledger, identity)
            if outage == "before_fill":
                for row in fills:
                    row["occurred_at"] = (second.bar_end + timedelta(seconds=1)).isoformat()
        assert pilot.cabinet(fact)
        assert not pilot.deferred
        assert pilot.model.layers[0]["price"] == (
            Decimal("100") if quantity == 1 else Decimal("99.875")
        )
        assert pilot.position_quantity == quantity
        pilot.observe(
            observation(executions[1]), fact, second.bar_end + timedelta(seconds=3)
        )
        if outage == "before_fill":
            assert pilot.audit_through == second.bar_end
            assert pilot.model.last_observation == first.bar_end
        else:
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
        assert restored.position_quantity == quantity
        assert restored.known_fills == {row["id"] for row in fills}
        with pytest.raises(PilotError, match="SUBING_SIMNOW_UNEXPECTED_WORKING_ORDER"):
            restored.cabinet(
                {**fact, "orders": [{**order, "status": "3", "filled": 0}]}
            )


@pytest.mark.parametrize("quantity", [1, 4])
def test_pinned_veighna_uses_native_session_identity_and_minimum(tmp_path, quantity):
    from queue import Queue
    from threading import Event

    from simulation_observer import PilotUnsent, build_gateway, claim_workdir

    with claim_workdir(tmp_path.resolve(), "simnow-first"):
        pytest.importorskip("vnpy_ctp")
        from vnpy_ctp.api import THOST_FTDC_TC_IOC, THOST_FTDC_VC_AV, THOST_FTDC_VC_CV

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
            gateway.bind_pilot_volume(str(DAY), InstrumentVolume(quantity, 1000))
            native_id = gateway.pilot_identity(str(DAY))
            sent = []
            td.reqOrderInsert = lambda request, reqid: (
                sent.append((request, reqid)) or 0
            )
            with pytest.raises(PilotUnsent):
                gateway.submit_pilot(
                    claim(native_id=native_id, quantity=quantity),
                    str(DAY),
                    gateway.fence + 1,
                )
            with pytest.raises(PilotUnsent, match="SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN"):
                gateway.submit_pilot(
                    claim(native_id=native_id, quantity=quantity + 1),
                    str(DAY),
                    gateway.fence,
                )
            stopped = Event()
            stopped.set()
            with pytest.raises(PilotUnsent, match="STOPPED_UNSENT"):
                gateway.submit_pilot(
                    claim(native_id=native_id, quantity=quantity), str(DAY), gateway.fence, stop=stopped
                )
            assert not sent
            gateway.submit_pilot(
                claim(native_id=native_id, quantity=quantity), str(DAY), gateway.fence
            )
            request, reqid = sent[0]
            assert (
                request["ExchangeID"],
                request["InstrumentID"],
                request["OrderRef"],
            ) == ("DCE", "jm2701", "3")
            assert (
                request["VolumeTotalOriginal"] == quantity
                and request["TimeCondition"] == THOST_FTDC_TC_IOC
                and request["VolumeCondition"]
                == (THOST_FTDC_VC_AV if quantity == 1 else THOST_FTDC_VC_CV)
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
        version=VERSION,
        run_id="shared",
        day=day,
        contract=contract,
        balance="100000",
        execution_profile=EXECUTION_PROFILE,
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
        pilot.bind_volume(day, InstrumentVolume(4, 1000))
        payload, now = observation(0, ["sell"])
        pilot.observe(payload, flat, now)
        first_action = pilot.prepare(flat, now)
        assert first_action["strategy"] != HTDY and first_action["quantity"] == 4
        # Force the other owner's opening through the same durable shared gate.
        action = pilot.prepare_htdy(flat, now)
        assert (
            action["kind"] == "OPEN"
            and action["side"] == "SHORT"
            and action["quantity"] == 4
        )
        action["native_id"] = f"{day}:DCE:1:2:31"
        pilot.claim_order(action, now)
        assert action["attribution"]["reasons"] == ["HTDY_SELL"]
        assert action["attribution"]["input_hash"] == "a" * 64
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
            quantity=4,
            filled=4,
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
            quantity=3,
            occurred_at=(first + timedelta(seconds=5)).isoformat(),
            fee=None,
        )
        position = dict(
            exchange="DCE",
            contract=contract,
            direction="SHORT",
            hedge_flag="1",
            quantity=4,
            frozen=0,
        )
        held = {
            **flat,
            "orders": [order],
            "fills": [fill, {**fill, "id": f"{day}:DCE:fill-32", "quantity": 1}],
            "positions": [position],
            "observed_at": (first + timedelta(seconds=6)).isoformat(),
        }
        assert pilot.cabinet(held)
        assert pilot.position_owner == HTDY and pilot.position_side == "SHORT"
        pilot.checkpoint(held)
        import json
        state = json.loads(ledger.db.execute("SELECT payload FROM pilot_checkpoint").fetchone()[0])
        assert state["opening_order"] == action["native_id"]
        assert state["owner"] == HTDY and state["quantity"] == 4
        assert pilot.position_quantity == 4
        assert pilot.known_fills == {f"{day}:DCE:fill-31", f"{day}:DCE:fill-32"}
        assert pilot.model.side is None
        payload, now = observation(1, ["buy"])
        held["observed_at"] = (now - timedelta(seconds=1)).isoformat()
        pilot.observe(payload, held, now)
        closing = pilot.prepare(held, now)
        assert closing["quantity"] == 4
        trace = closing["attribution"]
        assert trace["opening_order"] == action["native_id"]
        assert trace["reasons"] == ["HTDY_REVERSAL"]
        assert trace["signal_id"] == "htdy-1"
        assert trace["trigger"] == "STRATEGY"
        stressed = {**held, "account": {**held["account"], "equity": "1"}}
        locked = pilot.prepare(stressed, now)["attribution"]
        assert locked["trigger"] == "RISK" and locked["strategy"] == HTDY
        assert locked["reasons"] == ["HTDY_REVERSAL", "DAY_LOSS"]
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
        raise PilotError("SUBING_SIMNOW_FORMAL_MINUTE_BINDING_UNPROVEN")

    monkeypatch.setattr(host, "MarketDay", lambda day: opened)
    monkeypatch.setattr(host, "verify_live_prefix", bad_input)
    with pytest.raises(PilotError, match="SUBING_SIMNOW_FORMAL_MINUTE_BINDING_UNPROVEN"):
        host.wait_for_market(DAY, expiry)
    assert checked[-1] == "closed"


def test_startup_rejects_hole_inside_completed_grace_even_with_later_bar(monkeypatch):
    from types import SimpleNamespace

    import subing_simnow_host as host

    now = datetime.now(UTC)
    first = now - timedelta(seconds=85)
    second = now - timedelta(seconds=25)
    event = SimpleNamespace(confirmed_at=second + timedelta(seconds=3), notification_eligible=True)
    market = SimpleNamespace(
        day=DAY,
        contexts={},
        stream=object(),
        ends={"1m": {first, second}},
        active=lambda now: True,
    )
    rows = {(second, "jm", "1m"): event}

    def load_recovered(missing, now):
        if missing:
            assert missing == {(first, "jm", "1m")}
            raise PilotError("SIMNOW_SHARED_COMPLETED_PREFIX_PENDING")

    market.load_recovered_warmup = load_recovered
    monkeypatch.setattr(host, "read_completed", lambda *args: (rows, "0-0"))
    with pytest.raises(PilotError, match="SIMNOW_SHARED_COMPLETED_PREFIX_PENDING"):
        host.verify_live_prefix(market)
    rows[first, "jm", "1m"] = SimpleNamespace(confirmed_at=first + timedelta(seconds=3), notification_eligible=True)
    host.verify_live_prefix(market)


def test_minimum_volume_uses_native_contract_limits_without_clamping():
    assert InstrumentVolume(4, 200).quantity("OPEN", 0) == 4
    assert InstrumentVolume(2, 200).quantity("CLOSE", 4) == 4
    with pytest.raises(PilotError, match="SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN"):
        InstrumentVolume(5, 200).quantity("CLOSE", 4)
    with pytest.raises(PilotError, match="SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN"):
        InstrumentVolume(0, 200)


@pytest.mark.parametrize("unexpected_order", [False, True])
def test_flat_resume_preserves_interrupted_run_and_requires_flat_evidence(
    tmp_path, unexpected_order
):
    from subing_simnow import Pilot, VERSION

    original = dict(
        version=VERSION,
        run_id="shared",
        day=str(DAY),
        contract="JM2701",
        balance="100000",
        code="a" * 64,
        account_key="c" * 64,
        execution_profile=EXECUTION_PROFILE,
    )
    updated = {**original, "code": "b" * 64}
    day = str(DAY + timedelta(days=1))
    first = sample(trading_day=day, observed_at=(NOW + timedelta(days=1)).isoformat())
    first["account"].update(deposits="0", withdrawals="0")
    later = {**first, "observed_at": (NOW + timedelta(days=1, seconds=2)).isoformat()}
    if unexpected_order:
        later["positions"] = [dict(quantity=1, frozen=0)]
    with Ledger(
        tmp_path / "shared.sqlite3", account_key=original["account_key"]
    ) as ledger:
        initial = Pilot(ledger, original)
        initial.start(sample())
        initial.bind_volume(DAY, InstrumentVolume(1, 1000))
        ledger.publish(sample(), first, later)
        pilot = Pilot(ledger, updated, resume_flat_from=original["code"])
        if unexpected_order:
            with pytest.raises(PilotError, match="SUBING_SIMNOW_BASELINE_UNPROVEN"):
                pilot.start(later)
            assert [kind for kind, _ in ledger.events()] == [
                "baseline",
                "instrument_volume",
            ]
            return
        pilot.start(later)
        assert pilot.activation_after == datetime.fromisoformat(later["observed_at"])
        assert pilot.finished_day is None and pilot.day_equity[day] == Decimal("100000")
        assert [kind for kind, _ in ledger.events()] == [
            "baseline",
            "instrument_volume",
            "flat_resume",
        ]
        assert Pilot(ledger, updated).activation_after == pilot.activation_after


def test_atomic_multi_lot_reconciliation_retains_every_native_fill():
    action = claim(quantity=4)
    order = dict(
        id=action["native_id"],
        exchange="DCE",
        contract=action["contract"],
        direction="LONG",
        offset="OPEN",
        quantity=4,
        filled=4,
        price=action["price"],
        status="0",
        system_id="cabinet-101",
    )
    one = dict(
        id=f"{DAY}:DCE:f1",
        order_id=order["id"],
        exchange="DCE",
        contract=action["contract"],
        direction="LONG",
        offset="OPEN",
        price="1232",
        quantity=1,
        occurred_at=NOW.isoformat(),
        fee=None,
    )
    rest = {**one, "id": f"{DAY}:DCE:f2", "quantity": 3, "price": "1234"}
    matched = reconcile(sample(orders=[order], fills=[rest, one]), action, {})
    assert matched["quantity"] == 4
    assert Decimal(matched["price"]) == Decimal("1233.5")
    assert {row["id"] for row in matched["native_fills"]} == {one["id"], rest["id"]}
    with pytest.raises(PilotError, match="SIMNOW_NATIVE_ATOMIC_SIZE_UNPROVEN"):
        reconcile(
            sample(orders=[{**order, "filled": 1, "status": "2"}], fills=[one]),
            action,
            {},
        )


@pytest.mark.parametrize(
    "day_offset, dirty_cabinet", [(0, False), (0, True), (1, False)]
)
def test_adopt_empty_existing_book_preserves_baseline_and_settlement(
    tmp_path, day_offset, dirty_cabinet
):
    from subing_simnow import Pilot, VERSION

    original = dict(
        version=VERSION,
        run_id="shared",
        day=str(DAY),
        contract="JM2701",
        balance="100000",
        code="a" * 64,
        account_key="c" * 64,
    )
    updated = {**original, "code": "b" * 64, "execution_profile": EXECUTION_PROFILE}
    path = tmp_path / "book.sqlite3"
    baseline = sample()
    handoff_day = str(DAY + timedelta(days=day_offset))
    previous = sample(
        trading_day=handoff_day,
        observed_at=(NOW + timedelta(days=day_offset, seconds=1)).isoformat(),
    )
    last = sample(
        trading_day=handoff_day,
        observed_at=(NOW + timedelta(days=day_offset, seconds=2)).isoformat(),
    )
    last["account"].update(deposits="0", withdrawals="0")
    if dirty_cabinet:
        last["positions"] = [dict(quantity=1, frozen=0)]
    with Ledger(path, account_key=original["account_key"]) as ledger:
        Pilot(ledger, original).start(baseline)
        ledger.append("settlement_claim", {"day": str(DAY)})
        ledger.publish(baseline, previous, last)
        with pytest.raises(PilotError, match="SUBING_SIMNOW_RUN_IDENTITY_CHANGED"):
            Pilot(ledger, updated)
        pilot = Pilot(ledger, updated, adopt_empty_from=original["code"])
        if dirty_cabinet:
            with pytest.raises(PilotError, match="SUBING_SIMNOW_BASELINE_UNPROVEN"):
                pilot.start(last)
            assert [kind for kind, _ in ledger.events()] == [
                "baseline",
                "settlement_claim",
            ]
            return
        pilot.start(last)
        assert pilot.identity == updated
        assert [kind for kind, _ in ledger.events()] == [
            "baseline",
            "settlement_claim",
            "execution_revision",
        ]
    with Ledger(path, account_key=original["account_key"]) as ledger:
        pilot = Pilot(ledger, updated)
        assert pilot.baseline == baseline and pilot.settlement_attempts == {str(DAY)}
        assert handoff_day in pilot.day_equity
        assert pilot.activation_after == datetime.fromisoformat(last["observed_at"])
        assert list(ledger.samples()) == [baseline, previous, last]


def test_sessions_require_a_complete_night_and_continuation_consumes_old_code_once(tmp_path):
    from types import SimpleNamespace
    from simnow_continuous import continuation
    from subing_simnow_host import overnight_break
    path = tmp_path.resolve() / "book.db"
    with Ledger(path, account_key="a" * 64) as ledger:
        ledger.append("baseline", dict(identity=dict(code="old", balance="100")))
        assert continuation(path, "old") == ("100", ["--resume-flat-run-from", "old"])
        with pytest.raises(ValueError, match="UNEXPECTED_EXECUTION_VERSION"):
            continuation(path, "other")
        ledger.append("flat_resume", dict(identity=dict(code="current", balance="100")))
        assert continuation(path, "old") == ("100", [])
    sessions = [[NOW.isoformat(), (NOW + timedelta(hours=1)).isoformat()],
                [(NOW + timedelta(hours=9)).isoformat(), (NOW + timedelta(hours=10)).isoformat()]]
    market = SimpleNamespace(context={"sessions": sessions}, minutes=[NOW + timedelta(hours=1)], index=0)
    assert not overnight_break(market, NOW + timedelta(hours=2))
    market.index = 1
    assert overnight_break(market, NOW + timedelta(hours=2))


def closed_book(ledger, contract="JM2705", *, update=False):
    from types import SimpleNamespace
    from subing_simnow import Pilot, VERSION

    identity = dict(version=VERSION, run_id="shared", account_key="a" * 64,
                    contract="JM2701", day=str(DAY), balance="100000", code="a" * 64,
                    execution_profile=EXECUTION_PROFILE)
    pilot = Pilot(ledger, identity)
    close = sample(watermark=3)
    close["account"].update(currency="CNY", previous_balance="100000", deposits="0", withdrawals="0")
    ledger.publish(close)
    pilot.start(close)
    pilot.bind_volume(DAY, InstrumentVolume(1, 100))
    pilot.checkpoint(close)
    pilot.record("day_end", dict(day=str(DAY)))
    tomorrow = DAY + timedelta(days=1)
    market = SimpleNamespace(day=tomorrow, contract=contract, delayed_through=NOW,
                             context=dict(previous=str(DAY), metadata_hash="d" * 64))
    pair = [dict(close, trading_day=str(tomorrow), observed_at=(NOW + timedelta(days=1, seconds=i)).isoformat(),
                 account=dict(close["account"])) for i in (1, 2)]
    target = dict(identity, contract=contract, code="b" * 64 if update else identity["code"])
    return Pilot(ledger, target, resume_flat_from=identity["code"] if update else None), market, pair


@pytest.mark.parametrize("contract,update", [("JM2705", False), ("JM2709", True), ("JM2701", False)])
def test_flat_day_replay_preserves_book_and_drops_old_intents(tmp_path, contract, update):
    from subing_simnow import Pilot
    from simnow_continuous import continuation

    path = tmp_path.resolve() / "roll.db"
    with Ledger(path, account_key="a" * 64) as ledger:
        pilot, market, pair = closed_book(ledger, contract, update=update)
        target = pilot.target_identity
        pilot.htdy_target = "LONG"
        pilot.pending_signal = {"signal_id": "old"}
        ledger.publish(*pair)
        proof = pilot.flat_day_proof(market, *pair)
        assert pilot.identity["contract"] == "JM2701"
        pilot.resume_flat_day(proof)
        assert pilot.identity == target and not pilot.rolling
        assert pilot.pending_signal is pilot.htdy_target is pilot.volume is None
        assert pilot.prepare(pair[-1], NOW + timedelta(days=1, seconds=3)) is None
        assert pilot.baseline["trading_day"] == str(DAY)
        assert pilot.activation_after == datetime.fromisoformat(pair[-1]["observed_at"])
        assert [kind for kind, _ in ledger.events()][-1] == (
            "delayed_warmup" if contract == "JM2701" else "contract_roll"
        )
        assert continuation(path, "previous") == ("100000", [])
    with Ledger(path, account_key="a" * 64) as ledger:
        restored = Pilot(ledger, target)
        assert restored.identity == target and restored.day_equity == pilot.day_equity
        assert restored.activation_after == pilot.activation_after and not restored.rolling
        assert restored.cabinet(pair[-1])
        with pytest.raises(PilotError, match="LEDGER_CONFLICT"):
            restored.resume_flat_day(proof)
        assert len(list(ledger.events())) == 4 and len(list(ledger.samples())) == 3


@pytest.mark.parametrize("fault", ["holding", "frozen", "working", "fill", "watermark", "changed_funds",
                                   "previous", "stale_pair", "interrupted", "missing_close", "wrong_account",
                                   "close_frozen"])
def test_flat_roll_rejects_unproved_account_history(tmp_path, fault):
    from subing_simnow import Pilot

    with Ledger(tmp_path / "book") as ledger:
        pilot, market, pair = closed_book(ledger)
        if fault == "holding":
            for item in pair:
                item["positions"] = [dict(quantity=1, frozen=0)]
        if fault == "frozen":
            for item in pair:
                item["account"]["frozen_fee"] = "1"
        if fault == "working":
            pair[1]["orders"] = [dict(id="unknown")]
        if fault == "fill":
            pair[1]["fills"] = [dict(id="unknown")]
        if fault == "watermark":
            pair[1]["watermark"] += 1
        if fault == "changed_funds":
            for item in pair:
                item["account"]["previous_balance"] = "90000"
        if fault == "previous":
            market.context["previous"] = "2026-12-07"
        if fault == "interrupted":
            ledger.publish(dict(pair[0], positions=[dict(quantity=1, frozen=0)],
                                observed_at=(NOW + timedelta(days=1)).isoformat()))
        if fault == "missing_close":
            ledger.db.execute("DELETE FROM pilot_checkpoint")
        if fault == "close_frozen":
            import json
            close = next(ledger.samples())
            close["account"]["frozen_margin"] = "1"
            ledger.db.execute("UPDATE cabinet_samples SET payload=?", (json.dumps(close),))
        if fault == "wrong_account":
            with pytest.raises(PilotError, match="IDENTITY_CHANGED"):
                Pilot(ledger, dict(pilot.target_identity, account_key="b" * 64))
            return
        ledger.publish(*pair)
        if fault == "stale_pair":
            pair.reverse()
        with pytest.raises(PilotError):
            pilot.flat_day_proof(market, *pair)
        assert pilot.identity["contract"] == "JM2701" and pilot.rolling
        assert all(kind != "contract_roll" for kind, _ in ledger.events())


@pytest.mark.parametrize("risk", ["position_owner", "position_quantity", "claim", "deferred", "opening_order"])
def test_roll_with_old_obligation_holds_before_login(tmp_path, risk):
    from simnow_recovery import Recovery
    from threading import Event
    from types import SimpleNamespace

    with Ledger(tmp_path / "book") as ledger:
        pilot, market, _ = closed_book(ledger)
        setattr(pilot, risk, 1)
        projection = SimpleNamespace(status=lambda *_: None)
        recovery = Recovery(pilot, market, projection, Event(), None, False)
        recovery.wait = lambda *_: None
        with pytest.raises(PilotError, match="CONTRACT_CHANGED"):
            recovery.run(lambda _: pytest.fail("unexpected login"), None)
        assert pilot.recovery["hold"] and pilot.identity["contract"] == "JM2701"


@pytest.mark.parametrize("contract", ["JM2701", "JM2705"])
def test_flat_day_session_waits_for_prefix_then_reacquires_fresh_pair(tmp_path, monkeypatch, contract):
    from threading import Event
    from types import SimpleNamespace
    import subing_simnow_host as host
    from simnow_recovery import Recovery
    from subing_simnow import Pilot

    with Ledger(tmp_path / "book") as ledger:
        pilot, market, pair = closed_book(ledger, contract)
        checks, waits, fences = [], [], []
        market.verify_session = lambda: checks.append("rank")
        market.active = lambda _: True
        market.require_recovery_before = lambda _: None
        market.context["day_end"] = (NOW + timedelta(days=2)).isoformat()
        renewed = [dict(item, observed_at=(NOW + timedelta(days=1, seconds=i)).isoformat())
                   for i, item in enumerate(pair, 5)]
        rounds = iter((pair, renewed))
        projection = SimpleNamespace(status=lambda *_: None, flush=lambda *_: None)
        stop = Event()
        recovery = Recovery(pilot, market, projection, stop, None, False)
        assert recovery.watch_only
        recovery.wait = lambda phase, delay: waits.append((phase, delay))
        gateway = SimpleNamespace(check_fence=fences.append, bind_pilot_volume=lambda *_: None)
        cabinet = SimpleNamespace(
            gateway=gateway, sample_fence=19, state=SimpleNamespace(day=market.day),
            stable_sample=lambda: next(rounds), recovery=recovery, stop=stop,
            instrument=lambda: ({}, InstrumentVolume(2, 30)), settle=stop.set,
        )

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return NOW + timedelta(days=1, seconds=8)

        def pending_once(_):
            checks.append("prefix")
            if not waits:
                raise PilotError("SIMNOW_SHARED_COMPLETED_PREFIX_PENDING")

        monkeypatch.setattr(host, "datetime", Clock)
        monkeypatch.setattr(host, "verify_live_prefix", pending_once)
        recovery.run(lambda _: (SimpleNamespace(close=lambda: None), cabinet),
                     lambda c: host.run_session(c, ledger, pilot, market, None,
                                                Decimal("100000"), projection=projection))
        assert checks == ["rank", "prefix", "prefix", "rank"]
        assert waits == [("RECONCILING", 3)] and len(fences) >= 3
        assert pilot.activation_after.isoformat() == renewed[-1]["observed_at"]
        assert pilot.identity["contract"] == contract and pilot.volume.minimum == 2
        assert not pilot.claim and not pilot.recovery["hold"]
        assert Pilot(ledger, pilot.target_identity).activation_after == pilot.activation_after


def test_flat_roll_after_closed_htdy_trade_keeps_original_fills_and_equity(tmp_path):
    from types import SimpleNamespace
    from subing_simnow import HTDY, Pilot, VERSION

    identity = dict(version=VERSION, run_id="shared", contract="JM2701", day=str(DAY),
                    balance="100000", code="a" * 64, execution_profile=EXECUTION_PROFILE)
    with Ledger(tmp_path / "book") as ledger:
        pilot = Pilot(ledger, identity)
        baseline = sample(watermark=5)
        baseline["account"].update(currency="CNY", previous_balance="100000", deposits="0", withdrawals="0")
        ledger.publish(baseline)
        pilot.start(baseline)
        pilot.bind_volume(DAY, InstrumentVolume(1, 10))
        orders, fills = [], []
        for index, kind in enumerate(("OPEN", "CLOSE"), 1):
            at = NOW + timedelta(seconds=index * 10)
            action = claim(native_id=f"{DAY}:DCE:1:2:{index}", decision_id=f"d-{index}",
                           strategy=HTDY, kind=kind, offset=kind, bar_end=at.isoformat(),
                           price=str(100 + index), claimed_at=at.isoformat())
            pilot.record("claim", action, key="claim:" + action["decision_id"])
            terms = dict(direction="LONG" if kind == "OPEN" else "SHORT", contract="JM2701",
                         exchange="DCE", quantity=1, offset=kind, price=action["price"])
            orders.append(dict(terms, id=action["native_id"], status="0", filled=1, system_id=str(index)))
            fills.append(dict(terms, id=f"f-{index}", order_id=action["native_id"],
                              occurred_at=(at + timedelta(seconds=1)).isoformat()))
            positions = [dict(terms, hedge_flag="1", frozen=0)] if kind == "OPEN" else []
            current = dict(baseline, orders=orders, fills=fills, positions=positions,
                           observed_at=(at + timedelta(seconds=3)).isoformat(),
                           account=dict(baseline["account"], equity="100050", available="100050"))
            ledger.publish(current)
            assert pilot.cabinet(current)
            pilot.checkpoint(current)
        pilot.record("day_end", dict(day=str(DAY)))
        target = dict(identity, contract="JM2705")
        pilot = Pilot(ledger, target)
        tomorrow = DAY + timedelta(days=1)
        market = SimpleNamespace(day=tomorrow, contract="JM2705",
                                 context=dict(previous=str(DAY), metadata_hash="c" * 64))
        pair = [dict(baseline, trading_day=str(tomorrow),
                     observed_at=(NOW + timedelta(days=1, seconds=i)).isoformat(),
                     account=dict(current["account"], previous_balance="100050")) for i in (1, 2)]
        ledger.publish(*pair)
        pilot.resume_flat_day(pilot.flat_day_proof(market, *pair))
        restored = Pilot(ledger, target)
        assert restored.known_fills == {"f-1", "f-2"} and len(restored.known_orders) == 2
        assert restored.day_equity[str(tomorrow)] == Decimal("100050")
        assert restored.position_quantity == 0 and restored.identity == target
        assert [item["strategy"] for kind, item in ledger.events() if kind == "claim"] == [HTDY, HTDY]


def test_subing_decisions_have_distinct_ids_across_flat_day_restart(tmp_path):
    from types import SimpleNamespace
    from app.subing_model.account import encode_execution
    from subing_simnow import Pilot, VERSION
    from tests.unit.subing_one_lot.test_policy import fixture

    executions, tech, schedule, structures = fixture(
        [100, 101, 100, 101], {0: {"near_zero_golden": True}, 2: {"near_zero_golden": True}},
        next_day_at=2,
    )
    old, new = executions[0].bar, executions[2].bar
    identity = dict(version=VERSION, run_id="shared", contract=old.physical_contract,
                    day=str(old.trading_day), balance="100000", code="a" * 64,
                    execution_profile=EXECUTION_PROFILE)
    baseline = sample(watermark=0, trading_day=str(old.trading_day),
                      observed_at=(old.bar_end - timedelta(seconds=2)).isoformat())
    baseline["account"].update(currency="CNY", previous_balance="100000", deposits="0", withdrawals="0")

    def cancel_first(pilot, item, snapshot):
        at = item.bar.bar_end
        day = str(item.bar.trading_day)
        pilot.bind_volume(day, InstrumentVolume(1, 100))
        cal = schedule[day]
        body = dict(execution=encode_execution(item), technical=tech[at], structure=structures[at.isoformat()],
                    schedule=cal, sessions=[[cal["first_open"], cal["day_end"]]])
        now = at + timedelta(seconds=2)
        pilot.observe(body, snapshot, now)
        action = pilot.prepare(snapshot, now)
        assert action["attribution"]["run_id"] == "shared"
        action["native_id"] = day + ":DCE:1:1:1"
        pilot.claim_order(action, now)
        pilot.resolve(now, unsent="expired")
        return action["decision_id"]

    with Ledger(tmp_path / "roll.db") as ledger:
        pilot = Pilot(ledger, identity)
        ledger.publish(baseline)
        pilot.start(baseline)
        first = cancel_first(pilot, executions[0], baseline)
        close = dict(baseline, observed_at=(old.bar_end + timedelta(minutes=2)).isoformat())
        ledger.publish(close)
        pilot.checkpoint(close)
        pilot.record("day_end", dict(day=str(old.trading_day)))
        market = SimpleNamespace(day=new.trading_day, contract=identity["contract"], delayed_through=new.session_open_at,
                                 context=dict(previous=str(old.trading_day), metadata_hash="b" * 64))
        pair = [dict(baseline, trading_day=str(new.trading_day),
                     observed_at=(new.bar_end - timedelta(seconds=i)).isoformat()) for i in (4, 2)]
        ledger.publish(*pair)
        pilot.resume_flat_day(pilot.flat_day_proof(market, *pair))
        second = cancel_first(Pilot(ledger, identity), executions[2], pair[1])
        assert first == "shared:1" and second == f"shared:{market.contract}:{market.day}:1"
        restored = Pilot(ledger, identity)
        assert restored.claim is None and len(restored.unsent_orders) == 2


def test_flat_day_preserves_three_loss_pause_even_across_an_empty_segment(tmp_path):
    from app.subing_model.account import encode_execution
    from subing_simnow import Pilot
    from tests.unit.subing_one_lot.test_policy import losing_fixture, run

    executions, observations, engine, model, schedule, structures = losing_fixture()
    losses = model.restore(run(executions, observations, engine)["decision_checkpoint"])
    fresh = executions[13]
    day = str(fresh.bar.trading_day)
    at = fresh.bar.bar_end
    with Ledger(tmp_path / "flat") as ledger:
        pilot = Pilot(ledger, dict(contract=fresh.bar.physical_contract, run_id="shared"))
        pilot.model = losses
        pilot._reset_flat_strategy(carry_risk=True)
        pilot._reset_flat_strategy(carry_risk=True)
        pilot.day_equity[day] = Decimal("100000")
        pilot.bind_volume(day, InstrumentVolume(1, 10))
        pilot.observe(dict(execution=encode_execution(fresh), technical=observations[at],
                           structure=structures[at.isoformat()], schedule=schedule[day]),
                      sample(), at + timedelta(seconds=1))
        assert pilot.model.loss_streak == pilot.model.closed_trade_count == 3
        assert pilot.model.loss_pause_day == losses.loss_pause_day and pilot.model.loss_pause_at
        assert pilot.model.last_closed_net == losses.last_closed_net
        assert pilot.model.pending is None


@pytest.mark.parametrize("fault", ["none", "wrong_hold", "tail", "frozen", "pending", "next_balance"])
def test_manual_query_close_requires_latest_flat_pair_then_rechecks_new_day(tmp_path, fault):
    from types import SimpleNamespace
    from app.subing_model.account import encode_execution
    from simnow_continuous import continuation
    from subing_simnow import Pilot, VERSION
    from tests.unit.subing_one_lot.test_policy import fixture

    executions, tech, schedule, structures = fixture([100, 101, 80], {})
    last = executions[-1]
    end, day = last.bar.bar_end, last.bar.trading_day
    key = "a" * 64
    identity = dict(version=VERSION, run_id="shared", account_key=key, day=str(day), balance="100000",
                    contract=last.bar.physical_contract, code="b" * 64, execution_profile=EXECUTION_PROFILE)
    target = dict(identity, code="c" * 64)

    def snapshot(offset, generation=2, trading=day):
        row = sample(trading_day=str(trading), watermark=2, generation=generation,
                     started_at=(end + timedelta(seconds=offset)).isoformat(),
                     observed_at=(end + timedelta(seconds=offset + 1)).isoformat())
        row["account"].update(previous_balance="100000", deposits="0", withdrawals="0", currency="CNY")
        return row

    path = tmp_path.resolve() / "manual.db"
    with Ledger(path, account_key=key) as ledger:
        pilot = Pilot(ledger, identity)
        baseline = snapshot(-300, 1)
        ledger.publish(baseline)
        pilot.start(baseline)
        pilot.record("connection", dict(
            hold="incident", generation=1, phase="MANUAL_REQUIRED", changed_at=baseline["observed_at"],
            failure=dict(reason="SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT", section="account", trading_day=day.strftime("%Y%m%d")),
        ))
        pilot.observe_offline(dict(execution=encode_execution(last), technical=tech[end],
                                   structure=structures[end.isoformat()], schedule=schedule[str(day)],
                                   sessions=[[schedule[str(day)]["first_open"], end.isoformat()]]),
                              end + timedelta(seconds=1))
        first, second = snapshot(5), snapshot(9)
        if fault == "frozen":
            first["account"]["frozen_fee"] = second["account"]["frozen_fee"] = "5"
        ledger.publish(first, second)
        pilot.checkpoint(second)
        if fault == "tail":
            ledger.publish(snapshot(12, 3))
        if fault == "pending":
            pilot.claim = claim()
        now = end + timedelta(seconds=20)
        if fault not in ("none", "next_balance"):
            with pytest.raises(PilotError):
                pilot.resume_query_close("other" if fault == "wrong_hold" else "incident", target, now)
            assert Pilot(ledger, identity).recovery["hold"] == "incident"
            return
        pilot.resume_query_close("incident", target, now)
        with pytest.raises(PilotError):
            pilot.resume_query_close("incident", target, now)
        assert continuation(path, identity["code"]) == ("100000", [])
        pilot = Pilot(ledger, target)
        tomorrow = day + timedelta(days=1)
        market = SimpleNamespace(day=tomorrow, contract=identity["contract"], delayed_through=None,
                                 context={"previous": str(day), "metadata_hash": "f" * 64})
        assert pilot.needs_flat_day(market) and pilot.finished_day == str(day)
        pair = [snapshot(i, 3, tomorrow) for i in (86400, 86410)]
        if fault == "next_balance":
            for row in pair:
                row["account"]["previous_balance"] = "30000"
        ledger.publish(*pair)
        if fault == "next_balance":
            with pytest.raises(PilotError, match="FUNDS_CONFLICT"):
                pilot.flat_day_proof(market, *pair)
            return
        pilot.resume_flat_day(pilot.flat_day_proof(market, *pair))
        assert not Pilot(ledger, target).needs_flat_day(market)


@pytest.mark.parametrize("fault", ["ok", "wrong_hold", "stale", "next_day", "frozen", "gap", "pending",
                                  "claim", "wrong_reason", "code", "duplicate", "wrong_session", "missing_order",
                                  "insert_failed", "statement_ok", "statement_currency", "statement_funds",
                                  "statement_hash", "statement_day", "statement_orders", "statement_late",
                                  "statement_generation", "statement_wrong_previous", "statement_restart",
                                  "statement_restart_frozen", "statement_morning_ok", "statement_morning_late",
                                  "statement_morning_order", "statement_morning_day", "statement_morning_prefix",
                                  "statement_morning_stop", "statement_morning_frozen", "statement_morning_timeout",
                                  "statement_morning_projection", "statement_morning_tamper",
                                  "statement_morning_close", "statement_morning_foreign", "statement_morning_fast",
                                  "statement_morning_replaced", "statement_morning_auto",
                                  "statement_morning_auto_no_night", "statement_morning_auto_risk",
                                  "statement_morning_auto_pending", "statement_morning_auto_fills",
                                  "statement_morning_auto_old_fills", "statement_morning_auto_manual"])
def test_post_close_seal_keeps_interrupted_prefix_and_requires_fresh_pair(tmp_path, fault, monkeypatch):
    from types import SimpleNamespace
    from app.subing_model.account import encode_execution
    from simnow_continuous import continuation
    from subing_simnow import Pilot, VERSION, HTDY
    from tests.unit.subing_one_lot.test_policy import fixture

    executions, tech, schedule, structures = fixture([100, 101, 80], {})
    last = executions[0]
    at, day = last.bar.bar_end, last.bar.trading_day
    end = executions[-1].bar.bar_end
    key = "a" * 64
    identity = dict(version=VERSION, run_id="shared", account_key=key, day=str(day), balance="100000",
                    contract=last.bar.physical_contract, code="b" * 64, execution_profile=EXECUTION_PROFILE)
    auto = fault.startswith("statement_morning_auto")
    target = identity if auto else dict(identity, code="c" * 64)
    windows = [[schedule[str(day)]["first_open"], end.isoformat()]]
    market = SimpleNamespace(day=day, contract=identity["contract"], context=dict(
        sessions=windows, day_end=end.isoformat(), metadata_hash="e" * 64))
    def snapshot(offset, generation=2):
        row = sample(trading_day=str(day), watermark=2, generation=generation,
                     started_at=(end + timedelta(seconds=offset)).isoformat(),
                     observed_at=(end + timedelta(seconds=offset+1)).isoformat())
        row["account"].update(previous_balance="100000", deposits="0", withdrawals="0", currency="CNY")
        return row
    if fault.startswith("statement_morning"):
        schedule[str(day)]["next_open"] = (end + timedelta(hours=1)).isoformat()
    if fault == "statement_morning_auto_no_night":
        schedule[str(day)]["next_open"] = datetime.combine(
            day + timedelta(days=1), datetime.min.time(), UTC).replace(hour=1).isoformat()
    path = tmp_path.resolve() / ("jm-shared-simnow.sqlite3" if auto else "interrupted.db")
    with Ledger(path, account_key=key) as ledger:
        pilot = Pilot(ledger, identity)
        baseline = snapshot(-300, 1)
        ledger.publish(baseline)
        pilot.start(baseline)
        pilot.observe_offline(dict(execution=encode_execution(last), technical=tech[at],
                                   structure=structures[at.isoformat()], schedule=schedule[str(day)],
                                   sessions=windows), at + timedelta(seconds=1))
        pilot.record("instrument_volume", dict(day=str(day), minimum=1, maximum=10))
        order = claim(native_id=f"{day}:DCE:1:2:3", contract=market.contract, strategy=HTDY,
                      bar_end=at.isoformat(), claimed_at=at.isoformat())
        pilot.record("claim", order)
        pilot.record("resolution", dict(fill=None, known_at=(at+timedelta(seconds=2)).isoformat()))
        final_order = dict(id=order["native_id"], contract=market.contract, status="5", filled=0,
                           system_id="fixture", direction="LONG", offset="OPEN", quantity=1, price=order["price"])
        old = snapshot(-110, 1)
        old["orders"] = [final_order]
        ledger.publish(old)
        pilot.checkpoint(old)
        locked = (at+timedelta(seconds=20)).isoformat()
        reason = "other" if fault == "wrong_reason" else "SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION"
        flags = {}
        if auto:
            from subing_simnow import AUTO_MORNING
            reason = "SUBING_SIMNOW_COMPLETED_GAP"
            pilot.pause_market(reason, day, at + timedelta(seconds=20))
            locked = (end + timedelta(seconds=8)).isoformat()
            flags["morning_policy"] = AUTO_MORNING
        state = dict(hold="incident", generation=1, phase="MANUAL_REQUIRED", changed_at=locked,
                     **flags, failure=dict(reason=reason, failed_at=locked, generation=1,
                                           trading_day=day.strftime("%Y%m%d")))
        if fault == "statement_morning_auto":
            from threading import Event
            import json
            import simnow_recovery
            import simnow_continuous as supervisor
            import subing_simnow_host as runtime
            class CloseClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.fromisoformat(locked)
            monkeypatch.setattr(simnow_recovery, "datetime", CloseClock)
            monkeypatch.setattr(simnow_recovery, "uuid4", lambda: SimpleNamespace(hex="incident"))
            recovery = simnow_recovery.Recovery(pilot, market, SimpleNamespace(status=lambda *a: None),
                                                Event(), None, False)
            recovery.auto_morning = True
            recovery.ready(at)
            def fail(cabinet):
                cabinet.state.login(1, day.strftime("%Y%m%d"))
                raise PilotError(reason)
            def session_factory(generation):
                return SimpleNamespace(close=lambda: None), SimpleNamespace(
                    state=runtime.Readback(), failed=False, native_code=None)
            with pytest.raises(PilotError, match=reason):
                recovery.run(session_factory, fail)
            assert pilot.recovery["morning_policy"] == AUTO_MORNING
            monkeypatch.setattr(runtime, "execution_code", lambda: identity["code"])
            monkeypatch.setattr(supervisor, "following_day", lambda previous, first: day + timedelta(days=1))
            supervisor.save_once(path.parent / "morning-policy.json", json.dumps(dict(
                schema=AUTO_MORNING, account_key=key, run_id="shared", code=identity["code"],
                after=1, pending_sha256="d"*64)))
            plan, due = supervisor.scheduled_request(path.parent, end + timedelta(seconds=30))
            assert plan["policy"] == AUTO_MORNING
            assert supervisor.scheduled_request(path.parent, due, claim=True) == (plan, due)
            assert supervisor.scheduled_request(path.parent, due, claim=True) is None
        else:
            pilot.record("connection", state)
        if fault.startswith("statement_"):
            from simnow_statement import _BALANCES, _ZERO
            from guiyi_quant.subing_decision import _digest
            seq = ledger.db.execute("SELECT max(sequence) FROM events").fetchone()[0]
            assert continuation(path, identity["code"]) == (None, [])
            assert continuation(path, None, incident=seq, automatic=auto)[1][-1] == "incident"
            with pytest.raises(ValueError, match="INCIDENT_MISMATCH"):
                continuation(path, None, incident=seq - 1)
            tomorrow = day + timedelta(days=1)
            statement = dict(schema="simnow_ctp_daily_mtm_v1", trading_day=str(day), account_key=key,
                             currency="CNY", settlement_id=1, fragments=2, content_sha256="a" * 64,
                             balance="100000.00", detail_sections=[],
                             funds={**dict.fromkeys(_BALANCES, "100000.00"), **dict.fromkeys(_ZERO, "0.00")})
            statement["digest"] = _digest(statement)
            if fault == "statement_hash":
                statement["content_sha256"] = "b" * 64
            new = SimpleNamespace(day=tomorrow, contract=market.contract, delayed_through=None, context=dict(
                previous=str(day), first_open=(end + timedelta(hours=1)).isoformat(), metadata_hash="e" * 64))
            if fault.startswith("statement_morning"):
                from threading import Event
                import subing_simnow_host as host
                stop = Event()
                opened = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 1, tzinfo=UTC)
                check = opened - timedelta(minutes=15)
                current = check
                class Clock(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return current
                monkeypatch.setattr(host, "datetime", Clock)
                def advance(seconds):
                    nonlocal current
                    assert Pilot(ledger, identity).recovery["hold"] == "incident"
                    if fault == "statement_morning_stop":
                        stop.set()
                    current = opened + timedelta(seconds=140 if fault != "statement_morning_timeout" else 480)
                monkeypatch.setattr(stop, "wait", advance)
                new.context["sessions"] = [
                    [new.context["first_open"], (end + timedelta(hours=3)).isoformat()],
                    [opened.isoformat(), (opened + timedelta(hours=1)).isoformat()]]
                if fault == "statement_morning_auto_no_night":
                    new.context["first_open"] = opened.isoformat()
                    new.context["sessions"] = new.context["sessions"][1:]
                    new.minutes = [opened + timedelta(minutes=1)]
                if fault == "statement_morning_auto_risk":
                    pilot.halted_days.add(str(day))
                if fault == "statement_morning_auto_pending":
                    pilot.claim = {"native_id": "unknown"}
                if fault == "statement_morning_auto_manual":
                    pilot.recovery.pop("morning_policy")
                if fault == "statement_morning_auto_fills":
                    pilot.known_fills.add(f"{day}:DCE:1")
                if fault == "statement_morning_auto_old_fills":
                    assert pilot.auto_morning_eligible()
                    pilot.day_equity[str(day - timedelta(days=1))] = Decimal("100000")
                    pilot.known_fills.add(f"{day - timedelta(days=1)}:DCE:1")
                    assert pilot.auto_morning_eligible()
                    pilot = Pilot(ledger, identity)
                if fault == "statement_morning_day":
                    new.context["first_open"] = opened.isoformat()
                new.verify_session = lambda: None
                monkeypatch.setattr(host, "verify_live_prefix", lambda m: None)
                bars = [opened + timedelta(minutes=i) for i in (1, 2)]
                new._verified = {(t, "jm", "1m"): SimpleNamespace(
                    observation_id=f"{tomorrow}:{market.contract}:1m:{t.isoformat()}", stream_id=f"{i+1}-0",
                    raw_received_at=t + timedelta(seconds=1), confirmed_at=t + timedelta(seconds=6),
                    notification_eligible=fault != "statement_morning_late", to_json=lambda: "{}") for i, t in enumerate(bars)}
                if fault == "statement_morning_foreign":
                    new._verified[bars[0], "jm", "1m"].observation_id = "foreign"
                if fault == "statement_morning_fast":
                    new._verified[bars[0], "jm", "1m"].confirmed_at = bars[0] + timedelta(seconds=1)
                new.recovery_prefix = lambda now, start: (
                    None if fault == "statement_morning_prefix" and now > opened + timedelta(seconds=140) else bars)
                generations, phases = [], []
                def factory(generation):
                    generations.append(generation)
                    def read_pair():
                        nonlocal current
                        offset = int((current - end).total_seconds())
                        result = [snapshot(offset + i, generation) for i in (1, 5)]
                        for row in result:
                            row["trading_day"] = str(tomorrow)
                            if fault == "statement_morning_order" and generation == 2:
                                row["orders"] = [final_order]
                            if fault == "statement_morning_frozen" and generation == 3:
                                row["account"]["frozen_fee"] = "1"
                        current += timedelta(seconds=9)
                        return result
                    def close():
                        if fault == "statement_morning_close" and generation == 3:
                            raise PilotError("close")
                    return SimpleNamespace(close=close), SimpleNamespace(
                        login=lambda: None, stable_sample=read_pair, sample_fence=1, query_after=0,
                        gateway=SimpleNamespace(check_fence=lambda f: None, previous_statement=lambda d, s: statement))
                def flush(phase):
                    phases.append(phase)
                    if fault == "statement_morning_projection" and len(phases) == 2:
                        raise PilotError("projection")
                def morning():
                    host.close_interruption(pilot, target, new, "incident", SimpleNamespace(flush=flush),
                                            factory, stop, cross_day=True, morning=True, automatic=auto)
                if fault == "statement_morning_close":
                    with pytest.raises(PilotError, match="close"):
                        morning()
                    assert Pilot(ledger, target).morning_pending
                    assert continuation(path, identity["code"]) == (None, [])
                    return
                if fault not in {"statement_morning_ok", "statement_morning_tamper", "statement_morning_replaced",
                                 "statement_morning_auto", "statement_morning_auto_no_night",
                                 "statement_morning_auto_old_fills"}:
                    with pytest.raises(ValueError):
                        morning()
                    assert Pilot(ledger, identity).recovery["hold"] == "incident"
                    assert "WAITING_SESSION" not in phases
                    if auto:
                        assert not generations
                    return
                morning()
                assert generations == [2, 3] and phases == ["MANUAL_REQUIRED"] * 2
                restored = Pilot(ledger, target)
                assert restored.query_recheck and restored.statement_day == str(tomorrow)
                assert continuation(path, identity["code"]) == (None, [])
                assert pilot.target_identity == target
                if fault == "statement_morning_tamper":
                    import json
                    proof = list(ledger.events())[-1][1]
                    proof["morning"]["bars"][1]["id"] = "changed"
                    ledger.db.execute("UPDATE events SET payload=? WHERE kind='statement_close'", (json.dumps(proof),))
                    with pytest.raises(PilotError):
                        Pilot(ledger, target)
                    return
                cabinet = factory(4)[1]
                fresh = cabinet.stable_sample()
                cabinet.stable_sample = lambda: fresh
                cabinet.state = SimpleNamespace(day=None)
                cabinet.stop = stop
                cabinet.recovery = SimpleNamespace(recovering=False, stop=stop, report=lambda phase: None)
                cabinet.instrument = lambda: (object(), InstrumentVolume(1, 10))
                cabinet.gateway.bind_pilot_volume = lambda day, volume: stop.set()
                new.active = lambda now: True
                new.require_recovery_before = lambda activation: None
                if fault == "statement_morning_replaced":
                    new._verified[bars[0], "jm", "1m"].to_json = lambda: "replaced"
                    with pytest.raises(PilotError, match="MORNING_HANDOFF_INVALID"):
                        host.run_session(cabinet, ledger, pilot, new, None, Decimal("100000"))
                    assert continuation(path, identity["code"]) == (None, [])
                    return
                host.run_session(cabinet, ledger, pilot, new, None, Decimal("100000"))
                assert stop.is_set()
                replay = Pilot(ledger, target)
                assert not replay.query_recheck and replay.latest is None
                assert not replay.market_pause
                if auto:
                    assert Pilot(ledger, dict(target, contract="JM2999")).rolling
                assert continuation(path, "d" * 64) == ("100000", [])
                assert replay.activation_after == datetime.fromisoformat(fresh[-1]["observed_at"])
                return
            pair = [snapshot(i) for i in (5, 9)]
            for row in pair:
                row["trading_day"] = str(tomorrow if fault != "statement_day" else day)
                if fault == "statement_restart_frozen":
                    row["account"]["frozen_fee"] = "1"
                if fault == "statement_currency":
                    row["account"]["currency"] = "USD"
                if fault == "statement_funds":
                    row["account"]["previous_balance"] = "99999"
                if fault in {"statement_orders", "statement_day"}:
                    row["orders"] = [final_order]
            if fault == "statement_generation":
                pair[1]["generation"] += 1
            if fault == "statement_wrong_previous":
                new.context["previous"] = str(day - timedelta(days=1))
            ledger.publish(*pair)
            if fault.startswith("statement_restart"):
                pilot = Pilot(ledger, identity)
                retry = [snapshot(i, 3) for i in (14, 17)]
                for row in retry:
                    row["trading_day"] = str(tomorrow)
                ledger.publish(*retry)
            now = end + timedelta(seconds=4000 if fault == "statement_late" else 20)
            if fault not in ("statement_ok", "statement_restart"):
                with pytest.raises(ValueError):
                    pilot.reconcile_statement("incident", target, new, statement, now)
                assert Pilot(ledger, identity).recovery["hold"] == "incident"
                return
            pilot.reconcile_statement("incident", target, new, statement, now)
            restored = Pilot(ledger, target)
            assert restored.query_recheck and restored.statement_day == str(tomorrow)
            assert continuation(path, identity["code"]) == ("100000", [])
            assert restored.latest["technical"]["at"] == at.isoformat()
            with pytest.raises(PilotError):
                restored.reconcile_statement("incident", target, new, statement, now)
            fresh = [snapshot(i, 3) for i in (3700, 3710)]
            for row in fresh:
                row["trading_day"] = str(tomorrow)
            ledger.publish(*fresh)
            restored.resume_flat_day(restored.flat_day_proof(new, *fresh))
            replay = Pilot(ledger, target)
            assert replay.activation_after == datetime.fromisoformat(fresh[1]["observed_at"])
            assert replay.statement_day is None and not replay.query_recheck and replay.latest is None
            return
        if fault == "gap":
            interim = snapshot(-60, 1)
            interim["orders"] = [final_order]
            interim["account"]["frozen_fee"] = "1"
            ledger.publish(interim)
        pair = [snapshot(i) for i in (5, 9)]
        for row in pair:
            if fault == "next_day":
                row["trading_day"] = str(day+timedelta(days=1))
            if fault == "frozen":
                row["account"]["frozen_margin"] = "1"
            row["orders"] = [final_order]
        ledger.publish(*pair)
        if fault == "pending":
            pilot.pending_signal = {"id": "pending"}
        if fault == "claim":
            pilot.claim = order
        if fault == "code":
            target["run_id"] = "other"
        if fault == "wrong_session":
            market.context["day_end"] = at.isoformat()
        if fault == "missing_order":
            pilot.known_orders.add(f"{day}:DCE:1:2:4")
        now = end + timedelta(seconds=50 if fault == "stale" else 12)
        if fault == "insert_failed":
            import sqlite3
            saved = ledger.db.execute("SELECT payload FROM pilot_checkpoint").fetchone()
            ledger.db.execute("""CREATE TRIGGER fail_seal BEFORE INSERT ON events
                              BEGIN SELECT RAISE(ABORT,'blocked'); END""")
            with pytest.raises(sqlite3.IntegrityError):
                pilot.seal_delayed_session("incident", target, market, now)
            assert ledger.db.execute("SELECT payload FROM pilot_checkpoint").fetchone() == saved
            assert pilot.recovery["hold"] == Pilot(ledger, identity).recovery["hold"] == "incident"
            return
        if fault not in ("ok", "duplicate"):
            with pytest.raises(PilotError):
                pilot.seal_delayed_session("other" if fault == "wrong_hold" else "incident", target, market, now)
            assert Pilot(ledger, identity).recovery["hold"] == "incident"
            return
        pilot.seal_delayed_session("incident", target, market, now)
        if fault == "duplicate":
            with pytest.raises(PilotError):
                pilot.seal_delayed_session("incident", target, market, now)
        restored = Pilot(ledger, target)
        assert restored.latest["technical"]["at"] == at.isoformat()
        assert restored.recovery["phase"] == "WAITING_SESSION" and restored.query_recheck
        assert len(restored.known_orders) == 1 and not restored.known_fills
        assert continuation(path, identity["code"]) == ("100000", [])
        assert [kind for kind, _ in ledger.events()].count("delayed_close") == 1
        assert "day_end" not in [kind for kind, _ in ledger.events()]
        tomorrow = day + timedelta(days=1)
        fresh = [snapshot(i, 3) for i in (86400, 86410)]
        for row in fresh:
            row["trading_day"] = str(tomorrow)
        ledger.publish(*fresh)
        next_market = SimpleNamespace(day=tomorrow, contract=market.contract, delayed_through=None,
                                      context={"previous": str(day), "metadata_hash": "f" * 64})
        restored.resume_flat_day(restored.flat_day_proof(next_market, *fresh))
        reopened = Pilot(ledger, target)
        assert not reopened.query_recheck and reopened.latest is None
        assert reopened.activation_after == datetime.fromisoformat(fresh[-1]["observed_at"])


@pytest.mark.parametrize("fault", ["login", "fence", "projection", "stop", "wrong_hold", "ok"])
@pytest.mark.parametrize("cross_day", [False, True])
def test_delayed_close_host_is_query_only(monkeypatch, fault, cross_day):
    from types import SimpleNamespace as NS
    from threading import Event
    import subing_simnow_host as host
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(host, "datetime", Clock)
    calls, stop = [], Event()
    def step(key):
        calls.append(key)
        if fault == key:
            raise PilotError(key)
    def factory(generation):
        assert generation == 3
        def pair():
            if fault == "stop":
                stop.set()
            return {}, {}
        # A settlement, order, or strategy method is deliberately absent.
        return NS(close=lambda: step("closed")), NS(
            login=lambda: step("login"), stable_sample=pair, sample_fence=1,
            query_after=0, gateway=NS(check_fence=lambda fence: step("fence"),
                                      previous_statement=lambda day, stop: step("statement")))
    held = dict(phase="MANUAL_REQUIRED", hold="incident", generation=1,
                failure=dict(reason="SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION"))
    pilot = NS(recovery=held, latest={"technical": {"trading_day": str(DAY)}}, identity={"contract": "JM2701"},
               halt=None, claim=None, deferred={}, known_fills=set(), position_quantity=0, opening_order=None,
               position_owner=None, position_side=None, htdy_side=None, htdy_exit_signal=None, htdy_signal=None,
               htdy_target=None, pending_signal=None, model=None, seal_delayed_session=lambda *a: step("seal"),
               ledger=NS(db=NS(execute=lambda q: NS(fetchone=lambda: (2,))), publish=lambda *a: step("publish")))
    market = NS(day=DAY, contract="JM2701", verify_session=lambda: step("verify"),
                context=dict(day_end=(NOW-timedelta(minutes=2)).isoformat(),
                             next_open=(NOW+timedelta(hours=2)).isoformat()))
    if cross_day:
        market.day += timedelta(days=1)
        market.context.update(previous=str(DAY), first_open=(NOW + timedelta(minutes=15)).isoformat())
        pilot.latest["sessions"] = [[None, (NOW - timedelta(hours=5)).isoformat()]]
        pilot.seal_delayed_session = lambda *a: pytest.fail("wrong close")
        pilot.reconcile_statement = lambda *a: step("seal")
    def run():
        host.close_interruption(pilot, {}, market, "wrong" if fault=="wrong_hold" else "incident",
                                NS(flush=lambda phase: step("projection")), factory, stop, cross_day=cross_day)
    if fault == "ok":
        run()
        assert calls.count("seal") == 1 and calls.index("projection") < calls.index("seal")
        assert calls.count("statement") == int(cross_day)
    else:
        with pytest.raises(PilotError):
            run()
        assert "seal" not in calls
    if fault == "wrong_hold":
        assert not calls
    else:
        assert calls[-1] == "closed"


@pytest.mark.parametrize("fault", ["ok", "claim", "wrong_day", "generation", "frozen", "balance", "gap",
                                   "watermark", "future", "stale", "foreign", "exposed"])
def test_market_pause_fenced_resume_and_restart(tmp_path, fault):
    from subing_simnow import Pilot, HTDY
    from app.simulation_center.readback import ReadbackError
    identity = dict(day=str(DAY), contract="JM2701", run_id="pilot", balance="100000")
    def snapshot(sec):
        row = sample(watermark=2, started_at=(NOW+timedelta(seconds=sec)).isoformat(),
                     observed_at=(NOW+timedelta(seconds=sec+2)).isoformat())
        row["account"].update(previous_balance="100000", currency="CNY", deposits="0", withdrawals="0")
        return row
    with Ledger(tmp_path / "pause.sqlite") as ledger:
        pilot = Pilot(ledger, identity)
        baseline = snapshot(-10)
        ledger.publish(baseline)
        pilot.start(baseline)
        pilot.bind_volume(DAY, InstrumentVolume(1, 10))
        pilot.record("connection", dict(generation=1, phase="RECONCILING"))
        if fault == "claim":
            pilot.claim = claim()
            with pytest.raises(PilotError):
                pilot.pause_market("SUBING_SIMNOW_COMPLETED_GAP", DAY, NOW)
            return
        pilot.pause_market("SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION", DAY, NOW)
        pilot = Pilot(ledger, identity)
        assert pilot.market_pause and not pilot.prepare(baseline, NOW)
        with pytest.raises(PilotError, match="PAUSED"):
            pilot.claim_order(claim(), NOW)
        first, second = snapshot(125), snapshot(130)
        if fault == "generation":
            second["generation"] += 1
        if fault == "watermark":
            second["watermark"] += 1
        for row in (first, second):
            if fault == "frozen":
                row["account"]["frozen_margin"] = "10"
            if fault == "balance":
                row["account"]["equity"] = "80000"
            if fault == "wrong_day":
                row["trading_day"] = str(DAY + timedelta(days=1))
            if fault == "foreign":
                row["orders"] = [dict(id="foreign", status="5", filled=0, system_id="f", quantity=1,
                                      contract="JM2701", direction="LONG", offset="OPEN", price="100")]
            if fault == "exposed":
                row["positions"] = [dict(quantity=1, frozen=0, exchange="DCE", hedge_flag="1",
                                         direction="LONG", contract="JM2701")]
        ledger.publish(first, second)
        bars = (NOW + timedelta(seconds=10 if fault == "gap" else 60),
                NOW + timedelta(seconds=180 if fault == "future" else 120))
        now = NOW + timedelta(seconds=175 if fault == "stale" else 133)
        if fault == "exposed":
            pilot.position_owner, pilot.position_quantity, pilot.htdy_side = HTDY, 1, "LONG"
            pilot.htdy_exit_signal = {"source_id": "protect"}
            pilot.resume_market(bars, first, second, now)
            assert pilot.htdy_exit_signal and pilot.position_side == "LONG"
        elif fault != "ok":
            with pytest.raises((PilotError, ReadbackError)):
                pilot.resume_market(bars, first, second, now)
            assert Pilot(ledger, identity).market_pause
        else:
            pilot.resume_market(bars, first, second, now)
            replay = Pilot(ledger, identity)
            assert not replay.market_pause and replay.resume_after == now
            assert replay.volume.minimum == 1 and replay.decision_run_id != identity["run_id"]
            assert replay.prepare(second, now) is None
            with pytest.raises(PilotError):
                replay.resume_market(bars, first, second, now)


@pytest.mark.parametrize("fault", ["ok", "missing", "crossed", "aged", "lost_fence", "loss"])
def test_pause_host_rechecks_after_pair_and_ignores_stale_signals(tmp_path, monkeypatch, fault):
    from threading import Event
    from types import SimpleNamespace as NS
    import subing_simnow_host as host
    from simnow_recovery import Recovery
    from subing_simnow import Pilot, HTDY
    identity = dict(day=str(DAY), contract="JM2701", run_id="pilot", balance="100000")
    def snapshot(offset):
        row = sample(watermark=1, started_at=(NOW+timedelta(seconds=offset)).isoformat(),
                     observed_at=(NOW+timedelta(seconds=offset+2)).isoformat())
        row["account"].update(previous_balance="100000", currency="CNY", deposits="0", withdrawals="0")
        return row
    now = NOW + timedelta(seconds=133)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(host, "datetime", Clock)
    calls = []
    def poll(at, after, registry, **kwargs):
        if after < at:
            raise PilotError("SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION")
        calls.append("warm")
        return []
    def prefix(at, since):
        assert since == NOW
        calls.append("prefix")
        if fault == "missing" or fault == "crossed" and calls.count("prefix") > 1:
            return None
        return NOW + timedelta(minutes=1), NOW + timedelta(minutes=2)
    def fence(_):
        nonlocal now
        if fault == "lost_fence":
            raise PilotError("FENCE")
        if fault == "aged":
            now += timedelta(seconds=28)
    with Ledger(tmp_path / "pause") as ledger:
        pilot = Pilot(ledger, identity)
        baseline = snapshot(-10)
        ledger.publish(baseline)
        pilot.start(baseline)
        pilot.record("connection", dict(generation=1, phase="RECONCILING"))
        market = NS(day=DAY, active=lambda _: True, recovery_prefix=prefix, poll=poll,
                    index=0, minutes=[], require_recovery_before=lambda _: None)
        projection = NS(status=lambda *_: None, flush=lambda *_: calls.append("flush"))
        stop = Event()
        recovery = Recovery(pilot, market, projection, stop, None, False)
        assert list(recovery.poll(NOW, NOW-timedelta(seconds=1))) == []
        assert pilot.market_pause and not pilot.recovery.get("hold")
        if fault == "loss":
            pilot.position_owner, pilot.position_quantity, pilot.htdy_side = HTDY, 1, "LONG"
            row = snapshot(1)
            row["account"].update(equity="100", available="50", margin="50")
            row["positions"] = [dict(quantity=1, frozen=0, exchange="DCE", hedge_flag="1",
                                     direction="LONG", contract="JM2701")]
            pilot.check_pause_sample(row)
            assert str(DAY) in pilot.halted_days
            return
        cabinet = NS(stop=stop, recovery=recovery, stable_sample=lambda: (snapshot(125), snapshot(130)),
                     sample_fence=7, gateway=NS(check_fence=fence))
        if fault == "lost_fence":
            with pytest.raises(PilotError, match="FENCE"):
                host.try_resume_market(cabinet, ledger, pilot, market, projection)
        else:
            result = host.try_resume_market(cabinet, ledger, pilot, market, projection)
            if fault == "ok":
                assert result == now and calls == ["prefix", "flush", "prefix", "warm"]
                assert pilot.activation_after == now and not pilot.claim
            else:
                assert result is None
        assert bool(Pilot(ledger, identity).market_pause) == (fault != "ok")

@pytest.mark.parametrize("fault", ["ok", "early", "expired", "book", "code", "incident", "public"])
def test_morning_schedule_single_use(tmp_path, monkeypatch, fault):
    import json
    from hashlib import sha256
    import subing_simnow_host as host
    from simnow_continuous import scheduled_request
    workdir = tmp_path.resolve()
    book = workdir / "jm-shared-simnow.sqlite3"
    with Ledger(book) as ledger:
        ledger.append("baseline", dict(identity=dict(balance="100000", code="a" * 64)))
        ledger.append("connection", dict(hold="test", phase="MANUAL_REQUIRED",
                      failure=dict(reason="SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION")))
    monkeypatch.setattr(host, "execution_code", lambda: "b" * 64)
    due = datetime(2026, 12, 21, 0, 45, tzinfo=UTC)
    request = dict(day="2026-12-21", incident=2, book=sha256(book.read_bytes()).hexdigest(), code="b" * 64)
    path = workdir / "morning-reconciliation.json"
    assert scheduled_request(workdir, due) is None
    if fault in {"code", "book", "incident"}:
        request[fault] = 1 if fault == "incident" else "c" * 64
    path.write_text(json.dumps(request))
    path.chmod(0o644 if fault == "public" else 0o600)
    if fault == "expired":
        assert scheduled_request(workdir, due + timedelta(minutes=1), claim=True) is None
    elif fault == "ok":
        assert scheduled_request(workdir, NOW) == (request, due)
        assert scheduled_request(workdir, due, claim=True) == (request, due)
        assert scheduled_request(workdir, due, claim=True) is None
        return
    else:
        with pytest.raises(ValueError):
            scheduled_request(workdir, due - timedelta(seconds=int(fault == "early")), claim=True)
    assert not list(workdir.glob("*.claimed"))
