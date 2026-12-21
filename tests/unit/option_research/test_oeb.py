"""Synthetic boundary checks. The local OEB archives are never test fixtures in Git."""

import gzip
from hashlib import sha256

import pytest
from app.backtest_center.codec import digest, encode
from scripts.research import oeb_plus as plus, oeb_stress as stress


@pytest.fixture
def directory(tmp_path, monkeypatch):
    monkeypatch.setattr(plus, "ROOT", tmp_path)
    folder = tmp_path / "output"
    folder.mkdir()
    return folder


@pytest.fixture
def case():
    x = dict(
        id="example",
        p="ma",
        u="MA2405",
        option="MA2405P2500",
        cp="P",
        strike="2500",
        day="2024-01-02",
        expiry="2024-04-03",
        last="2024-01-02",
        mult="10",
        level="ITM",
        signal="2024-01-02T09:15:00+08:00",
        entry="2024-01-02T09:16:00+08:00",
        exit="2024-01-02T10:00:00+08:00",
    )
    quote = dict(status="OK", av=3, bv=1, down="1", up="50", delay=1)
    buy = dict(quote, at="2024-01-02 09:16:01", ask=12, bid=11, px="12")
    sell = dict(
        quote,
        day=x["last"],
        at="2024-01-02 10:00:01",
        order="2024-01-02 10:00:00",
        qty=1,
        ask=15,
        bid=14,
        px="14",
    )
    return dict(
        x=x,
        buy=buy,
        qty=2,
        sells=[sell, dict(sell, at="2024-01-02 10:00:02", delay=2)],
        marks={},
    )


@pytest.fixture
def result(case):
    def fill(n, quote, balance):
        return dict(
            id=str(n),
            contract=case["x"]["option"],
            at=quote["at"],
            qty=quote.get("qty", 2),
            price=quote["px"],
            cash=str(balance),
            fee="1" if not n else "0",
            side="SELL" if n else "BUY",
        )

    fills = [
        fill(0, case["buy"], 999759),
        fill(1, case["sells"][0], 999899),
        fill(2, case["sells"][1], 1000039),
    ]
    return dict(id="example", level="ITM", net="39", fills=fills)


def test_fixed_legs_and_archive_integrity(directory, case, result):
    legs = directory / "legs.json"
    raw = encode([case]).encode()
    legs.write_bytes(raw)
    pin = sha256(raw).hexdigest()
    cases = plus.read_cases(legs, pin)
    native = directory / "native.json.gz"
    meta = dict(n=1, legs=pin, plus="4.5.0", matcher="OptionCounterPartyMatcher")
    report = dict(
        snapshot=meta, run_id=digest(meta), result=[result], sha=digest([result])
    )
    plus.publish(native, gzip.compress(encode(report).encode()))
    assert plus.verify(native, pin, cases) == 3
    report["result"][0]["net"] = "40"
    native.write_bytes(gzip.compress(encode(report).encode()))
    with pytest.raises(ValueError, match="OPTION_ARCHIVE_MISMATCH"):
        plus.verify(native, pin, cases)
    legs.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="OPTION_LEGS_CHANGED"):
        plus.read_cases(legs, pin)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "0"),
        ("price", "13.5"),
        ("fee", "1"),
        ("cash", "999900"),
        ("side", "BUY"),
        ("qty", 2),
        ("contract", "MA2409P2500"),
        ("at", "2024-01-02 10:00:00"),
    ],
)
def test_fill_reconciliation_rejects_rehashed_changes(case, result, field, value):
    result["fills"][1][field] = value
    with pytest.raises(ValueError, match="OPTION_FILL_MISMATCH"):
        plus.reconcile([case], [result])


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("u", "MA2409", "CONTRACT"),
        ("mult", "15", "TERMS"),
        ("expiry", "2024-01-01", "TERMS"),
        ("signal", "2024-01-02T09:16:00+08:00", "SIGNAL_CLOCK"),
        ("entry", "2024-01-02T09:16:01+08:00", "SIGNAL_CLOCK"),
    ],
)
def test_underlying_expiry_multiplier_and_strict_time(case, field, value, reason):
    case["x"][field] = value
    with pytest.raises(ValueError, match="OPTION_" + reason):
        plus.check_case(case)


def test_book_capacity_and_exit_completion(case):
    case["buy"]["av"] = 1
    with pytest.raises(ValueError, match="OPTION_DEPTH"):
        plus.check_case(case)
    case["buy"]["av"] = 2
    case["sells"].pop()
    with pytest.raises(ValueError, match="OPTION_OPEN_POSITION"):
        plus.check_case(case)
    case["sells"][0]["at"] = case["sells"][0]["order"]
    with pytest.raises(ValueError, match="OPTION_FILL_CLOCK"):
        plus.check_case(case)


def test_overnight_needs_marks_and_charges_yesterday_close(case, result):
    case["x"]["last"] = "2024-01-03"
    for index, leg in enumerate(case["sells"], 1):
        leg.update(
            day="2024-01-03",
            order="2024-01-03 09:00:00",
            at=f"2024-01-03 09:00:0{index}",
        )
        result["fills"][index].update(
            at=leg["at"],
            fee="0.5",
            cash=str((999899 if index == 1 else 1000039) - index * 0.5),
        )
    with pytest.raises(ValueError, match="OPTION_MARKS"):
        plus.check_case(case)
    case["marks"] = {"2024-01-02": "12.5"}
    plus.check_case(case)
    result["net"] = "38"
    assert plus.reconcile([case], [result]) == 3


