"""Read-only projections of validated shared Plus research accounts.

These are fixed-window research artifacts, never live accounts or regular HTDY Runs.
Archive registration is explicit and separate from the read path.
"""

import gzip
import json
import os
import re
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from io import BytesIO
from itertools import combinations, groupby
from tempfile import NamedTemporaryFile
from typing import Literal

from app.backtest_center.codec import digest
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.rollover_trial import settlement_attribution
from app.core.env import PROJECT_ROOT
from app.research_result_files import MAX_BYTES, read_result_file, safe_result_root
from guiyi_quant.htdy_paper import VERSION as PAPER_VERSION
from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY, slippage_cost
from guiyi_quant.htdy_paper.journal import inspect as inspect_journal
from pydantic import BaseModel, ConfigDict, Field, model_validator

PRODUCTS = ("al", "oi", "pk", "ta", "ur", "zn")
VERSION = "htdy_shared_research_report_v1"
COST_REPORT = "htdy_shared_research_report_v2"
LEGACY_NATIVE_POLICY = "shared_htdy_prefix_research_v2"
NATIVE_POLICY = "shared_htdy_prefix_research_v3"
OUTPUT = PROJECT_ROOT / "output"
ARCHIVE = "htdy-six-periods-20261216/portfolio20"
STAGE = "htdy-stage2-20261216"
NATIVE = STAGE + "/native"
BUNDLE_REVISION = "1ccc2cd78667d8dba16ee128f147197279e9a7686622b0d6256aa1460afc7ef3"


def frozen_bundle(output):
    """Only the registered historical bundle, never a rotating current or previous path."""
    from app.backtest_center.plus_inputs import BASE_FILES, _bundle_file, _hash

    root = safe_result_root(output / STAGE / "frozen" / "bundle")
    hashes = [_hash(_bundle_file(root, name, "HTDY_BUNDLE_MISSING")) for name in BASE_FILES]
    if sha256("\n".join(hashes).encode()).hexdigest() != BUNDLE_REVISION:
        raise ValueError("HTDY_BUNDLE_DRIFT")
    return root


# The initial study predates the CLI. Lock both identity and compressed original.
BASELINES = {
    "A1": (
        "7039d2251c7267dfc08874fb5a34a289ca1aa05fbc4ec5ca73367f4f838c054d",
        "1c9b62d89de2f86f926e6738b6c5c30a28ad03ab1113918c27ab8a1ac7e2020a",
    ),
    "A2": (
        "4357c5e1d522ee4a2985b7398706bc41059d34df9c91b173c858d6bf55b254dd",
        "74c0c603df6f5ba714e4131101ab0a7069aa6d7e355326cbb65330402ebb06c5",
    ),
    "B1": (
        "233d60aa7e339376c1d11bef8da8b2cb75685b500f5fdd4e75d676939da6265c",
        "9749546f966c17c91188f8a6b44f0dc4e6283e3e32435d947f3359c5390506a3",
    ),
    "B2": (
        "e1a406b6737382d98b86ae9091edd3bb007d0a4d379c36015bacd4de6622c45a",
        "e705ed7bf0daf68bbde41a9a5e1d372f8ac35b503d8557b10f71bff88620b3b2",
    ),
    "C1": (
        "9a8af1dcbbe72536276c64e5431d0ed942c10ed4e61b9952bdec31691762702a",
        "00b3ec4fa81b72e9503104a6fad1222a34237aab057ba68ac42f15d3ea1c3d44",
    ),
    "C2": (
        "0a9d6a98a7d7dd1ba67d7b4255261f9a34bad5cbe17042f966d28d12bd9e1915",
        "949d0c3976c0a8d6f59532355a823b5e95993a1153a849dbaddbddfe500efbb5",
    ),
}


class PortfolioConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    capital: int = Field(ge=10_000, le=10_000_000)
    slip: int = Field(ge=1, le=3)
    frequencies: dict[str, Literal["5m", "15m", "30m", "60m"]]
    modes: dict[str, Literal["both", "long_only", "short_only"]]

    commission: str = Field(default="1", pattern=r"^(?:[1-9]|10)(?:[.][0-9]{1,4})?$")
    max_margin: str = Field(default="1", pattern=r"^[01](?:[.][0-9]{1,4})?$")
    delay: int = Field(default=2, ge=2, le=600)
    max_positions: int = Field(default=6, ge=1, le=6)
    max_lots: int = Field(default=100, ge=1, le=100)
    risk_policy: Literal["none", "atr_fixed", "atr_equity", "sector", "pause"] = "none"

    @model_validator(mode="after")
    def check_legs(self):
        if (
            set(self.frequencies) != set(PRODUCTS)
            or self.frequencies.keys() != self.modes.keys()
        ):
            raise ValueError("HTDY_PORTFOLIO_SCOPE")
        if not (
            D("0.0001") <= D(self.max_margin) <= 1 and 1 <= D(self.commission) <= 10
        ):
            raise ValueError("HTDY_PORTFOLIO_LIMIT")
        self.commission = format(D(self.commission).normalize(), "f")
        self.max_margin = format(D(self.max_margin).normalize(), "f")
        return self


class EvidenceError(ValueError):
    pass


def require(valid):
    if not valid:
        raise EvidenceError("HTDY_PORTFOLIO_EVIDENCE_INVALID")


def money(value):
    number = D(value)
    require(number.is_finite())
    return number


def unpack(raw):
    with gzip.GzipFile(fileobj=BytesIO(raw)) as f:
        data = f.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES)
    return data


def product(contract):
    require(
        re.fullmatch(r"[A-Z]{2}[0-9]{4}", contract) and contract[:2].lower() in PRODUCTS
    )
    return contract[:2].lower()


def ratio_drop(peak, value):
    require(peak > 0 and value > 0)
    return (peak - value) / peak


def verify_trades(result, config, *, independent=False):
    fills = {}
    flow = defaultdict(list)
    inventory = {}
    settled = {}
    costs = D(0)
    last = None
    for item in result["fills"]:
        identity, contract = item["native_trade_id"], item["contract"]
        p = product(contract)
        qty = item["quantity"]
        require(type(qty) is int and qty > 0 and identity not in fills)
        available, intent, order, at = (
            datetime.fromisoformat(item[k])
            for k in (
                "signal_available_at",
                "intent_created_at",
                "native_order_at",
                "native_fill_at",
            )
        )
        require(available <= intent < order < at and (last is None or at >= last))
        last = at
        require(
            item["direction"] in ("LONG", "SHORT") and item["side"] in ("BUY", "SELL")
        )
        signed = qty if item["direction"] == "LONG" else -qty
        opening = item["position_effect"] == "OPEN"
        require((item["side"] == "BUY") == ((signed > 0) == opening))
        if opening:
            mode = config["modes"][p]
            require(mode == "both" or mode == item["direction"].lower() + "_only")
            require(p not in inventory)
            inventory[p] = (contract, signed)
        else:
            require(item["position_effect"] in ("CLOSE", "CLOSE_TODAY"))
            require(inventory.pop(p, None) == (contract, signed))
        settled[item["trading_day"]] = dict(inventory)
        flow[item["native_fill_at"]].append((p, opening))
        fills[identity] = item
        fee = money(item["fee"])
        require(fee >= 0)
        if independent:
            tick = execution_tick(p, date.fromisoformat(item["trading_day"]))
            expected = slippage_cost(config["slip"], tick, GUIDED_PRODUCTS[p].multiplier, qty)
            commission = money(item["commission"])
            require(
                money(item["price"]) == money(item["reference_open"]) > 0
                and money(item["price"]) % tick == 0
                and money(item["execution_cost"]) == expected
                and commission >= 0 and fee == commission + expected
            )
        else:
            require("execution_cost" not in item)
        costs += fee

    unused = dict(fills)
    trades, wins, closed, net = [], 0, 0, D(0)
    for tr in result["trades"]:
        entry = unused.pop(tr["native_entry_id"])
        contract = entry["contract"]
        p = product(contract)
        require(
            entry["position_effect"] == "OPEN" and tr["status"] in ("CLOSED", "OPEN")
        )
        require(all(entry[k] == tr[k] for k in ("contract", "quantity", "direction")))
        price = money(entry["price"])
        require(
            entry["modeled_fill_at"] == tr["entry_at"]
            and price == money(tr["entry_price"])
        )
        fee = money(entry["fee"])
        end = None
        if tr["status"] == "CLOSED":
            end = unused.pop(tr["native_exit_id"])
            require(
                end["position_effect"] != "OPEN"
                and end["native_fill_at"] > entry["native_fill_at"]
            )
            require(
                all(entry[k] == end[k] for k in ("contract", "quantity", "direction"))
            )
            fee += money(end["fee"])
            close = money(end["price"])
            require(
                close == money(tr["exit_price"])
                and end["modeled_fill_at"] == tr["exit_at"]
            )
            pnl = money(tr["net_pnl"])
            closed += 1
            wins += int(pnl > 0)
        else:
            require(tr.get("native_exit_id") is None and inventory[p][0] == contract)
            close = money(tr["mark_price"])
            require(close == money(result["daily"][-1]["after"]["prices"][p][0]))
            pnl = money(tr["unrealized_pnl"]) - fee
        size = tr["quantity"] * (1 if tr["direction"] == "LONG" else -1)
        require(
            fee == money(tr["fees"])
            and (close - price) * size * GUIDED_PRODUCTS[p].multiplier - fee == pnl
        )
        net += pnl
        execution_cost = sum(
            (money(f["execution_cost"]) for f in (entry, end) if f is not None), D(0)
        ) if independent else D(0)
        trades.append(
            dict(
                contract=contract,
                product=p,
                quantity=tr["quantity"],
                direction=tr["direction"],
                entry_at=entry["native_fill_at"],
                exit_at=end["native_fill_at"] if end else None,
                modeled_entry_at=tr["entry_at"],
                modeled_exit_at=tr["exit_at"],
                entry_price=price,
                exit_price=close,
                fees=fee,
                commission=fee - execution_cost,
                execution_cost=execution_cost,
                net=pnl,
                role=end["role"] if end else "MARK",
                entry_id=entry["native_trade_id"],
                exit_id=end["native_trade_id"] if end else None,
            )
        )
    require(not unused and costs == sum(t["fees"] for t in trades))
    execution_total = sum((t["execution_cost"] for t in trades), D(0))
    return (
        dict(
            fees=costs,
            commission=costs - execution_total,
            execution_cost=execution_total,
            net=net,
            closed=closed,
            win_rate=D(wins) / closed if closed else None,
            trades=sorted(trades, key=lambda t: t["entry_at"]),
        ),
        flow,
        settled,
    )


