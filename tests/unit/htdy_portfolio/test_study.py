import pytest

from scripts.research.htdy_study import write, folds


def test_partial_and_symlink_export(tmp_path):
    def incomplete():
        yield ["1"]
        raise ValueError

    report = tmp_path / "a.csv"
    report.write_text("old")
    with pytest.raises(ValueError):
        write(tmp_path, "a", "a", incomplete())
    (tmp_path / "b.csv").symlink_to(report)
    with pytest.raises(ValueError):
        write(tmp_path, "b", "b", [["x"]])
    assert report.read_text() == "old"


def test_roll_choice_excludes_test_period():
    rows = [
        dict(day=str(i), equity=str(200 + (i % 2)), pnl=str(1 if i % 2 else -1))
        for i in range(726)
    ]
    data = {p + t: dict(run_id=p + t, days=rows.copy()) for p in "ABCD" for t in "12"}
    first = list(folds(data))[:8]
    for t in "12":
        data["D" + t]["days"][362] = dict(day="362", equity="300", pnl="99")
    rerun = list(folds(data))[:8]
    assert first[-1][8] != rerun[-1][8]
    assert [r[:8] for r in first] == [r[:8] for r in rerun]
