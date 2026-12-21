"""Materialize just the six Dec 3–18 physical slices. No changes to the registered bundle."""

import json
import os
import sys
import traceback
from contextlib import redirect_stdout, redirect_stderr
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from app.backtest_center.codec import encode, digest
from htdy_portfolio import PRODUCTS, ROOT, require

OUT = ROOT / "output/sprint9/execution"
START, END = "2026-12-03", "2026-12-18"
DAY = date.fromisoformat
TZ = ZoneInfo("Asia/Shanghai")


def seal(name, data):
    path = OUT / name
    require(path.resolve() == path and OUT in path.parents, "PATH")
    path.parent.mkdir(exist_ok=True, parents=True)
    if not path.exists():
        with path.open("xb") as f:
            f.write(data)
    require(path.read_bytes() == data, "DRIFT_" + path.name)


def put(name, obj):
    seal(name, encode(obj).encode())


def read(name):
    path = OUT / name
    require(path.resolve() == path and OUT in path.parents)
    return json.loads(path.read_bytes())


def plan(product):
    require(product in PRODUCTS)
    path = ROOT / f"output/paired-oos-20261218/post-{product}.json"
    require(path.resolve() == path)
    packet = json.loads(path.read_bytes())
    s = packet["payload"]
    days = [r["trading_day"] for r in s["rank1"]]
    require(
        digest(s) == packet["sha256"]
        and s["product"] == product
        and s["frequency"] == "60m"
        and days == sorted(set(days))
        and len(days) == 12
        and (days[0], days[-1]) == (s["since"], s["through"]) == (START, END),
        "PLAN",
    )
    for d, r in zip(days, s["rank1"]):
        require(
            d in s["sessions"]
            and [v["contract"] for v in s["segments"] if v["start"] <= d <= v["end"]]
            == [r["contract"]],
            "OWNER",
        )
    return s


def error(e):
    return (
        type(e).__name__,
        getattr(e, "code", None),
        [
            (Path(f.filename).name, f.lineno)
            for f in traceback.extract_tb(e.__traceback__)[-4:]
        ],
    )


def minutes(bars):
    raw = []
    for b in bars:
        require(
            b.open_interest is not None
            and b.turnover is not None
            and int(b.open_interest) == b.open_interest
        )
        raw.append(
            [
                int(b.bar_end.astimezone(TZ).strftime("%Y%m%d%H%M%S")),
                int(b.trading_day.strftime("%Y%m%d")),
                *[
                    str(getattr(b, k))
                    for k in ("open", "high", "low", "close", "volume", "turnover")
                ],
                int(b.open_interest),
            ]
        )
    require(raw and sorted({r[0] for r in raw}) == [r[0] for r in raw])
    return raw