def test_never_overwrite_or_escape_output(directory):
    dst = directory / "results"
    plus.publish(dst, b"first")
    with pytest.raises(ValueError, match="OPTION_NEW_FILE_REQUIRED"):
        plus.publish(dst, b"replacement")
    assert dst.read_bytes() == b"first"
    (directory / "link").symlink_to(directory.parent)
    for path in [
        directory / "link" / "file",
        directory / ".." / "file",
        directory.parent / "file",
    ]:
        with pytest.raises(ValueError, match="OPTION_LOCAL_PATH"):
            plus.publish(path, b"out")


@pytest.fixture
def feature():
    return dict(
        编号="leg",
        候选="M1",
        合约="MA2405P2500",
        样本="开发",
        节前="0",
        信号="2024-01-02T09:15:00+08:00",
        下单="2024-01-02 09:16:00",
        前盘口="2024-01-02 09:15:58.761",
        报价秒="1.2389999999999999",
        价差百分比="3",
        双边深度="3",
        五分钟量="1",
        方向效率="0.30",
        短长波幅比="1",
    )


def test_quote_timestamp_controls_threshold_and_never_admits_same_time(feature):
    assert {"流动", "厚度", "顺势", "扩波"} <= stress.eligibility(feature)
    feature.update(前盘口="2024-01-02 09:15:55", 报价秒="5.000000000000001")
    assert "新报" in stress.eligibility(feature)
    feature.update(前盘口="2024-01-02 09:15:54.999999", 报价秒="5.000001")
    assert "新报" not in stress.eligibility(feature)
    feature.update(前盘口=feature["下单"], 报价秒="0")
    with pytest.raises(ValueError, match="OPTION_QUOTE_CLOCK"):
        stress.eligibility(feature)


def test_earliest_allowed_exit_without_crossing_contracts(feature):
    row = dict(
        编号="leg",
        候选="M1",
        合约="MA2405P2500",
        规则="原退",
        路径="original",
        开仓="2024-01-02 09:16:01",
        退出指令="2024-01-02 14:00:00",
        首卖="2024-01-02 14:00:01",
    )
    earlier = dict(
        row,
        规则="损20",
        路径="stop",
        退出指令="2024-01-02 10:00:00",
        首卖="2024-01-02 10:00:01",
    )
    pool = stress.candidates([feature], [row, earlier])
    spec = ("-", "-", "流动", "顺势", "损20", "-")
    assert stress.select_paths(pool, spec, "开发") == ["stop"]
    assert stress.select_paths(pool, spec, "开发", silver=True) == []
    assert stress.select_paths(pool, ("-",) * 6, "开发") == ["original"]
    with pytest.raises(ValueError, match="OPTION_PATH_BINDING"):
        stress.candidates([feature], [row, dict(earlier, 合约="MA2409P2500")])


def test_grid_stability_and_missing_matrix():
    assert len(set(map(stress.title, stress.grid()))) == 385
    assert stress.shocks(72, 5)["双延3量50"] == [72, 5, 3, 3, 50, 50]
    assert len(stress.shocks(0, 60, silver=True)) == 33
    with pytest.raises(ValueError, match="OPTION_MATRIX_INCOMPLETE"):
        list(stress.screen([], ["account"], 80))


def test_screen_uses_unrounded_retention_and_strict_drawdown_improvement():
    base = dict(
        年2022=-10,
        撤2022=5,
        净收益=100,
        盘中回撤=10,
        最佳=10,
        信号=2,
        年2024=0,
        年2025=0,
        年2026=0,
    )
    early = dict(base, 年2022=-1, 撤2022=4, 盘中回撤=9)

    def score(ret, dd):
        dev = dict(base, 净收益=stress.D(ret), 盘中回撤=dd)
        return stress.score(
            ("-",) * 6, "example", 1, [early, base, dev, base], [base] * 4, 80
        )

    assert score("79.999", 9)["同时达标"] == 0
    assert score("80", 10)["同时达标"] == 0
    assert score("80", 9)["同时达标"] == 1
    assert score("80", 9)["年22不亏且达标"] == 0


def test_stability_requires_complete_unique_scenarios_and_correct_deltas():
    portfolios = {k: ["test", 72, 5] for k in ("A", "B", "C", "AG")}
    tests = {k: stress.shocks(72, 5, silver=k == "AG") for k in portfolios}
    plan = dict(
        version="oeb9-v1",
        research_only=True,
        auto_order=False,
        portfolios=portfolios,
        ticks=[1, 2],
        samples=list(stress.PERIODS),
        tests=tests,
    )
    rows = [
        dict(
            账户=account,
            样本=period,
            单边跳=tick,
            测试=name,
            连续休市小时=gap,
            报价上限秒=age,
            入延秒=entry,
            出延秒=exit_delay,
            卖量百分比=ask,
            买量百分比=bid,
            净收益=100 - entry,
            净增=-entry,
            盘中回撤=10 + exit_delay,
            回撤差=exit_delay,
        )
        for account, cases in tests.items()
        for period in stress.PERIODS
        for tick in (1, 2)
        for name, (gap, age, entry, exit_delay, ask, bid) in cases.items()
    ]
    assert stress.check_stability(plan, rows) == len(rows)
    with pytest.raises(ValueError, match="OPTION_SCENARIO_INCOMPLETE"):
        stress.check_stability(plan, rows[:-1])
    with pytest.raises(ValueError, match="OPTION_SCENARIO_KEY"):
        stress.check_stability(plan, [*rows, rows[0]])
    rows[-1]["净增"] += 1
    with pytest.raises(ValueError, match="OPTION_SCENARIO_DELTA"):
        stress.check_stability(plan, rows)
