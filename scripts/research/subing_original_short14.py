"""Recompute the Original short-holding evidence from opened course and market archives."""

from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_short14 as policy
from guiyi_quant.subing_original.exits import ExitObservation
from scripts.research import subing_original_short_structure as geometry
from scripts.research import subing_original_short_study as studies


ROOT = studies.ROOT
OUTPUT = ROOT / "output/subing-original-evidence-14/short-v2.json"
COURSES = ROOT.parent / "subing-knowledge-foundation-data/third-camp-v2"
TICK = timedelta(microseconds=1)
VIDEOS = {3: (1845,), 4: (286, 300, 322, 360, 358, 380, 362, 2010, 2040, 2070), 11: (873, 913)}
COURSE_009 = "009.2进场条件10 .14.mp4"
COURSE_009_SHA256 = "dbf0fd6aebe0a3f90895a43418a402720030c480f248d88f1d1861354708a79a"
DAY = (
    ("2023-12-05T15:00:00+08:00", 286, "95950", "90800", "116683.34", "-8621.19", "-6632.20"),
    ("2023-12-06T15:00:00+08:00", 300, "93600", "93400", "115278.57", "-9145.24", "-7134.81"),
    ("2023-12-07T15:00:00+08:00", 322, "95750", "95750", "113902.38", "-9264.14", "-7560.68"),
)
QUARTER = (
    ("2023-12-06T09:15:00+08:00", 360, "89700", "86000", "92433.34", "-3010.86", "-3041.69"),
    ("2023-12-06T09:30:00+08:00", 358, "88400", "87500", "91969.05", "-3049.14", "-3043.18"),
    ("2023-12-06T09:45:00+08:00", 380, "88350", "87000", "91480.95", "-3084.27", "-3051.40"),
    ("2023-12-06T10:00:00+08:00", 362, "90600", "90300", "91150.00", "-2813.40", "-3003.80"),
)


def _capture_frames(file, expected_sha256, seconds):
    if studies.archive.digest(file) != expected_sha256:
        raise ValueError("SHORT14_VIDEO_IDENTITY")
    frames = {}
    for second in seconds:
        image = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(second), "-i", str(file),
             "-map", "0:v:0", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True,
        ).stdout
        if len(image) < 10000:
            raise ValueError("SHORT14_FRAME_NOT_DECODED")
        frames[second] = sha256(image).hexdigest()
    return {"video": file.name, "video_sha256": expected_sha256, "rgb24_frame_sha256": frames}


def _archive_frames():
    manifest = json.loads((COURSES / "archive.json").read_bytes())
    assets = {item["course"]: item for item in manifest["assets"] if item["kind"] == "mp4"}
    artifacts = {}
    for course, seconds in VIDEOS.items():
        asset = assets[course]
        file = Path(manifest["source_root"]) / asset["name"]
        artifacts[course] = {**_capture_frames(file, asset["sha256"], seconds), "asset_id": asset["asset_id"]}
    return artifacts


def _lc_case(rows, period, clip):
    records = [(datetime.fromisoformat(end), second, *(D(value) for value in prices)) for end, second, *prices in rows]
    previous_end = records[0][0]
    opened = previous_end + 2 * TICK
    position = studies._position("lc", "LC2407", period, opened, opened.date(),
                                 identity=f"course04:{period}:given-existing-short", quantity=4)
    trace = []
    for previous, current in zip(records, records[1:]):
        previous_end, _, previous_high, _, _, previous_dif, previous_dea = previous
        end, second, high, close, average, dif, dea = current
        confirmed = end + TICK
        source = clip["rgb24_frame_sha256"][second]
        bar = ExitObservation("lc", "LC2407", period, end, confirmed, close, previous_end, None, previous_high)
        frame = policy.holding.ShortHoldingFrame(bar, end.date(), True, previous_end + TICK)
        ma = policy.ChartMA21("lc", "LC2407", period, end, confirmed, average, source)
        result = policy.review_short_holding(position, frame, chart_ma21=ma)
        position = result.holding.position
        trace.append({"bar_end": end, "price_source_second": second, "previous_high": previous_high,
                      "high": high, "close": close, "chart_ma21": average, "observations": result.observations,
                      "plain_macd_golden_cross": previous_dif <= previous_dea and dif > dea,
                      "review_actions": result.review_actions, "account_order": result.holding.exit,
                      "scenario_quantity_unchanged": position.decision.quantity})
    if [row["review_actions"] for row in trace] != [()] * (len(rows) - 2) + [("REVIEW_REDUCE_OR_CLOSE",)]:
        raise ValueError("SHORT14_LC_TRANSCRIPTION_OR_REPLAY_DRIFT")
    return {"scope": "COURSE_TRANSCRIBED_SCREEN_FACTS_GIVEN_EXISTING_SHORT", "managed_frequency": period,
            "transcribed_rows": [{"bar_end": end, "clip_second": second, "high": high, "close": close,
                                   "chart_ma21": average, "dif": dif, "dea": dea}
                                  for end, second, high, close, average, dif, dea in records], "trace": trace}


