"""Independent scans keep their own labels, sample gaps and correction families."""

import pytest

from scripts.research.s9a_factors import classify, summarize


def positive():
    r = {k: "30" for k in ("H1", "L1", "H2", "L2", "H3", "L3")}
    r.update(
        {
            k: "0.5"
            for k in (
                "diff1",
                "diff2",
                "diff3",
                "ic1",
                "ic2",
                "ic3",
                "first",
                "second",
                "adj",
            )
        }
    )
    return dict(
        r,
        weeksH="20",
        weeksL="20",
        q="0.05",
        qadj="0.05",
        bonf="0.05",
        offsets="5",
        eligible="True",
        stable="True",
        passed="True",
        strong="True",
    )


def test_strong_main_missing_and_invalid_flags():
    r = positive()
    assert classify(r) == "严格"
    assert classify(dict(r, offsets="4.0", strong="False")) == "主检"
    assert (
        classify(
            dict(
                r,
                weeksL="19",
                eligible="False",
                stable="False",
                passed="False",
                strong="False",
            )
        )
        == "不足"
    )
    with pytest.raises(ValueError, match="标志不符"):
        classify(dict(r, adj="-0.01"))


def test_opposite_auxiliary_does_not_change_baseline():
    r = positive()
    s = {k: r for k in ("base", "short", "long")}
    assert summarize(s)["sensitive_check"] == 1
    s["short"] = {k: "-0.5" if v == "0.5" else v for k, v in r.items()}
    assert summarize(s) == dict(insufficient=0, main=1, strict=1, sensitive_check=0)