def minutes(raw, result, capital, flow):
    # The trading clock is the union of the six sessions. Include settlements
    # in extremes, not in the per-minute averages.
    peaks = {}
    avg = usage = highest = ratio = worst = D(0)
    peak = low = capital
    held, total, max_n = set(), 0, 0
    daily = iter(result["daily"])
    day = next(daily)
    last = ""

    def observe(eq, mg, cash):
        nonlocal peak, worst, highest, ratio, low, max_n
        require(
            eq.is_finite()
            and eq > 0
            and mg.is_finite()
            and mg >= 0
            and cash.is_finite()
            and cash >= 0
        )
        peak = max(peak, eq)
        worst = max(worst, ratio_drop(peak, eq))
        highest = max(highest, mg)
        pct = mg / eq
        ratio = max(ratio, pct)
        low = min(low, cash)
        max_n = max(max_n, len(held))
        peaks[day["day"]] = max(peaks.get(day["day"], 0), pct)
        return pct

    def settle():
        a = day["after"]
        require({product(c) for c in a["positions"]} == held and day["day"] in peaks)
        observe(D(a["equity"]), D(a["margin"]), D(a["cash"]))

    for line in BytesIO(unpack(raw)):
        stamp, trading, eq, mg, cash, frozen, names = (
            line.decode("ascii").rstrip("\n").split("|")
        )
        if trading != day["day"]:
            settle()
            day = next(daily)
        require(last < stamp and day["day"] == trading and D(frozen) >= 0)
        last = stamp
        for p, opening in flow.pop(stamp, ()):
            if opening:
                require(p not in held)
                held.add(p)
            else:
                held.remove(p)
        require(names == ",".join(sorted(held)))
        margin = D(mg)
        usage += observe(D(eq), margin, D(cash))
        avg += margin
        total += 1
    settle()
    require(
        not flow and next(daily, None) is None and total == result["steps"] == 332790
    )
    return dict(
        minute_drawdown=worst,
        peak_margin=highest,
        peak_usage=ratio,
        min_cash=low,
        max_held=max_n,
        avg_margin=avg / total,
        avg_usage=usage / total,
        minutes=total,
    ), peaks