def replay():
    videos = _archive_frames()
    first_camp = ROOT.parent / "期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）"
    course009 = _capture_frames(first_camp / COURSE_009, COURSE_009_SHA256, (2085, 2105, 2556, 2570))
    opened = geometry.replay()
    rules = COURSES / "refined/rules"
    evidence = [rules / (card + ".md") for card in ("c004_r01", "c003_r03", "c004_r03", "c011_r02",
                "c012_r05", "c017_r05", "c005_r05", "c016_r05")]
    evidence.append(COURSES / "refined/research/user-confirmations-20261108/confirmations.json")
    return _wire({
        "policy": policy.POLICY, "scope": "COURSE_REINSPECTION_AND_ALREADY_OPEN_MARKET_ONLY", "simulated_fills": 0,
        "bottom_review_scope": "FIRST_KNOWN_ON_CURRENT_COMPLETED_BAR_SAME_HOLDING_SOURCE_ONCE",
        "course_assets": videos, "first_camp_009": {**course009,
            "reviewed_course_uses": ["LC2401_DAILY_RETROSPECTIVE_DIVERGENCE_REDUCTION", "FAST_DROP_GOLDEN_CROSS_REDUCTION",
                                     "CHOPPY_REPEATED_AVERAGE_CROSS_FLATTEN"],
            "scope": "LESSON_EVIDENCE_ONLY_NO_ACTION_INPUT"},
        "course_evidence_sha256": {str(file.relative_to(COURSES)): studies.archive.digest(file)
                                                                 for file in evidence},
        "code_sha256": {str(Path(file).relative_to(ROOT)): studies.archive.digest(Path(file))
                        for file in (__file__, policy.__file__, policy.holding.__file__, geometry.__file__)},
        "lc2407": {"1d": _lc_case(DAY, "1d", videos[4]), "15m": _lc_case(QUARTER, "15m", videos[4])},
        "original_short_course_context": {
            "C003_R03": "JM2405_15M_DISPLAYED_MA21_COURSE_PERSONAL_EXIT_EXAMPLE",
            "C004_R03": "LC2407_15M_BOX_VIEW; DOWN_BREAK_AND_RETURN_STOP_EXPLAINED_HYPOTHETICALLY",
            "C011_R02": "I2405_HEADER_WITH_2021_11_19_CURSOR; PHYSICAL_LEG_HISTORY_UNPROVEN; EXIT_ONLY",
            "C005_R05": "SA2405_VISUAL_HIGHER_CHECKS; ACCOUNT_MARK_AND_ACTUAL_TRANSFER_TIME_UNKNOWN",
            "clock": "DISPLAYED_COMPLETED_BAR_END_PLUS_ONE_MICROSECOND_PROXY",
        },
        "jm2605_owner_day_high": opened["existing_fixed_high_case"], "sa2405_handover": opened["course_handover"],
        "jm2605_geometry": {period: {k: result[k] for k in ("verified_market_bars", "counts", "prefix_and_resume", "cases")}
                            for period, result in opened["periods"].items()},
        "market_training_index": opened["training_index"], "market_sha256": opened["market_sha256"],
        "h6": "PARTIAL", "unknown": (
            "PREVIOUS_HIGH_REDUCE_VERSUS_FLATTEN_OUTSIDE_COURSE_EXAMPLE", "SHORT_MA21_VERSUS_EMA21_GENERALIZATION",
            "ORIGINAL_BOX_BOUNDARY_CLOCK_AND_SIZE", "ORIGINAL_BOTTOM_PIVOT_MACD_CONFIRMATION_AND_SIZE",
            "AUTONOMOUS_SHORT_HANDOVER_CLOCK_AND_OLD_PROTECTION",
        ),
    })


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    content = studies.blind.encoded(replay())
    if OUTPUT.exists():
        if OUTPUT.read_bytes() != content:
            raise ValueError("SHORT14_REPORT_CHANGED")
    else:
        studies.blind.publish(OUTPUT, content)
    print(OUTPUT)
