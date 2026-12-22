"""Post-review controls must remain separate from the original decision stream."""
from copy import deepcopy
from itertools import permutations
from types import SimpleNamespace

import pytest

from app.backtest_center.codec import digest, encode
from scripts.research import subing_dynamic_diagnosis as diagnosis
from scripts.research import subing_dynamic_replay as replay
from scripts.research import subing_dynamic_report as report
from scripts.research import subing_dynamic_signals as signals
from tests.unit.subing_original.test_course_signals import bar, signal
from tests.unit.subing_original.test_dynamic_signals import point


def market(*, structure=None, opening_high="100", later=None, same_clock=False):
    """Twenty prior physical crosses, an owned opening range and one long cross."""
    key = "JM2505"
    rows = [bar(i, phase="WARMUP" if i < 18 else "OWNED", dif="11" if i % 2 else "9", dea="10")
            for i in range(22)]
    rows[18]["high"] = opening_high
    for i in (19, 20):
        rows[i].update(close="101", high="102")
    rows[21].update(close="103", high="104", ema="101")
    cross = dict(rows[21], direction="LONG", frequency="15m", physical_contract=key, height="10")
    if later is not None:
        rows.append(bar(22, close="110", high="111", ema="102", volume="55", dif="11", dea="10"))
        rows[-1].update(later)
    upper = [bar(i, ema=str(61+i), close="99") for i in (14, 18, 21)]
    if same_clock:
        upper[1]["close"] = "75"
    series = {f: rows if f == "15m" else upper for f in ("15m", "30m", "60m", "1d")}
    item = dict(product="jm", physical_contract=key, frequencies={k: dict(bars=v) for k, v in series.items()},
                crossings={"15m": [cross], "30m": [], "60m": []})
    points = {f: {signals.AT(r["bar_end"]): point(r, in_box=True, box_low="90", box_high="120")
                  for r in bars} for f, bars in series.items()}
    points["15m"][signals.AT(cross["bar_end"])].update(structure or {})
    rank = [dict(contract=key, trading_day="2025-01-02"), dict(contract=key, trading_day="2025-01-03")]
    return {key: SimpleNamespace(contract=key, item=item, data=series)}, rank, {key: points}, None


def test_background_removes_only_veto_and_keeps_true_platform_in_selection():
    args = market(later={})
    original = deepcopy(args)
    baseline = signals.observations(*args, "daily")
    event, = diagnosis.background(*args)
    assert baseline[0]["reason"] == "RANGE"
    assert event["reason"] == "PASS" and event["action"] == "OPEN"
    assert event["structure"] == baseline[0]["structure"]
    assert event["structure"]["in_box"] and event["structure"]["box_high"] == "120"
    selected, = diagnosis.select([event], "background").values()
    assert selected["structure"] == event["structure"]
    assert args == original and signals.observations(*args, "daily") == baseline


@pytest.mark.parametrize("change,reason", [
    (dict(false_break=True, break_status="RETURNED"), "FAILED_BREAK"),
    (dict(break_status="OPPOSITE"), "FAILED_BREAK"),
    (dict(ready=False), "UNKNOWN_STRUCTURE"),
    (dict(stage="LATE"), "LATE_TREND"),
    (dict(space_long="16.99"), "SPACE"),
])
def test_background_preserves_other_vetoes(change, reason):
    event, = diagnosis.background(*market(structure=change))
    assert event["reason"] == reason and not diagnosis.select([event], "largest")
    if reason == "FAILED_BREAK":
        assert diagnosis.background(*market(structure=change, later={})) == [event]


