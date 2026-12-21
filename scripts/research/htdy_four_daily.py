"""FOUR644 independent Plus replay, from its original activation to one closed trading day."""

import argparse
import fcntl
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import traceback
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "output" / "htdy-four644-daily"
FIRST = date(2026, 12, 21)
SYMBOLS = ("eb", "oi", "pk", "ur")
ENGINE = "6e06969704c5d790b6aa736e3f941c54a3fe993b"


def verify_sources():
    """Signal generation runs in the API Python, before exec of the frozen Plus engine."""
    for name in (
        "scripts/research/phase1_htdy_repaint.py",
        "packages/quant-core/guiyi_quant/indicators/htdy_original.py",
        "scripts/research/htdy_universe.py",
        "scripts/research/htdy_portfolio.py",
        "scripts/research/htdy_portfolio_native.py",
    ):
        path = ROOT / name
        raw = subprocess.run(
            ["/usr/bin/git", "-C", str(ROOT), "show", ENGINE + ":" + name], check=True, capture_output=True
        ).stdout
        check(path.resolve() == path and path.read_bytes() == raw, "FROZEN_SOURCE_DRIFT")


def check(ok, code):
    if not ok:
        raise ValueError(code)


def coverage(feed, packets):
    """Read back each physical segment through its last execution day, including roll exits."""
    from app.backtest_center.plus_inputs import SHANGHAI

    targets = {}
    for p, packet in packets.items():
        seen = set()
        for seg in packet["segments"]:
            c = seg["contract"]
            check(re.fullmatch(p.upper() + r"[0-9]{4}", c) and c not in seen, "CONTRACT_SCOPE")
            seen.add(c)
            through = date.fromisoformat(seg["through"])
            ends = feed._day(through).ends[p, "1m"]
            targets.setdefault(through, {})[c] = tuple(t.astimezone(SHANGHAI) for t in ends)
    return targets


def stage_bundle(folder, by_date, values, *, fetch):
    with TemporaryDirectory(prefix="inputs-", dir=folder) as stage:
        prepare_bundle(folder, by_date, values, fetch, Path(stage))


def prepare_bundle(folder, by_date, values, fetch, stage):
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.plus_bundle_access import bundle_access
    from app.backtest_center.plus_bundle_update import (
        _ENV,
        _readback,
        _sdk,
        _validate_tree,
    )

    active = Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"])
    python = Path(values["GUIYI_BACKTEST_PLUS_PYTHON"])
    target = folder / "bundle"
    targets = {c for contracts in by_date.values() for c in contracts}

    def verify(bundle):
        _validate_tree(bundle)
        return {str(day): _readback(python, bundle, day, group) for day, group in by_date.items()}

    if target.exists():
        print("verified", verify(target))
        return
    local = stage / "bundle"
    (local / "h5/future").mkdir(parents=True)
    (local / "algo").mkdir()
    with bundle_access(active):
        check(active.resolve() == active, "UNSAFE_SOURCE")
        for f in list(active.iterdir()) + [active / "h5/future" / (c + ".h5") for c in targets]:
            if f.is_file() and f.suffix in {".pk", ".h5", ".npy", ".json", ".pkl"}:
                dest = local / f.relative_to(active)
                check(f.resolve() == f and dest.resolve() == dest, "UNSAFE_SOURCE")
                if subprocess.run(["/bin/cp", "-c", str(f), str(dest)], capture_output=True).returncode:
                    shutil.copyfile(f, dest)
    try:
        counts = verify(local)
    except BacktestError as exc:
        if not fetch or exc.code not in {
            "PLUS_EXECUTION_MINUTE_COVERAGE_MISSING",
            "PLUS_EXECUTION_MINUTES_MISSING",
            "PLUS_TRADING_CALENDAR_COVERAGE_MISSING",
            "PLUS_PHYSICAL_DAILY_FACTS_MISSING",
        }:
            raise
        env = {k: os.environ[k] for k in _ENV if k in os.environ}
        env.update(
            PATH=f"{python.parent}:{os.defpath}",
            RQSDK_LICENSE=values["RQSDK_LICENSE"],
            RQDATAC_CONF=values["RQSDK_LICENSE"],
        )
        print("refresh isolated SDK input", sorted(targets))
        _sdk(python.with_name("rqsdk"), stage, tuple(sorted(targets)), env)
        counts = verify(local)
    check(not os.path.lexists(target), "STAGED_BUNDLE_EXISTS")
    local.rename(target)
    print("Plus", counts)


