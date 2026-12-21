from datetime import datetime, timedelta
from decimal import Decimal as D
import json
import os
import pytest
from app.market_data.option_observation import TZ
from app.simulation_center.option_preflight import loss_count, preflight, prepare
from scripts import option_forward as forward

ENTRY = datetime(2026, 12, 10, 21, 17, tzinfo=TZ)
DAY = "2026-12-11"
OBS = ENTRY - timedelta(minutes=1)
C = "P2701C8300"
X = dict(
    day=DAY,
    p="p",
    option=C,
    entry=ENTRY.isoformat(),
    signal=(OBS - timedelta(minutes=1)).isoformat(),
    u="P2701",
    strike="8300.0",
    cp="C",
    expiry="2026-12-16",
)
PLAN = [dict(X, id=k, candidate=k) for k in ["P3", "P4"]]
FILTERS = [
    dict(编号=k, 候选=k, 连续休市小时=6, 交易日=DAY, 信号=X["signal"], 期权=C, 通过=1)
    for k in ["P3", "P4"]
]
RISK = dict(
    account="A1",
    premium_at_risk="0",
    cash="100000",
    hold_new=[],
    entries={k: {} for k in ("P3", "P4")},
)
EMPTY = dict(逐笔=[], 成交=[])
QUOTE = dict(
    day=DAY,
    symbol=C,
    exchange_at=(ENTRY - timedelta(seconds=1)).isoformat(),
    received_at=(ENTRY - timedelta(milliseconds=100)).isoformat(),
    status="OK",
    bid="190",
    ask="194",
    av="4",
    bv="4",
    low="0.5",
    high="1000",
)


def request():
    (r,) = prepare("A1", EMPTY, "100000", RISK, PLAN, FILTERS, DAY, OBS)
    return r


def run(q=QUOTE, now=ENTRY, halt=False, match=True, **changes):
    return preflight(dict(request(), **changes), q, now, halted=halt, reconciled=match)


def test_group_and_limits():
    r = run()
    assert r["planned"] == r["visible"] == r["checked_lots"] == 2 and r["ids"] == [
        "P3",
        "P4",
    ]
    assert r["executable"] is r["auto_order"] is r["broker_enabled"] is False
    assert run(used="8100")["blocks"] == ["TOTAL_PREMIUM_LIMIT"]
    assert run(account="C1", used="8100")["planned"] == 2
    assert run(account="B1", losses=4)["planned"] == 2
    assert run(losses=5)["planned"] == run(account="C1", losses=3)["planned"] == 1
    assert run(account="C2", losses=2)["planned"] == 2
    assert run(cash="4200")["blocks"] == ["CASH_SHORTFALL"]
    assert run(dict(QUOTE, av="1"))["blocks"] == ["INSUFFICIENT_ASK_DEPTH"]
    assert run(dict(QUOTE, av="1"))["checked_lots"] == 0
    assert run(halt=True, match=False)["blocks"] == ["MANUAL_HALT", "UNRECONCILED"]


def test_time_scope():
    assert run(q=None)["blocks"] == ["NO_STREAM_BOOK"]
    assert run(dict(QUOTE, received_at=ENTRY.isoformat()))["blocks"] == [
        "NOT_VISIBLE_BEFORE_ENTRY"
    ]
    assert run(
        dict(QUOTE, exchange_at=(ENTRY - timedelta(seconds=6)).isoformat()),
        account="C2",
    )["blocks"] == ["STALE"]
    assert (
        run(
            dict(QUOTE, exchange_at=(ENTRY - timedelta(seconds=5)).isoformat()),
            account="C2",
        )["blocks"]
        == []
    )
    assert run(now=ENTRY + timedelta(seconds=61))["blocks"] == ["TIME_INVALID"]
    assert run(expiry=DAY)["blocks"] == ["EXPIRY"]
    f = [dict(FILTERS[0], 连续休市小时=72)]
    assert prepare("A1", EMPTY, "100000", RISK, PLAN, f, DAY, OBS)[0]["blocks"] == [
        "HOLIDAY"
    ]
    assert prepare("A1", EMPTY, "100000", RISK, PLAN, FILTERS, DAY, ENTRY) == []
    with pytest.raises(ValueError):
        prepare("A1", EMPTY, "100000", RISK, PLAN, [FILTERS[0]] * 2, DAY, OBS)


