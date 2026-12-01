from guiyi_quant.newow.historical_path import build_historical_path


def trade(b, s, bp=100, sp=120, force=False):
    return dict(buyDate=b, sellDate=s, buyPrice=bp, sellPrice=sp, forceClose=force)


def test_forceclose_has_no_sell_and_duration_survives_missing_future_proof():
    days = [f"2026-01-{i:02}" for i in range(1, 31)]
    trades = [
        trade(days[0], days[5]),
        trade(days[6], days[11]),
        trade(days[19], days[-1], force=True),
    ]
    result = build_historical_path(
        trades=trades,
        kline_dates=days,
        daily_dates=days,
        period="1d",
        today=days[-1],
        current="110",
        target="120",
        cost="100",
        weekly_signals=[],
    )
    assert result["status"] == "ready"
    assert len(result["buys"]) == 2 and len(result["sells"]) == 1
    eta = result["eta"]
    assert eta["base"] == 5 and eta["remain"] == 2.5 and eta["elapsed"] == 10
    assert eta["overdue"] and eta["date"] is None and eta["date_status"] == "unavailable"


def test_insufficient_samples_are_explicit():
    r = build_historical_path(
        trades=[],
        kline_dates=[],
        daily_dates=[],
        period="1d",
        today="2026-01-30",
        current="110",
        target="120",
        cost="100",
        weekly_signals=[],
    )
    assert r["status"] == "unavailable" and r["reason"] == "TRADE_SAMPLES_MISSING"


def test_recent_window_keeps_whole_trade_and_flat_week_background():
    days = [f"2026-01-{i:02}" for i in range(1, 31)]
    r = build_historical_path(
        trades=[trade(days[0], days[11]), trade(days[19], days[24])],
        kline_dates=days,
        daily_dates=days,
        period="1d",
        today=days[-1],
        current="110",
        target="120",
        cost="100",
        weekly_signals=[
            dict(date=days[10], type="buy"),
            dict(date=days[20], type="sell"),
        ],
    )
    assert r["buys"][0]["date"] == days[0]
    assert r["background"][0]["state"] == "flat"
    assert [x["state"] for x in r["background"]] == ["flat", "hold", "flat"]


def test_weekly_eta_uses_calendar_weeks_not_daily_index():
    r = build_historical_path(
        trades=[
            trade("2026-01-01", "2026-01-08"),
            trade("2026-01-09", "2026-01-16"),
            trade("2026-01-17", "2026-01-30", force=True),
        ],
        kline_dates=["2026-01-01", "2026-01-30"],
        daily_dates=[],
        period="1w",
        today="2026-01-30",
        current="110",
        target="120",
        cost="100",
        weekly_signals=[],
    )
    assert r["eta"]["base"] == 1 and r["eta"]["remain"] == 0.5
    assert r["eta"]["date"] is None and r["eta"]["date_reason"] == "CALENDAR_PROOF_UNAVAILABLE"


def test_explicit_path_strategy_query_is_bounded_and_cache_distinct():
    import pytest
    from app.market_data.newow.product_service import ProductServiceQuery

    for strategy in [
        "trend",
        "oscillation",
        "main_rise",
        "fusion",
        "osc-test",
        "osc-test2",
        "osc-test3",
        "osc-test4",
        "osc-test5",
    ]:
        assert (
            ProductServiceQuery(
                "rb",
                "trend",
                "1d",
                section="explanation",
                decision_v2=True,
                path_strategy=strategy,
            ).path_strategy
            == strategy
        )
    with pytest.raises(ValueError):
        ProductServiceQuery("rb", "trend", "1d", path_strategy="fusion")
    with pytest.raises(ValueError):
        ProductServiceQuery(
            "rb",
            "trend",
            "1d",
            section="explanation",
            decision_v2=True,
            path_strategy="private",
        )


