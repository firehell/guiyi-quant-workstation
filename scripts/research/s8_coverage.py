"""Recheck sprint-43 gaps on the same inputs. Never replace a frozen research run."""

import csv
from datetime import date
from decimal import localcontext
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys
import sysconfig
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/sprint8/coverage"
BASE = ROOT / "output/sprint43"
P1 = ROOT / "output/phase1-donchian-202612"


def require(ok, code):
    if not ok:
        raise ValueError(code)


def save(name, rows):
    with NamedTemporaryFile(
        "w", dir=OUT, delete=False, newline="", encoding="utf-8-sig"
    ) as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    Path(f.name).replace(OUT / name)


def matrix():
    with (BASE / "matrix.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    products = (ROOT / "data/universe/active_products.txt").read_text().upper().split()
    expected = {
        (s, p, t)
        for s in ("htdy", "subing", "donchian")
        for p in products
        for t in ("1", "2")
    }
    require(
        len(rows) == len(expected) == 258
        and {(r["strategy"], r["product"], r["ticks"]) for r in rows} == expected,
        "SCOPE",
    )
    return rows


def refresh_indexes():
    from phase1_donchian_inputs import prepare
    from app.backtest_center.codec import digest

    codes = {}
    for p in ("ic", "im"):
        try:
            data = prepare(p, "60m", date(2026, 11, 16), date(2026, 12, 1))
        except Exception as exc:
            if not getattr(exc, "code", None):
                raise
            codes[p] = exc.code
        else:
            target = OUT / (p + ".json")
            raw = json.dumps(dict(payload=data, sha256=digest(data))).encode()
            if not target.exists():
                with target.open("xb") as f:
                    f.write(raw)
            require(target.read_bytes() == raw, "INDEX_DRIFT")
    return codes


def retry(bundle, indexes):
    import phase1_donchian_native as ch
    from app.backtest_center.codec import digest
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.plus_reconcile import MONEY_CONTEXT
    from phase1_donchian_verify import verify

    results = []
    for row in matrix():
        if row["strategy"] != "donchian" or row["status"] != "BLOCKED":
            continue
        p, tick = row["product"].lower(), int(row["ticks"])
        stem = "scope-" + p + "-60m"
        proof = json.loads((P1 / (stem + "-eligibility.json")).read_bytes())
        rec = dict(
            product=p,
            ticks=tick,
            prior=row["reason"],
            status="BLOCKED",
            reason="",
            input_sha="",
            run_id="",
            artifact="",
            sha256="",
            days="",
            fills="",
            net="",
        )
        results.append(rec)
        if p in indexes:
            rec["reason"] = indexes[p]
            continue
        path = OUT / (p + ".json") if p in ("ic", "im") else P1 / (stem + "-input.json")
        packet = json.loads(path.read_bytes())
        data = packet["payload"]
        rec["input_sha"] = key = digest(data)
        require(
            key == packet["sha256"]
            and (p in ("ic", "im") or key == proof["sha256"])
            and (
                data["product"],
                data["frequency"],
                data["since"],
                data["through"],
                len(data["rank1"]),
            )
            == (p, "60m", "2026-11-16", "2026-12-01", 12),
            "P1_INPUT_DRIFT",
        )
        try:
            run = ch.simulate(
                data, key, ch.VARIANTS[0], "both", {1: 0, 2: 3}[tick], bundle
            )
            name = OUT / (run["run_id"] + ".json.gz")
            raw = gzip.compress(
                json.dumps(run, separators=(",", ":")).encode(), mtime=0
            )
            if not name.exists():
                with NamedTemporaryFile(dir=OUT) as f:
                    f.write(raw)
                    f.flush()
                    os.link(f.name, name)
            require(raw == name.read_bytes(), "RUN_DRIFT")
            rec.update(
                run_id=run["run_id"],
                artifact=name.name,
                sha256=hashlib.sha256(raw).hexdigest(),
            )
            if "diagnostic" in run["result"]:
                rec["reason"] = run["result"]["diagnostic"]
            else:
                with localcontext(MONEY_CONTEXT):
                    info = verify(name, path, bundle)
                require(info["days"] == 12, "COVERAGE")
                rec.update(
                    status="COMPLETED",
                    days=12,
                    fills=info["fills"],
                    net=info["net_cny"],
                )
        except BacktestError as exc:
            rec["reason"] = exc.code
        print(p, tick, rec["reason"] or rec["status"], flush=True)
    require(len(results) == 58, "PREVIOUS_SCOPE")
    save("donchian.csv", results)


def extension(bundle):
    import h5py
    from app.backtest_center.codec import digest
    from app.backtest_center.plus_inputs import _day
    from app.backtest_center.plus_costs import reviewed_cost_path
    from htdy_portfolio_native import PRODUCTS, archived_contract

    rows = []
    for window in ("extension", "post"):
        anchor = None
        start, end, count = (
            ("2026-04-01", "2026-12-02", 165)
            if window == "extension"
            else ("2026-12-03", "2026-12-18", 12)
        )
        for p in (*PRODUCTS, "jm"):
            path = ROOT / (
                "output/paired-oos-20261218/post-" + p + ".json"
                if window == "post"
                else "output/htdy60-43-3y-20261215/" + p + ".json"
            )
            packet = json.loads(path.read_bytes())
            data = packet["payload"]
            require(
                packet["sha256"] == digest(data) and data["product"] == p,
                "EXTENSION_DRIFT",
            )
            ownership = [
                (r["trading_day"], r["contract"])
                for r in data["rank1"]
                if start <= r["trading_day"] <= end
            ]
            calendar = [d for d, _ in ownership]
            require(
                len(calendar) == count
                and calendar == sorted(set(calendar))
                and (calendar[0], calendar[-1]) == (start, end)
                and (not anchor or calendar == anchor),
                "EXTENSION_CALENDAR",
            )
            anchor = calendar
            for d, contract in ownership:
                require(
                    [
                        segment["contract"]
                        for segment in data["segments"]
                        if segment["start"] <= d <= segment["end"]
                    ]
                    == [contract]
                    and d in data["sessions"],
                    "EXTENSION_OWNER",
                )
            for part in data["segments"]:
                c = part["contract"]
                if part["through"] < start:
                    continue
                days = {
                    d
                    for d in data["sessions"]
                    if part["warmup"] <= d <= part["through"]
                }
                file = bundle / "h5/future" / (c + ".h5")
                observed = set()
                if file.is_file():
                    with h5py.File(file, "r") as h:
                        observed = {str(_day(e["date"])) for e in h["index"][:]}
                costs = (
                    reviewed_cost_path(c)
                    if p == "jm"
                    else archived_contract().reviewed_cost_path(c, historical=True)
                )
                dated = set()
                if costs and costs.is_file():
                    dated = {
                        r["trading_date"]
                        for r in json.loads(costs.read_bytes())["rows"]
                        if r["contract"] == c
                    }
                target = {d for d in days if d >= max(start, part["start"])}
                rows.append(
                    dict(
                        window=window,
                        product=p,
                        contract=c,
                        warmup_start=part["warmup"],
                        target_start=min(target),
                        through=part["through"],
                        source=packet["sha256"],
                        index_days_missing=len(days - observed),
                        active_and_roll_days_missing=len(target - observed),
                        warmup_days_missing=len(days - target - observed),
                        missing_dates=" ".join(sorted(days - observed)),
                        cost_days_missing=len(target - dated),
                        cost_last=max(dated, default=""),
                    )
                )
    save("extension.csv", rows)


def main():
    if not OUT.exists():
        OUT.mkdir(parents=True)
    require(OUT.resolve() == OUT, "OUTPUT")
    if sys.argv[1:] == [] or sys.argv[1:] == ["--coverage-only"]:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory

        indexes = refresh_indexes() if len(sys.argv) == 1 else None
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
        os.execve(
            exe,
            [exe, "-B", "-u", __file__, "native", json.dumps(indexes)],
            {
                **os.environ,
                **{k: values[k] for k in PLUS},
                "HTDY_API_LIB": sysconfig.get_path("purelib"),
            },
        )
    sys.path.append(os.environ["HTDY_API_LIB"])
    from app.backtest_center.plus_bundle_access import bundle_access

    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    with bundle_access(bundle):
        if sys.argv[2] != "null":
            retry(bundle, json.loads(sys.argv[2]))
        extension(bundle)


if __name__ == "__main__":
    main()
