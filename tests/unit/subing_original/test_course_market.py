from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_course_market as market


def prices():
    days = [(datetime(2023, 1, 1, tzinfo=timezone.utc) + timedelta(days=i)) for i in range(7)]
    sectors = {"jm": "black", "i": "black", "j": "black", "p": "agriculture"}
    opens = {p: {d.date().isoformat(): d for d in days} for p in sectors}
    returns = {p: {d.date().isoformat(): (D("-.02"), d + timedelta(hours=8)) for d in days} for p in sectors}
    return returns, opens, sectors


def test_preopen_tracks_five_completed_days_and_excludes_self():
    returns, opens, sectors = prices()
    days = list(opens["jm"])
    for day in days[2:5]:
        returns["jm"][day] = D(".01"), returns["jm"][day][1]
    returns["i"][days[4]] = D(".02"), returns["i"][days[4]][1]
    table = market.preopen(returns, opens, sectors)
    book = table["jm"]
    assert book[days[0]] == dict(active=None, hits=None, sector_side=None, known_at=None)
    assert book[days[1]]["sector_side"] == "SHORT"
    assert book[days[4]]["active"] is None
    assert book[days[5]] == dict(active=True, hits=2, sector_side=None, known_at="2023-01-05T08:00:00+00:00")
    assert table["p"][days[5]]["sector_side"] is None
    returns["jm"][days[5]] = D(0), returns["jm"][days[5]][1]
    changed = market.preopen(returns, opens, sectors)
    assert changed["jm"][days[5]] == book[days[5]]
    assert changed["jm"][days[6]]["active"] is False


def test_preopen_rejects_equality_and_missing_daily_coverage():
    returns, opens, sectors = prices()
    returns["j"]["2023-01-01"] = D(".02"), opens["i"]["2023-01-02"]
    with pytest.raises(ValueError, match="PREOPEN_CLOCK"):
        market.preopen(returns, opens, sectors)
    returns["j"]["2023-01-01"] = None, None
    with pytest.raises(ValueError, match="MISSING_DAILY"):
        market.preopen(returns, opens, sectors)


def test_cache_and_bundle_cannot_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(market, "OUTPUT", tmp_path)
    with pytest.raises(ValueError, match="PREPARE_ATTENTION_FIRST"):
        market.attention("jm")
    (tmp_path / (market.ATTENTION_PIN + ".json")).write_text(json.dumps({"jm": {}}))
    with pytest.raises(ValueError, match="ATTENTION_IDENTITY"):
        market.attention("jm")
    assert market.bundle_for("i", tmp_path / "bundle") != market.bundle_for("jm", tmp_path / "bundle")
    with pytest.raises(ValueError, match="PRODUCT"):
        market.bundle_for("not_in_scope", tmp_path / "bundle")
