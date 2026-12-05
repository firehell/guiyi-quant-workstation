from app.backtest_center.luyao_sampling import COHORTS, opportunity, entry_groups


def test_disjoint_cohorts_and_quota_pools():
    groups = []
    for day, natural, screened in COHORTS.values():
        assert not set(natural.split()) & set(screened.split())
        groups.append(set((natural + " " + screened).split()))
    assert not groups[0] & groups[1]


def test_opportunity_anchor_requires_proven_space_at_recent_trigger():
    p = dict(
        bars=list(range(10)),
        observations=[dict(i=2, side="LONG")],
        pivots=[dict(side="high", price="102"), dict(side="low", price="98")],
        current="100",
        reward_distance={"LONG": "2", "SHORT": "2"},
    )
    assert opportunity(p, "ANCHOR")
    p["reward_distance"]["LONG"] = "3"
    assert not opportunity(p, "ANCHOR")
    p["pivots"].pop(0)
    assert not opportunity(p, "ANCHOR")
    p["observations"][0]["i"] = 0
    assert not opportunity(p, "ANCHOR")


def test_absolute_sampling_uses_own_minute_and_daily_prefix():
    p = dict(
        minute_bars=list(range(50)),
        daily_range_location={"low": "100", "high": "200"},
        flow_observations=[dict(i=20, side="LONG", close="120")],
    )
    assert opportunity(p, "ABSOLUTE_REVERSAL")
    p["flow_observations"][0]["side"] = "SHORT"
    assert not opportunity(p, "ABSOLUTE_REVERSAL")
    p["flow_observations"][0].update(close="183", i=19)
    assert not opportunity(p, "ABSOLUTE_REVERSAL")


def test_positive_agreement_counts_require_same_route_side_and_actual_time():
    cases = [
        dict(
            case_id="W01",
            sampling_arm="opportunity",
            cohort="replication",
            status="SCORED",
            first_trigger_at={"A": "15:00", "B": "14:30"},
        )
    ]
    labels = {
        r: {"W01": dict(take=True, direction="LONG", route="ANCHOR")}
        for r in ("A", "B")
    }
    stats = entry_groups(cases, labels)["opportunity_replication"]
    assert (
        stats["both_take"],
        stats["same_side_route"],
        stats["same_first_trigger"],
    ) == (1, 1, 0)
    labels["B"]["W01"]["take"] = False
    assert entry_groups(cases, labels)["opportunity_replication"]["one_take"] == 1


def test_new_entry_study_reports_no_joint_entry_per_arm():
    from app.backtest_center.luyao_sampling import entry_conclusions
    counts = dict(cases=2, both_take=0, one_take=1, both_skip=1, same_first_trigger=0)
    lines = entry_conclusions({"natural_discovery":counts,"opportunity_replication":counts})
    assert "自然抽样·发现组" in lines[0] and "机会筛选·复验组" in lines[1]
    assert "没有共同决定做" in lines[-1]