def save(path, data):
    check(path.resolve() == path and BASE in path.parents, "OUTPUT_PATH")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists():
        check(path.read_bytes() == data, "OUTPUT_CONFLICT")
        return
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    try:
        os.link(f.name, path)
    finally:
        Path(f.name).unlink()


def add_signals(rows, segments, owners, activated):
    from scripts.research.phase1_htdy_repaint import outputs

    signals = []
    for i, b in enumerate(rows):
        if b.trading_day < FIRST or b.bar_end <= activated:
            continue
        matches = [
            x.contract.upper() for x in segments if x.start_trading_day <= b.trading_day <= x.end_trading_day
        ]
        check(i >= 31 and matches == [owners[b.trading_day]], "PREFIX_OR_OWNER")
        signals.append([i, matches[0], list(outputs(rows[i - 31 : i + 1], 31))])
    return signals


def build_inputs(feed, end, activated):
    from app.backtest_center.codec import digest
    from app.backtest_center.selection import _dated_sessions
    from app.market_data.aggregation import expected_intraday_ends
    from app.market_data.domain import (
        ActualDominantTradingDayQuery,
        BarFrequency,
        ContractTradingDayQuery,
    )

    result = {}
    for p in SYMBOLS:
        with feed._market() as (m, _):
            calendar = [
                d
                for d, opened in m.catalog.calendar_days(
                    p, FIRST - timedelta(days=45), end + timedelta(days=15)
                )
                if opened
            ]
            days = [d for d in calendar if FIRST <= d <= end]
            check(days and days[0] == FIRST and days[-1] == end and calendar[-1] > end, "TRADING_DAYS")
            mapping = m.main_contracts(symbol=p, since=FIRST, through=end)
            check([x.trade_date for x in mapping] == days, "MAPPING")
            rank = [dict(trading_day=str(x.trade_date), contract=x.contract.upper()) for x in mapping]
            segments = []
            for x in rank:
                if not segments or segments[-1]["contract"] != x["contract"]:
                    if segments:
                        segments[-1]["through"] = x["trading_day"]
                    segments.append(dict(contract=x["contract"], start=x["trading_day"]))
                segments[-1].update(end=x["trading_day"], through=x["trading_day"])
            sessions = {}
            for seg in segments:
                idx = calendar.index(date.fromisoformat(seg["start"]))
                n = 0
                while n < 32:
                    idx -= 1
                    check(idx >= 0, "WARMUP_MISSING")
                    n += len(
                        expected_intraday_ends(m.session_windows(symbol=p, trading_day=calendar[idx]), "60m")
                    )
                lo = calendar[idx]
                seg["warmup"] = str(lo)
                for d in calendar[idx : calendar.index(date.fromisoformat(seg["through"])) + 1]:
                    sessions[str(d)] = _dated_sessions(m, p, d)
                bars = m.query_contract_trading_days(
                    ContractTradingDayQuery(
                        p, seg["contract"], BarFrequency.H1, lo, date.fromisoformat(seg["end"])
                    )
                ).bars
                seg["signal_bars"] = [
                    [b.bar_end.isoformat(), *[str(getattr(b, k)) for k in ("open", "high", "low", "close")]]
                    for b in bars
                ]
            rs = m.query_actual_dominant_trading_days(
                ActualDominantTradingDayQuery(
                    p, BarFrequency.H1, date.fromisoformat(segments[0]["warmup"]), end
                )
            )
            rows = rs.bars
            owners = {d: x["contract"] for d, x in zip(days, rank, strict=True)}
            hist = [
                [
                    b.bar_end.isoformat(),
                    str(b.trading_day),
                    *[str(getattr(b, k)) for k in ("open", "high", "low", "close", "volume")],
                ]
                for b in rows
            ]
            signals = add_signals(rows, rs.resolved_contract_segments, owners, activated)
            want = [
                t
                for d in days
                for t in expected_intraday_ends(m.session_windows(symbol=p, trading_day=d), "60m")
                if t > activated
            ]
            check([rows[i].bar_end for i, _, _ in signals] == want, "SIGNAL_GRID")
            result[p] = dict(
                product=p,
                frequency="60m",
                since=str(FIRST),
                through=str(end),
                rank1=rank,
                segments=segments,
                history=hist,
                signals=signals,
                sessions=sessions,
                mapping_sha256=digest(rank),
                successor=str(calendar[calendar.index(end) + 1]),
            )
            print("input", p, len(rows), len(signals), [(i, c, v) for i, c, v in signals if v][-5:])
    check(len({tuple(x["trading_day"] for x in v["rank1"]) for v in result.values()}) == 1, "CALENDAR_DRIFT")
    return result


