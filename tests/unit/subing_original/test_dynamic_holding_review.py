"""Synthetic round receipts and time prefixes, independent of any real blind chart."""
from datetime import datetime, timedelta
import gzip
from hashlib import sha256
import json

import pytest

from app.backtest_center.codec import digest, encode
from scripts.research import subing_dynamic_holding_review as review

DAY = "2026-04-20"
BASE = datetime.fromisoformat("2026-04-20T09:30:00+08:00")


def stamp(minutes, seconds=0):
    return (BASE + timedelta(minutes=minutes, seconds=seconds)).isoformat()


def physical(product="jm"):
    def bar(i, prior):
        price = "999991" if i > 30 else ("777771" if prior and i == 30 else "101")
        return dict(bar_end=stamp(i), confirmed_at=stamp(i, 1), trading_day=DAY, phase="OWNED", source="basis",
                    completed=True, quality="VERIFIED", factor_ready=True, epoch=1, open="100", high="102",
                    low="98", close=price, volume="1000", ema="100.12", dif=0.1, dea=-0.1)

    series = {freq: dict(owned_status="VERIFIED", bars=[bar(i, freq != "30m") for i in range(-1800, 61, 30)])
              for freq in ("30m", "60m", "1d")}
    return dict(product=product, physical_contract=product.upper() + "2609", frequencies=series)


def record(product="jm", pin="pin"):
    key = product.upper() + "2609"
    qty, side = (1, "LONG") if product == "jm" else (2, "SHORT")
    event = dict(contract=key, frequency="30m", side=side, at=stamp(0), kind="CROSS", source="basis",
                 cross_at=stamp(0), trading_day=DAY, near="NEAR", action="OPEN", reason="PASS")
    app = dict(event, origin=stamp(0))
    fill = dict(contract=key, direction=side, position_effect="OPEN", role="OPEN", price="101.5",
                trading_day=DAY, quantity=qty, positions_before={}, positions_after={key: qty if side == "LONG" else -qty},
                native_fill_at=stamp(2), modeled_fill_at=stamp(1), native_order_at=stamp(1),
                native_order_id="entry_order", native_trade_id="entry_receipt", signal_bar_end=stamp(0),
                signal_available_at=stamp(0, 2), signal_id="entry", origin=stamp(0))
    child = dict(direction=side, quantity=4, filled=qty, position_effect="OPEN", native_order_at=stamp(1),
                 native_order_id="entry_order", candidate_bar_end=stamp(2))
    attempt = dict(contract=key, decision="owner", signal_id="entry", role="OPEN", origin=stamp(0),
                   signal_bar_end=stamp(0), orders=[child])
    point = dict(at=stamp(30), contract=key, frequency="30m", side=side, quantity=qty, status="CLEAR",
                 reasons=["PRIVATE_REASON"], handover=None)
    report = dict(filters=[event], applications=[dict(app, status="QUEUED")], native_fills=[fill],
                  attempts=[attempt], management=[point, dict(point, at=stamp(60), reasons=["LATER"])])
    snap = dict(study=review.behavior.STUDY, product=product, window="forward", variant="daily", ticks=1,
                start=review.forward.START, end=review.forward.END, rank="rank", factors={key: pin},
                filters=digest([event]), selected=digest([app]))
    result = dict(report=report)
    return dict(snapshot=snap, run_id=digest(snap), result=result, result_sha256=digest(result))


@pytest.fixture
def inputs(monkeypatch, tmp_path):
    root = tmp_path.resolve()
    monkeypatch.setattr(review, "ROOT", root)
    monkeypatch.setattr(review, "HOLDING", root / "holding")
    monkeypatch.setattr(review.forward, "OUTPUT", root)
    monkeypatch.setattr(review.behavior.human, "answers", lambda: pytest.fail("unexpected answer lookup"))
    (root / "segments").mkdir()
    manifests, records = {}, {}
    for product in ("jm", "sa"):
        raw = encode(physical(product)).encode()
        pin = sha256(raw).hexdigest()
        (root / "segments" / (pin + ".gz")).write_bytes(gzip.compress(raw))
        records[product] = record(product, pin)
        manifests[product] = dict(rank="rank", pins=records[product]["snapshot"]["factors"])
    monkeypatch.setattr(review.forward, "manifests", lambda _: manifests)
    monkeypatch.setattr(review.forward, "FACTORS_PIN", digest(manifests))
    return records