def test_adapter_experiment_uses_its_projection_and_shanghai_trade_dates(monkeypatch):
    from types import SimpleNamespace as S
    from tests.newow.test_caution_v3402 import bars
    from guiyi_quant.newow.product_contracts import FeatureRuntimeStatus
    from app.market_data.newow.historical_path import project_historical_path
    import guiyi_quant.newow.oscillation_experiments as experiments
    import app.market_data.newow.historical_path as adapter

    source = bars([100] * 30)
    frames = tuple(
        S(
            bar=S(bar=b, calculation_segment_id="calc"),
            availability=S(status=FeatureRuntimeStatus.READY),
            actions=(),
        )
        for b in source
    )
    replay = S(frames=frames, identity=S(strategy=S(value="oscillation")))
    captured = {}

    def projected(values, kind):
        captured["kind"] = kind.value
        return {
            "trades": [
                dict(
                    entry_bar_end="2026-01-01T17:00:00+00:00",
                    exit_bar_end="2026-01-03T17:00:00+00:00",
                    entry_reference_price="100",
                    exit_reference_price="120",
                    force_close=False,
                )
            ]
        }

    def build(**kw):
        captured.update(kw)
        return dict(background=[])

    monkeypatch.setattr(experiments, "run_experiment_reference", projected)
    monkeypatch.setattr(adapter, "build_historical_path", build)
    p = dict(raw="110")
    prices = dict(
        current_price=p,
        status_card=dict(target=dict(raw="120"), absorb=dict(raw="100")),
    )
    project_historical_path(
        replay=replay,
        daily=None,
        weekly=None,
        cutoff=source[-1].bar_end,
        prices=prices,
        frequency="1d",
        strategy="osc-test4",
    )
    assert captured["kind"] == "osc-test4"
    assert captured["trades"][0]["buyDate"].startswith("2026-01-02T01:00:00")
    assert captured["trades"][0]["sellDate"].startswith("2026-01-04T01:00:00")


def test_fusion_adapter_uses_eligible_osc_then_trend_actions(monkeypatch):
    from types import SimpleNamespace as S
    from tests.newow.test_caution_v3402 import bars
    from guiyi_quant.newow.product_contracts import (
        FeatureRuntimeStatus,
        TradeEligibility,
    )
    from app.market_data.newow.historical_path import project_historical_path
    import app.market_data.newow.historical_path as adapter

    source = bars([100] * 30)
    captured = {}

    def replay(strategy, eligibility):
        def action(b):
            return S(
                kind=S(value="BUILD"),
                bar_end=b.bar_end,
                reference_price=b.low,
                trade_eligibility=eligibility,
            )

        frames = tuple(
            S(
                bar=S(bar=b, calculation_segment_id="calc"),
                availability=S(status=FeatureRuntimeStatus.READY),
                actions=(action(b),) if i == 20 else (),
            )
            for i, b in enumerate(source)
        )
        return S(frames=frames, identity=S(strategy=S(value=strategy)))

    def compute(segments, strategy, **kwargs):
        captured["actions"] = segments[0].actions
        captured["strategy"] = strategy
        return {"ordinary": {"trades": []}}

    monkeypatch.setattr(adapter, "compute_page_performance", compute)
    p = dict(raw="110")
    prices = dict(
        current_price=p,
        status_card=dict(target=dict(raw="120"), absorb=dict(raw="100")),
    )
    project_historical_path(
        replay=replay("trend", TradeEligibility.INITIAL_CLEAR_NO_ENTRY),
        fusion_peer=replay("oscillation", TradeEligibility.INITIAL_CLEAR_NO_ENTRY),
        daily=None,
        weekly=None,
        cutoff=source[-1].bar_end,
        prices=prices,
        frequency="1d",
        strategy="fusion",
    )
    assert captured["strategy"] == "fusion" and len(captured["actions"]) == 1


def test_test5_path_reuses_current_oscillation_events_instead_of_legacy_hhv(monkeypatch):
    from dataclasses import replace
    from newow.test_trueup import witness
    from newow.test_experiments import make_bar
    from guiyi_quant.newow.product_adapters import build_product_identity, replay_strategy
    from app.market_data.newow.historical_path import project_historical_path
    import app.market_data.newow.historical_path as adapter

    bars = tuple(replace(make_bar(i), bar=replace(make_bar(i).bar,
        open=b.open, high=b.high, low=b.low, close=b.close))
        for i, b in enumerate(witness()))
    replay = replay_strategy(build_product_identity("rb", "oscillation", "1d"), bars)
    captured = []
    def capture(**kwargs):
        captured.append(kwargs["trades"])
        return dict(background=[])
    monkeypatch.setattr(adapter, "build_historical_path", capture)
    price = dict(current_price=dict(raw="119"),
                 status_card=dict(target=dict(raw="121"), absorb=dict(raw="100")))
    for strategy in ("oscillation", "osc-test5"):
        project_historical_path(replay=replay, daily=None, weekly=None,
            cutoff=bars[-1].bar.bar_end, prices=price, frequency="1d", strategy=strategy)
    assert captured[0] == captured[1]
    assert len(captured[0]) == 1
    assert captured[0][0]["sellPrice"] == "121"
    assert captured[0][0]["sellDate"].startswith("2026-01-13")
    assert captured[0][0]["forceClose"] is False