def rate_window(packet, part):
    dates = [x["trading_day"] for x in packet["rank1"]] + [packet["successor"]]
    return dates[dates.index(part["start"]) : dates.index(part["through"]) + 2]


def parameters(folder, packets, fetch):
    from contextlib import redirect_stderr, redirect_stdout
    from xml.etree import ElementTree

    from app.backtest_center.codec import encode
    from app.market_data.rqdata_adapter import RQDataClient
    from app.private_settings import load_private_execution_settings
    from app.runtime_handover import runtime_directory

    from scripts.research.htdy_forward_terms import _fetch, _urls
    from scripts.research.subing_model_facts import FIELDS, public_value

    client = None
    for d in (date.fromisoformat(x["trading_day"]) for x in packets["pk"]["rank1"]):
        for url in _urls(d):
            path = folder / "czce" / (str(d) + url[-4:])
            check(path.resolve() == path, "UNSAFE_DOCUMENT")
            if path.is_file():
                continue
            check(fetch, "MISSING_EXCHANGE_DOCUMENT")
            code, raw = _fetch(url)
            check(code == "OK", "CZCE_" + code)
            check(
                ElementTree.fromstring(raw).tag == "Contracts"
                if url.endswith("xml")
                else str(d) in raw.decode("utf-8-sig").splitlines()[0],
                "BAD_DOCUMENT",
            )
            save(path, raw)
    for packet in packets.values():
        for part in packet["segments"]:
            c = part["contract"]
            dates = rate_window(packet, part)
            path = folder / "rates" / (c + ".json")
            check(path.resolve() == path, "UNSAFE_RATES")
            if not path.is_file():
                check(fetch, "MISSING_RATES")
                with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
                    if client is None:
                        client = RQDataClient(
                            settings=load_private_execution_settings(runtime_directory() / "project.env")[0]
                        )
                    raw = client.api.futures.get_trading_parameters(
                        c, start_date=part["start"].replace("-", ""), end_date=dates[-1].replace("-", "")
                    )
                rows = []
                for x in raw.reset_index().to_dict("records"):
                    check(x["order_book_id"] == c, "RATES_IDENTITY")
                    row = {
                        k: public_value(v)
                        for k, v in x.items()
                        if k
                        in FIELDS + ["min_order_quantity", "max_order_quantity", "trade_unit", "price_unit"]
                    }
                    rows.append(dict(row, contract=c, trading_date=str(x["trading_date"])[:10]))
                check([r["trading_date"] for r in rows] == dates, "MISSING_SETTLEMENT_MARGIN")
                save(path, encode(rows).encode())
            rows = json.loads(path.read_bytes())
            check(
                [r["trading_date"] for r in rows] == dates and all(r["contract"] == c for r in rows),
                "RATES_WINDOW",
            )
            print(
                "rates",
                c,
                rows[0]["trading_date"],
                rows[-1]["trading_date"],
                rows[0]["min_order_quantity"],
                rows[0]["max_order_quantity"],
                rows[0]["open_commission"],
            )


def launch(folder, values):
    from app.api.workstation_settings import PLUS

    exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    lib = sysconfig.get_path("purelib")
    env = {
        **os.environ,
        **{k: values[k] for k in PLUS},
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(folder / "bundle"),
        "API_LIB": lib,
        "HTDY_API_LIB": lib,
        "OPENBLAS_NUM_THREADS": "1",
    }
    os.execve(exe, [exe, "-B", "-u", str(Path(__file__).resolve()), "--native", folder.name], env)


