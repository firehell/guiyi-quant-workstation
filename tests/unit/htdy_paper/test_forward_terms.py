from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest
from scripts.research import htdy_forward_terms as m

DAY = date(2026, 12, 17)
NOW = datetime(2026, 12, 17, 9, 2, tzinfo=m.CST)


@pytest.fixture
def site(monkeypatch, tmp_path):
    clock = [NOW]
    windows = (Obj(start=NOW.replace(minute=0), end=NOW.replace(hour=15, minute=0)),)
    params = dict(
        order_book_id="TA2703",
        trading_date=str(DAY),
        commission_type="by_volume",
        open_commission=3,
        close_commission=2,
        close_commission_today=0,
        long_margin_ratio="0.07",
        short_margin_ratio="0.07",
        min_order_quantity="3",
        max_order_quantity="30000",
    )
    instrument = Obj(order_book_id="TA2703", tick_size=2, contract_multiplier=5)
    quote = Obj(
        order_book_id="TA2703",
        datetime=NOW,
        limit_down="5000",
        limit_up="6000",
        prev_settlement="5500",
    )
    settled = dict(order_book_id="TA2703", date=DAY, settlement="5612", close="5666")
    calls = []

    def capture(contracts, fields, **kwargs):
        calls.append(contracts)
        return [params]

    observed = dict(
        order_book_id="TA2703",
        commission_type="by_volume",
        open_commission_ratio=3,
        close_commission_ratio=2,
        close_commission_today_ratio=0,
    )
    client = Obj(
        api=Obj(
            user=Obj(get_quota=lambda: dict(bytes_limit=10_000_000, bytes_used=10)),
            futures=Obj(
                get_trading_parameters=capture,
                get_commission_margin=lambda **kw: [observed],
            ),
            instruments=lambda c: instrument,
            current_snapshot=lambda c: quote,
        ),
        exchange_daily=lambda *_: [settled],
    )
    monkeypatch.setattr(m, "_clock", lambda: clock[0])
    monkeypatch.setattr(m, "load_private_execution_settings", lambda *_: ({}, None))
    monkeypatch.setattr(m, "_metadata", lambda *_: {"ta": windows})
    monkeypatch.setattr(m, "RQDataClient", lambda **_: client)
    root = tmp_path / "terms"
    return Obj(
        clock=clock,
        params=params,
        quote=quote,
        calls=calls,
        observed=observed,
        client=client,
        root=root,
        settled=settled,
        refresh=lambda: m.refresh(root, DAY, {"ta": "TA2703"}, clock[0])["ta"],
        load=lambda: m.load_terms(root, DAY, "TA2703", clock[0]),
    )


def test_once_per_slot_first_knowledge_and_settlement(site):
    site.observed["open_commission_ratio"] = None
    assert site.refresh() == site.refresh() == "PAPER_CURRENT_FEES_MISSING"
    assert len(site.calls) == m.attempts(site.root, DAY) == 1
    with pytest.raises(ValueError, match="PAPER_TERMS_MISSING"):
        site.load()
    site.clock[0] = NOW.replace(minute=5)
    site.observed["open_commission_ratio"] = 3
    assert site.refresh() == "READY"
    terms = site.load()
    assert terms.known == site.clock[0] and terms.minimum == 3 and terms.maximum == 200
    assert (
        terms.fees.open_per_contract == 3 and terms.fees.close_today_per_contract == 0
    )
    with pytest.raises(ValueError, match="NOT_KNOWN"):
        m.load_terms(site.root, DAY, "TA2703", NOW)
    site.clock[0] = NOW.replace(minute=30)
    assert site.refresh() == "READY" and site.load() == terms and len(site.calls) == 2
    site.clock[0] = NOW.replace(hour=15)
    assert site.refresh() == "PAPER_SETTLEMENT_PENDING"
    site.clock[0] = NOW.replace(hour=15, minute=5)
    assert site.refresh() == "READY"
    assert m.load_settlement(site.root, DAY, "TA2703", site.clock[0]) == D("5612")
    with pytest.raises(ValueError, match="NOT_KNOWN"):
        m.load_settlement(site.root, DAY, "TA2703", NOW)


def test_never_use_close_or_wrong_day_as_settlement(site):
    site.clock[0] = NOW.replace(hour=15, minute=5)
    site.settled.pop("settlement")
    assert site.refresh() == "PAPER_SETTLEMENT_MISSING"
    site.settled.update(settlement="10", date=DAY - timedelta(days=1))
    site.clock[0] = NOW.replace(hour=15, minute=30)
    assert site.refresh() == "PAPER_SETTLEMENT_MISSING"


@pytest.mark.parametrize(
    "fields",
    [
        {"order_book_id": "TA2701"},
        {"trading_date": "2026-12-16"},
        {"open_commission": 5},
        {"close_commission_today": 7},
        {"minimum": "0", "min_order_quantity": 0},
        {"min_order_quantity": "1.5"},
        {"short_margin_ratio": "0.05"},
        {"max_order_quantity": 1},
    ],
)
def test_partial_or_other_contract_rejected(site, fields):
    site.params.update(fields)
    assert site.refresh().startswith("PAPER_")
    with pytest.raises(ValueError):
        site.load()


