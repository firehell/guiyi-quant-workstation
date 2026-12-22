from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_focus as study


def example():
    days = [datetime(2024, 4, 1, tzinfo=timezone.utc) + timedelta(days=n) for n in range(9)]
    sectors = {"a": "one", "b": "one", "c": "one", "d": "two"}
    opening = {p: {d.date().isoformat(): d for d in days} for p in sectors}
    returns = {p: {d.date().isoformat(): (D("-.02"), d + timedelta(hours=7)) for d in days} for p in sectors}
    return returns, opening, sectors


def test_all_prefixes_match_and_never_use_same_day():
    history, opens, sectors = example()
    days = list(opens["a"])
    history["c"][days[6]] = D("0.4"), history["c"][days[6]][1]
    full = study.preopen(history, opens, sectors)
    for i, day in enumerate(days):
        earlier = {p: {d: history[p][d] for d in days[:i]} for p in sectors}
        cropped = {p: {d: opens[p][d] for d in days[:i+1]} for p in sectors}
        result = study.preopen(earlier, cropped, dict(reversed(sectors.items())))
        assert all(result[p][day] == full[p][day] for p in sectors)
    assert full["a"][days[4]]["active"] is None
    assert full["a"][days[6]]["active"] is True
    assert full["a"][days[7]]["reason"] == "NO_MAJORITY"
    assert full["d"][days[6]]["active"] is None


def test_all_pool_rank_ties_and_zone_independence():
    history, opens, sectors = example()
    for i in range(9):
        p = "other" + str(i)
        history[p] = {d: (D(".03"), at) for d, (_, at) in history["a"].items()}
        opens[p] = opens["a"]
        sectors[p] = "high"
    day = list(opens["a"])[-1]
    table = study.preopen(history, opens, sectors)
    assert all(table[p][day]["rank"] == 10 for p in "abc")
    assert table["a"][day]["side"] == "SHORT" and table["a"][day]["agreeing"] == 2
    sectors["new"] = "high"
    history["new"], opens["new"] = history["other0"], opens["other0"]
    row = study.preopen(history, opens, sectors)["a"][day]
    assert row["reason"] == "OUTSIDE_TOP_TEN" and row["rank"] == 11


def test_missing_peer_move_is_unknown_for_entire_pool_and_clock_is_strict():
    history, opens, sectors = example()
    days = list(opens["a"])
    history["d"].pop(days[1])
    table = study.preopen(history, opens, sectors)
    assert all(table[p][days[5]]["active"] is None for p in sectors)
    assert table["a"][days[7]]["active"] is True
    opens["b"][days[7]] -= timedelta(hours=1)
    history["c"][days[6]] = D("-.02"), opens["b"][days[7]]
    with pytest.raises(ValueError, match="FOCUS_CLOCK"):
        study.preopen(history, opens, sectors)


def test_strength_penalizes_backtracking_and_zero_path_is_flat():
    values = {"steady": [D(1)] * 5, "back": list(map(D, [3, -1, 3, -1, 1])), "flat": [D(0)] * 5}
    total, distance, smooth, score = study.scores(values)
    assert total["steady"] == total["back"] and distance["steady"] < distance["back"]
    assert score["back"] < score["steady"]
    assert smooth["flat"] == score["flat"] == 0


def test_scope_and_cache_are_pinned(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "OUTPUT", tmp_path)
    with pytest.raises(ValueError, match="FOCUS_WINDOW"):
        study.focus("test")
    with pytest.raises(ValueError, match="CACHE_MISSING"):
        study.focus("universe")
    (tmp_path / (study.PINS["universe"] + ".json")).write_text(json.dumps({}))
    with pytest.raises(ValueError, match="CACHE_CHANGED"):
        study.focus("universe")
