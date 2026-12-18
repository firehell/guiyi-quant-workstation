from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace as Obj
from decimal import Decimal as D

import pytest

from app.market_data.aggregation import SessionWindow
from scripts.research import htdy_forward_roll as r

DAY = date(2026, 12, 18)
OLD = "ZN2701"
START = datetime(2026, 12, 17, 13, tzinfo=UTC)
NOW = START + timedelta(seconds=30)
END = START + 2 * r.ONE
WHEN = END + timedelta(seconds=6)
NEXT = date(2026, 12, 21)


@pytest.fixture
def case(tmp_path, monkeypatch):
    r._sessions.cache_clear()
    monkeypatch.setattr(r, "_attempts", {})
    inst = Obj(
        order_book_id=OLD,
        type="Future",
        listed_date="2026-01-16",
        de_listed_date="2027-01-15",
        maturity_date="2027-01-15",
        tick_size=5,
        contract_multiplier=5,
    )
    quote = Obj(
        order_book_id=OLD,
        datetime=NOW,
        trading_date=DAY,
        limit_down=21280,
        limit_up=25495,
        prev_settlement=23390,
    )
    params = dict(
        order_book_id=OLD,
        trading_date=DAY,
        min_order_quantity=1,
        max_order_quantity=3000,
        long_margin_ratio=0.11,
        short_margin_ratio=0.11,
    )
    fees = dict(
        order_book_id=OLD,
        commission_type="by_volume",
        open_commission_ratio=3,
        close_commission_ratio=3,
        close_commission_today_ratio=0,
    )
    row = dict(
        order_book_id=OLD,
        datetime="2026-12-17 21:02:00",
        trading_date=DAY,
        open=23690,
        high=23705,
        low=23685,
        close=23700,
        volume=123,
    )
    settled = dict(order_book_id=OLD, trading_date=DAY, settlement=23750)
    obj = Obj(
        now=NOW,
        inst=inst,
        row=row,
        rows=[row],
        params=params,
        calls=[],
        root=tmp_path / "terms",
        settled=settled,
    )

    def price(c, start, end, freq):
        assert c == OLD and start == end == DAY and freq == "1m"
        obj.calls.append(c)
        return obj.rows

    def lookup(ids, fields, **kw):
        if not kw:
            return [params]
        if kw["start_date"] == str(NEXT):
            return [
                dict(
                    order_book_id=OLD,
                    trading_date=NEXT,
                    long_margin_ratio=0.12,
                    short_margin_ratio=0.13,
                )
            ]
        return [
            dict(
                order_book_id=OLD,
                trading_date=DAY,
                commission_type="by_volume",
                open_commission=3,
                close_commission=3,
                close_commission_today=0,
            )
        ]

    api = Obj(
        futures=Obj(
            get_trading_parameters=lookup, get_commission_margin=lambda **_: [fees]
        ),
        instruments=lambda c: inst,
        current_snapshot=lambda c: quote,
    )
    monkeypatch.setattr(
        r,
        "_client",
        lambda: Obj(api=api, price=price, exchange_daily=lambda *args: [settled]),
    )
    monkeypatch.setattr(r.t, "_clock", lambda: obj.now)
    monkeypatch.setattr(
        r,
        "_metadata",
        lambda d, c, successor=False: (
            NEXT if successor else (SessionWindow(START, START + 120 * r.ONE),)
        ),
    )
    obj.load = lambda: r.load_terms(obj.root, DAY, OLD, obj.now)
    yield obj
    r._sessions.cache_clear()


def test_bind_exact_physical_minute_across_books(case):
    spec = case.load()
    assert spec.source_id.startswith("htdy_roll_exit_v1:")
    assert spec.known == NOW and spec.minimum == 1 and spec.fees.close_per_contract == 3
    assert not (case.root / str(DAY) / f"{OLD}-trading.json").exists()
    with pytest.raises(ValueError, match="ROLL_SCOPE"):
        r.t.load_terms(case.root / "roll", DAY, OLD, NOW)
    case.now = END + r.FINAL
    with pytest.raises(ValueError, match="PENDING"):
        r.minute(case.root, spec, END, END + r.FINAL)
    assert not case.calls
    case.now = WHEN
    first = r.minute(case.root, spec, END, WHEN)
    assert (
        first.contract == OLD
        and first.day == DAY
        and first.bar_end == END
        and first.open == 23690
    )
    assert first.terms_id == spec.source_id and first.confirmed_at == WHEN
    case.row["open"] = 123
    assert first == r.minute(case.root, case.load(), END, WHEN)
    assert case.calls == [OLD]