def native(day):
    """Restore the exact research engine. Keep market and account data outside this archive."""
    import io
    import tarfile

    folder = BASE / str(day)
    check(folder.resolve() == folder and day >= FIRST and __debug__, "UNSAFE_NATIVE")
    tree = subprocess.run(
        [
            "/usr/bin/git",
            "-C",
            str(ROOT),
            "archive",
            ENGINE,
            "services/quant-api/app",
            "packages/quant-core/guiyi_quant",
            "data/universe",
        ],
        check=True,
        capture_output=True,
    ).stdout
    with TemporaryDirectory(dir=folder) as work:
        with tarfile.open(fileobj=io.BytesIO(tree)) as archive:
            archive.extractall(work, filter="data")
        sys.path[:0] = [str(Path(work) / p) for p in ("services/quant-api", "packages/quant-core")]
        sys.path.append(os.environ["HTDY_API_LIB"])
        import app
        import guiyi_quant

        app.__path__ = [str(Path(work) / "services/quant-api/app")]
        check(Path(work) in Path(guiyi_quant.__file__).parents, "NATIVE_PACKAGE")
        run_frozen(folder)


def run_frozen(folder):
    from decimal import Decimal, localcontext
    from types import FunctionType

    import htdy_universe as u

    path = ROOT / "output/htdy-four-v-six-20261220/复算/htdy_four_six.py"
    pin = "7072624af16ba3d257e18984d0eaf7c6f049c6a0aa3cd91e2d4c71fe732f1f02"
    six = u.load_module(path, u.read(path, pin), pin)
    import htdy_portfolio_native as ht

    ht.archived_contract()
    src = six.FOLDER / "htdy_frozen_base.py"
    mod = u.read(src).replace(b"ROOT=Path(__file__).resolve().parents[2]", b"from htdy_universe import ROOT")
    base = sys.modules["htdy_frozen_base"] = u.load_module(src, mod, u.sha(mod))
    import htdy_frozen_rules as w

    check(w.R == six.SRC and w.ROOT == ROOT and w.sha(Path(w.__file__)) == six.fr.RULE, "FROZEN_CONTRACT")
    base.R = w.R = folder
    ad = u.load_module(u.SOURCE / "run.py", u.read(u.SOURCE / "run.py", u.ARCHIVE_SHA), u.ARCHIVE_SHA)
    check(ad.bundle == folder / "bundle", "WRONG_BUNDLE")
    ad.limits = w.limits
    raw = u.read(folder / "INPUTS.json.gz")
    packets = json.loads(gzip.decompress(raw))
    check(set(packets) == set(six.FOUR) == set(SYMBOLS), "WRONG_PRODUCTS")
    days = [x["trading_day"] for x in packets["eb"]["rank1"]]
    check(days[0] == str(FIRST) and days[-1] == folder.name, "WRONG_RANGE")
    driver = u.read(Path(__file__).resolve())
    runs = folder / "runs" / ht.digest([u.sha(driver), u.sha(raw)])
    save(runs / "INPUTS.json.gz", raw)
    save(runs / "htdy_four_daily.py", driver)
    with ht.bundle_access(ad.bundle), localcontext(ht.MONEY_CONTEXT):
        data = {}
        for p in six.FOUR:
            packet = packets[p]
            specs = []
            for seg in packet["segments"]:
                c = ad.contract = seg["contract"]
                cfg = ad.NativeConfig(
                    c,
                    ad.day(seg["warmup"]),
                    ad.day(seg["start"]),
                    ad.day(seg["through"]),
                    Decimal(200000),
                    Decimal(1),
                    0,
                    "historical",
                    signal_frequency="60m",
                    strategy_id="htdy_60m_prefix_research",
                    minimum_order_size=True,
                )
                fact = ad.preflight(
                    cfg,
                    ad.bundle,
                    sessions={
                        k: v for k, v in packet["sessions"].items() if seg["warmup"] <= k <= seg["through"]
                    },
                )
                check(fact.compatibility == six.fr.study["1"]["snapshot"]["engine"], "PLUS_ENGINE_DRIFT")
                fees = w.terms(ad, cfg, fact)
                fees.verify_unchanged()
                check(set(w.limits(cfg, fact, fees)) == set(ad.execution_calendar(cfg, fact)), "LIMITS_DRIFT")
                ht.validate_bars(cfg, fact, seg)
                specs.append((cfg, fact, fees))
            data[p] = (packet, ht.digest(packet), specs)
        execute = FunctionType(
            six.fr.execute.__code__,
            dict(
                vars(six.fr),
                RUNS=runs,
                DRIVER=u.sha(driver),
                params=six.params,
                publish=save,
                period=lambda _: days,
            ),
        )
        execute(ht, ad, w, data, "long", 1)
        index = json.loads(u.read(runs / "long1.json"))
        check(re.fullmatch(r"long1-[0-9a-f]{64}\.json\.gz", index["file"]), "RUN_FILENAME")
        run = runs / index["file"]
        obj = json.loads(gzip.decompress(u.read(run, index["sha256"])))
        check(
            ht.digest(obj["snapshot"]) == index["run_id"] == obj["run_id"]
            and ht.digest(obj["result"]) == obj["sha"]
            and [r["day"] for r in obj["result"]["daily"]] == days
            and obj["snapshot"]["inputs"] == {p: ht.digest(packet) for p, packet in packets.items()},
            "RUN_DRIFT",
        )
        print("RUN", run)


