"""I2309 course illustration. Audit adjacent candles, without assuming a fill or timestamp from a mouse pointer."""
from decimal import Decimal as D
import gzip
from hashlib import file_digest, sha256
import json
import sys
from pathlib import Path

from scripts.research import subing_original_entry15 as entry
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_chain_check import read, ROOT

OUT = ROOT / "output/subing-original-evidence-19/iron"
MARKET = OUT / "market.json.gz"
REPORT = OUT / "report.json"
VIDEO = ROOT.parent / "期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/004.8.6小资金和短线交易 .mp4"
REQUEST = ("i", "I2309", "5m", "2023-08-04 15:00")


def capture():
    source = entry.source
    config, _ = source.load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    root = Path(config["GUIYI_CANONICAL_DATA_ROOT"])
    engine = source.create_engine(source.normalize_database_url(config["DATABASE_URL"]), connect_args={"connect_timeout": 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            raw = entry._encode(entry.inputs.read(market, *REQUEST))
    except source.SQLAlchemyError:
        sys.exit("IRON19_CATALOG_UNAVAILABLE")
    except source.MarketDataError as exc:
        sys.exit(f"IRON19_MDS {exc.code}")
    finally:
        engine.dispose()
    OUT.mkdir(parents=True, exist_ok=True)
    if not MARKET.exists():
        publish(MARKET, gzip.compress(raw, mtime=0))
    if gzip.decompress(MARKET.read_bytes()) != raw:
        raise ValueError("IRON19_CAPTURE_DRIFT")
    print(sha256(raw).hexdigest())


def replay():
    from datetime import datetime

    with VIDEO.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != "86b10e021021d5b72e3c520ce956c2c497e3e8591382d44fb7fc09659dcc42e6":
            raise ValueError("IRON19_VIDEO_IDENTITY")
    read(OUT.parent / "course-index/004-2100.json", "eb7b0d1dcea86f7fd298f29150a604482801c5b691a040c6b35731f6e3ae5b75")
    raw = gzip.decompress(MARKET.read_bytes())
    pin = sha256(raw).hexdigest()
    if pin != "beec09907d63280e767e331be967e086f07f106d62efbf99add183b5778361bb":
        raise ValueError("IRON19_MARKET_DRIFT")
    series = json.loads(raw)
    if (series["contract"], series["frequency"], series["end"]) != REQUEST[1:]:
        raise ValueError("IRON19_PHYSICAL_SCOPE")
    keys = [datetime.fromisoformat(row[0]).astimezone(entry.source.TZ).strftime("%m%d %H:%M")
            for row in series["rows"]]
    first, screen = keys.index("0802 14:55"), keys.index("0803 22:10")
    target = tuple(keys[first:screen + 1])
    frames = entry.original.inspect_prefix(series, target)
    matches = frames[target[-1]]
    if (matches["close"] != 820 or matches["volume"] != 2168 or round(matches["sma21"], 2) != D("817.07")
            or round(matches["dif"], 2) != 1.05 or round(matches["dea"], 2) != .73):
        raise ValueError("IRON19_SCREEN")
    signal = frames[target[0]]
    if signal["cross"] != "DEATH" or not signal["below_sma"]:
        raise ValueError("IRON19_CROSS")
    exit_key = next(k for k in target[1:] if frames[k]["over_previous_high"])
    # Recompute without the screen's subsequent prices at both endpoints.
    for end in (target[0], exit_key):
        rows = series["rows"][:keys.index(end) + 1]
        prefix = series | {"rows": rows, "endpoints_sha256": entry.source.payload_hash([r[:2] for r in rows])}
        expected = target[:target.index(end) + 1]
        if entry.original.inspect_prefix(prefix, expected) != {k: frames[k] for k in expected}:
            raise ValueError("IRON19_PREFIX_DRIFT")
    return entry.source._wire(dict(market_sha256=pin, evidence_sha256=series["proof_sha256"],
        scope="I2309_5M_COURSE_AFTER_THE_FACT_NOT_A_FILL", seconds=[2270, 2338],
        visible_end=matches, cross=signal, first_strict_close_above_previous_high=exit_key,
        cursor_neighborhood=["0802 21:40", "0802 21:45", "0802 21:50"],
        path={k: frames[k] for k in target[:target.index(exit_key)+1]},
        exact_cursor_bar=None, protection_quantity=None, independent_score=None, intent=None))


if __name__ == "__main__":
    if sys.argv[1:] == ["--capture"]:
        capture()
    elif not sys.argv[1:]:
        raw = entry._encode(replay())
        if not REPORT.exists():
            publish(REPORT, raw)
        if REPORT.read_bytes() != raw:
            raise ValueError("IRON19_REPORT_DRIFT")
        print(sha256(raw).hexdigest())
    else:
        sys.exit("expected --capture or no arguments")