@pytest.mark.parametrize(
    "change",
    [
        {"order_book_id": "ZN2702"},
        {"trading_date": DAY - timedelta(days=1)},
        {"volume": -1},
        {"datetime": "2026-12-17 21:03:00"},
        {"open": 23691},
        {"low": 23705},
        {"high": 26000},
        {"close": 0},
        {"volume": 1.5},
        None,
    ],
)
def test_never_substitute_another_contract_or_time(case, change):
    spec = case.load()
    if change is None:
        case.rows.append(case.row.copy())
    else:
        case.row.update(change)
    case.now = WHEN
    with pytest.raises(ValueError):
        r.minute(case.root, spec, END, WHEN)
    assert not list((case.root / "roll" / str(DAY)).glob("*-exit-*"))


def test_late_mark_must_not_be_used_as_exit(case):
    spec = case.load()
    case.now = END + timedelta(seconds=37)
    with pytest.raises(ValueError, match="LATE"):
        r.minute(case.root, spec, END, case.now)
    assert not case.calls
    assert r.mark(case.root, spec, END, case.now)[0] == 23700
    with pytest.raises(ValueError, match="LATE"):
        r.minute(case.root, spec, END, case.now)
    with pytest.raises(ValueError, match="STALE"):
        r.mark(case.root, spec, END, case.now + r.ONE)
    with pytest.raises(ValueError, match="OFF_SESSION"):
        r.minute(case.root, spec, START, case.now)
    with pytest.raises(ValueError, match="INTENT_CLOCK"):
        r.minute(case.root, spec, START + r.ONE, case.now)


def test_reject_expired_contract(case):
    case.inst.maturity_date = "2026-12-17"
    with pytest.raises(ValueError, match="INSTRUMENT_INVALID"):
        r.ends(DAY, OLD)


def test_only_old_settlement_and_calendar_successor(case):
    case.load()
    case.now = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    assert r.compare_fees(case.root, DAY, OLD, case.now) == "FEE_MATCH"
    assert r.load_settlement(case.root, DAY, OLD, case.now) == 23750
    with pytest.raises(ValueError, match="SETTLEMENT_PENDING"):
        r.load_settlement_margin(case.root, DAY, OLD, case.now, -1)
    case.now = case.now.replace(hour=11)
    assert r.load_settlement_margin(case.root, DAY, OLD, case.now, -1) == D(".13")
    assert r.load_settlement_margin(case.root, DAY, OLD, case.now, 1) == D(".12")


def test_mark_is_not_execution_evidence(case):
    spec = case.load()
    case.now = END + r.FINAL
    close, mark_source = r.mark(case.root, spec, END, case.now)
    assert close == 23700
    case.row["open"] = 23700
    case.now = WHEN
    executed = r.minute(case.root, spec, END, WHEN)
    assert executed.open == 23700 and executed.source_id != mark_source
    assert case.calls == [OLD, OLD]
    with pytest.raises(ValueError, match="MINUTE_LATE"):
        r.minute(case.root, spec, END, WHEN + r.ONE)


def test_provider_failures_are_local_and_throttled(case, monkeypatch):
    spec = case.load()
    case.now = WHEN

    def fail():
        raise RuntimeError("provider address redacted")

    monkeypatch.setattr(r, "_client", fail)
    with pytest.raises(ValueError, match="^PAPER_ROLL_EXECUTION_FACTS_UNAVAILABLE$"):
        r.minute(case.root, spec, END, WHEN)
    with pytest.raises(ValueError, match="^PAPER_ROLL_MINUTE_PENDING$"):
        r.minute(case.root, spec, END, WHEN)


def test_reject_wrong_day_terms_and_successor_settlement(case):
    case.params["trading_date"] = DAY - timedelta(days=1)
    with pytest.raises(ValueError, match="PAPER_ROLL_CURRENT_PARAMETERS_MISSING"):
        case.load()
    case.settled["order_book_id"] = "ZN2702"
    case.now = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="PAPER_ROLL_SETTLEMENT_MISSING"):
        r.load_settlement(case.root, DAY, OLD, case.now)


def test_roll_exit_may_not_relabel_old_minute_as_current(case):
    spec = case.load()
    case.now = WHEN
    r.minute(case.root, spec, END, WHEN)
    with pytest.raises(ValueError, match="PAPER_ROLL_MINUTE_LATE"):
        r.minute(case.root, spec, END, WHEN + r.ONE)
    with pytest.raises(ValueError, match="PAPER_ROLL_TERMS_DRIFT"):
        r.minute(case.root, r.replace(spec, limit_down=D("20000")), END, WHEN)


def test_snapshot_receipt_outside_admission_window_is_never_saved(case, monkeypatch):
    spec = case.load()
    case.now = WHEN
    original = r._fetch_bar

    def delayed(s, end):
        result = original(s, end)
        case.now += r.ONE
        return result

    monkeypatch.setattr(r, "_fetch_bar", delayed)
    with pytest.raises(ValueError, match="PAPER_ROLL_MINUTE_LATE"):
        r.minute(case.root, spec, END, WHEN)
    assert not list((case.root / "roll" / str(DAY)).glob("*-exit-*"))
