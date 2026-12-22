"""Prepare and verify separate historical inputs for the 484-day time shift. Never dispatch accounts."""
import argparse
from datetime import datetime
from decimal import localcontext
import gc
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig
import traceback

from app.backtest_center.codec import digest, encode
from scripts.research.subing_course_market import check, preopen

OUTPUT = Path(__file__).resolve().parents[2] / "output/subing-course-20261222/forward-inputs"
START, END, N = "2024-07-01", "2026-06-30", 484
AT = datetime.fromisoformat


def source(p):
    from scripts.research import subing_atr_breadth as breadth, subing_v5_universe as u

    check(p in breadth.PRODUCTS, "PRODUCT")
    item = u.scope()[p]
    _, proof, snap, costs = u.source(p, item)
    rank = [r for r in proof["rank1_proof"] if START <= r["trading_day"] <= END]
    dates = [r["trading_day"] for r in rank]
    check(len(dates) == N and sorted(set(dates)) == dates and dates[0] == START and dates[-1] == END,
          "CALENDAR")
    return rank, proof, snap, costs


def blocked(product, exc):
    frame = traceback.extract_tb(exc.__traceback__)[-1]
    print("BLOCKED", product, getattr(exc, "code", type(exc).__name__),
          Path(frame.filename).name, frame.lineno, flush=True)


def factors(products):
    from scripts.research import subing_v5_universe as u

    check(OUTPUT.resolve() == OUTPUT, "OUTPUT_PATH")
    failed = []
    for p in products:
        rank, *_ = source(p)
        target = OUTPUT / "inputs" / (p + ".json")
        if target.exists():
            check(json.loads(target.read_bytes())["rank"] == digest(rank), "RANK_DRIFT")
            continue
        try:
            u.factors_for_rank(p, dict(rank=digest(rank), start=START, end=END), rank,
                               market_context=None, destination=OUTPUT)
        except Exception as exc:
            blocked(p, exc)
            failed.append(p)
        gc.collect()
    check(not failed, "BLOCKED_" + "_".join(failed))


# The first pin covers the native selection, legs, calendars and dated costs for all 20 products.
SOURCE_PIN = "05fd81ce86637f43baf0754ff91c041efafb08f41a82a2fcede4cd2f16901e5c"
ATTENTION_PIN = "ecbc9b96330271b5b5241bfa08c326009aeeaf1397fffdbf40013ac63d62d9ca"
FACTORS_PIN = "20c9ba86389aefad834a142a9244ba99303b7cc1c023d257d02b26519e3692d3"


def bundle_for(product, current: Path):
    from scripts.research.subing_atr_breadth import PRODUCTS

    check(product in PRODUCTS, "PRODUCT")
    # The six contracts affected by revision-02 do not occur in this later window.
    return current.parent / ".guiyi-plus-step2-20261203-9j9bq2bb" / "bundle"


def identity(rank, proof, snap, costs):
    return [digest(rank), digest(proof["segments"]), snap["input_sha256"], digest(snap["data_files"]), digest(costs)]


def plan(proof):
    """Keep listing/indicator warmup and the outgoing leg's native overlap on rollover day."""
    rows = []
    for segment, leg in zip(proof["segments"], proof["rollover"]["legs"], strict=True):
        if segment["end"] < START or segment["start"] > END:
            continue
        cfg = leg["config"]
        check(segment["contract"] == cfg["contract"] and segment["start"] == cfg["start"]
              and cfg["end"] >= segment["end"] and cfg["warmup_start"] < cfg["start"], "LEG_DRIFT")
        start = max(START, segment["start"])
        rows.append((dict(segment, start=start, end=min(END, segment["end"])),
                     dict(cfg, start=start, end=min(END, cfg["end"]))))
    check(rows and rows[0][0]["start"] == START and rows[-1][0]["end"] == END
          and all(seg["end"] < following["start"] == cfg["end"]
                  for (seg, cfg), (following, _) in zip(rows, rows[1:])), "LEG_COVERAGE")
    return rows


def terms(cfg, packet, profile):
    """Resolve a dated cost profile only by the source Run's original hash.

    The historical reader's fallback reads from its pinned Git commit. The native
    worker is a single-product process. Keep its extracted artifacts in this study.
    """
    from scripts.research import subing_v5_transfer as transfer

    previous, lookup = transfer.OUT, transfer.reviewed_cost_path
    expected = profile["cost_artifact_sha256"]
    archive = OUTPUT / "terms" / (expected + ".json")
    check(archive.resolve() == archive, "COST_PATH")

    def matching(contract, **kwargs):
        path = lookup(contract, **kwargs)
        return path if path and sha256(path.read_bytes()).hexdigest() == expected else None

    try:
        transfer.OUT, transfer.reviewed_cost_path = OUTPUT, matching
        return transfer.terms(cfg, packet, profile)
    finally:
        transfer.OUT, transfer.reviewed_cost_path = previous, lookup


def manifests(products):
    return {p: json.loads((OUTPUT / "inputs" / (p + ".json")).read_bytes()) for p in products}


def source_identity(products):
    return {p: identity(*source(p)) for p in products}


