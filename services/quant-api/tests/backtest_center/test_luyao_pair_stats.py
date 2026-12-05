from app.backtest_center.luyao_pair_stats import summarize_pairs


def packet(current, oi="120000", side="LONG"):
    return dict(
        current=current,
        direction=side,
        risk_distance={"LONG": "6", "SHORT": "6"},
        reward_distance={"LONG": "12", "SHORT": "12"},
        minute_bars=[{"oi": oi}],
    )


def label(key, take, **updates):
    return dict(
        dict(
            case_id=key,
            direction="LONG",
            take=take,
            pressure="115",
            invalidation="97",
            structure_ok=True,
            trigger_valid=True,
            reason="sealed",
        ),
        **updates,
    )


def case(key, route, first, last):
    return dict(
        case_id=key,
        route=route,
        product="test",
        contract="TEST2501",
        trigger_at="t0",
        cutoff="t1",
        trigger=first,
        close=last,
    )


def test_compare_within_reader_and_separate_relabeling_from_price_move():
    c = case("W01", "ANCHOR", packet("100"), packet("104", "95000"))
    d = case("W02", "ABSOLUTE_REVERSAL", packet("100"), packet("100"))
    first = {
        "A": [label("W01", True), label("W02", False)],
        "B": [label("W01", True), label("W02", False)],
    }
    last = {
        "A": [
            label("W01", False, pressure="122", trigger_valid=False),
            label("W02", True),
        ],
        "B": [label("W01", False), label("W02", False)],
    }
    out = summarize_pairs([c, d], first, last)
    anchor = out["routes"]["ANCHOR"]
    assert (
        anchor["joint_take_to_skip"],
        anchor["any_take_to_skip"],
        anchor["cases"],
    ) == (1, 1, 1)
    assert out["routes"]["ABSOLUTE_REVERSAL"]["reviewers"]["A"]["skip_to_take"] == 1
    row = out["cases"][0]["reviews"]["A"]
    assert {c["condition"] for c in row["changes"]} == {
        "liquidity",
        "trigger_valid",
        "stop",
    }
    assert row["frozen_levels_at_close"]["checks"]["space"] is False
    assert row["close"]["checks"]["space"] is True
    assert row["close"]["stop_distance"] == "7"


def test_short_boundary_missing_levels_and_opposed_review():
    c = case(
        "W01",
        "ABSOLUTE_REVERSAL",
        packet("100", side="SHORT"),
        packet("99", side="SHORT"),
    )
    a = label("W01", True, direction="SHORT", pressure="88", invalidation="106")
    b = label("W01", False, pressure=None, invalidation=None, structure_ok=None)
    out = summarize_pairs([c], {"A": [a], "B": [b]}, {"A": [b], "B": [b]})
    g = out["routes"]["ABSOLUTE_REVERSAL"]
    assert g["any_take_to_skip"] == 1 and g["joint_take_to_skip"] == 0
    row = out["cases"][0]["reviews"]["A"]
    assert all(row["trigger"]["checks"].values())
    assert row["close"]["checks"]["space"] is None
    assert row["close"]["checks"]["direction"] is False
    assert row["frozen_levels_at_close"]["remaining_space"] == "11"