def settlements(result, capital, peaks, settled):
    previous = peak = year_peak = capital
    total = {p: D(0) for p in PRODUCTS}
    overlap = Counter()
    years, days = [], []
    inventory = {}
    by_day = defaultdict(list)
    for fill in result["fills"]:
        by_day[fill["trading_day"]].append(fill)
    for row in result["daily"]:
        key = row["day"]
        date.fromisoformat(key)
        require(
            "2023-12-03" <= key <= "2026-12-02" and (not days or days[-1]["day"] < key)
        )
        year = 1 + int(key > "2024-12-02") + int(key > "2025-12-02")
        if year > len(years):
            year_peak = previous
            years.append(dict(start=key, end=key, net=D(0), drawdown=D(0)))
        pos = row["after"]
        prior = dict(inventory.values())
        inventory = settled.pop(key, inventory)
        require(
            dict(inventory.values()) == pos["positions"]
            and set(row["changes"]) == set(PRODUCTS)
        )
        eq, margin = money(pos["equity"]), money(pos["margin"])
        require(
            eq == money(pos["cash"]) + margin
            and margin == sum(map(money, pos["per_margin"].values()))
        )
        require(abs(eq - money(pos["native"]["total_value"])) <= D("0.00001"))
        changes = {p: money(row["changes"][p]) for p in PRODUCTS}
        require(previous + sum(changes.values()) == eq)
        fills = by_day.pop(key, [])
        require(set(row["marks"]) == set(PRODUCTS))
        for p, amount in changes.items():
            marks = row["marks"][p]
            contracts = {m["contract"] for m in marks}
            require(
                len(contracts) == len(marks) and all(product(c) == p for c in contracts)
            )
            required = {
                c
                for c in [*prior, *pos["positions"], *(f["contract"] for f in fills)]
                if product(c) == p
            }
            require(required <= contracts)
            require(
                all(
                    m["quantity"] == pos["positions"].get(m["contract"], 0)
                    for m in marks
                )
            )
            recomputed = settlement_attribution(
                [dict(m) for m in marks],
                fills,
                prior,
                multiplier=GUIDED_PRODUCTS[p].multiplier,
            )
            require(recomputed == amount)
            total[p] += amount
        overlap.update(combinations((p for p in PRODUCTS if changes[p] < 0), 2))
        peak, year_peak = max(peak, eq), max(year_peak, eq)
        period = years[-1]
        period.update(
            end=key,
            net=period["net"] + eq - previous,
            drawdown=max(period["drawdown"], ratio_drop(year_peak, eq)),
        )
        days.append(
            dict(
                day=key,
                equity=eq,
                pnl=eq - previous,
                margin=margin,
                held=len(inventory),
                peak_usage=peaks[key],
                drawdown=ratio_drop(peak, eq),
                changes=changes,
            )
        )
        previous = eq
    require(len(days) == 726 and len(years) == 3 and not settled and not by_day)
    dd = max(d["drawdown"] for d in days)
    require(abs(dd - money(result["analysis"]["max_drawdown"])) < D("0.00000001"))
    return dict(
        days=days,
        years=years,
        contribution=total,
        return_rate=(previous - capital) / capital,
        drawdown=dd,
        overlap=[
            dict(a=p, b=q, days=overlap[p, q]) for p, q in combinations(PRODUCTS, 2)
        ],
    )


def source_bytes(output, label, uid, origin):
    require(re.fullmatch("[A-Z][123]", label) and re.fullmatch("[0-9a-f]{64}", uid))
    require(origin in (ARCHIVE, NATIVE))
    directory = safe_result_root(output / origin)
    prefix = directory / (label + "-" + uid)
    raw = read_result_file(prefix.with_suffix(".json.gz"))
    stream = read_result_file(prefix.with_suffix(".minutes.gz"))
    return raw, stream


