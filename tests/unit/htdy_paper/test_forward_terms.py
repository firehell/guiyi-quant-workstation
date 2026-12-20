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


@pytest.fixture
def czce(site, monkeypatch):
    prior = DAY - timedelta(days=1)
    state = Obj(
        prior=prior,
        mode="404",
        prior_limit="",
        current_limit="",
        control=10000,
        date=DAY,
        settlement="7562.00",
        calls=[],
    )
    site.params.update(
        order_book_id="PK2703", min_order_quantity=1, max_order_quantity=float("nan")
    )
    site.observed.update(order_book_id="PK2703")
    site.quote.order_book_id = "PK2703"
    site.quote.prev_settlement = 7562
    site.quote.limit_down = 7108
    site.quote.limit_up = 8016
    site.client.api.instruments = lambda c: Obj(
        order_book_id=c, tick_size=2, contract_multiplier=5
    )

    def params(ids, fields, **kwargs):
        if kwargs:
            return []
        return [
            site.params,
            dict(
                order_book_id="OI2705",
                trading_date=state.date,
                max_order_quantity=state.control,
            ),
            dict(order_book_id="TA2703", trading_date=DAY, max_order_quantity=30000),
        ]

    site.client.api.futures.get_trading_parameters = params

    def metadata(*args, previous=False, **kwargs):
        if previous:
            return {"pk": prior}
        return {
            "pk": [
                Obj(start=NOW.replace(minute=0), end=NOW.replace(hour=11, minute=30)),
                Obj(
                    start=NOW.replace(hour=13, minute=30),
                    end=NOW.replace(hour=15, minute=0),
                ),
            ]
        }

    monkeypatch.setattr(m, "_metadata", metadata)

    def read(url):
        state.calls.append(url)
        is_prior = url in m._urls(prior)
        if not is_prior and state.mode != "ok":
            if state.mode == "timeout":
                raise TimeoutError()
            if state.mode != "partial" or url.endswith(".xml"):
                raise m.HTTPError(url, 404, "missing", None, None)
        day = prior if is_prior else DAY
        cap = state.prior_limit if is_prior else state.current_limit
        txt = [f"郑州商品交易所期货结算参数表({day})", "合约代码|当日结算价|交易限额"]
        xml = []
        for c, v in (("PK703", cap), ("OI705", "10000"), ("TA703", "30000")):
            txt.append(f"{c}|{state.settlement}|{v}")
            xml.append(
                f"<Contract><CtrCd>{c}</CtrCd><YrCd>2027</YrCd><MnthCd>{c[-2:]}</MnthCd>"
                f"<PrdCd>{c[:2]}</PrdCd><ExchCd>XZCE</ExchCd><PrdTp>期货</PrdTp>"
                f"<MaxOrdSz>限价指令1000手|市价指令200手</MaxOrdSz><TradingLimit>{v}</TradingLimit></Contract>"
            )
        return (
            "\n".join(txt)
            if url.endswith(".txt")
            else "<Contracts>" + "".join(xml) + "</Contracts>"
        ).encode()

    monkeypatch.setattr(m, "_czce_read", read)
    state.refresh = lambda: m.refresh(site.root, DAY, {"pk": "PK2703"}, site.clock[0])[
        "pk"
    ]
    state.check = lambda: m.limit_check(site.root, DAY, "PK2703", site.clock[0])
    state.load = lambda: m.load_terms(site.root, DAY, "PK2703", site.clock[0])
    return state


@pytest.mark.parametrize(
    "cap,expected", [("", "LIMIT_MATCH"), ("2000", "LIMIT_DIFFERENCE")]
)
def test_pending_limits_reconciled_without_rewriting(site, czce, cap, expected):
    assert czce.refresh() == czce.refresh() == "READY"
    assert len(czce.calls) == 4
    first = czce.load()
    assert first.minimum == 1 and first.source_id.startswith(m.AS_OF + ":")
    assert czce.check() == "LIMIT_PENDING"
    meta = m._load(site.root, DAY, "PK2703", NOW, "trading")
    assert meta["parameters"]["max_order_quantity"] is None
    assert list(meta["opening_limit_evidence"]["prior"]["trading_days"]) == [
        "2026-12-16"
    ]
    site.clock[0] = NOW.replace(hour=15, minute=30)
    czce.refresh()
    assert czce.check() == "LIMIT_PENDING"
    site.clock[0] = NOW.replace(hour=16)
    czce.mode = "ok"
    czce.current_limit = cap
    czce.refresh()
    assert czce.check() == expected
    assert czce.load() == first
    assert m.limit_check(site.root, DAY, "PK2703", NOW) == "LIMIT_PENDING"