def market_inputs():
    from scripts.research.subing_adaptive_universe47 import local_market
    from app.market_data.domain import (
        ActualDominantTradingDayQuery,
        ContractTradingDayQuery,
        BarFrequency,
    )
    from phase1_htdy_repaint import outputs
    import copy

    with local_market() as m:
        for p in PRODUCTS:
            s = plan(p)
            for part in s["segments"]:
                c = part["contract"]
                require(c[:-4] == p.upper() and c[-4:].isdigit())
                try:
                    bars = m.query_contract_trading_days(
                        ContractTradingDayQuery(
                            p,
                            c,
                            BarFrequency.M1,
                            DAY(part["warmup"]),
                            DAY(part["through"]),
                        )
                    ).bars
                    put(f"minute/{c}.json", minutes(bars))
                    print("MDS", c, len(bars), flush=True)
                except Exception as e:
                    print("MISSING", c, error(e), flush=True)
                    for d in sorted(s["sessions"]):
                        if part["warmup"] <= d <= part["through"]:
                            try:
                                bars = m.query_contract_trading_days(
                                    ContractTradingDayQuery(
                                        p, c, BarFrequency.M1, DAY(d), DAY(d)
                                    )
                                ).bars
                                put(f"split/{c}-{d}.json", minutes(bars))
                            except Exception as err:
                                print("day missing", c, d, error(err), flush=True)
            for freq in ["60m", "5m"] if p == "zn" else ["60m"]:
                v = copy.deepcopy(s)
                v["frequency"] = freq
                if freq == "5m":
                    for part in v["segments"]:
                        bars = m.query_contract_trading_days(
                            ContractTradingDayQuery(
                                p,
                                part["contract"],
                                BarFrequency(freq),
                                DAY(part["warmup"]),
                                DAY(part["end"]),
                            )
                        ).bars
                        part["signal_bars"] = [
                            [
                                b.bar_end.isoformat(),
                                *[
                                    str(getattr(b, k))
                                    for k in ("open", "high", "low", "close")
                                ],
                            ]
                            for b in bars
                        ]
                res = m.query_actual_dominant_trading_days(
                    ActualDominantTradingDayQuery(
                        p, BarFrequency(freq), DAY(v["segments"][0]["warmup"]), DAY(END)
                    )
                )
                history = [
                    [
                        r.bar_end.isoformat(),
                        str(r.trading_day),
                        *[
                            str(getattr(r, k))
                            for k in ("open", "high", "low", "close", "volume")
                        ],
                    ]
                    for r in res.bars
                ]
                owners = {r["trading_day"]: r["contract"] for r in v["rank1"]}
                sig = []
                for i, b in enumerate(res.bars):
                    if str(b.trading_day) < START:
                        continue
                    require(
                        i >= 31
                        and [
                            x.contract
                            for x in res.resolved_contract_segments
                            if x.start_trading_day <= b.trading_day <= x.end_trading_day
                        ]
                        == [owners[str(b.trading_day)]]
                    )
                    sig.append(
                        [
                            i,
                            owners[str(b.trading_day)],
                            list(outputs(res.bars[i - 31 : i + 1], 31)),
                        ]
                    )
                if freq == "60m":
                    require(
                        s["history"] == history and s["signals"] == sig, "PREFIX_DRIFT"
                    )
                v.update(history=history, signals=sig)
                put(f"signal/{p}-{freq}.json", v)
                print(p, freq, len(sig), flush=True)


def rates():
    from app.private_settings import load_private_execution_settings
    from app.market_data.rqdata_adapter import RQDataClient
    from scripts.research.subing_model_facts import FIELDS, public_value
    from scripts.research.htdy_forward_terms import _fetch, _urls

    settings, _ = load_private_execution_settings(
        Path.home() / "Library/Application Support/GuiyiQuant/project.env"
    )
    with open(os.devnull, "w") as dev:
        with redirect_stdout(dev), redirect_stderr(dev):
            client = RQDataClient(settings=settings)
            days = list(map(str, client.api.get_trading_dates(START, "2026-12-21")))
        require(
            days[:-1] == [x["trading_day"] for x in plan("al")["rank1"]]
            and days[-1] == "2026-12-21"
        )
        put("calendar.json", days)
        for p in PRODUCTS:
            for part in plan(p)["segments"]:
                c = part["contract"]
                require(c[:-4] == p.upper() and c[-4:].isdigit())
                name = f"rates/{c}.json"
                if (OUT / name).exists():
                    continue
                with redirect_stdout(dev), redirect_stderr(dev):
                    frame = client.api.futures.get_trading_parameters(
                        c,
                        start_date=part["start"],
                        end_date=days[days.index(part["through"]) + 1],
                    )
                rows = []
                for r in frame.reset_index().to_dict("records"):
                    require(r["order_book_id"] == c)
                    row = {
                        k: public_value(v)
                        for k, v in r.items()
                        if k
                        in FIELDS
                        + [
                            "min_order_quantity",
                            "max_order_quantity",
                            "trade_unit",
                            "price_unit",
                        ]
                    }
                    rows.append(
                        dict(row, contract=c, trading_date=str(r["trading_date"])[:10])
                    )
                print(
                    c, len(rows), rows[-1]["trading_date"] if rows else "-", flush=True
                )
                if rows:
                    put(name, rows)
    for d in days[:-1]:
        for url in _urls(DAY(d)):
            name = d + url[-4:]
            cached = ROOT / "output/htdy-strength3-20261219/dec/czce" / name
            require(cached.resolve() == cached)
            if cached.is_file():
                raw = cached.read_bytes()
            else:
                code, raw = _fetch(url)
                require(code == "OK" and raw, code)
            seal("czce/" + name, raw)


if __name__ == "__main__":
    sys.excepthook = lambda t, e, tb: print("FAIL", error(e), flush=True)
    market_inputs()
    rates()