def project(output, label, uid, origin):
    raw, stream = source_bytes(output, label, uid, origin)
    sha = sha256(raw).hexdigest()
    if origin == ARCHIVE:
        require(BASELINES[label] == (uid, sha))
    data = json.loads(unpack(raw))
    s, r = data["snapshot"], data["result"]
    require(digest(s) == data["run_id"] == uid and digest(r) == data["sha"])
    if origin == ARCHIVE:
        require(s["policy"] == "shared_htdy_multiperiod_v1")
    else:
        require(s["policy"] in (LEGACY_NATIVE_POLICY, NATIVE_POLICY))
    independent = s["policy"] == NATIVE_POLICY
    require(
        sha256(stream).hexdigest() == r["minute_sha"]
        and label == s["group"] + str(s["slip"])
    )
    config = PortfolioConfig.model_validate(
        {
            **{k: s[k] for k in PortfolioConfig.model_fields if k in s},
            "capital": int(s["capital"]),
        }
    ).model_dump()
    require(money(s["capital"]) == config["capital"])
    with localcontext() as ctx:
        ctx.prec = 38
        capital = D(config["capital"])
        trade, flow, inventory = verify_trades(r, config, independent=independent)
        risk, peaks = minutes(stream, r, capital, flow)
        performance = settlements(r, capital, peaks, inventory)
        require(trade["net"] == sum(performance["contribution"].values()))
        for p, net in performance["contribution"].items():
            require(net == sum(t["net"] for t in trade["trades"] if t["product"] == p))
    return dict(
        version=COST_REPORT if independent else VERSION,
        execution_policy=INDEPENDENT if independent else LEGACY,
        origin=origin,
        label=label,
        run_id=uid,
        config=config,
        sha=sha,
        conditions={
            k: v
            for k, v in config.items()
            if k not in ("capital", "slip", "frequencies", "modes")
        },
        minute_sha=r["minute_sha"],
        **trade,
        **risk,
        **performance,
    )


def publish(output, label, uid, origin, expected=None):
    report = project(output, label, uid, origin)
    if expected is not None:
        require(expected == report["config"] and report["execution_policy"] == INDEPENDENT)
    data = json.dumps(
        report, ensure_ascii=False, default=str, allow_nan=False, separators=(",", ":")
    ).encode()
    directory = safe_result_root(output / STAGE / "reports")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (uid + ".json")
    with NamedTemporaryFile(dir=directory, delete=False) as f:
        f.write(
            b'{"sha":"'
            + sha256(data).hexdigest().encode()
            + b'","report":'
            + data
            + b"}"
        )
    os.replace(f.name, path)
    return path


