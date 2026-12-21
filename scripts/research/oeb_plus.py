"""Audit or replay fixed option legs with the workstation's offline Plus interpreter."""

import argparse
import gzip
from hashlib import sha256
import json
import os
from datetime import date, datetime, timedelta
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import sysconfig
from tempfile import NamedTemporaryFile

if __name__ == "__main__" and sys.argv[1:2] == ["--native"]:
    sys.path.append(os.environ["OEB_API_LIB"])

from app.backtest_center.codec import digest, encode
from app.backtest_center.plus_reconcile import MONEY_CONTEXT

ROOT = Path(__file__).resolve().parents[2]
CASH = D("1000000")
MULTIPLIERS = {"ma": 10, "p": 10, "ag": 15}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def local_file(path, *, new=False):
    path = Path(path).absolute()
    require(
        path.is_relative_to(ROOT / "output") and path.resolve() == path,
        "OPTION_LOCAL_PATH",
    )
    if new:
        require(not path.exists() and path.parent.is_dir(), "OPTION_NEW_FILE_REQUIRED")
    else:
        require(path.is_file(), "OPTION_INPUT_MISSING")
    return path


def publish(path, raw):
    target = local_file(path, new=True)
    with NamedTemporaryFile(dir=target.parent) as stage:
        stage.write(raw)
        stage.flush()
        os.fsync(stage.fileno())
        os.link(stage.name, target)


def clock(text):
    value = datetime.fromisoformat(text)
    require(value.utcoffset() in (None, timedelta(hours=8)), "OPTION_TIMEZONE")
    return value.replace(tzinfo=None)


def check_case(case):
    x = case["x"]
    opening, expiry, last = map(date.fromisoformat, (x["day"], x["expiry"], x["last"]))
    require(
        opening <= last <= expiry
        and x["p"] in MULTIPLIERS
        and D(x["mult"]) == MULTIPLIERS[x["p"]],
        "OPTION_TERMS",
    )
    require(
        x["u"][:-4] == x["p"].upper()
        and x["u"][-4:].isdigit()
        and x["cp"] in ("C", "P")
        and x["option"] == x["u"] + x["cp"] + str(int(D(x["strike"])))
        and D(x["strike"]) == int(D(x["strike"])) > 0,
        "OPTION_CONTRACT",
    )
    entry, exit_at = clock(x["entry"]), clock(x["exit"])
    require(
        clock(x["signal"]) < entry < clock(case["buy"]["at"]) < exit_at,
        "OPTION_SIGNAL_CLOCK",
    )
    marks = case["marks"]
    require(
        bool(marks) == (opening != last)
        and (not marks or min(marks) == x["day"])
        and all(
            opening <= date.fromisoformat(day) < last and D(str(value)) > 0
            for day, value in marks.items()
        ),
        "OPTION_MARKS",
    )
    left = 0
    previous = entry
    previous_order = entry
    day = x["day"]
    for i, r in enumerate([case["buy"], *case["sells"]]):
        qty = r["qty"] if i else case["qty"]
        side = "bid" if i else "ask"
        require(
            type(qty) is int
            and type(r["bv"]) is int
            and type(r["av"]) is int
            and min(r["bv"], r["av"]) > 0
            and 0 < qty <= r["bv" if i else "av"]
            and r["status"] == "OK",
            "OPTION_DEPTH",
        )
        value = D(str(r["px"]))
        require(
            0 < D(str(r["bid"])) <= D(str(r["ask"]))
            and value == D(str(r[side]))
            and D(str(r["down"])) <= value <= D(str(r["up"])),
            "OPTION_PRICE",
        )
        stamp = clock(r["at"])
        order = clock(r["order"]) if i else entry
        require(
            previous < stamp
            and order < stamp
            and (order == previous_order or order > previous)
            and (order >= exit_at if i else stamp - entry <= timedelta(seconds=60))
            and abs((stamp - order).total_seconds() - r["delay"]) < 0.000001,
            "OPTION_FILL_CLOCK",
        )
        if i:
            require(
                day <= r["day"] <= x["last"]
                and (r["day"] == x["last"] or r["day"] in marks),
                "OPTION_FILL_DAY",
            )
            day = r["day"]
        previous = stamp
        previous_order = order
        left += -qty if i else qty
        require(left >= 0, "OPTION_OVERSELL")
    require(left == 0 and day == x["last"], "OPTION_OPEN_POSITION")