def test_opening_range_same_clock_upper_and_rollover_boundaries():
    blocked, = diagnosis.background(*market(opening_high="110"))
    assert blocked["reason"] == "OPENING_BOX"
    seed, = diagnosis.background(*market(same_clock=True))
    assert seed["reason"] == "UPPER_EMA" and seed["action"] == "OBSERVE"
    resumed = diagnosis.background(*market(same_clock=True, later={}))
    assert resumed[0] == seed and resumed[1]["kind"] == "BREAK" and resumed[1]["reason"] == "PASS"
    assert all(p["known"] < resumed[1]["at"] for p in resumed[1]["prior"])
    for reset in (dict(trading_day="2025-01-03"), dict(dif="9")):
        assert diagnosis.background(*market(same_clock=True, later=reset)) == [seed]
    with pytest.raises(ValueError, match="RANK_PAIR"):
        diagnosis.background(*market(same_clock=True, later=dict(epoch=2)))
    physical, rank, points, _ = market()
    with pytest.raises(ValueError, match="FOCUS_TIME"):
        diagnosis.background(physical, rank, points, {"2025-01-02": dict(active=True, known_at=seed["at"])})


def test_real_prefix_recomputation_excludes_the_next_session_and_rejects_changed_decisions():
    physical, rank, _, _ = market()
    key = "JM2505"
    rank[1]["first_session_open"] = "2025-01-03T01:00:00+00:00"
    tomorrow = bar(96, trading_day=rank[1]["trading_day"], close="105", high="106", dif="11", dea="10")
    physical[key].data["15m"].append(tomorrow)
    samples = [dict(contract=key, through=rank[0]["trading_day"])]
    events = diagnosis.background(physical, rank, signals.structures(physical), None)
    cut, = diagnosis.prefixes(physical, {key: rank}, None, events, samples)
    assert cut == dict(samples[0], events=1, sha256=digest(events))
    tomorrow.update(close="1000", high="1001")
    assert diagnosis.prefixes(physical, {key: rank}, None, events, samples) == [cut]
    with pytest.raises(ValueError, match="CONTROL_PREFIX"):
        diagnosis.prefixes(physical, {key: rank}, None, [dict(events[0], action="CHANGED")], samples)


def candidates():
    return [dict(signal(freq), structure=dict(trend="LONG" if freq == "15m" else "MIXED"),
                 trading_day="2025-01-02", near="NEAR", action="OPEN", impulse=freq == "15m")
            for freq in ("15m", "30m", "60m")]


def test_a26_largest_only_among_simultaneous_passes_and_no_opposite_order():
    fast, medium, slow = candidates()
    for rows in permutations([fast, medium, slow]):
        for step in diagnosis.STEPS:
            selected, = diagnosis.select(rows, step).values()
            assert selected["frequency"] == ("15m" if step == "background" else "60m")
            assert not diagnosis.select([fast, dict(slow, side="SHORT")], step)
    denied = dict(slow, reason="FAR", action="SKIP")
    later = dict(slow, at=bar(1)["bar_end"], cross_at=bar(1)["bar_end"])
    for step in ("largest", "confirmed"):
        picked = diagnosis.select([fast, medium, denied, later], step)
        assert [s["frequency"] for s in picked.values()] == ["30m", "60m"]
        with pytest.raises(ValueError, match="MULTIPLE"):
            diagnosis.select([fast, dict(slow, contract="JM2509")], step)
        with pytest.raises(ValueError, match="MULTIPLE"):
            diagnosis.select([fast, fast], step)
    with pytest.raises(ValueError, match="CONTROL"):
        diagnosis.select([fast], "daily")


def anchor_pair(pins, events, ticks=1, window="development", product="jm", **changes):
    contract = product.upper() + "2505"
    baseline = [dict(e, contract=contract, action="OBSERVE", reason="RANGE") for e in candidates()]

    def cut(rows):
        return [dict(contract=contract, through="2025-01-02", events=len(rows), sha256=digest(rows))]

    base = dict(study=replay.STUDY, window=window, product=product, start="2025-01-02", end="2025-01-03",
                holding=replay.VERSION, filters=digest(baseline), prefixes=cut(baseline),
                modules=replay.pins(), protocol=replay.protocol(), factors={contract: "source"},
                rank="rank", files=[[contract, "price", "terms", "costs"]], risk_minutes={"count": 30},
                execution="native", engine="plus", preopen="labels")
    base["input_sha256"] = digest(base)
    anchor = replay.snapshot(base, "daily", ticks, {})
    control = dict(base, modules=dict(base["modules"], **pins), post_review=diagnosis.proposal(),
                   filters=digest(events), prefixes=cut(events),
                   reference_input=base["input_sha256"])
    del control["input_sha256"]
    control.update(changes)
    control["input_sha256"] = digest(control)
    return anchor, control