@pytest.mark.parametrize(
    "changes",
    [
        dict(control=0),
        dict(control=None),
        dict(date=DAY - timedelta(days=1)),
        dict(prior_limit="2000"),
        dict(mode="timeout"),
        dict(mode="partial"),
        dict(settlement="7500"),
        dict(mode="ok", current_limit="1000"),
    ],
)
def test_czce_not_a_generic_null_fallback(czce, changes):
    vars(czce).update(changes)
    assert czce.refresh() != "READY"
    assert czce.check() == "NO_TRADING_TERMS"


@pytest.mark.parametrize("maximum", [None, "nan", float("inf"), "absent"])
def test_czce_field_must_be_present_and_explicit(site, czce, maximum):
    if maximum == "absent":
        site.params.pop("max_order_quantity")
    else:
        site.params["max_order_quantity"] = maximum
    assert czce.refresh() != "READY"


def test_czce_prefer_direct_same_day(czce):
    czce.mode = "ok"
    assert czce.refresh() == "READY" and czce.check() == "LIMIT_DIRECT"
    assert len(czce.calls) == 2


def test_dated_fee_review_preserves_cash_and_reprices_only_real_fills(site):
    from guiyi_quant.htdy_paper.local import _wire
    from guiyi_quant.htdy_paper import ExecutionMinute

    assert site.refresh() == "READY"
    terms = site.load()
    contract = terms.contract
    bar = ExecutionMinute(
        contract,
        DAY,
        NOW,
        NOW,
        D("5500"),
        D("5400"),
        D("5600"),
        D(10),
        terms.limit_down,
        terms.limit_up,
        terms.tick,
        1,
        terms.multiplier,
        True,
        "test",
        terms.source_id,
    )
    fill = dict(
        contract=contract,
        price=D("5500"),
        effect="open",
        signed_quantity=-3,
        fee=D("9"),
    )
    entries = [
        (
            "execute",
            dict(operation="execute", facts=dict(bar=_wire(bar)), effect=_wire(fill)),
        )
    ]

    def review():
        return m.fee_review(site.root, DAY, {"ta": contract}, entries, site.clock[0])[
            contract
        ]

    assert review()["difference"] is None
    site.params["open_commission"] = 4
    site.clock[0] = NOW.replace(hour=16)
    assert site.refresh() == "READY"
    assert review() == dict(
        fills=1, posted="9", dated="12", difference="3", status="FEE_DIFFERENCE"
    )
    assert site.load() == terms and fill["fee"] == 9
    entries[0][1]["effect"] = _wire(dict(fill, fee=D(39), commission=D(9), execution_cost=D(30)))
    assert review()["posted"] == "9" and review()["difference"] == "3"


def test_shared_weekend_does_not_spend_night_slot_or_query_provider(monkeypatch, tmp_path):
    day = date(2026, 12, 21)
    day_open = datetime(2026, 12, 21, 9, 1, tzinfo=m.CST)
    night_open = datetime(2026, 12, 18, 21, 1, tzinfo=m.CST)
    clocks = {"jm": [night_open, day_open]}
    root = tmp_path / "terms"
    monkeypatch.setattr(m, "load_private_execution_settings", lambda *_: pytest.fail("No provider access"))
    for delta in (1, 2):
        for hour in (0, 11, 21, 23):
            at = (night_open + timedelta(days=delta)).replace(hour=hour)
            status = m.refresh(root, day, {"jm": "JM2705"}, at, clocks=clocks)
            assert status == {"jm": "PAPER_WAITING_FIRST_SESSION"}
            assert m.attempts(root, day) == 0


@pytest.fixture
def jm_site(site, monkeypatch):
    day = date(2026, 12, 21)
    at = datetime(2026, 12, 21, 9, 2, tzinfo=m.CST)
    contract = "JM2705"
    mapping = {"jm": contract}
    windows = (Obj(start=at.replace(minute=0), end=at.replace(hour=14, minute=45)),)
    site.clock[0] = at
    site.client.api.instruments = lambda c: Obj(order_book_id=c, tick_size="0.5", contract_multiplier=60)
    site.params.update(order_book_id=contract, trading_date=str(day), commission_type="by_money",
                       open_commission="0.0001", close_commission="0.0001", close_commission_today="0.0001",
                       min_order_quantity="1", max_order_quantity="2000",
                       long_margin_ratio="0.12", short_margin_ratio="0.12")
    site.observed.update(order_book_id=contract, commission_type="by_money", open_commission_ratio="0.0001",
                         close_commission_ratio="0.0001", close_commission_today_ratio="0.0001")
    site.quote.order_book_id = contract
    site.quote.datetime = at
    site.quote.limit_down, site.quote.limit_up, site.quote.prev_settlement = "1350", "1650", "1500"
    site.settled.update(order_book_id=contract, date=day, settlement="1512")
    monkeypatch.setattr(m, "_metadata", lambda *_: {"jm": windows})
    clocks = {"jm": [at + timedelta(minutes=1)]}
    site.refresh = lambda: m.refresh(site.root, day, mapping, site.clock[0], clocks=clocks)["jm"]
    site.load = lambda: m.load_terms(site.root, day, contract, site.clock[0])
    site.day, site.contract = day, contract
    return site


