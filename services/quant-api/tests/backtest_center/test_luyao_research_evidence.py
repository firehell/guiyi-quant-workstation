import pytest

from app.backtest_center.luyao_research_evidence import summarize_study


def test_joint_take_requires_same_direction_and_proper_clock_for_trigger():
    def label(i, side, route):
        return dict(case_id=str(i), direction=side, route=route, trigger_i=3, take=True)

    anchor = "ANCHOR"
    reversal = "ABSOLUTE_REVERSAL"
    a = [label(i, "LONG", anchor) for i in range(4)]
    b = [
        label(0, "LONG", anchor),
        label(1, "SHORT", anchor),
        label(2, "LONG", reversal),
        {**label(3, "LONG", anchor), "take": False},
    ]
    study = dict(
        status="REVEALED",
        labels={"A": a, "B": b},
        prefixes=[
            dict(
                case_id=str(i),
                current="100",
                reward_distance={"LONG": "4"},
                pivots=[dict(side="high", price="102")],
            )
            for i in range(4)
        ],
        result=dict(
            cases=[
                dict(case_id=str(i), cohort="discovery", status="SCORED")
                for i in range(4)
            ]
        ),
        study_id="study",
        protocol={"version": "v"},
        result_digest="abc",
        revealed_at="today",
    )
    group = summarize_study(study)["groups"][0]
    assert (
        group["joint_take"],
        group["one_take"],
        group["opposite_take"],
        group["vetoed"],
    ) == (2, 1, 1, 2)
    assert (group["anchor"], group["other_route"], group["same_trigger"]) == (1, 1, 1)
    with pytest.raises(ValueError, match="NOT_REVEALED"):
        summarize_study({"status": "OPEN"})