def test_explicit_open_reference_preserves_holding_buys_and_closed_only_eta():
    days = [f"2026-01-{i:02}" for i in range(1, 31)]
    result = build_historical_path(
        trades=[trade(days[0], days[5]), trade(days[6], days[11])],
        open_reference=dict(buyDate=days[19], buyPrice="100", markDate=days[-1], markPrice="110"),
        unified_trueup=True,
        kline_dates=days, daily_dates=days, period="1d", today=days[-1],
        current="110", target="120", cost="100", weekly_signals=[],
    )
    assert result["version"] == "guiyi_futures_historical_path_v1"
    assert result["reference_policy"] == "unified_trueup"
    assert result["status"] == "ready" and result["holding"] is True
    assert result["buys"][-1] == dict(date=days[19], price="100")
    # The visible closed trade and the OPEN entry already meet the window minimum.
    assert [b["date"] for b in result["buys"]] == [days[6], days[19]]
    assert [s["date"] for s in result["sells"]] == [days[11]]
    assert result["eta"]["status"] == "ready"
    assert result["eta"]["samples"] == 2
    assert result["eta"]["base"] == 5
    assert result["eta"]["elapsed"] == 10
    assert result["eta"]["remain"] == 2.5
    assert result["eta"]["from_price"] == "100"


def test_test5_adapter_forwards_current_open_reference_without_fabricated_clear(monkeypatch):
    from newow.test_experiments import make_bar
    from guiyi_quant.newow.product_adapters import build_product_identity, replay_strategy
    from app.market_data.newow.historical_path import project_historical_path
    import app.market_data.newow.historical_path as adapter

    bars = tuple(make_bar(i) for i in range(14))
    replay = replay_strategy(build_product_identity("rb", "oscillation", "1d"), bars)
    captured = {}
    def capture(**kwargs):
        captured.update(kwargs)
        return dict(background=[])
    monkeypatch.setattr(adapter, "build_historical_path", capture)
    project_historical_path(replay=replay, daily=None, weekly=None,
        cutoff=bars[-1].bar.bar_end, prices=dict(current_price=dict(raw="100"),
            status_card=dict(target=dict(raw="110"), absorb=dict(raw="90"))),
        frequency="1d", strategy="osc-test5")
    assert len(captured["trades"]) == 2
    assert not any(t["forceClose"] for t in captured["trades"])
    assert captured["open_reference"]["buyDate"].startswith("2026-01-14")
    assert captured["open_reference"]["buyPrice"] == "90"


def test_one_closed_plus_open_is_ready_holding_with_eta_samples_missing():
    days = [f"2026-01-{i:02}" for i in range(1, 21)]
    result = build_historical_path(
        trades=[trade(days[0], days[5])],
        open_reference=dict(buyDate=days[9], buyPrice="100", markDate=days[-1], markPrice="110"),
        unified_trueup=True,
        kline_dates=days, daily_dates=days, period="1d", today=days[-1],
        current="110", target="120", cost="100", weekly_signals=[],
    )
    assert result["status"] == "ready" and result["holding"] is True
    assert result["buys"] == [dict(date=days[0], price="100"), dict(date=days[9], price="100")]
    assert result["sells"] == [dict(date=days[5], price="120")]
    assert result["eta"] == dict(status="unavailable", reason="SAMPLES_MISSING")


def test_public_eta_oracle_matches_duration_and_explicitly_diverges_on_missing_prefix():
    import json
    from pathlib import Path

    fixture = json.loads((Path(__file__).parent / "fixtures/path-public-3449.json").read_text())
    assert fixture["source"]["sha256"] == "685a44629ad938bcc427fbc790e4fa57b5ee7a9a6d0b327a15795c12590430bb"
    normal, missing, flat = fixture["cases"]
    result = build_historical_path(**normal["input"])
    for key in ("samples", "base", "elapsed", "remain", "overdue", "ratio"):
        assert result["eta"][key] == normal["public"]["eta"][key]
    result = build_historical_path(**missing["input"])
    assert result["eta"]["reason"] == "CALENDAR_PREFIX_MISSING"
    assert missing["public"]["eta"]["base"] == 1  # Deliberate futures boundary divergence.
    result = build_historical_path(**flat["input"])
    assert result["eta"]["reason"] == "SAMPLES_MISSING"
    assert result["holding"] is False


