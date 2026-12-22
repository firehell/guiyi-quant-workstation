"""Read the 20 archived, common-window physical inputs and derive strictly pre-open labels."""
import argparse
from datetime import datetime
from decimal import localcontext
import gc
import json
import os
from pathlib import Path
import sys
import sysconfig

from app.backtest_center.codec import digest, encode

OUTPUT = Path(__file__).resolve().parents[2] / "output" / "subing-course-20261222"
ATTENTION_PIN = "8e7f89ad1a5aca193300894b156d723b4dfa8ea8baaea9acd9858cd32377d3a9"
AT = datetime.fromisoformat


def check(condition, reason):
    if not condition:
        raise ValueError("SUBING_COURSE_" + reason)


def bundle_for(product, current: Path) -> Path:
    from scripts.research import subing_atr_breadth as breadth, subing_v5_revision as revision

    check(product in breadth.PRODUCTS, "PRODUCT")
    if product in revision.PRODUCTS:
        return revision.BUNDLE
    return current.parent / ".guiyi-plus-step2-20261203-9j9bq2bb" / "bundle"


def load(product, bundle):
    """The caller holds bundle_access for preflight and the lifetime of the native account."""
    from scripts.research import subing_atr_breadth as breadth, subing_v5_batch as batch
    from scripts.research import subing_v5_revision as revision, subing_v5_transfer as transfer
    from scripts.research.subing_v5_universe import scope

    ids, manifests = breadth.evidence()
    check(product in manifests and bundle.resolve() == bundle, "SCOPE")
    uid = ids[product + "/1"]
    snapshot, _ = breadth.load(uid, breadth.GATES / "subing/output/subing-v5-universe/runs")
    item = scope()[product]
    if product in revision.PRODUCTS:
        item = dict(item, revision=revision.VERIFIED)
    check(snapshot["source"] == item["uid"] and snapshot["product"] == product
          and snapshot["rank"] == item["rank"] == manifests[product]["rank"]
          and snapshot["factors"] == manifests[product]["pins"]
          and (item["start"], item["end"]) == ("2023-01-03", "2024-03-29"), "ORIGIN")
    specs, segments, rank = transfer.inputs(product, bundle, selected=item)
    files = [[cfg.contract, packet.slice_hash, cost.artifact_sha256, cost.rows_sha256]
             for cfg, packet, cost in specs]
    check(files == snapshot["files"] and digest(rank) == snapshot["rank"], "PREFLIGHT")
    minutes, _, physical, pins = batch.attach(product, item, specs, rank, directory=breadth.directory(product))
    check(pins == snapshot["minutes"] and {c: part.identity for c, part in physical.items()} == snapshot["factors"],
          "MINUTE_IDENTITY")
    return specs, segments, rank, minutes, physical


def preopen(returns, opens, sectors):
    """Use only prior completed trading days. Missing initial history stays explicitly unknown."""
    from scripts.research.subing_atr_breadth import active_names

    check(returns.keys() == opens.keys() == sectors.keys() and sectors, "UNIVERSE")
    days = sorted(next(iter(opens.values())))
    check(all(list(book) == days and set(returns[p]) == set(days) for p, book in opens.items()), "CALENDAR")
    attention = {p: {} for p in sectors}
    history = []
    for day in days:
        prefix = history[-5:]
        known = max((item[2] for item in prefix), default=None)
        for p, sector in sectors.items():
            check(known is None or known < opens[p][day], "PREOPEN_CLOCK")
            hits = sum(p in item[1] for item in prefix) if len(prefix) == 5 else None
            side = None
            if prefix:
                peers = [prefix[-1][0][q] for q in sectors if q != p and sectors[q] == sector]
                if sum(x > 0 for x in peers) * 2 > len(peers):
                    side = "LONG"
                elif sum(x < 0 for x in peers) * 2 > len(peers):
                    side = "SHORT"
            attention[p][day] = dict(hits=hits, active=None if hits is None else hits >= 2,
                                     sector_side=side, known_at=known.isoformat() if known else None)
        moves = {p: values[day][0] for p, values in returns.items()}
        clocks = [values[day][1] for values in returns.values()]
        check(all(clocks) and None not in moves.values(), "MISSING_DAILY")
        history.append((moves, active_names(moves), max(clocks)))
    return attention


def prepare():
    from app.market_data.product_taxonomy import load_product_taxonomy
    from scripts.research import subing_atr_breadth as breadth

    _, manifests = breadth.evidence()
    scope = json.loads((breadth.ARCHIVE / "scope.json").read_bytes())
    taxonomy = load_product_taxonomy()
    sectors = {p: taxonomy[p].sector for p in breadth.PRODUCTS}
    opens, returns = {}, {}
    with localcontext() as ctx:
        ctx.prec = 28
        for p in breadth.PRODUCTS:
            _, returns[p], _ = breadth.market(p, manifests[p], scope[p])
            rank, *_ = breadth.source(p, scope[p])
            opens[p] = {r["trading_day"]: AT(r["first_session_open"]) for r in rank}
        result = preopen(returns, opens, sectors)
    pin = digest(result)
    print("ATTENTION", pin, len(result), sum(map(len, result.values())))
    check(pin == ATTENTION_PIN, "ATTENTION_DRIFT")
    from scripts.research.subing_v5_universe import seal
    path = OUTPUT / (pin + ".json")
    check(path.resolve() == path, "CACHE_PATH")
    seal(path, encode(result).encode())


def attention(product):
    """Verified immutable cache built once with scripts/run_research.py and this script."""
    path = OUTPUT / (ATTENTION_PIN + ".json")
    check(path.resolve() == path and path.is_file(), "PREPARE_ATTENTION_FIRST")
    table = json.loads(path.read_bytes())
    check(digest(table) == ATTENTION_PIN and product in table, "ATTENTION_IDENTITY")
    return table[product]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", nargs="+")
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    if not args.check:
        return prepare()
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

    for product in args.check:
        bundle = bundle_for(product, Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"]))
        with bundle_access(bundle), localcontext() as ctx:
            ctx.prec = 28
            inputs = load(product, bundle)
            check(list(attention(product)) == [r["trading_day"] for r in inputs[2]], "ATTENTION_DAYS")
            print("VERIFIED", product, len(inputs[0]), len(inputs[3]), flush=True)
            del inputs
            gc.collect()


if __name__ == "__main__":
    main()
