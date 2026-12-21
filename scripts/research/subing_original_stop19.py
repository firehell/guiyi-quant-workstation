"""Check the first-camp risk example in quoted points, without supplying missing fills."""
from decimal import Decimal as D
from hashlib import file_digest, sha256
from pathlib import Path
import subprocess

from scripts.research.subing_original_batch6 import encoded, publish
from scripts.research.subing_original_chain_check import read

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/subing-original-evidence-19/stop"
FRAME = OUT / "025-2989.png"
REPORT = OUT / "report.json"
VIDEO = ROOT.parent / "期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/025.专项训练3 遵守交易系统 坚定交易信心 .mp4"
VIDEO_SHA = "d9399779b7fb05444ac71c768646964d01e870e40a219b09fecffb6da3cf998d"
FRAME_SHA = "f649982369bb9ee51e23b2e541de9dcc37a0d9e218587df9fd8d77f6fbd3902b"


def illustration(first_lots):
    if type(first_lots) is not int or first_lots not in (1, 2):
        raise ValueError("STOP19_UNDOCUMENTED_FIRST_LEG")
    entry, first, last, target = map(D, ("105000", "104400", "103500", "104000"))
    rest = 10 - first_lots
    mean = (first * first_lots + rest * last) / 10
    return dict(first_lots=first_lots, rest_lots_if_only_two_exits=rest,
                average_if_only_two_exits=str(mean), loss_points_per_lot=str(entry - mean),
                difference_from_1000_point_example=str(target - mean))


def replay():
    with VIDEO.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != VIDEO_SHA:
            raise ValueError("STOP19_SOURCE_DRIFT")
    read(FRAME, FRAME_SHA)
    for offset, pin in ((2700, "32b3b4b33098340368634a762d2e53e644df80dfc5d862e89468c089171c4df0"),
                        (3000, "ff22179958b6306331d650ece08dfb3f0f9e01e50971fb97d271f552f6dc190d")):
        read(OUT.parent / "course-index" / f"025-{offset}.json", pin)
    return dict(source_video=VIDEO_SHA, screen_seconds=2989, screen=FRAME_SHA,
                source_type="MANUALLY_READ_LESSON_SLIDE_ILLUSTRATION_NOT_A_TRADE",
                oral_location_seconds=[2948, 3016],
                printed=dict(entry=105000, lots=10, budget_points=1000, offset_example=103950,
                             nominal_automatic_protection=104000, earlier_reduction_price=104400,
                             last_exit_price=103500, approximate_average=104000),
                offset_example_loss_points=105000 - 103950,
                if_only_two_exits=[illustration(n) for n in (1, 2)],
                interim_fills=None, actual_average=None, currency_risk=None, admissible_quantity=None,
                updates_owner_P3=False, order=None, score=None)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    frame = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", "2989", "-i", str(VIDEO),
                            "-map", "0:v:0", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
                           check=True, capture_output=True).stdout
    if sha256(frame).hexdigest() != FRAME_SHA:
        raise ValueError("STOP19_FRAME_DRIFT")
    if not FRAME.exists():
        publish(FRAME, frame)
    raw = encoded(replay())
    if not REPORT.exists():
        publish(REPORT, raw)
    if REPORT.read_bytes() != raw:
        raise ValueError("STOP19_REPORT_DRIFT")
    print(sha256(raw).hexdigest())