def test_six_snapshots_bind_to_paired_daily_without_overwriting_the_baseline():
    from scripts.research.subing_dynamic_confirmed import VERSION

    pins, events, shared = diagnosis.sources(), candidates(), {}
    identities = set()
    assert diagnosis.ROOT == replay.OUTPUT / "diagnosis"
    assert diagnosis.SCOPE == (("development", "jm"), ("holdout", "jm"), ("universe", "sa"))
    assert diagnosis.STEPS == ("background", "largest", "confirmed")
    assert not set(diagnosis.STEPS).intersection(signals.STAGES)
    for ticks in (1, 2):
        anchor, frozen = anchor_pair(pins, events, ticks)
        before = deepcopy((anchor, frozen, events))
        for step in diagnosis.STEPS:
            snap, picked = diagnosis.snapshot(frozen, events, step, ticks)
            report.validate_control(snap, anchor, pins, events, shared)
            assert snap["holding"] == (VERSION if step == "confirmed" else replay.VERSION)
            assert snap["decision_policy"] == replay.STUDY + "_diagnosis_" + step
            assert snap["reference_input"] == anchor["input_sha256"] != snap["input_sha256"]
            assert snap["money_policy"] == anchor["money_policy"]
            assert snap["selected"] == digest(list(picked.values()))
            assert (anchor, frozen, events) == before
            identities.add(digest(snap))
    assert len(identities) == 6


@pytest.mark.parametrize("change", [
    dict(rank="other"), dict(factors={}), dict(files=[]), dict(engine="other"),
    dict(risk_minutes={"count": 29}), dict(execution="other"), dict(holding="other"),
    dict(modules={}), dict(reference_input="other"), dict(preopen="other"),
])
def test_rehashing_control_with_unrelated_inputs_is_not_a_valid_pair(change):
    pins, events = diagnosis.sources(), candidates()
    anchor, frozen = anchor_pair(pins, events, **change)
    snap, _ = diagnosis.snapshot(frozen, events, "background", 1)
    with pytest.raises(ValueError, match="CONTROL"):
        report.validate_control(snap, anchor, pins, events, {})


@pytest.mark.parametrize("drift", ["events", "prefix", "ticks", "assignment", "base", "control"])
def test_controls_cannot_drift_across_cost_or_stage(drift):
    pins, events, shared = diagnosis.sources(), candidates(), {}
    anchor, frozen = anchor_pair(pins, events)
    first, _ = diagnosis.snapshot(frozen, events, "background", 1)
    report.validate_control(first, anchor, pins, events, shared)
    if drift == "events":
        events[0]["source"] = "unrelated"
    anchor, frozen = anchor_pair(pins, events, 2)
    if drift == "prefix":
        frozen["prefixes"][0]["events"] = 12
        del frozen["input_sha256"]
        frozen["input_sha256"] = digest(frozen)
    snap, _ = diagnosis.snapshot(frozen, events, "confirmed", 2)
    if drift == "ticks":
        snap["money_policy"]["slippage_ticks"] = 1
    if drift == "assignment":
        snap["selected"] = first["selected"]
    if drift == "base":
        anchor["rank"] = "replaced"
    if drift == "control":
        snap["control"] = "largest"
    with pytest.raises(ValueError, match="CONTROL"):
        report.validate_control(snap, anchor, pins, events, shared)


