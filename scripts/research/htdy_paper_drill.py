"""One-shot B1 historical rehearsal using raw signals and physical Plus inputs.

The adapter never reads SimNow, sends notifications or starts a persistent worker.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

DAY = date(2023, 12, 4)
ROOT = Path(__file__).resolve().parents[2]
CLOCK = timedelta(seconds=2)  # Historical model only.
MODE = "HISTORICAL_PAPER_DRILL"


def physical_day():
    import htdy_portfolio_native as h
    from app.backtest_center.execution_ticks import execution_tick

    snapshot = json.load(sys.stdin)
    scope = {}
    with h.bundle_access(h.bundle):
        for p, f in snapshot["frequencies"].items():
            data = json.loads((h.INPUT / f / (p + ".json")).read_bytes())
            s = data["payload"]
            h.require(h.digest(s) == data["sha256"] == snapshot["inputs"][p])
            part = s["segments"][0]
            c = part["contract"]
            cfg = h.NativeConfig(c, h.day(part["warmup"]), h.day(part["start"]), h.day(part["through"]),
                                 D(200000), D(1), 1, "historical", signal_frequency=f,
                                 strategy_id="htdy_" + f + "_prefix_research", minimum_order_size=True)
            sessions = {d: w for d, w in s["sessions"].items() if part["warmup"] <= d <= part["through"]}
            packet = h.preflight(cfg, h.bundle, sessions=sessions)
            costs = h.terms(cfg, packet)
            h.validate_bars(cfg, packet, part)
            evidence = [c, packet.slice_hash, costs.rows_sha256, costs.artifact_sha256]
            h.require(evidence == snapshot["execution_slices"][p][0]
                      and packet.dataset_revision == snapshot["bundle_revision"])
            facts = packet.days[DAY]
            row = costs.rows[DAY]
            h.require(row["commission_type"] in ("by_volume", "by_money"))
            lo, _, hi, _ = h.limits(cfg, packet, costs)[DAY]
            minutes = [m for m in packet.minutes.values() if m.session.day == DAY]
            h.require(minutes and [m.end for m in minutes] == [
                t for s0 in packet.sessions if s0.day == DAY for t in s0.minute_ends()])
            scope[p] = dict(contract=c, terms=h.digest(evidence), minimum=lo, maximum=hi,
                            tick=execution_tick(p, DAY), multiplier=h.GUIDED_PRODUCTS[p].multiplier,
                            limit_down=facts.limit_down, limit_up=facts.limit_up, settlement=facts.settlement,
                            settlement_rates=costs.margin_at_settlement[DAY], row=row,
                            minutes=[[m.end.isoformat(), m.open, m.low, m.high, m.volume] for m in minutes])
            packet.verify_unchanged()
    print(json.dumps(scope, default=str))


def native_snapshot(snapshot):
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    cfg, _ = profile(runtime_directory() / PROFILE)
    env = {**os.environ, **{k: cfg[k] for k in PLUS},
           "HTDY_API_LIB": sysconfig.get_path("purelib"), "OPENBLAS_NUM_THREADS": "1"}
    result = subprocess.run([cfg["GUIYI_BACKTEST_PLUS_PYTHON"], "-B", str(Path(__file__).resolve()), "--native"],
                            cwd=ROOT, env=env, text=True, capture_output=True,
                            input=json.dumps(snapshot), timeout=180)
    if result.returncode:
        raise ValueError("PAPER_PHYSICAL_PREFLIGHT_FAILED")
    return json.loads(result.stdout)


def prepare(snapshot, scope):
    from app.backtest_center.codec import digest
    from app.research_result_files import safe_result_root, read_result_file
    from guiyi_quant.htdy_paper import Observation, frequencies, require
    from guiyi_quant.indicators.htdy_original import compute_htdy_original

    signals = []
    count = 0
    for p, f in frequencies("B").items():
        source = safe_result_root(ROOT / "output/htdy-six-periods-20261216" / f)
        s = json.loads(read_result_file(source / (p + ".json")))["payload"]
        require(digest(s) == snapshot["inputs"][p] and s["frequency"] == f
                and s["product"] == p, "PAPER_DAY_INPUT")
        first, = [r for r in s["rank1"] if r["trading_day"] == DAY.isoformat()]
        require(first["contract"] == scope[p]["contract"], "PAPER_DAY_CONTRACT")
        day_rows = [i for i, r in enumerate(s["history"]) if r[1] == DAY.isoformat()]
        observed = [(i, c, w) for i, c, w in s["signals"] if s["history"][i][1] == DAY.isoformat()]
        require(day_rows and [i for i, _, _ in observed] == day_rows, "PAPER_DAY_ENDPOINTS")
        for i, c, w in observed:
            count += 1
            window = s["history"][i-31:i+1]
            ends = [datetime.fromisoformat(r[0]) for r in window]
            require(len(ends) == 32 and ends == sorted(set(ends)) and first["contract"] == c,
                    "PAPER_CONTEXT_UNPROVEN")
            calc = compute_htdy_original(ends, *[[float(r[k]) for r in window] for k in range(2, 7)])
            directions = tuple(k for k, v in (("buy", calc.buy_observation),
                                               ("sell", calc.sell_observation)) if v[-1])
            require(list(directions) == w, "PAPER_SIGNAL_DIFFERENCE")
            if directions:
                end = ends[-1]
                signals.append(Observation("B", f"{c}/{f}/{end.isoformat()}", digest(window), c,
                                           f, DAY, end, end + CLOCK, end + CLOCK, directions))
    return sorted(signals, key=lambda q: (q.end, q.contract)), count


if __name__ == "__main__" and sys.argv[1:] == ["--native"]:
    try:
        physical_day()
        sys.exit(0)
    except Exception as exc:
        import traceback
        print(type(exc).__name__, [(Path(x.filename).name, x.lineno)
                                   for x in traceback.extract_tb(exc.__traceback__)[-4:]], file=sys.stderr)
        sys.exit(1)


def rehearse(snapshot, native, scope, directory):
    from app.backtest_center.codec import digest
    from guiyi_quant.htdy_paper import ExecutionMinute, product, require
    from guiyi_quant.htdy_paper.local import LocalPaper
    from guiyi_quant.htdy_paper.session import Account, Terms
    from guiyi_quant.paper import FeeSchedule

    signals, endpoints = prepare(snapshot, scope)
    clocks = {p: {datetime.fromisoformat(t): values for t, *values in d["minutes"]} for p, d in scope.items()}
    activation = min(min(clock) for clock in clocks.values()) - timedelta(minutes=1)
    initial = Account("B", activation, D(1), 1)
    state = initial
    events, drafts, fills, misses = [], [], [], []

    def apply(key, operation, **facts):
        nonlocal state
        state, effect = getattr(state, operation)(**facts)
        events.append((key, operation, facts, state))
        return effect

    for signal in signals:
        p = product(signal.contract)
        clock, spec = clocks[p], scope[p]
        row = spec["row"]
        require(row["contract"] == signal.contract and row["trading_date"] == DAY.isoformat(),
                "PAPER_TERMS_MISMATCH")
        fee_parts = []
        for key in ("open_commission", "close_commission", "close_commission_today"):
            rate = D(row[key])
            fee_parts.extend([rate, D(0)] if row["commission_type"] == "by_money" else [D(0), rate])
        margin = row["long_margin_ratio" if signal.directions == ("buy",) else "short_margin_ratio"]
        terms = Terms(signal.contract, DAY, activation, spec["terms"], spec["minimum"], spec["maximum"],
                      D(spec["tick"]), D(spec["multiplier"]), D(margin), D(spec["limit_down"]),
                      D(spec["limit_up"]), FeeSchedule(*fee_parts, spec["terms"]))
        intent = next(t for t in clock if t > signal.seen)
        for phase in ("signal", "reopen"):
            # Native minute callback after the intent submits at the following executable open.
            candidate = next(t for t in clock if t - timedelta(minutes=1) > intent)
            key = signal.source_id + "/" + phase
            action = apply(key, "plan", signal=signal, terms=terms, now=intent, expected_end=candidate)
            if not action.delta:
                break
            drafts.append(dict(key=key, kind=action.role, contract=signal.contract, target=action.target,
                               delta=action.delta, intent=intent.isoformat(), source=signal.source_id))
            o, low, high, volume = map(D, clock[candidate])
            minute = ExecutionMinute(signal.contract, DAY, candidate, candidate + CLOCK, o, low, high,
                                     volume, terms.limit_down, terms.limit_up, terms.tick, 1,
                                     terms.multiplier, True, f"{signal.contract}/1m/{candidate.isoformat()}",
                                     terms.source_id)
            fill = apply(minute.source_id, "execute", bar=minute)
            if not fill:
                misses.append(minute.source_id)
                proposed = o + terms.tick * (1 if action.delta > 0 else -1)
                require(volume >= abs(action.delta) and terms.limit_down < o < terms.limit_up
                        and terms.limit_down <= proposed <= terms.limit_up and not low <= proposed <= high,
                        "PAPER_CANCELLATION_CAUSE_UNPROVEN")
                drafts.append(dict(key=minute.source_id, kind="NO_FILL", contract=signal.contract))
                break
            fills.append(fill)
            drafts.append(dict(key=minute.source_id, kind="PAPER_FILL", contract=signal.contract,
                               signed_quantity=fill["signed_quantity"], price=str(fill["price"]),
                               fee=str(fill["fee"]), known_at=minute.confirmed_at.isoformat()))
            if action.role != "REVERSE_CLOSE":
                break
            intent = minute.confirmed_at

    # Only compare the native executions after independent decisions and physical matching.
    source = native["daily"][0]
    require(source["day"] == DAY.isoformat(), "PAPER_DAY_MISMATCH")
    witness = [q for q in native["fills"] if q["trading_day"] == DAY.isoformat()]
    require(len(witness) == len(fills), "PAPER_FILL_COUNT")
    cancellations = []
    for attempt in native["attempts"]:
        if attempt.get("trading_day") != DAY.isoformat():
            continue
        for order in attempt["orders"]:
            if order["status"] != "FILLED":
                require(order["status"] == "CANCELLED"
                        and order["candidate_guard"] == "SLIPPAGE_OUTSIDE_MINUTE_RANGE",
                        "PAPER_CANCELLATION_DIFFERENCE")
                cancellations.append(attempt["contract"] + "/1m/" + order["candidate_bar_end"])
    require(sorted(misses) == sorted(cancellations), "PAPER_CANCELLATION_TIME_DIFFERENCE")
    for a, b in zip(witness, fills, strict=True):
        require(a["contract"] == b["contract"] and D(a["price"]) == b["price"] and D(a["fee"]) == b["fee"]
                and datetime.fromisoformat(a["native_fill_at"]) == b["fill_at"]
                and a["quantity"] * (1 if a["side"] == "BUY" else -1) == b["signed_quantity"]
                and a["position_effect"].lower() == b["effect"], "PAPER_FILL_DIVERGED")
    marks = {}
    for lot in state.positions:
        spec = scope[product(lot.contract)]
        rates = spec["settlement_rates"]
        require(rates["contract"] == lot.contract and rates["trading_date"] == DAY.isoformat(),
                "PAPER_SETTLEMENT_TERMS_MISSING")
        rate = rates["long_margin_ratio" if lot.signed > 0 else "short_margin_ratio"]
        marks[lot.contract] = D(spec["settlement"]), D(rate)
    report = apply("settle/" + DAY.isoformat(), "mark", day=DAY, at=datetime.fromisoformat(source["at"]),
                   marks=marks, source_id=digest(source), settlement=True)
    account = source["after"]
    require(report["equity"] == D(account["equity"]) and report["margin"] == D(account["margin"])
            and report["available"] == D(account["cash"])
            and {x.contract: x.signed for x in state.positions} == account["positions"],
            "PAPER_DAY_DIVERGED")
    drafts.append(dict(key="settle/" + DAY.isoformat(), kind="PAPER_SETTLEMENT", equity=str(state.equity),
                       available=str(state.available), margin=str(state.margin)))
    require(len({d["key"] for d in drafts}) == len(drafts), "PAPER_DRAFT_DUPLICATE")
    path = directory / "drill" / "B1-first-day.sqlite"
    for key, op, facts, expected in events:
        local = LocalPaper(path, initial)
        actual, effect = local.commit(key, op, **facts)
        if effect is not None:
            require(actual == expected, "PAPER_EVENT_DRIFT")
    require(LocalPaper(path, initial).read() == state, "PAPER_DRILL_RESTART")
    for key, op, facts, expected in events:
        require(LocalPaper(path, initial).commit(key, op, **facts) == (state, None), "PAPER_DUPLICATE_EFFECT")
    return dict(mode=MODE, day=DAY.isoformat(), run_id=digest(snapshot), signal_endpoints=endpoints,
                signals=len(signals), commands=len(events), verified_fills=len(fills), misses=misses,
                equity=str(state.equity), margin=str(state.margin), available=str(state.available),
                positions=account["positions"], restart_verified=True, duplicate_effects=0,
                draft_only=True, sent=0, natural_days=0, drafts=drafts)


def main():
    from app.research_result_files import safe_result_root
    from htdy_paper_replay import archive, DEST, publish

    snapshot, native = archive("B1")
    result = rehearse(snapshot, native, native_snapshot(snapshot), safe_result_root(DEST))
    publish(DEST / "drill.json", result, "PAPER_DRAFT_CONFLICT")
    return {k: v for k, v in result.items() if k != "drafts"}


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise ValueError
        print(main())
    except Exception:
        raise SystemExit("PAPER_DRILL_UNVERIFIED") from None