def read_verified(output, path):
    uid = path.stem
    envelope = json.loads(read_result_file(path))
    v = envelope["report"]
    data = json.dumps(
        v, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    require(sha256(data).hexdigest() == envelope["sha"])
    require(v["version"] in (VERSION, COST_REPORT) and v["run_id"] == uid)
    source, stream = source_bytes(output, v["label"], uid, v["origin"])
    require(
        v["sha"] == sha256(source).hexdigest()
        and v["minute_sha"] == sha256(stream).hexdigest()
    )
    if v["origin"] == ARCHIVE:
        require(BASELINES[v["label"]] == (uid, v["sha"]))
    else:
        data = json.loads(unpack(source))
        snapshot = data["snapshot"]
        policy = NATIVE_POLICY if v["version"] == COST_REPORT else LEGACY_NATIVE_POLICY
        require(snapshot["policy"] == policy and digest(snapshot) == data["run_id"] == uid)
    if v["version"] == COST_REPORT:
        require(v["origin"] == NATIVE and v["execution_policy"] == INDEPENDENT)
        require(money(v["fees"]) == money(v["commission"]) + money(v["execution_cost"]))
    else:
        require(v.get("execution_policy", LEGACY) == LEGACY)
        # Old reports are immutable. Present split costs in memory only.
        v.update(execution_policy=LEGACY, commission=v["fees"], execution_cost="0")
        for row in v["trades"]:
            row.update(commission=row["fees"], execution_cost="0")
    return v


READ_ERRORS = (
    ValueError,
    ArithmeticError,
    OSError,
    EOFError,
    zlib.error,
    LookupError,
    TypeError,
    StopIteration,
)


def grouped_days(days, key):
    for _, group in groupby(days, key=key):
        rows = list(group)
        initial = D(rows[0]["equity"]) - D(rows[0]["pnl"])
        peak, dd = initial, D(0)
        for row in rows:
            equity = D(row["equity"])
            peak = max(peak, equity)
            dd = max(dd, ratio_drop(peak, equity))
        yield dict(
            start=rows[0]["day"],
            end=rows[-1]["day"],
            net=str(equity - initial),
            drawdown=str(dd),
        )


def paper_evidence(output, report):
    label, uid = report["label"], report["run_id"]
    if report["origin"] != ARCHIVE or label not in {"A1", "A2", "B1", "B2"}:
        return None
    try:
        folder = safe_result_root(output / STAGE / "paper")
        summary = json.loads(read_result_file(folder / "summary.json"))
        mode = "HISTORICAL_LEDGER_REPLAY"
        require(
            summary["version"] == PAPER_VERSION
            and summary["mode"] == mode
            and summary["natural_days"] == 0
            and summary["account_enabled"] is False
        )
        (account,) = [a for a in summary["accounts"] if a["run_id"] == uid]
        raw, _ = source_bytes(output, label, uid, ARCHIVE)
        source = json.loads(unpack(raw))
        require((uid, sha256(raw).hexdigest()) == BASELINES[label])
        identity = dict(
            mode=mode,
            run_id=uid,
            label=label,
            capital=str(report["config"]["capital"]),
            result=source["sha"],
        )
        require(
            all(account[k] == v for k, v in identity.items())
            and account["restart_verified"] is True
        )
        directory = safe_result_root(folder / "journals")
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(read_result_file(directory / f"{label}-{uid}.sqlite"))
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            entries, tip = inspect_journal(db, identity)
        result = source["result"]
        require(
            tip == account["ledger_sha256"]
            and len(entries) == len(report["days"]) == account["days"]
        )
        fills = iter(result["fills"])
        for (day, event), original in zip(entries, result["daily"], strict=True):
            require(day == original["day"] and event["settlement"] == original)
            for fill in event["fills"]:
                require(
                    all(fill[k] == v for k, v in next(fills).items())
                    and fill["trading_day"] == day
                )
        last = report["days"][-1]
        require(
            next(fills, None) is None
            and account["fills"] == len(result["fills"])
            and account["last_day"] == last["day"]
            and D(account["equity"]) == D(last["equity"])
            and D(account["margin"]) == D(last["margin"])
            and D(account["available"])
            == D(result["daily"][-1]["after"]["cash"])
            == D(last["equity"]) - D(last["margin"])
            and account["positions"] == result["daily"][-1]["after"]["positions"]
        )
        return {
            k: account[k]
            for k in ("mode", "days", "fills", "equity", "restart_verified")
        } | {"natural_days": 0}
    except (*READ_ERRORS, sqlite3.Error, AttributeError):
        # Unavailable local ledger evidence must not be presented as verified.
        return None


def diagnostics(output, report):
    days = report["days"]
    require(len(days) >= 120)
    window = days[-60:]
    recent = next(grouped_days(window, lambda _: 0))
    previous = next(grouped_days(days[-120:-60], lambda _: 0))
    worst = min(window, key=lambda d: D(d["pnl"]))
    underwater = 0
    for row in reversed(days):
        if not D(row["drawdown"]):
            break
        underwater += 1
    flags = []
    if D(recent["net"]) < 0:
        flags.append("NEGATIVE_60D")
    if D(recent["net"]) < D(previous["net"]):
        flags.append("LOWER_60D_NET")
    if underwater:
        flags.append("UNRECOVERED_AT_END")
    return dict(
        rolling_days=len(window),
        net=recent["net"],
        previous_net=previous["net"],
        drawdown=recent["drawdown"],
        loss_days=sum(D(d["pnl"]) < 0 for d in window),
        underwater_days=underwater,
        worst_day=worst["day"],
        worst_pnl=worst["pnl"],
        flags=flags,
        paper=paper_evidence(output, report),
    )


def reports(output, uid=None):
    directory = safe_result_root(output / STAGE / "reports")
    files = defaultdict(list)
    if directory.exists():
        for path in directory.iterdir():
            if re.fullmatch(r"[a-f0-9]{64}\.json", path.name):
                files[path.name[:64]].append(path)
    items, unavailable = [], []
    for identity, paths in files.items():
        if uid and identity != uid:
            continue
        try:
            require(len(paths) == 1)
            report = read_verified(output, paths[0])
            if uid:
                report["diagnostics"] = diagnostics(output, report)
                report["weeks"] = list(
                    grouped_days(
                        report["days"],
                        lambda v: date.fromisoformat(v["day"]).isocalendar()[:2],
                    )
                )
                report["months"] = list(
                    grouped_days(report["days"], lambda v: v["day"][:7])
                )
            else:
                for k in ("days", "trades", "years", "overlap"):
                    del report[k]
            items.append(report)
        except READ_ERRORS:
            unavailable.append(identity)
    if not uid:
        unavailable.extend(
            label for label, (key, _) in BASELINES.items() if key not in files
        )
    return sorted(items, key=lambda v: (v["label"], v["run_id"])), unavailable
