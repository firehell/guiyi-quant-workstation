from copy import deepcopy
from datetime import date, timedelta
import json
import pytest

from app.research_center import sprint_nine as s9
from app.research_center import sprint_paper as web
from guiyi_quant.htdy_paper.execution import INDEPENDENT


def days(n):
    return [
        dict(
            trading_day=str(date(2026, 1, 1) + timedelta(days=i)),
            previous_market_day=str(date(2026, 1, 1) + timedelta(days=i - 1)),
            limit_checks={},
            qualified_at_close=True,
            accounts={
                g: dict(
                    fee_alerts={},
                    execution_boundary="2026-01-01",
                    policy_at_settlement=INDEPENDENT,
                    products={
                        "zn": dict(
                            moves=[["ZN2701", 1], ["ZN2701", -1]], fills=2, positions={}
                        )
                    },
                )
                for g in ("A", "B")
            },
        )
        for i in reversed(range(n))
    ]


def test_active_sample_resets_for_gap_and_carried_position():
    history = days(61)
    web.active_sample(history)
    assert (
        history[0]["pair"]["sample_ready"]
        and history[0]["accounts"]["A"]["streak_closed"] == 61
    )
    history[-2]["qualified_at_close"] = False
    history[-2]["accounts"]["A"]["products"]["zn"] = dict(
        moves=[["ZN2701", 1]], fills=1, positions={"ZN2701": 1}
    )
    history[-3]["accounts"]["A"]["products"]["zn"] = dict(
        moves=[["ZN2701", -1]], fills=1, positions={}
    )
    web.active_sample(history)
    assert (
        history[0]["pair"]["consecutive"] == 59
        and not history[0]["pair"]["sample_ready"]
    )
    assert [history[0]["accounts"][g]["streak_closed"] for g in ("A", "B")] == [58, 59]
    copied = deepcopy(history)
    web.active_sample(history)
    assert history == copied


def test_both_books_need_complete_round_trips():
    history = days(60)
    for d in history[:31]:
        d["accounts"]["B"]["products"]["zn"] = dict(moves=[], fills=0, positions={})
    web.active_sample(history)
    assert (
        history[0]["pair"]["consecutive"] == 60
        and not history[0]["pair"]["sample_ready"]
    )
    history[0]["accounts"]["B"]["products"]["zn"]["positions"] = {"ZN2701": 1}
    with pytest.raises(ValueError):
        web.active_sample(history)


def test_no_silent_fallback_on_corrupt_active_close(tmp_path):
    path = tmp_path / web.ACTIVE_FILE
    path.parent.mkdir()
    path.write_text('{"version":"x","days":[]}')
    with pytest.raises(ValueError):
        web.active_review(tmp_path)


def test_snapshot_validation(tmp_path):
    p = tmp_path / "sprint9"
    p.mkdir()
    path = p / "results.json"
    path.write_text(
        json.dumps(dict(version="s9_results_v1", payload={}, sha256=s9.digest({})))
    )
    with pytest.raises(ValueError):
        s9.results(tmp_path)
    path.write_text(
        json.dumps(
            dict(version="s9_results_v1", payload={"a": []}, sha256=s9.digest({}))
        )
    )
    with pytest.raises(ValueError):
        s9.results(tmp_path)
    with pytest.raises(ValueError):
        s9.grid([dict(key="a"), dict(key="a")], "key", [("a",)])
    with pytest.raises(ValueError):
        s9.amount("NaN")


def test_mixed_day_and_missing_trading_day_do_not_qualify():
    history = days(60)
    history[-1]["accounts"]["A"]["fills_by_policy"] = {web.LEGACY: 2}
    web.active_sample(history)
    assert (
        not history[-1]["pair"]["verified"] and not history[0]["pair"]["sample_ready"]
    )
    assert history[0]["pair"]["consecutive"] == 59
    history[3]["previous_market_day"] = "2026-01-09"
    web.active_sample(history)
    assert history[0]["pair"]["consecutive"] == 4
    assert history[0]["accounts"]["A"]["streak_closed"] == 4
