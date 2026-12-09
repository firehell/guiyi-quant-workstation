from types import SimpleNamespace as NS
from app.tq_simulation_market import recovery_batch, BATCH_PRODUCTS


def state(phase="READY", blocked=None):
    products = tuple(
        NS(product="P" + str(i), owner="contract" + str(i)) for i in range(60)
    )
    return NS(
        phase=phase,
        products=products,
        blocked_products=tuple(p.product for p in products)
        if blocked is None
        else blocked,
        positions=tuple(NS(product="P" + str(i)) for i in (11, 22, 33, 44)),
    )


def test_recovery_batches_cover_all_without_starving_unavailable_held():
    s = state()
    cursor = 0
    seen = set()
    for _ in range(15):
        batch, cursor = recovery_batch(s, cursor)
        assert len(batch) == BATCH_PRODUCTS
        seen.update(batch)
    assert seen == {p.product for p in s.products}


def test_full_recovery_prioritizes_held_and_does_not_invent_unknown_owner():
    s = state("RECOVERY_REQUIRED")
    s.products += (NS(product="UNKNOWN", owner=None),)
    batch, _ = recovery_batch(s, 37)
    assert set(batch) == {p.product for p in s.positions}


def test_ready_recovery_only_selects_known_blocked_and_rotates_shrinking_set():
    s = state(blocked=("P2", "P3"))
    s.products += (NS(product="UNOWNED", owner=None),)
    s.blocked_products += ("UNOWNED",)
    assert recovery_batch(s, 0)[0] == ("P2", "P3")
    s.blocked_products = ()
    assert recovery_batch(s, 99) == ((), 0)


def test_bridge_bounds_signal_and_recovery_work_in_same_request(monkeypatch):
    import io
    import json
    from contextlib import nullcontext
    from datetime import datetime, UTC
    from app import tq_simulation_market as bridge

    products = tuple(chr(65 + i) for i in range(20))
    s = NS(
        phase="READY",
        products=tuple(
            NS(product=p, owner=p + "2701", last_bar=None) for p in products
        ),
        blocked_products=products,
        positions=(),
        activated_at=datetime.now(UTC),
    )

    class Market:
        started = s.activated_at

        def __init__(self, chosen, *, record_closed_tails=False, require_completed_journal=False):
            assert chosen == products and record_closed_tails and require_completed_journal
            self.closed_tails = {}

        def activate(self, now):
            pass

        def poll(self, now, after, *, max_products):
            assert max_products == 4
            return tuple(
                NS(product=p, contract=p + "2701", source_id=p) for p in products[:max_products]
            )

        def recovery(self, state, now, *, products):
            assert len(products) <= 4
            return products

        def close(self):
            pass

        issues = {}

    request = {
        "mode": "poll",
        "request_id": "a" * 32,
        "state": "checkpoint",
        "contracts": [],
    }
    monkeypatch.setattr(
        bridge, "load_operational_products", lambda: tuple(p.lower() for p in products)
    )
    monkeypatch.setattr(bridge, "TRADING_PRODUCTS", tuple(p.lower() for p in products))
    monkeypatch.setattr(bridge, "compose_market", lambda products: nullcontext(
        Market(products, record_closed_tails=True, require_completed_journal=True)
    ))
    monkeypatch.setattr(bridge, "load_market_state", lambda _: s)
    monkeypatch.setattr(
        bridge.codec, "encode", lambda p: p if isinstance(p, str) else p.product
    )
    monkeypatch.setattr(
        bridge,
        "authority",
        lambda market, product, now, contract, trading_day=None: {
            "product": product,
            "contract": contract,
        },
    )
    monkeypatch.setattr(
        bridge.sys,
        "stdin",
        NS(buffer=io.BytesIO((json.dumps(request) + "\n").encode())),
    )
    output = io.StringIO()
    monkeypatch.setattr(bridge.sys, "stdout", output)
    assert bridge.main() == 0
    response = json.loads(output.getvalue())
    assert (
        response["status"] == "ok" and response["request_id"] == request["request_id"]
    )
    assert (
        len(response["signals"])
        == len(response["facts"])
        == len(response["recovery"])
        == 4
    )


def test_scope_recovery_never_calculates_retired_products():
    s = state()
    allowed = ("P2", "P3")
    assert recovery_batch(s, 0, allowed)[0] == allowed


def test_new_tq_requests_reject_retired_contract_before_calculating(monkeypatch):
    import io
    import json
    from contextlib import nullcontext
    from datetime import UTC, datetime

    import pytest
    from app import tq_simulation_market as bridge
    from guiyi_quant.trading_universe import TRADING_PRODUCTS

    requests = [
        dict(mode="poll", request_id="b" * 32,
             contracts=[{"product": p, "contract": p + "2701"}])
        for p in ("BZ", "PB", "PF", "PL", "PR", "PX", "SN", "SS")
    ]
    market = NS(started=datetime.now(UTC), activate=lambda _: None,
                poll=lambda *a, **k: pytest.fail("calculated for retired request"))
    monkeypatch.setattr(bridge, "load_operational_products", lambda: TRADING_PRODUCTS)
    monkeypatch.setattr(bridge, "compose_market", lambda _: nullcontext(market))
    monkeypatch.setattr(bridge.sys, "stdin", NS(buffer=io.BytesIO(
        "".join(json.dumps(request) + "\n" for request in requests).encode()
    )))
    output = io.StringIO()
    monkeypatch.setattr(bridge.sys, "stdout", output)
    assert bridge.main() == 0
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert len(responses) == len(requests)
    assert {r["code"] for r in responses} == {"TQ_PRODUCT_RETIRED"}


def test_legacy_contract_authority_constructs_only_its_own_reader_identity(monkeypatch):
    from datetime import datetime, UTC, date
    from app import simnow_portfolio_market as portfolio
    from app.simnow_controlled_market import MarketBridge
    market = object.__new__(portfolio.PortfolioMarket)
    market.products = ('OI',)
    market._views = {}
    monkeypatch.setattr(portfolio, 'load_operational_products', lambda: ('oi', 'ap'))
    calls = []
    def authority(view, day, now, contract):
        calls.append((view.product, day, contract))
        assert set(view.__dict__) == {'product', 'identity', 'reader'}
        assert view.reader == market.reader
        return 'authority-proof'
    monkeypatch.setattr(MarketBridge, 'authority', authority)
    assert market.contract_authority('AP', date(2026,11,19), datetime.now(UTC), 'AP2701') == 'authority-proof'
    assert calls == [('AP', date(2026,11,19), 'AP2701')]
    assert market.products == ('OI',) and market._views == {}