def test_shared_jm_current_parameters_settlement_and_by_money_fees(jm_site):
    s = jm_site
    assert s.refresh() == "READY"
    spec = s.load()
    assert (spec.minimum, spec.maximum, spec.multiplier, spec.tick) == (1, 1000, 60, D("0.5"))
    assert spec.margin_rate == D("0.12")
    assert spec.fees.amount("close_today", D("1500"), spec.multiplier) == D(9)
    assert m.load_previous_settlement(s.root, s.day, s.contract, spec.known) == D("1500")
    with pytest.raises(ValueError, match="NOT_KNOWN"):
        m.load_previous_settlement(s.root, s.day, s.contract, spec.known - timedelta(seconds=1))
    s.clock[0] = s.clock[0].replace(hour=15, minute=5)
    assert s.refresh() == "READY"
    assert m.load_settlement(s.root, s.day, s.contract, s.clock[0]) == D("1512")
    assert m.fee_check(s.root, s.day, s.contract, s.clock[0]) == "FEE_MATCH"


@pytest.mark.parametrize("invalid", [
    {"min_order_quantity": 2}, {"max_order_quantity": 1383}, {"max_order_quantity": None},
    {"open_commission": "0.00015"}, {"short_margin_ratio": "0.20"},
])
def test_shared_jm_rejects_missing_or_incompatible_current_parameters(jm_site, invalid):
    jm_site.params.update(invalid)
    assert jm_site.refresh().startswith("PAPER_")
    with pytest.raises(ValueError, match="PAPER_TERMS_MISSING"):
        jm_site.load()


def test_shared_jm_roll_close_only_and_settlement_rate_identity(jm_site):
    from scripts.research import htdy_forward_roll as roll

    s = jm_site
    assert s.refresh() == "READY"
    raw = m._load(s.root, s.day, s.contract, s.clock[0], "trading")
    raw["exit_only"] = True
    raw["parameters"]["max_order_quantity"] = "200"
    assert roll._exit_terms(raw).source_id.startswith(roll.PREFIX)
    with pytest.raises(ValueError, match="PAPER_ROLL_SCOPE"):
        m._terms(raw)
    raw["opening_slots"] = 1334
    with pytest.raises(ValueError, match="PAPER_JM_REPORT_LIMIT_UNPROVEN"):
        roll._exit_terms(raw)
    next_day = s.day + timedelta(days=1)
    source = Obj(api=Obj(futures=Obj(get_trading_parameters=lambda *args, **kw: [
        dict(order_book_id=s.contract, trading_date=next_day, long_margin_ratio="0.14", short_margin_ratio="0.15")
    ])))
    data = m._margin(source, s.contract, s.day, next_day)
    m._publish(s.root / str(s.day) / (s.contract + "-margin.json"), data)
    assert m.load_settlement_margin(s.root, s.day, s.contract, s.clock[0], 4) == D("0.14")
    assert m.load_settlement_margin(s.root, s.day, s.contract, s.clock[0], -4) == D("0.15")


def test_four_eb_first_known_capture_minimum_and_missing_field(site, monkeypatch):
    day = date(2026, 12, 21)
    at = datetime(2026, 12, 21, 9, 2, tzinfo=m.CST)
    windows = (Obj(start=at.replace(minute=0), end=at.replace(hour=15, minute=0)),)
    site.clock[0] = at
    site.client.api.instruments = lambda c: Obj(order_book_id=c, tick_size=1, contract_multiplier=5)
    site.params.update(order_book_id="EB2701", trading_date=str(day), min_order_quantity="8",
                       max_order_quantity=None)
    site.observed.update(order_book_id="EB2701")
    site.quote.order_book_id = "EB2701"
    site.quote.datetime = at
    monkeypatch.setattr(m, "_metadata", lambda *_: {"eb": windows})
    clocks = {"eb": [at + timedelta(minutes=1)]}
    assert m.refresh(site.root, day, {"eb": "EB2701"}, at, clocks=clocks)["eb"] == "READY"
    assert m.load_four_terms(site.root, day, "EB2701", at).minimum == 8
    del site.params["max_order_quantity"]
    with pytest.raises(ValueError, match="FIELD_MISSING"):
        m._trading(site.client, "EB2701", day, windows, [site.params], {}, None, None)
