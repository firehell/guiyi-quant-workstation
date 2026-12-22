from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_atr_breadth as study


def test_decile_boundary_and_ties_use_strict_magnitude():
    moves = {str(i): D(".03") for i in range(9)}
    moves.update(long=D(".02"), short=D("-.02"), next=D(".019"))
    assert study.active_names(moves) == set(moves) - {"next"}
    assert study.active_names({"p": D("-.01")}) == set()
    assert study.active_names(dict(moves, missing=None)) is None


def test_daily_pair_requires_previous_confirmed_before_session():
    owner = dict(trading_day="2023-01-04", source_day="2023-01-03", first_session_open="2023-01-03T13:00+00:00")
    prev = dict(trading_day=owner["source_day"], quality="VERIFIED", completed=True, close="100",
                phase="LISTING_PREFIX", bar_end="2023-01-03T07:00+00:00", confirmed_at="2023-01-03T07:01+00:00")
    current = dict(prev, trading_day=owner["trading_day"], phase="OWNED", close="102",
                   bar_end="2023-01-04T07:00+00:00", confirmed_at="2023-01-04T07:01+00:00")
    assert study.change(current, prev, owner) == D(".02")
    assert study.change(current, dict(prev, completed=False), owner) is None
    with pytest.raises(ValueError, match="DAILY_PREFIX"):
        study.change(current, dict(prev, confirmed_at=owner["first_session_open"]), owner)
    with pytest.raises(ValueError, match="DAILY_PREFIX"):
        study.change(current, dict(prev, trading_day="2023-01-02"), owner)


def test_activity_uses_only_five_earlier_days_and_sector_excludes_self():
    days = [f"2023-01-0{i}" for i in range(1, 8)]
    sectors = dict(jm="black", j="black", i="black", ap="agriculture")
    row = dict(product="jm", origin="2023-01-06T13:15+00:00", day=days[-1], side="SHORT")
    known = datetime.fromisoformat("2023-01-06T07:01+00:00")
    history = {p: {d: (D("-.03"), known) for d in days[:-1]} for p in sectors}
    for day in days[1:4]:
        history["jm"][day] = D(0), known
    history["i"][days[-2]] = D(0), known
    signal = study.classify(row, days, history, sectors)
    assert signal["hits"] == 2 and signal["active"]
    assert signal["peers"] == 2 and signal["agreeing"] == 1 and not signal["aligned"]
    history["jm"][days[4]] = D(0), known
    assert study.classify(row, days, history, sectors)["active"] is False
    assert study.classify(dict(row, day=days[3]), days, history, sectors)["active"] is None
    history["i"][days[-2]] = None, None
    unknown = study.classify(row, days, history, sectors)
    assert unknown["aligned"] is None and unknown["active"] is None
    history["i"][days[-2]] = D(".04"), datetime.fromisoformat(row["origin"])
    with pytest.raises(ValueError, match="FUTURE_CLOSE"):
        study.classify(row, days, history, sectors)


def test_best_product_removed_as_whole_and_open_mark_excluded():
    rounds = [dict(product=p, closed=closed, net=D(net), tick=1, active=True, aligned=False)
              for p, closed, net in [("a", True, 40), ("a", True, -20), ("b", True, -5), ("b", False, 100)]]
    total = next(study.summary(rounds))
    assert total["wins"] == 1 and total["losses"] == 2 and total["net"] == 15
    assert total["open_mark"] == 100 and total["unclosed"] == 1
    assert total["best"] == "a" and total["ex_best_net"] == -5 and total["ex_best_closed"] == 1
