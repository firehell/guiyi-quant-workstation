"""FOUR644 forward windows are anchored to qualified paper settlements, never report availability."""
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
import sqlite3

from guiyi_quant.htdy_paper import CAPITAL, FOUR, FOUR_CAPS, FOUR_MARGIN
from guiyi_quant.htdy_paper.execution import INDEPENDENT
from guiyi_quant.htdy_paper.session import FourAccount, Lot

from app.simulation_center.htdy_drawdown import Curve, gap, native_minutes, paper_minutes, stamp
from app.simulation_center.htdy_stages import activity, stages


def row(index, equity="200000"):
    mark = dict(equity=equity)
    counts = activity(dict(signals=[["t", "OI2705", "none"]], fills=[]))
    part = dict(low=equity, high=equity, drop="0")
    return dict(day=str(date(2026, 12, 21) + timedelta(days=index)), qualified=True, issues=[],
                paper=mark, native=mark, status="INCOMPLETE", paper_activity=counts,
                native_activity=counts, paper_minute=part, native_minute=part, delta=dict(net="0", pnl="0"))


def test_complete_qualified_and_reconciled_days_are_independent_and_backfillable():
    rows = [row(i) for i in range(124)]
    rows[0].update(qualified=False, issues=["PARTIAL_ACTIVATION_DAY"])
    rows[2].update(issues=["GAP"], qualified=False)
    rows[3].update(native=None, status="PENDING")
    rows[4].update(native=None, status="INVALID")
    rows[-1].update(paper=None, native=None, status="UNSETTLED")
    assert stages(rows[:6])["reports"] == []
    first = stages(rows[:7])["reports"][0]
    assert first["target"] == 5 and first["through"] == rows[6]["day"]
    assert first["paired"] == 3 and first["missing"] == [r["day"] for r in rows[3:5]]
    assert first["invalid"] == [rows[4]["day"]] and first["actual_fills"] == 0
    assert first["excluded"] == [rows[0]["day"], rows[2]["day"]]
    for i in (3, 4):
        rows[i].update(native=rows[i]["paper"], status="DIFFERENCE", analysis=dict(pending=i == 3),
                       delta=dict(pnl="2", net="5"), signals=dict(paper_only=[1], native_only=[]),
                       fills=dict(paper_only=[], native_only=[]), positions=dict(paper_only=[], native_only=[]))
    before = deepcopy(rows)
    result = stages(rows)
    assert rows == before and result == stages(rows)
    assert result["days"] == result["paired"] == 121 and result["different"] == result["excluded"] == 2
    assert [r["target"] for r in result["reports"]] == [5, 20, 60, 120]
    first = result["reports"][0]
    assert first["paired"] == 5 and first["missing"] == [] and first["pending"] == [rows[3]["day"]]
    assert first["mismatches"]["signals"] == first["pnl_days"] == 2
    assert first["delta"]["net"] == "0" and first["paper"]["risk"] is None
    assert result["reports"][-1]["through"] == rows[121]["day"]
    for r in rows[:7]:
        r["native"] = None
    assert stages(rows[:7])["reports"][0]["paper"]["paired"] is None


def test_cutoffs_retain_activation_peak_and_omit_only_unproven_metrics():
    rows = [row(0, "210000")] + [row(i, "210000") for i in range(1, 121)]
    rows[0].update(qualified=False, issues=["PARTIAL_ACTIVATION_DAY"])
    rows[0]["paper_minute"] = dict(high="220000", low="210000", drop="0")
    rows[2]["paper_minute"] = dict(high="210000", low="190000", drop="0")
    rows[60]["native_minute"] = gap("缺价", "t", "OI2705")
    rows[61] = row(61, "168000")
    rows[75].update(native=None, status="PENDING")
    sixty, final = stages(rows)["reports"][2:]
    assert D(sixty["paper"]["risk"]["daily"]) == 0
    assert round(D(sixty["paper"]["risk"]["intraday"]), 2) == D("13.64")
    assert sixty["native"]["risk"]["intraday"] is None and sixty["risk_delta"]["intraday"] is None
    assert sixty["native"]["risk"]["gaps"][0]["contract"] == "OI2705"
    assert D(sixty["risk_delta"]["daily"]) == 0
    assert D(final["paper"]["risk"]["daily"]) == 20 and final["native"]["risk"]["daily"] is None
    assert final["risk_delta"]["daily"] is None
    rows[60]["native_minute"] = rows[60]["paper_minute"]
    assert round(D(stages(rows)["reports"][2]["risk_delta"]["intraday"]), 2) == D("13.64")
    part, whole = Curve(), Curve()
    for value in (190000, 220000):
        part.add(D(value))
    whole.add(CAPITAL)
    whole.merge(part.pack())
    assert whole.drop == D(".05")


START = datetime(2026, 12, 22, 1, tzinfo=UTC)
TIMES = [stamp(START + timedelta(minutes=i)) for i in range(1, 4)]
DAY = "2026-12-22"
SCOPE = dict(contracts={p: p.upper() + "2705" for p in FOUR_CAPS}, sessions=dict.fromkeys(FOUR_CAPS, TIMES))


def test_native_minutes_validate_stream_digest_session_and_end(tmp_path):
    path = tmp_path / "run.minutes.gz"
    result = dict(daily=[dict(day=DAY, pre=dict(equity="210000"))])

    def write(times):
        lines = [f"{ts}|{DAY}|{value}|0|0|0|0\n" for ts, value in zip(times, [220000, 190000, 210000])]
        path.write_bytes(gzip.compress("".join(lines).encode()))
        result["minute_sha"] = sha256(path.read_bytes()).hexdigest()
        return native_minutes(path, result, SCOPE, START)

    assert round(D(write(TIMES)["drop"]) * 100, 2) == D("13.64")
    assert write(TIMES[1:])["at"] == TIMES[0]
    assert write(TIMES[:-1])["at"] == TIMES[-1]
    assert "reason" in write(TIMES[::-1])
    result["daily"][0]["pre"]["equity"] = "200000"
    assert "收盘" in write(TIMES)["reason"]
    path.write_bytes(b"corrupt")
    assert "摘要" in native_minutes(path, result, SCOPE, START)["reason"]


def test_paper_uses_held_physical_contract_and_requires_all_held_minutes():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE bars(day,period,endpoint,symbol,price,source)")
    initial = FourAccount(FOUR, START, FOUR_MARGIN, 1, execution_policy=INDEPENDENT)
    held = {"OI2705": Lot("OI2705", START.date(), 1, D(10000), D(10), D(10000), D(".1"))}
    events = held, {}, held, CAPITAL
    for at, value in zip(TIMES, ("12000", "9000", "10000"), strict=True):
        db.execute("INSERT INTO bars VALUES(?,?,?,?,?,?)", (DAY, "1m", at, "oi", value, at))
    proof = paper_minutes(db, DAY, SCOPE, initial, CAPITAL, events)
    assert round(D(proof["drop"]) * 100, 2) == D("13.64")
    assert initial.positions == ()
    changed = deepcopy(SCOPE)
    changed["contracts"]["oi"] = "OI2709"
    assert paper_minutes(db, DAY, changed, initial, CAPITAL, events)["contract"] == "OI2705"
    db.execute("DELETE FROM bars WHERE endpoint=?", (TIMES[1],))
    assert paper_minutes(db, DAY, SCOPE, initial, CAPITAL, events)["at"] == TIMES[1]
    db.close()