def test_group_loss_counter():
    rows = [dict(编号=k, 手数=1, 组="P3", 余=0) for k in ("P3", "P4")]
    fills = [
        [DAY, "", k, s, 1, "120" if s == "B" else "100"]
        for s in ("B", "S")
        for k in ("P3", "P4")
    ]
    assert loss_count(dict(逐笔=rows, 成交=fills)) == 1
    rows[1]["余"] = 1
    assert loss_count(dict(逐笔=rows, 成交=fills[:-1])) == 0


def test_product_costs_and_silver():
    opt = "MA2701P3200"
    ma = dict(product="ma", contract=opt, expiry="2026-12-24")
    q = dict(QUOTE, ask="248.5", symbol=opt)
    assert run(q, **ma)["planned"] == 2 and run(q, account="B2", **ma)["planned"] == 1
    assert D(run(q, account="C1", **ma)["budget"]) == 3000
    ag = dict(product="ag", account="AG1", contract="AG2701P10100", expiry="2026-12-18")
    assert run(dict(QUOTE, symbol=ag["contract"]), **ag)["planned"] == 1
    with pytest.raises(ValueError):
        run(account="AG1")


def test_observe_before_entry_readback_and_no_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "ROOT", tmp_path)
    monkeypatch.setattr(forward, "FORWARD", tmp_path)
    monkeypatch.setattr(forward, "matched", lambda state: True)
    monkeypatch.setattr(forward.oeb_plus, "local_file", lambda path: path)
    state = dict(through=None, accounts={"A1": dict(权益="100000")})
    (tmp_path / "实测进度.json").write_text(json.dumps(state))
    args = (dict(day=DAY), OBS, {"A1": EMPTY}, PLAN, FILTERS, {"A1": dict(RISK)})
    assert not forward.stage_checks(state, *args)
    batch = json.loads((tmp_path / "执行核验/待核.json").read_bytes())
    stream = dict(confirmed=[C], day=DAY, generation="g", quotes={C: QUOTE})
    pending = tmp_path / "执行核验/待核.json"
    pending.write_text(json.dumps(dict(batch, items=[])))
    forward.check_due(batch, stream, ENTRY)
    assert not forward.decision_path("A1", C, X["entry"]).exists()
    pending.write_text(json.dumps(batch))
    os.utime(pending, (OBS.timestamp(), OBS.timestamp()))
    forward.check_due(batch, stream, ENTRY)
    path = forward.decision_path("A1", C, X["entry"])
    old = path.read_bytes()
    assert json.loads(old)["result"]["checked_lots"] == 2
    forward.check_due(batch, dict(stream, quotes={}), ENTRY + timedelta(seconds=1))
    assert old == path.read_bytes()
    assert not forward.stage_checks(
        state, args[0], ENTRY + timedelta(seconds=63), *args[2:]
    )
    assert args[-1]["A1"]["checks"]["P3"] == args[-1]["A1"]["checks"]["P4"]


def test_old_position_never_passes_on_a_stale_balance():
    a = dict(
        逐笔=[dict(编号="old", 组="old", 手数=1, 余=1)],
        成交=[[DAY, "", "old", "B", 1, "1500"]],
    )
    (item,) = prepare(
        "A1", a, "100000", dict(RISK, premium_at_risk="1500"), PLAN, FILTERS, DAY, OBS
    )
    r = preflight(item, QUOTE, ENTRY, halted=False, reconciled=True)
    assert r["blocks"] == ["POSITION_RECHECK_REQUIRED"] and r["checked_lots"] == 0