def read_cases(path, pin):
    raw = local_file(path).read_bytes()
    require(sha256(raw).hexdigest() == pin, "OPTION_LEGS_CHANGED")
    cases = json.loads(raw)
    identifiers = {c["x"]["id"] for c in cases}
    require(
        cases and all(identifiers) and len(identifiers) == len(cases), "OPTION_CASE_ID"
    )
    for case in cases:
        check_case(case)
    return cases


def reconcile(cases, results):
    """Check actual native callbacks independently against each fixed order and quote."""
    ids = set()
    for case, row in zip(cases, results, strict=True):
        x = case["x"]
        require(row["id"] == x["id"] and row["level"] == x["level"], "OPTION_RESULT_ID")
        cash = CASH
        for i, (quote, fill) in enumerate(
            zip([case["buy"], *case["sells"]], row["fills"], strict=True)
        ):
            qty = quote["qty"] if i else case["qty"]
            price = D(str(quote["px"]))
            fee = D("2") if x["p"] == "ag" else D("0.5")
            if i and quote["day"] == x["day"] and x["p"] != "p":
                fee = D(0)
            cash += price * qty * D(x["mult"]) * (1 if i else -1) - fee * qty
            require(
                fill["id"]
                and fill["id"] not in ids
                and fill["contract"] == x["option"]
                and fill["side"] == ("SELL" if i else "BUY")
                and clock(fill["at"]) == clock(quote["at"])
                and fill["qty"] == qty
                and D(fill["price"]) == price
                and D(fill["fee"]) == fee * qty
                and D(fill["cash"]) == cash,
                "OPTION_FILL_MISMATCH",
            )
            ids.add(fill["id"])
        require(D(row["net"]) == cash - CASH, "OPTION_NET_MISMATCH")
    return len(ids)


def verify(path, pin, cases):
    snap = json.loads(gzip.decompress(local_file(path).read_bytes()))
    meta = snap["snapshot"]
    require(
        meta["legs"] == pin
        and meta["n"] == len(cases)
        and meta["plus"] == "4.5.0"
        and meta["matcher"] == "OptionCounterPartyMatcher"
        and digest(meta) == snap["run_id"]
        and digest(snap["result"]) == snap["sha"],
        "OPTION_ARCHIVE_MISMATCH",
    )
    return reconcile(cases, snap["result"])


def run(args, native):
    if args.action == "replay":
        local_file(args.output, new=True)
        if not native:
            from app.api.workstation_settings import PLUS, PROFILE, profile
            from app.runtime_handover import runtime_directory

            values, _ = profile(runtime_directory() / PROFILE)
            exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
            env = {
                **os.environ,
                **{k: values[k] for k in PLUS},
                "OEB_API_LIB": sysconfig.get_path("purelib"),
            }
            os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)
    cases = read_cases(args.legs, args.sha256)
    if args.reference:
        count = verify(args.reference, args.sha256, cases)
        print("archive ok", len(cases), count, flush=True)
    if args.action == "verify":
        return
    from scripts.research import oeb_matcher

    symbols = {c["x"][field] for c in cases for field in ("u", "option")}
    meta = oeb_matcher.instruments(
        Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"]), symbols
    )
    files = [Path(__file__), Path(oeb_matcher.__file__)]
    sources = [sha256(path.read_bytes()).hexdigest() for path in files]
    results = [oeb_matcher.execute(meta, case) for case in cases]
    count = reconcile(cases, results)
    require(
        sources == [sha256(path.read_bytes()).hexdigest() for path in files],
        "OPTION_SOURCE_CHANGED",
    )
    identity = dict(
        legs=args.sha256,
        source=sources[0],
        adapter=sources[1],
        plus=oeb_matcher.rqalpha_plus.__version__,
        matcher="OptionCounterPartyMatcher",
        n=len(cases),
    )
    report = dict(
        run_id=digest(identity), snapshot=identity, sha=digest(results), result=results
    )
    publish(args.output, gzip.compress(encode(report).encode(), mtime=0))
    print("replay ok", len(cases), count)


def main():
    native = sys.argv[1:2] == ["--native"]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "replay"))
    parser.add_argument("--legs", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(sys.argv[2:] if native else sys.argv[1:])
    if args.action == "verify" and (not args.reference or args.output):
        parser.error("verify requires --reference and no --output")
    if args.action == "replay" and not args.output:
        parser.error("replay requires --output")
    try:
        with localcontext(MONEY_CONTEXT):
            run(args, native)
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, ValueError) and str(exc).startswith("OPTION_")
            else type(exc).__name__
        )
        raise SystemExit("OPTION_RESEARCH_FAILED " + reason) from None


if __name__ == "__main__":
    main()
