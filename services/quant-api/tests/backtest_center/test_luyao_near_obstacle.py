from app.backtest_center.luyao_near_obstacle import local_obstacle


def test_obstacle_requires_confirmation_and_survives_later_closes():
    bars = [dict(h=str(h), l=str(30-h), c="15") for h in [16,17,20,17,16,18,16,17,25]]
    assert local_obstacle(dict(bars=bars,current="15"), "LONG") == 18
    assert local_obstacle(dict(bars=bars,current="15"), "SHORT") == 12
    bars[-1]["c"] = "19"
    assert local_obstacle(dict(bars=bars,current="19"), "LONG") == 20
    assert local_obstacle(dict(bars=bars[-4:],current="15"), "LONG") is None