def test_quote_precedes_session(site):
    site.quote.datetime = NOW - timedelta(days=1)
    assert site.refresh() != "READY"


def test_capped_limit_and_market_bounds_are_distinct():
    values = dict(min_order_quantity="1", max_order_quantity="3000")
    assert m._bounds("ZN2701", DAY, values) == (1, 500, m.SHFE_LIMIT)
    assert m._bounds("OI2705", DAY, values)[:2] == (1, 200)
    with pytest.raises(ValueError):
        m._bounds("OI2711", DAY, values)


def test_no_symlink_or_edit(site, tmp_path):
    path = tmp_path / "alias"
    path.symlink_to(site.root)
    with pytest.raises(ValueError):
        m.refresh(path, DAY, {"ta": "TA2703"}, NOW)
    assert site.refresh() == "READY"
    path = site.root / str(DAY) / "TA2703-trading.json"
    path.write_bytes(path.read_bytes().replace(b"TA2703", b"TA2705"))
    with pytest.raises(ValueError, match="PAPER_TERMS_DIGEST"):
        site.load()


@pytest.mark.parametrize(
    "commission,expected",
    [(3, "FEE_MATCH"), (4, "FEE_DIFFERENCE"), (None, "FEE_PENDING")],
)
def test_fee_capture_and_after_close_check_is_immutable(site, commission, expected):
    site.params["open_commission"] = None
    assert site.refresh() == "READY"
    original = site.load()
    assert original.fees.source_id.startswith("rqdata_observed_simulation_fee_v1:")
    site.params["open_commission"] = commission
    site.clock[0] = NOW.replace(hour=15, minute=30)
    assert site.refresh() == "READY"
    assert m.fee_check(site.root, DAY, "TA2703", site.clock[0]) == expected
    assert m.fee_check(site.root, DAY, "TA2703", NOW) == "FEE_PENDING"
    assert original == site.load()


def test_settlement_binds_next_open_trading_day_and_side(site, monkeypatch):
    assert site.refresh() == "READY"
    successor = DAY + timedelta(days=1)
    metadata = m._metadata
    monkeypatch.setattr(
        m,
        "_metadata",
        lambda *args, successors=False: (
            {"ta": successor} if successors else metadata(*args)
        ),
    )

    def capture(c, *, fields, start_date, end_date):
        assert c == "TA2703" and start_date == end_date == str(successor)
        return [
            dict(
                order_book_id=c,
                trading_date=start_date,
                long_margin_ratio="0.13",
                short_margin_ratio="0.145",
            )
        ]

    site.client.api.futures.get_trading_parameters = capture
    site.clock[0] = NOW.replace(hour=19)
    assert site.refresh() == "READY"
    assert m.load_settlement_margin(site.root, DAY, "TA2703", site.clock[0], 1) == D(
        "0.13"
    )
    assert m.load_settlement_margin(site.root, DAY, "TA2703", site.clock[0], -1) == D(
        "0.145"
    )
    with pytest.raises(ValueError, match="NOT_KNOWN"):
        m.load_settlement_margin(site.root, DAY, "TA2703", NOW, 1)
    with pytest.raises(ValueError, match="CALENDAR"):
        m._next_session([(DAY, True), (DAY + timedelta(days=2), True)], DAY)


@pytest.mark.parametrize("changed", ["day", "id", "rows", "limit", None])
def test_exchange_empty_cap_requires_both_exact_day_witnesses(monkeypatch, changed):
    text = "郑州商品交易所期货结算参数表(2026-12-17)\n合约代码|交易限额\nPK703|  "
    xml = "<Contracts><Contract><CtrCd>PK703</CtrCd><YrCd>2027</YrCd><MnthCd>03</MnthCd><PrdCd>PK</PrdCd><ExchCd>XZCE</ExchCd><PrdTp>期货</PrdTp><MaxOrdSz>限价指令1000手|市价指令200手</MaxOrdSz><TradingLimit></TradingLimit></Contract></Contracts>"
    if changed == "day":
        text = text.replace("17)", "16)")
    elif changed == "id":
        xml = xml.replace("2027", "2037")
    elif changed == "rows":
        text += "\nPK703| "
    elif changed == "limit":
        xml = xml.replace("</TradingLimit>", "1</TradingLimit>")

    def read(url):
        assert url.startswith(
            "https://www.czce.com.cn/cn/DFSStaticFiles/Future/2026/20261217/FutureData"
        )
        return (text if url.endswith(".txt") else xml).encode()

    monkeypatch.setattr(m, "_czce_read", read)
    proofs = m._clear_proofs(DAY, ["PK2703"])
    assert bool(proofs) == (changed is None)
    if proofs:
        m._verify_czce_daily_limits(
            "PK2703",
            {DAY: {"max_order_quantity": None}},
            proofs["PK2703"],
            8,
            {DAY: (1, 1, 200)},
        )