def main():

    ap = argparse.ArgumentParser()
    ap.add_argument("day", type=date.fromisoformat)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--run", action="store_true")
    args = ap.parse_args()
    day = args.day
    check(day >= FIRST, "BEFORE_START")
    folder = BASE / str(day)
    check(folder.resolve() == folder, "UNSAFE_DESTINATION")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The launched Plus process inherits this daily lock, including across execve.
    lock = os.open(folder / ".daily.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        os.set_inheritable(lock, True)
        prepare(day, folder, args)
    finally:
        os.close(lock)


def prepare(day, folder, args):
    from app.api.workstation_settings import PROFILE, profile
    from app.runtime_handover import runtime_directory

    from scripts.research.htdy_forward_feed import FourFeed

    feed = FourFeed()
    try:
        ctx = feed._day(day)
        check(
            set(ctx.contracts) == set(SYMBOLS) and max(max(x) for x in ctx.ends.values()) < datetime.now(UTC),
            "DAY_OPEN",
        )
        from app.backtest_center.codec import encode
        from app.simulation_center.htdy_forward_store import identity

        paper = identity(runtime_directory() / "htdy-four-forward/accounts", four=True)
        check(
            paper["id"] == "617b041333014193bc7fb50fe4c313cd"
            and paper["revision"] == "ebc6e2e3fc0bdf5fca9297367f1ceee38462b790",
            "ACCOUNT_DRIFT",
        )
        from app.simulation_center.htdy_daily import (
            paper_days,
            read_minutes,
            read_native,
        )

        _, marks = paper_days(runtime_directory() / "htdy-four-forward/accounts", paper)
        check(str(day) in marks, "PAPER_NOT_SETTLED")
        record = read_native(paper, str(day), marks[str(day)])
        if record:
            print("ALREADY_PUBLISHED", record["run_id"])
            check("reason" not in read_minutes(paper, str(day), record), "SAME_RUN_MINUTES_REQUIRED")
            return
        verify_sources()
        packets = build_inputs(feed, day, datetime.fromisoformat(paper["activated"]))
        check(
            [r["trading_day"] for r in packets["eb"]["rank1"]] == [s for s in marks if s <= str(day)],
            "SETTLEMENT_WINDOW",
        )
        targets = coverage(feed, packets)
        check(all(packets[p]["rank1"][-1]["contract"] == c for p, c in ctx.contracts.items()), "RANK1_DRIFT")
        values = profile(runtime_directory() / PROFILE)[0]
        save(folder / "INPUTS.json.gz", gzip.compress(encode(packets).encode(), mtime=0))
        stage_bundle(folder, targets, values, fetch=args.fetch)
        parameters(folder, packets, args.fetch)
    finally:
        feed.close()
    if args.run:
        launch(folder, values)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--native"]:
            native(date.fromisoformat(sys.argv[2]))
        else:
            main()
    except Exception as exc:
        code = getattr(exc, "code", None)
        print(
            "STOP",
            type(exc).__name__,
            code or (str(exc) if re.fullmatch(r"[A-Z_0-9]{2,80}", str(exc)) else ""),
            [(Path(t.filename).name, t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-7:]],
        )
        sys.exit(1)