def test_seal_before_render_and_receipts_only(inputs, monkeypatch):
    original = review._page
    private = review.HOLDING / "sealed/predictions.json"

    def render(cards, pin):
        assert digest(json.loads(private.read_bytes())) == pin
        assert [c["quantity"] for c in cards] == [1, 2]
        assert all(c["at"] == stamp(30) and len(c["candles"]) == 60 for c in cards)
        return original(cards, pin)

    monkeypatch.setattr(review, "_page", render)
    result = review.prepare(inputs)
    assert result["questions"] == result["unanswered"] == 2 and result["independent_score"] is None
    page = review.ROOT / result["page"]
    assert list(page.parent.iterdir()) == [page] and result["page_sha256"] == sha256(page.read_bytes()).hexdigest()
    html = page.read_text()
    assert html.count("<svg") == 2 and "多仓 1 手" in html and "空仓 2 手" in html
    assert "主管 30m" in html and result["commitment"] in html and "101.5" in html
    assert all(term not in html for term in ("999991", "777771", "PRIVATE_REASON", "LATER", "entry_receipt",
                                              "04-20 10:30", " selected", "sealed/", "predictions.json"))
    report = inputs["jm"]["result"]["report"]
    report["management"][-1].update(reasons=["NEW_OUTCOME"], status="HOLD")
    report["native_fills"].append(dict(native_fill_at=stamp(32), position_effect="CLOSE_TODAY"))
    inputs["jm"]["result_sha256"] = digest(inputs["jm"]["result"])
    assert review.prepare(inputs) == result
    report["management"][0]["status"] = "HOLD"
    inputs["jm"]["result_sha256"] = digest(inputs["jm"]["result"])
    with pytest.raises(ValueError, match="PIN_DRIFT"):
        review.prepare(inputs)


def test_first_flat_fill_no_replacement_if_interrupted(inputs):
    run = inputs["jm"]
    report = run["result"]["report"]
    fill, = report["native_fills"]
    report["native_fills"] = [
        dict(fill, native_fill_at=stamp(-90), trading_day="2026-04-17"),
        dict(fill, native_fill_at=stamp(-60), positions_before={fill["contract"]: 1}),
        dict(fill, native_fill_at=stamp(-20), position_effect="CLOSE"), fill,
        dict(fill, native_fill_at=stamp(5), position_effect="CLOSE"), dict(fill, native_fill_at=stamp(10))]
    run["result_sha256"] = digest(run["result"])
    result = review.prepare(inputs)
    assert result["missing_slots"] == ["H01"] and result["questions"] == 1
    assert "JM2609" not in (review.ROOT / result["page"]).read_text()


def test_same_clock_add_is_private_and_does_not_raise_visible_quantity(inputs):
    run = inputs["sa"]
    report = run["result"]["report"]
    report["management"][0].update(status="HOLD", reasons=[])
    report["attempts"].append(dict(contract="SA2609", role="OPEN", add_to="owner", signal_bar_end=stamp(30),
                                   orders=[dict(native_order_id="next_order", filled=2)]))
    run["result_sha256"] = digest(run["result"])
    result = review.prepare(inputs)
    sealed = json.loads((review.HOLDING / "sealed/predictions.json").read_bytes())
    assert sealed["predictions"][1]["action"] == "ADD" and "next_order" not in str(sealed)
    html = (review.ROOT / result["page"]).read_text()
    assert "空仓 2 手" in html and "空仓 4 手" not in html and "next_order" not in html


@pytest.mark.parametrize("field,value", [("quantity", 4), ("frequency", "60m"), ("side", "SHORT"),
                                         ("contract", "JM2701"), ("at", stamp(60))])
def test_rejects_unreceipted_or_ambiguous_state(field, value):
    run = record()
    apps = review.behavior._index(run, "forward", "jm")[2]
    report = run["result"]["report"]
    report["management"][0][field] = value
    with pytest.raises(ValueError, match="MANAGEMENT"):
        review._first(report, apps)


@pytest.mark.parametrize("period,index,change", [
    ("30m", -2, dict(confirmed_at=stamp(30, 3))), ("30m", -2, dict(completed=False)),
    ("30m", -3, dict(source="other")), ("30m", -3, dict(epoch=2)), ("60m", -3, dict(confirmed_at=stamp(30))),
    ("1d", -3, dict(quality="UNKNOWN"))])
def test_strict_prefix_and_entry_source(period, index, change):
    run = record()
    apps = review.behavior._index(run, "forward", "jm")[2]
    fill, app, _, point = review._first(run["result"]["report"], apps)
    packet = physical()
    packet["frequencies"][period]["bars"][index].update(change)
    with pytest.raises(ValueError):
        review._card("H01", packet, fill, app, point)


def test_drifted_market_or_result_never_published(inputs):
    inputs["jm"]["result_sha256"] = "other"
    with pytest.raises(ValueError, match="RUN"):
        review.prepare(inputs)
    inputs["jm"]["result_sha256"] = digest(inputs["jm"]["result"])
    for path in (review.forward.OUTPUT / "segments").iterdir():
        path.write_bytes(gzip.compress(b"changed"))
    with pytest.raises(ValueError, match="PHYSICAL_PIN"):
        review.prepare(inputs)
    assert not review.HOLDING.exists()


def test_intraminute_first_check_never_substitutes_a_later_close():
    run = record()
    apps = review.behavior._index(run, "forward", "jm")[2]
    fill, app, _, point = review._first(run["result"]["report"], apps)
    assert review._card("H01", physical(), fill, app, dict(point, at=stamp(320))) is None


def test_no_flat_opening_keeps_the_slot_missing(inputs):
    run = inputs["sa"]
    fill, = run["result"]["report"]["native_fills"]
    fill["trading_day"] = "2026-04-17"
    run["result_sha256"] = digest(run["result"])
    result = review.prepare(inputs)
    assert result["questions"] == 1 and result["missing_slots"] == ["H02"]
    assert "SA2609" not in (review.ROOT / result["page"]).read_text()
