from datetime import datetime, timedelta
from decimal import Decimal as D

from guiyi_quant import subing_original_risk29 as rules
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_intraday29 as intraday
from scripts.research import subing_original_risk29 as study
from scripts.research import subing_original_holding29 as holding


def _at(clock):
    return datetime.fromisoformat(f"2026-01-22T{clock}:00+08:00")


def test_p14_current_manager_and_one_completed_1450_mark():
    basis = dict(final_session_open=_at("13:30"), day_close=_at("15:00"), remaining_gross=D("-1"))
    assert rules.tail_reason("15m", observed_at=_at("14:50"), **basis) == rules.TAIL_REASON
    assert rules.tail_reason("30m", observed_at=_at("14:50"), **basis) == rules.TAIL_REASON
    assert rules.tail_reason("60m", observed_at=_at("14:50"), **basis) is None
    assert rules.tail_reason("5m", observed_at=_at("14:50"), **basis) is None
    assert rules.tail_reason("30m", observed_at=_at("14:55"), **basis) is None
    assert rules.tail_reason("30m", observed_at=_at("14:50"),
                             **(basis | {"remaining_gross": D("0")})) is None


def test_t6_excludes_crossing_and_short_buckets_and_rechecks_later_loss():
    session = dict(session_open=_at("13:30"), session_close=_at("15:00"))
    assert rules.full_hour_after_handover(bar_end=_at("14:30"), **session,
                                          handover_at=_at("13:30") + timedelta(microseconds=1))
    assert not rules.full_hour_after_handover(bar_end=_at("14:30"), **session, handover_at=_at("13:45"))
    assert not rules.full_hour_after_handover(bar_end=_at("15:00"), **session, handover_at=_at("14:30"))
    assert rules.handover_duration_reason(completed_hours=5, remaining_gross=D("-1")) is None
    assert rules.handover_duration_reason(completed_hours=6, remaining_gross=D("0")) is None
    assert rules.handover_duration_reason(completed_hours=6, remaining_gross=D("-1")) == rules.HANDOVER_REASON
    assert rules.handover_duration_reason(completed_hours=7, remaining_gross=D("-1")) == rules.HANDOVER_REASON


def test_bad_turnover_never_enters_later_totals_and_missing_day_vwap_is_explicit():
    first, accepted = intraday.Turnover().observe(low=D("99"), high=D("101"), amount=D("1000"),
                                                volume=D("1"), multiplier=D("10"))
    assert accepted and first.verified_average == D("100")
    bad, accepted = first.observe(low=D("100"), high=D("110"), amount=D("9999"),
                                  volume=D("5"), multiplier=D("10"))
    assert not accepted and bad.excluded_weight == 50 and bad.verified_average is None
    later, accepted = bad.observe(low=D("102"), high=D("106"), amount=D("3120"),
                                  volume=D("3"), multiplier=D("10"))
    assert accepted and later.valid_only_average == 103 and later.accepted_weight == 40
    assert later.verified_average is None
    assert first.verified_average == 100


def test_p15_boundary_close_and_p16_verified_43_day_aggregation():
    assert not intraday.close_left_range(D("110"), D("100"), D("110"))
    assert intraday.close_left_range(D("110.5"), D("100"), D("110"))
    assert intraday.close_left_range(D("99.5"), D("100"), D("110"))
    report = intraday.report()
    assert report["counts"] == dict(days=43, minutes=14715, days_with_close_break=42, first_wick_differs=25,
                                     verified_average_minutes=14713)
    assert report["operational_close_frequency"] is report["observation_duration"] is report["action"] is None
    assert D(report["example"]["verified_average"]).quantize(D("0.01")) == D("1083.53")
    assert report["example"]["close_ge_1pc_above"]
    assert len(report["excluded"]) == 2
    assert all(item["verified_average"] is None for item in report["excluded"])


def test_new_holding_replays_real_1450_and_counts_only_complete_60m_after_real_handover():
    report = study.replay()
    tail, duration = report["p14"], report["t6"]
    assert report["research_base"].endswith("subing_original_holding29")
    assert tail["given_entries"] == 86 and tail["statuses"] == dict(FLAT=72, GAIN=11, LOSS=1, UNRESOLVED=2)
    assert tail["clear_queued"] == tail["settled"] == 1 and tail["autonomous_entries"] == 0
    case = tail["january22"]
    assert D(case["gross"]) == D("-720") and case["active_frequency"] == "30m"
    fill, = case["receipt"]["fills"]
    assert fill["quantity"] == 3 and D(fill["price"]) == D("1127") and D(fill["fee"]) == D("20.286")
    assert fill["fill_at"] == "2026-01-22T06:51:00+00:00"
    assert duration["given_origins"] == 88 and duration["transfers"] == 10 and duration["reached_six"] == 6
    assert duration["full_clears"] == duration["settled"] == duration["autonomous_entries"] == 0
    first = next(row for row in duration["records"] if row["origin"] == "2025-12-08T13:15:00+00:00")
    assert first["transfer"]["at"] == "2025-12-09T06:30:00+00:00"
    assert first["excluded_60m_buckets"][0]["at"] == "2025-12-09T07:00:00+00:00"
    assert first["counted"][0]["start"] == "2025-12-09T13:00:00+00:00"
    assert first["counted"][0]["at"] == "2025-12-09T14:00:00+00:00"
    assert first["counted"][5]["count"] == 6 and D(first["counted"][5]["remaining_gross"]) == D("1560")
    probe = first["execution_probe"]
    assert not probe["triggered_by_t6"] and probe["receipt"]["status"] == "SETTLED"
    probe_fill, = probe["receipt"]["fills"]
    assert probe_fill["fill_at"] == "2025-12-10T14:01:00+00:00"
    assert (probe_fill["quantity"], D(probe_fill["price"]), D(probe_fill["fee"])) == (2, D("1078"), D("12.936"))


def test_p14_full_clear_covers_pending_reduce_and_preserves_existing_clear():
    data, _ = study.holding.old.previous._load()
    clock = data[1][study.P14_DATE]["30m"]
    origin = study.holding.old.Scenario("30m", clock.management_ends[0], None, ("GIVEN_P14_CONFLICT_TEST",))
    digest, _ = study.owner_answers()
    at = _at("14:50")
    for action, quantity in (("REDUCE", 1), ("CLEAR", 3)):
        path = holding.Study(data, origin, "risk29-p14-test-existing-" + action)
        for end in clock.minute_ends:
            path.step(path.index[end])
            if end == at:
                break
        book = path.account
        position = book.positions[study.CONTRACT]
        intent = ExitObligation(f"{position.position_id}:TEST:{action}", position.position_id, study.CONTRACT,
                                action, quantity, quantity, at, ("GIVEN_PREEXISTING_EXIT",), (digest,))
        book.apply(SubmitExit(intent))
        result = study._tail_row(path, at, clock.minute_ends[-1], "30m", digest)
        assert result["prior_exit"]["intent_id"] == intent.intent_id
        assert book.pending_exits[study.CONTRACT] == intent
        if action == "REDUCE":
            assert result["superseded_exit"] == intent.intent_id
            fill, = result["receipt"]["fills"]
            assert fill["quantity"] == 3 and fill["action"] == "CLEAR"
            assert fill["decision_id"] != intent.intent_id
            assert result["receipt"]["status"] == "SETTLED" and result["receipt"]["remaining"] == 0
        else:
            assert result["superseded_exit"] is result["receipt"] is None
