"""Daily native Plus observations joined to audited FOUR644 settlements, never intraday estimates."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal as D, localcontext
import json
import re

from app.backtest_center.codec import digest as checksum
from app.runtime_handover import runtime_directory
from guiyi_quant.htdy_paper import CAPITAL, FOUR, require
from guiyi_quant.htdy_paper.local import _restore

from .htdy_attribution import explain
from .htdy_forward_store import books, identity, open_db, safe_file, stamp
from .htdy_drawdown import gap, journal_days, paper_minutes
from .htdy_stages import activity, stages
from .htdy_paper import _fills, _returns


def report_path(profile, day):
    require(date.fromisoformat(day).isoformat() == day and re.fullmatch("[0-9a-f]{32}", profile["id"]),
            "COMPARISON_ID_INVALID")
    return runtime_directory() / "htdy-four-daily" / profile["id"] / (day + ".json")


def paper_days(root, profile, *, trace=None, minutes=None):
    book = books(root, profile)[FOUR]
    state, entries = book.audit()
    fills = defaultdict(list)
    for f in _fills(entries):
        fills[f["trading_day"]].append([f[k] for k in (
            "fill_at", "contract", "effect", "signed_quantity", "price", "commission", "execution_cost")])
    marks = {}
    for i, (_, e) in enumerate(entries):
        if trace is not None and i and e["operation"] == "execute" and e["effect"] is None:
            bar = _restore(e["facts"]["bar"])
            for _, order in entries[i - 1][1]["state"][1]["pending"][1]:
                if (order["terms"][1]["contract"] == bar.contract
                        and _restore(order["expected_end"]) == bar.bar_end):
                    decision = order["decision"][1]
                    if decision["role"] == "SIGNAL_OPEN":
                        obs = _restore(decision["observation"])
                        key = stamp(obs.end), bar.contract[:2]
                        trace.setdefault(key, {})["unfilled"] = (obs.source_id, bar, decision["delta"])
        if trace is not None and e["operation"] == "plan":
            signal = _restore(e["facts"]["signal"])
            decision = e["effect"][1]
            key = stamp(signal.end), signal.contract[:2]
            evidence = trace.setdefault(key, {})
            evidence.setdefault("plans", []).append((decision["role"], decision["reason"], signal.source_id))
        if e["operation"] == "mark" and e["effect"]["settlement"]:
            effect = _restore(e["effect"])
            lots = effect["positions"]
            day = str(effect["day"])
            marks[day] = dict(equity=str(effect["equity"]), margin=str(effect["margin"]), fills=fills[day],
                              positions=[[x["contract"], x["signed"], str(x["basis"])] for x in lots], signals=[])
    with closing(open_db(root, profile, readonly=True)) as db:
        db.execute("BEGIN")
        days = list(db.execute("SELECT day,settled,qualified,issues,scope FROM days ORDER BY day"))
        require([x["day"] for x in days if x["settled"]] == list(marks)
                and (not marks or str(state.settled_day) == next(reversed(marks))), "COMPARISON_WINDOW")
        if minutes is not None and sum(d["settled"] and d["qualified"] for d in days) >= 60:
            with localcontext() as ctx:
                ctx.prec = 38
                history = journal_days(entries)
                prior = CAPITAL
                complete_count = 0
                for d in days:
                    if not d["settled"]:
                        continue
                    day = d["day"]
                    minutes[day] = paper_minutes(db, day, json.loads(d["scope"]), book.initial, prior, history[day])
                    prior = D(marks[day]["equity"])
                    complete_count += int(d["qualified"] and not json.loads(d["issues"]))
                    if complete_count >= 120:
                        break
        for row in db.execute(
            "SELECT o.day,o.source,o.signal,o.status,b.endpoint,b.symbol FROM observations o "
            "LEFT JOIN bars b ON o.source=b.source AND o.day=b.day AND b.period='60m' "
            "WHERE o.book=? ORDER BY o.day,b.endpoint,b.symbol", (FOUR,)
        ):
            if row["day"] not in marks:
                continue
            obs = _restore(json.loads(row["signal"])) if row["signal"] else None
            if obs:
                require(obs.group == FOUR and str(obs.day) == row["day"] and obs.source_id == row["source"]
                        and stamp(obs.end) == row["endpoint"], "COMPARISON_SIGNAL_INVALID")
            if trace is not None:
                key = row["endpoint"], row["symbol"].upper()
                trace.setdefault(key, {}).update(
                    source=row["source"], status=row["status"],
                    contract=obs.contract if obs else None,
                    direction=obs.directions[0] if obs and obs.directions else None,
                )
            marks[row["day"]]["signals"].append([
                row["endpoint"], obs.contract if obs else row["symbol"],
                (obs.directions or ("none",))[0] if obs else "blocked",
            ])
    return days, marks


def _differences(paper, native, key, numeric):
    def records(side):
        return Counter(tuple(x[:numeric]) + tuple(D(v) for v in x[numeric:]) for x in side[key])

    def detail(items):
        return [[str(v) if isinstance(v, D) else v for v in row] for row in items.elements()]

    a, b = records(paper), records(native)
    return dict(paper=len(_counted(paper, key)), native=len(_counted(native, key)),
                paper_only=detail(a - b), native_only=detail(b - a))


def _counted(side, key):
    return [x for x in side[key] if key != "signals" or x[2] not in ("none", "blocked")]


def _side(source, previous):
    equity = D(source["equity"])
    margin = D(source["margin"])
    require(equity.is_finite() and margin.is_finite() and margin >= 0, "COMPARISON_AMOUNT")
    return dict(**_returns(equity), margin=str(margin), pnl=str(equity - previous))


def binding(profile, day, paper):
    return dict(schema=1, account=profile["id"], profile=checksum(profile), day=day, ledger=checksum(paper))


def read_native(profile, day, paper):
    path = report_path(profile, day)
    try:
        file = safe_file(path)
    except FileNotFoundError:
        return None
    require(file.stat().st_size < 2_000_000, "COMPARISON_SIZE")
    envelope = json.loads(file.read_bytes())
    obj = envelope["record"]
    require(checksum(obj) == envelope["sha256"] and obj["binding"] == binding(profile, day, paper)
            and re.fullmatch("[a-f0-9]{64}", obj["run_id"]), "COMPARISON_BINDING")
    return obj


def minute_file(profile, day):
    return report_path(profile, day).with_suffix(".minute.json")


def read_minutes(profile, day, record):
    """A missing sidecar can be supplied later without replacing the signed-off daily record."""
    try:
        path = safe_file(minute_file(profile, day))
        require(path.stat().st_size < 8192, "COMPARISON_MINUTE_SIZE")
        envelope = json.loads(path.read_bytes())
        proof = envelope["record"]
        require(envelope["sha256"] == checksum(proof) and proof["daily"] == checksum(record)
                and record.get("minute_sha", proof["minute"]["sha256"]) == proof["minute"]["sha256"]
                and re.fullmatch("[a-f0-9]{64}", proof["minute"]["sha256"]), "COMPARISON_MINUTE_BINDING")
        return proof["minute"]
    except FileNotFoundError:
        return record.get("gap") or gap("缺少回测分钟原件")
    except (OSError, ArithmeticError, TypeError, ValueError, LookupError):
        return gap("回测分钟证据核验失败")


def _join(row, paper, record, previous, trace=None):
    native = record["native"]
    prior = D(record["previous"])
    require(prior.is_finite() and (previous is None or previous == prior), "COMPARISON_PREFIX")
    a, b = row["paper"], _side(native, prior)
    changes = {key: str(D(a[key]) - D(b[key])) for key in ("pnl", "net", "return_pct", "margin")}
    diffs = {k: _differences(paper, native, k, n)
             for k, n in (("signals", 3), ("fills", 4), ("positions", 2))}
    different = any(v["paper_only"] or v["native_only"] for v in diffs.values()) or any(map(D, changes.values()))
    eligible = row["qualified"] and not row["issues"] and bool(paper["signals"]) and bool(paper["fills"])
    status = "DIFFERENCE" if different else "MATCH" if eligible else "INCOMPLETE"
    analysis = explain(diffs, changes, paper, native, trace or {}) if different else None
    return dict(status=status, run_id=record["run_id"], native=b, delta=changes, analysis=analysis, **diffs)


def read_comparison():
    root = runtime_directory() / "htdy-four-forward/accounts"
    profile = identity(root, four=True)
    trace, minutes = {}, {}
    days, marks = paper_days(root, profile, trace=trace, minutes=minutes)
    rows = []
    with localcontext() as ctx:
        ctx.prec = 38
        previous = last_native = CAPITAL
        for item in days:
            day = item["day"]
            row = dict(day=day, qualified=bool(item["qualified"]), issues=json.loads(item["issues"]),
                       status="UNSETTLED", paper=None, native=None)
            rows.append(row)
            if not item["settled"]:
                continue
            paper = marks[day]
            row.update(paper=_side(paper, previous), status="PENDING",
                       paper_activity=activity(paper), paper_minute=minutes.get(day))
            previous = D(paper["equity"])
            try:
                record = read_native(profile, day, paper)
                if record:
                    row.update(_join(row, paper, record, last_native, trace),
                               native_activity=activity(record["native"]), native_minute=read_minutes(profile, day, record))
            except (ValueError, OSError, ArithmeticError, TypeError, LookupError, AttributeError):
                row["status"] = "INVALID"
            last_native = D(row["native"]["equity"]) if row["native"] else None
    progress = stages(rows)
    for row in rows:
        for side in ("paper", "native"):
            row.pop(side + "_minute", None)
            row.pop(side + "_activity", None)
    return dict(account=FOUR, run_id=profile["id"], capital=str(CAPITAL), days=rows, progress=progress)