def test_night_session_uses_verified_trading_days_for_elapsed_not_wall_dates():
    days=['2026-01-16','2026-01-19','2026-01-20','2026-01-21','2026-01-22','2026-01-23','2026-01-26']
    trades=[trade('2026-01-16','2026-01-20'),trade('2026-01-21','2026-01-22'),trade('2026-01-23','2026-01-26',force=True)]
    trades[0].update(buyTradingDay='2026-01-19',sellTradingDay='2026-01-20')
    trades[-1].update(buyTradingDay='2026-01-26')
    r=build_historical_path(trades=trades,kline_dates=days,daily_dates=days,period='60m',today='2026-01-23',trading_day='2026-01-26',current='110',target='120',cost='100',weekly_signals=[])
    assert r['eta']['elapsed']==0 and r['eta']['base']==1


def test_night_snapshot_without_completed_daily_bar_keeps_duration_but_not_fake_elapsed():
    days=['2026-01-12','2026-01-13','2026-01-14','2026-01-15','2026-01-16']
    trades=[trade(days[0],days[1]),trade(days[2],days[3]),trade(days[4],days[4],force=True)]
    r=build_historical_path(trades=trades,kline_dates=days,daily_dates=days,period='60m',today='2026-01-16',trading_day='2026-01-19',current='110',target='120',cost='100',weekly_signals=[])
    assert r['eta']['base']==1 and r['eta']['remain']==.5
    assert r['eta']['elapsed'] is None and r['eta']['overdue'] is None
    assert r['eta']['elapsed_reason']=='CALENDAR_ELAPSED_UNAVAILABLE'


def test_path_uses_open_and_the_replays_reference_price_policy(monkeypatch):
    from datetime import date
    from types import SimpleNamespace as S

    from app.market_data.newow import historical_path
    from guiyi_quant.newow.product_contracts import FeatureRuntimeStatus
    from guiyi_quant.newow.reference_pricing import GAP_FILL_PRICE_POLICY
    from tests.newow.test_caution_v3402 import bars

    source = bars([100] * 30)
    frames = tuple(S(bar=S(bar=b, calculation_segment_id="calc"),
        availability=S(status=FeatureRuntimeStatus.READY), actions=()) for b in source)
    policy = {}

    def project(segments, strategy, **kwargs):
        assert strategy == "trend"
        assert [bar.open for bar in segments[0].bars] == [bar.open for bar in source]
        policy.update(kwargs)
        return {"ordinary": {"trades": []}}

    monkeypatch.setattr(historical_path, "compute_page_performance", project)
    replay = S(frames=frames, identity=S(strategy=S(value="trend"), formula_versions=(GAP_FILL_PRICE_POLICY,)))
    path = historical_path.project_historical_path(replay=replay, daily=replay, weekly=None,
        cutoff=source[-1].bar_end, prices={"current_price": {"raw": "110"},
            "status_card": {"target": {"raw": "120"}, "absorb": {"raw": "100"}}},
        frequency="1d", snapshot_trading_day=date(2026, 1, 30))
    assert policy["gap_fill"] is True
    assert path["source"]["reference_price_policy"] == GAP_FILL_PRICE_POLICY


def test_recent_path_counts_open_entry_before_falling_back_to_last_eight_trades():
    from datetime import date, timedelta

    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(45)]
    trades = [trade(days[2], days[8]), trade(days[14], days[20]), trade(days[29], days[35])]
    path = build_historical_path(
        trades=trades, open_reference={"buyDate": days[40], "buyPrice": 103},
        kline_dates=days, daily_dates=days, period="1d", today=days[-1],
        current=110, target=120, cost=100, weekly_signals=[], unified_trueup=True,
    )
    assert [point["date"] for point in path["buys"]] == [days[29], days[40]]
    assert [point["date"] for point in path["sells"]] == [days[35]]
    assert path["eta"]["samples"] == 3  # ETA still uses the complete history.