@pytest.mark.parametrize("drift", ["missing", "date", "contract", "count", "hash", "source"])
def test_same_control_cuts_recompute_from_their_own_physical_prefix(drift):
    first = candidates()
    other = dict(first[0], contract="JM2509")
    later = dict(first[-1], trading_day="2025-01-03")
    rows = [*first, other, later]
    cuts = [dict(contract="JM2505", through="2025-01-02", events=len(first), sha256=digest(first)),
            dict(contract="JM2509", through="2025-01-02", events=1, sha256=digest([other]))]
    # Both strategies share the physical dates, not their decisions or event digests.
    anchor = [dict(c, events=1, sha256=digest([dict(reason="RANGE")])) for c in cuts]
    report.validate_cuts(cuts, rows, anchor)
    if drift == "missing":
        cuts.pop()
    if drift == "date":
        cuts[0].update(through="2025-01-03", events=len(first)+1, sha256=digest([*first, later]))
    if drift == "contract":
        cuts[1] = cuts[0].copy()
    if drift == "count":
        cuts[0]["events"] += 1
    if drift == "hash":
        cuts[0]["sha256"] = digest(rows)
    if drift == "source":
        rows[0]["source"] = "revised"
    with pytest.raises(ValueError, match="CONTROL"):
        report.validate_cuts(cuts, rows, anchor)


def store_controls(root, window, product, pins, *, omit=None):
    """Tiny local reader fixture, with no native execution or PnL claims."""
    folder = root / "diagnosis" / window / product
    folder.mkdir(parents=True)
    primary = root / window / product
    primary.mkdir(parents=True)
    runs, accounts = [], []
    events = [dict(e, contract=product.upper() + "2505") for e in candidates()]
    for ticks in (1, 2):
        anchor, frozen = anchor_pair(pins, events, ticks, window, product)
        aid = digest(anchor)
        (primary / (aid + ".json")).write_text(encode(dict(snapshot=anchor)))
        accounts.append(dict(window=window, product=product, variant="daily", ticks=ticks,
                             net="0", run_id=aid, input_sha256=anchor["input_sha256"]))
        for step in diagnosis.STEPS:
            if (step, ticks) == omit:
                continue
            snap, selected = diagnosis.snapshot(frozen, events, step, ticks)
            uid = digest(snap)
            applications = [dict(e, status="RISK_REJECTED") for e in selected.values()]
            result = dict(report=dict(filters=events, applications=applications, attempts=[],
                                      native_fills=[], management=[]))
            run = dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result))
            stats = dict(run_id=uid, result_sha256=digest(result), audit_pins=replay.audit_pins(), rounds=[])
            (folder / (uid + ".json")).write_text(encode(run))
            (folder / (uid + "-" + digest(stats) + ".audit")).write_text(encode(stats))
            runs.append(dict(run_id=uid, result_sha256=digest(result), audit_sha256=digest(stats)))
    proof = dict(window=window, product=product, pins=pins, post_review=diagnosis.proposal(),
                 audit=replay.audit_pins(), runs=runs)
    (folder / ("verified-" + digest(proof) + ".json")).write_text(encode(proof))
    return accounts


@pytest.mark.parametrize("omit", [None, ("largest", 2)])
def test_after_review_read_only_distinct_cohorts_and_requires_all_pairs(tmp_path, monkeypatch, omit):
    root = tmp_path.resolve()
    monkeypatch.setattr(report, "OUT", root)
    monkeypatch.setattr(diagnosis, "ROOT", root / "diagnosis")
    monkeypatch.setattr(report.behavior.human, "answers", lambda: [])
    pins = diagnosis.sources()
    accounts = [r for w, p in diagnosis.SCOPE for r in store_controls(root, w, p, pins, omit=omit)]
    before = deepcopy(accounts)

    def files():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}

    original = files()
    if omit:
        with pytest.raises(ValueError, match="INCOMPLETE_DIAGNOSIS"):
            report.after_review(accounts)
    else:
        result = report.after_review(accounts)
        assert len(result["accounts"]) == 18 and set(result["human"]) == set(diagnosis.STEPS)
        assert all("chains" not in r and r["proof"].startswith("diagnosis/") for r in result["accounts"])
        assert not {a["run_id"] for a in accounts} & {r["run_id"] for r in result["accounts"]}
    assert accounts == before and files() == original