def load(product, bundle):
    from app.backtest_center.plus_inputs import NativeConfig, preflight
    from scripts.research.subing_atr_breadth import PRODUCTS
    from scripts.research.subing_v5_batch import attach

    check(OUTPUT.resolve() == OUTPUT and bundle.resolve() == bundle and product in PRODUCTS, "FORWARD_SCOPE")
    index = manifests(PRODUCTS)
    check(digest(index) == FACTORS_PIN, "MANIFEST_DRIFT")
    inputs = source(product)
    native = json.loads((OUTPUT / (SOURCE_PIN + ".json")).read_bytes())
    check(digest(native) == SOURCE_PIN and identity(*inputs) == native[product], "NATIVE_INPUT_DRIFT")
    rank, proof, snap, costs = inputs
    specs, segments = [], []
    for segment, raw in plan(proof):
        cfg = NativeConfig.from_effective(raw)
        check(cfg.product == product and cfg.signal_frequency == "15m"
              and cfg.commission_multiplier == 1 and cfg.execution_delay_minutes == 0
              and not cfg.minimum_order_size, "SOURCE_CONFIG")
        packet = preflight(cfg, bundle)
        files = snap["data_files"]
        check(all(files[k] == v for k, v in packet.snapshot()["data_files"].items()), "NATIVE_BUNDLE")
        profile = costs[cfg.contract]
        check(files[cfg.contract + ".dated_cost_profile.json"] == profile["cost_artifact_sha256"]
              and "limit_one_lot" not in profile.get("order_policy", ""), "NATIVE_COST")
        specs.append((cfg, packet, terms(cfg, packet, profile)))
        segments.append(segment)
    metadata = index[product]
    check(digest(rank) == metadata["rank"], "RANK_PIN")
    minutes, _, physical, _ = attach(product, metadata, specs, rank, directory=OUTPUT, expected_days=N)
    check({key: part.identity for key, part in physical.items()} == metadata["pins"], "PHYSICAL_PIN")
    return specs, segments, rank, minutes, physical


def daily(p, manifest):
    from scripts.research.subing_atr_breadth import change

    rank, *_ = source(p)
    check(digest(rank) == manifest["rank"], "RANK_PIN")
    owners = {r["trading_day"]: r for r in rank}
    returns = {}
    for contract, pin in manifest["pins"].items():
        raw = gzip.decompress((OUTPUT / "segments" / (pin + ".gz")).read_bytes())
        check(sha256(raw).hexdigest() == pin, "PHYSICAL_PIN")
        data = json.loads(raw)
        check((data["product"], data["physical_contract"]) == (p, contract), "CONTRACT")
        bars = data["frequencies"]["1d"]["bars"]
        by_day = {bar["trading_day"]: bar for bar in bars}
        check(len(bars) == len(by_day), "DAILY_DUPLICATE")
        for day, owner in owners.items():
            if owner["contract"] == contract:
                bar = by_day[day]
                rate = change(bar, by_day.get(owner["source_day"]), owner)
                check(rate is not None, "DAILY_UNVERIFIED")
                returns[day] = rate, AT(bar["confirmed_at"])
    return {d: AT(r["first_session_open"]) for d, r in owners.items()}, returns


def prepare(products):
    from app.market_data.product_taxonomy import load_product_taxonomy
    from scripts.research.subing_v5_universe import seal

    check(OUTPUT.resolve() == OUTPUT, "OUTPUT_PATH")
    native = source_identity(products)
    check(digest(native) == SOURCE_PIN, "SOURCE_CHANGED")
    seal(OUTPUT / (SOURCE_PIN + ".json"), encode(native).encode())
    index = manifests(products)
    taxonomy = load_product_taxonomy()
    sectors = {p: taxonomy[p].sector for p in products}
    opens, returns = {}, {}
    with localcontext() as ctx:
        ctx.prec = 28
        for p in products:
            opens[p], returns[p] = daily(p, index[p])
        labels = preopen(returns, opens, sectors)
    print("FACTORS", digest(index), "ATTENTION", digest(labels), flush=True)
    check(digest(index) == FACTORS_PIN and digest(labels) == ATTENTION_PIN, "FORWARD_CACHE_DRIFT")
    seal(OUTPUT / (ATTENTION_PIN + ".json"), encode(labels).encode())


def attention(product):
    path = OUTPUT / (ATTENTION_PIN + ".json")
    check(path.resolve() == path and path.is_file(), "PREPARE_ATTENTION_FIRST")
    labels = json.loads(path.read_bytes())
    check(digest(labels) == ATTENTION_PIN and product in labels, "ATTENTION_IDENTITY")
    return labels[product]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", nargs="+")
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    if not args.check:
        from scripts.research.subing_atr_breadth import PRODUCTS
        factors(PRODUCTS)
        return prepare(PRODUCTS)
    if not args.native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
        os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]],
                  {**os.environ, **{k: values[k] for k in PLUS}, "V5_API_LIB": sysconfig.get_path("purelib")})
    sys.path.append(os.environ["V5_API_LIB"])
    import hdf5plugin  # noqa: F401
    from app.backtest_center.plus_bundle_access import bundle_access
    from scripts.research.subing_atr_breadth import PRODUCTS

    failed = []
    for product in (PRODUCTS if args.check == ["all"] else args.check):
        bundle = bundle_for(product, Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"]))
        with bundle_access(bundle), localcontext() as ctx:
            ctx.prec = 28
            try:
                inputs = load(product, bundle)
                check(list(attention(product)) == [r["trading_day"] for r in inputs[2]], "ATTENTION_DAYS")
                print("VERIFIED", product, len(inputs[0]), len(inputs[3]), flush=True)
                del inputs
            except Exception as exc:
                blocked(product, exc)
                failed.append(product)
            gc.collect()
    check(not failed, "BLOCKED_" + "_".join(failed))


if __name__ == "__main__":
    main()
