from decimal import Decimal

from app.simulation_center.htdy_daily import _join, _side


def test_daily_match_requires_eligible_fills_and_exact_evidence():
    amount = Decimal('200000')
    day = dict(equity='200005', margin='100', positions=[['EB2701', 1, '123.0']],
               signals=[['10:00', 'EB2701', 'buy']], fills=[])
    row = dict(paper=_side(day, amount), qualified=True, issues=[])
    record = dict(native=day, previous='200000', run_id='a'*64)
    assert _join(row, day, record, amount)['status'] == 'INCOMPLETE'
    day['fills'].append(['10:03','EB2701','open',1,'123','3','5'])
    assert _join(row, day, record, amount)['status'] == 'MATCH'
    assert _join(dict(row, qualified=False), day, record, amount)['status'] == 'INCOMPLETE'
    changed = dict(day, positions=[['EB2701', -1, '123']])
    assert _join(row, changed, record, amount)['status'] == 'DIFFERENCE'
    changed = dict(day, signals=[['10:00','EB2701','sell']])
    assert _join(row, changed, record, amount)['status'] == 'DIFFERENCE'
    changed = dict(day, fills=day['fills'] * 2)
    assert len(_join(row, changed, record, amount)['fills']['paper_only']) == 1


def _diff(a, b, previous="200000", trace=None):
    return _join(dict(paper=_side(a, Decimal("200000")), qualified=True, issues=[]),
                 a, dict(native=b, previous=previous, run_id="b"*64), Decimal(previous), trace)


def _day():
    return dict(equity="200000", margin="0", positions=[], signals=[["10:00", "EB2701", "buy"]],
                fills=[["10:03", "EB2701", "open", 1, "20000", "3", "5"]])


def test_price_and_cost_attribution_and_prior_balance():
    a, b = _day(), _day()
    assert _diff(a, b)["analysis"] is None
    a["fills"][0][4:] = ["20002", "3.5", "7"]
    a["equity"] = "199987.50"
    b["equity"] = "199990"
    result = _diff(a, b, "199990")
    r = result["analysis"]
    assert r["pending"] is False
    assert [Decimal(r[k]) for k in ("carry", "price", "commission", "slippage", "residual")] == [
        10, -10, Decimal("-0.5"), -2, 0]
    assert sum(Decimal(r[k]) for k in ("carry", "price", "commission", "slippage", "residual")) == Decimal(result["delta"]["net"])
    a["fills"][0][3] = b["fills"][0][3] = -1
    assert _diff(a, b)["analysis"]["price"] == "10"
    a["fills"][0][0] = "10:04"
    r = _diff(a, b)["analysis"]
    assert r["price"] == "0" and r["pending"] and r["findings"][0]["at"] == "10:03"


def test_rejection_only_attributed_for_exact_scope_and_source():
    a, b = _day(), _day()
    a["fills"] = []
    b["triggers"] = [["10:03", "EB2701", "10:00", "SIGNAL_OPEN"]]
    trace = {("10:00", "EB"): dict(plans=[("REJECT", "ESTIMATED_MARGIN_LIMIT", "event")],
                                  source="event", contract="EB2701", direction="buy")}
    r = _diff(a, b, trace=trace)["analysis"]
    assert "40%" in r["findings"][0]["detail"] and r["findings"][0]["at"] == "10:00"
    for change in (dict(source="other"), dict(contract="EB2702"), dict(direction="sell"),
                   dict(plans=[("REJECT", "FREE_CASH", "event")] * 2)):
        changed = {key: {**item, **change} for key, item in trace.items()}
        assert _diff(a, b, trace=changed)["analysis"]["findings"][0]["title"] == "成交未配对"


def test_blocked_observation_and_unexplained_settlement():
    a, b = _day(), _day()
    a["signals"] = [["10:00", "eb", "blocked"]]
    a["margin"] = "1234.50"
    a["equity"] = "200032"
    r = _diff(a, b, trace={("10:00", "EB"): dict(status="BLOCKED:FORWARD_LATE_RECEIPT")})["analysis"]
    assert "超时" in r["findings"][0]["detail"]
    assert r["residual"] == "32" and r["pending"]
    assert any(x["title"] == "保证金不同" for x in r["findings"])
    a = _day()
    a["equity"] = "199990"
    r = _diff(a, b)["analysis"]
    assert r["residual"] == "-10" and r["pending"]
    r = _diff(_day(), dict(b, equity="199980"), "199980")["analysis"]
    assert r["carry"] == "20" and r["residual"] == "0" and len(r["findings"]) == 1


def test_unfilled_minute_must_match_the_opening_decision():
    from datetime import datetime
    from types import SimpleNamespace
    a, b = _day(), _day()
    a["fills"] = []
    end = "2026-12-21T02:03:00.000000+00:00"
    b["fills"][0][0] = end
    b["triggers"] = [[end, "EB2701", "10:00", "SIGNAL_OPEN"]]
    bar = SimpleNamespace(bar_end=datetime.fromisoformat(end), contract="EB2701",
                          volume=0, session_open=True, open=20000, limit_up=20000)
    evidence = dict(contract="EB2701", direction="buy", source="event", unfilled=("event", bar, 1))
    trace = {("10:00", "EB"): evidence}
    assert "成交量" in _diff(a, b, trace=trace)["analysis"]["findings"][0]["detail"]
    bar.volume = 10
    assert "涨停" in _diff(a, b, trace=trace)["analysis"]["findings"][0]["detail"]
    bar.contract = "EB2702"
    assert _diff(a, b, trace=trace)["analysis"]["findings"][0]["pending"]
