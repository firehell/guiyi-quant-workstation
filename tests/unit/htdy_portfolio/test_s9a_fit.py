"""A 线只读合并、重叠样本与统计边界。"""

from decimal import Decimal as D
import hashlib
import json

import pytest

from scripts.research import s9a_fit as fit


def test_fold_boundaries_exclude_training_days_and_incomplete_tail():
    seq = [D(i) for i in range(727)]
    second = seq[:]
    second[363] = second[242]
    rows = list(fit.rolling("A", list(range(726)), (seq, second)))
    assert len(rows) == 4
    assert rows[0]["train_start"] == 0 and rows[0]["train_end"] == 241
    assert rows[0]["test_start"] == 242 and rows[0]["test_end"] == 362
    assert rows[1]["test_start"] == 363 and rows[-1]["test_end"] == 725
    assert (rows[0]["train_positive"], rows[0]["test_positive"]) == (1, 0)
    assert rows[0]["test1"] == 121 and rows[0]["test2"] == 0
    assert len(list(fit.rolling("PS", list(range(461)), (seq, seq)))) == 1


def test_environment_excludes_open_trades_missing_warmup_and_outlier():
    t = dict(
        方向="空", 行情="趋势", 波动="预热不足", 数量="1", 状态="CLOSED", 扣费损益="1"
    )
    rows = [t] * 20 + [dict(t, 状态="OPEN", 扣费损益="-500")]
    env = fit.environment("AL", (rows, rows))
    assert fit.describe(env, "方向") == "空"
    assert fit.describe(env, "波动") == "样本不足"
    stress = [dict(t, 扣费损益="-1")] * 19 + [dict(t, 扣费损益="100")]
    assert fit.describe(fit.environment("AL", (rows, stress)), "行情") == "未通过"
    assert fit.describe(fit.environment("AL", (rows, rows[:19])), "行情") == "样本不足"


@pytest.mark.parametrize(
    ("change", "oos", "expected"),
    [
        ({}, "较强支持", "优先复验"),
        ({}, "本次不支持", "暂缓"),
        ({"最低可用": "-0.01"}, "", "暂缓"),
        ({"净利": "0"}, "", "暂缓"),
        ({"已平": "29"}, "", "观察"),
        ({"去最大盈利": "0"}, "", "观察"),
        ({"前半净利": "-1"}, "", "观察"),
    ],
)
def test_recheck_is_not_a_promotion_gate(change, oos, expected):
    row = dict(
        净利="100", 最低可用="0", 已平="30", 去最大盈利="1", 前半净利="1", 后半净利="99"
    )
    assert fit.verdict([row, row | change], oos)[0] == expected


def test_exit_improvement_needs_both_costs_and_same_window():
    base = dict(净利="1", 最大回撤百分比="4", 首日="a", 末日="b", 天数="2")
    data = {("A", "主样本", v, k): base.copy() for v in fit.VERSIONS for k in fit.TICKS}
    for k in fit.TICKS:
        data["A", "主样本", "B", k].update(净利="2", 最大回撤百分比="3")
    data["A", "主样本", "C", "1"].update(净利="3", 最大回撤百分比="2")
    assert fit.improvements(data, "A", "主样本") == "B"
    data["A", "主样本", "B", "2"]["末日"] = "c"
    with pytest.raises(ValueError, match="跨窗比较"):
        fit.improvements(data, "A", "主样本")


def test_entry15_partial_progress_does_not_select_filters(tmp_path):
    folder = tmp_path / "main"
    folder.mkdir()
    path = folder / "a-1-run.json.gz"
    path.write_bytes(b"test")
    card = dict(
        product="a",
        risk="A",
        ticks="1",
        status="COMPLETED",
        run_id="run",
        artifact=str(path),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    (folder / "a-A-1.json").write_text(json.dumps(card))
    (folder / "a-B-1.json").write_text("{")
    status = fit.entry_status(["A"], {}, tmp_path)[0]
    assert (
        status["verified"] == 1
        and status["status"] == "待全量审计"
        and not status["improved"]
    )
    path.write_bytes(b"drift")
    with pytest.raises(ValueError, match="原件摘要"):
        fit.entry_status(["A"], {}, tmp_path)


def test_fail_closed_on_duplicate_account():
    with pytest.raises(ValueError, match="重复键"):
        fit.unique([{"key": "a"}] * 2, "key")


def test_entry15_complete_accounts_still_need_full_audit(tmp_path):
    import csv

    folder = tmp_path / "main"
    folder.mkdir()
    rows = []
    main = {"A": [dict(首日="a", 末日="b", 净利="1")] * 2}
    for g in fit.VERSIONS:
        for k in fit.TICKS:
            uid = g + k
            path = folder / f"a-{k}-{uid}.json.gz"
            path.write_bytes(uid.encode())
            gain = "2" if g in ("B", "C") else "1"
            drawdown = "0.5" if g == "B" or (g == "C" and k == "1") else "1"
            card = dict(
                product="a",
                risk=g,
                ticks=k,
                status="COMPLETED",
                run_id=uid,
                net_pnl=gain,
                artifact=str(path),
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            (folder / f"a-{g}-{k}.json").write_text(json.dumps(card))
            rows.append(
                dict(
                    品种="A",
                    组=g,
                    单边跳=k,
                    RunID=uid,
                    SHA256=card["sha256"],
                    首日="a",
                    末日="b",
                    净利=gain,
                    最大回撤百分比=drawdown,
                )
            )
    for count in (11, 12):
        with (tmp_path / "账户.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0])
            w.writeheader()
            w.writerows(rows[:count])
        row = fit.entry_status(["A"], main, tmp_path)[0]
        assert row["verified"] == 12 and row["improved"] == ("B" if count == 12 else "")


def test_entry_cross_rejects_partial_or_mismatched_report(tmp_path):
    import csv

    audited = {}
    comparisons = []
    for g in fit.VERSIONS:
        row = {"品种": "AL", "组": g}
        for k in fit.TICKS:
            audited["AL", g, k] = dict(
                净利="1", 最大回撤百分比="1.2", 平仓="34", 负可用日="0"
            )
            for name, value in dict(
                原净利="1", 新净利="1", 回撤降幅="0", 平仓="34", 负可用日="0"
            ).items():
                row[f"主{k}跳{name}"] = value
            if g == "A":
                audited["AL", g, k]["负可用日"] = "2"
            row[f"主{k}跳负可用日"] = "2"
        if g != "A":
            comparisons.append(row)
    for count in (4, 5):
        with (tmp_path / "跨窗速查.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as f:
            writer = csv.DictWriter(f, fieldnames=comparisons[0])
            writer.writeheader()
            writer.writerows(comparisons[:count])
        assert len(fit.entry_cross(["AL"], audited, tmp_path)) == (
            5 if count == 5 else 0
        )
    audited["AL", "F", "2"]["负可用日"] = "3"
    with pytest.raises(ValueError, match="跨窗表"):
        fit.entry_cross(["AL"], audited, tmp_path)
    audited["AL", "F", "2"].update(负可用日="0", 净利="2")
    with pytest.raises(ValueError, match="跨窗表"):
        fit.entry_cross(["AL"], audited, tmp_path)
