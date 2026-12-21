"""Read-only Phase 1 SuBing journal reconstruction and fixed-day sensitivity."""

import argparse
from collections import Counter
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median

from sqlalchemy import select, text

from app.subing_model.store import ModelStore, digest, events, runs

CUTOFF = datetime.fromisoformat("2026-12-10T21:34:03+08:00")
OLD_PORTFOLIO = "subing-portfolio-16-20261125T010411219002"
OLD_JM = "subing-dev-20261104T161601"
FIXED_DAY = "2026-11-26"
DATABASE_FILE = (
    Path.home() / "Library/Application Support/GuiyiQuant/subing-paper/subing-model-database.url"
)
PREFIX_CHECKPOINTS = (1, 100, 300)


def read_journals():
    from app.subing_model.store import verify_journal

    store = ModelStore(DATABASE_FILE.read_text().strip())
    try:
        with store.engine.connect() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            entries = {}
            for row in connection.execute(select(runs)).mappings():
                run = row["run_id"]
                if run not in (OLD_PORTFOLIO, OLD_JM):
                    continue
                rows = connection.execute(
                    select(events).where(events.c.run_id == run).order_by(events.c.sequence)
                ).mappings().all()
                verify_journal(run, rows, row["sequence"], row["tail_hash"])
                if any(datetime.fromisoformat(e["payload"]["observed_at"]) > CUTOFF for e in rows):
                    raise ValueError("JOURNAL_SNAPSHOT_EXCEEDS_CUTOFF")
                entries[run] = {"row": dict(row), "events": [dict(event) for event in rows]}
            if set(entries) != {OLD_PORTFOLIO, OLD_JM}:
                raise ValueError("EXPECTED_JOURNALS_MISSING")
            return entries
    finally:
        store.engine.dispose()


def verified_input(path, run):
    entry = json.loads(path.read_text())[run]
    row, rows = entry["row"], entry["events"]
    previous = "0" * 64
    for sequence, event in enumerate(rows, 1):
        expected = digest({
            "run_id": run, "sequence": sequence, "event_id": event["event_id"],
            "input_hash": event["input_hash"], "previous_hash": previous,
        })
        assert event["sequence"] == sequence and event["previous_hash"] == previous
        assert event["input_hash"] == digest(event["payload"]) and event["event_hash"] == expected
        assert datetime.fromisoformat(event["payload"]["observed_at"]) <= CUTOFF
        previous = expected
    assert len(rows) == row["sequence"] and previous == row["tail_hash"]
    return row, [e["payload"] for e in rows]


def check_times(technical, structure, endpoint):
    assert datetime.fromisoformat(technical["at"]) == endpoint
    if technical.get("daily_at"):
        assert datetime.fromisoformat(technical["daily_at"]) < endpoint
    for time in (structure.get("at"), structure.get("boundary_at"), (structure.get("hourly") or {}).get("at")):
        if time:
            assert datetime.fromisoformat(time) <= endpoint


def replay_jm(row, payloads):
    from app.subing_model.pipeline import Pipeline
    from app.subing_model.worker import code_hashes
    from app.subing_model_recovery import apply_event, model_state

    assert row["identity"]["code_hashes"] == code_hashes()
    pipeline = Pipeline(row["identity"])
    observations = Counter()
    delays = []
    outcomes = 0
    for payload in payloads:
        observed = datetime.fromisoformat(payload["observed_at"])
        if payload.get("facts"):
            assert datetime.fromisoformat(payload["facts"]["captured_at"]) <= observed
        for raw in payload.get("observations", []):
            endpoint = datetime.fromisoformat(raw["data"]["bar_end"])
            confirmed = datetime.fromisoformat(raw["confirmed_at"])
            assert endpoint <= confirmed <= observed
            observations[raw["channel"].split(":")[-1]] += 1
            delays.append((observed - endpoint).total_seconds())
        apply_event(pipeline, payload)
        outcomes += payload.get("outcome") is not None
    assert pipeline.sequence == row["sequence"]
    assert model_state(pipeline) == row["state"]
    account = pipeline.account.engine if pipeline.account else None
    return {
        "run": row["run_id"],
        "source_files": len(row["identity"]["code_hashes"]),
        "sequence": pipeline.sequence,
        "outcome_hash_parity": outcomes,
        "state_hash": digest(model_state(pipeline)),
        "tail_hash": row["tail_hash"],
        "observations": observations,
        "delay_seconds": [min(delays), median(delays), max(delays)],
        "account": {
            "cash": str(account.cash),
            "fills": len(account.fills),
            "position": len(account.layers),
            "decision_count": len(account.model.chain),
        } if account else None,
    }


def select_fixed_day(payloads, products):
    selected = []
    for event in payloads:
        if event["day"] != FIXED_DAY:
            continue
        rows = {product: row for product, row in event["rows"].items() if product in products}
        if not rows:
            continue
        trimmed = {**event, "rows": rows}
        if event.get("contexts") is not None:
            trimmed["contexts"] = {p: event["contexts"][p] for p in products}
        selected.append(trimmed)
    if not selected or not selected[0].get("contexts"):
        raise ValueError("FIXED_DAY_CONTEXTS_UNAVAILABLE")
    return selected


def replay_portfolio(row, payloads, *, capital=None, checkpoints=PREFIX_CHECKPOINTS):
    from app.subing_model.account import decode_execution
    from app.subing_portfolio_journal import PortfolioJournal, source_hashes
    from guiyi_quant.subing_one_lot.portfolio import INITIAL_CASH

    budget_offset = (capital - INITIAL_CASH) if capital is not None else Decimal(0)

    class ResearchPortfolioJournal(PortfolioJournal):
        def __init__(self, identity, run):
            super().__init__(None, run, identity)
            if budget_offset:
                original_equity = self.portfolio.equity
                self.portfolio.equity = lambda: original_equity() + budget_offset
                self.portfolio.day_start = capital

    assert row["identity"]["code_hashes"] == source_hashes()
    journal = ResearchPortfolioJournal(row["identity"], row["run_id"])
    prefix_hashes = {}
    high = capital if capital is not None else INITIAL_CASH
    drawdown = Decimal(0)
    peak_margin = Decimal(0)
    delays = []
    clock_counts = Counter()
    current_day = None
    day_ends = {}
    economics = {}
    for payload in payloads:
        at = datetime.fromisoformat(payload["minute"])
        observed = datetime.fromisoformat(payload["observed_at"])
        for product, item in payload["rows"].items():
            execution = decode_execution(item["execution"])
            capture = datetime.fromisoformat(item["execution_facts"]["captured_at"])
            assert execution.bar.bar_end == at <= execution.bar.confirmed_at <= observed
            assert capture <= observed
            check_times(item["technical"], item["structure"], at)
            delays.append((observed - at).total_seconds())
            clock_counts[product] += 1
            economics[(execution.bar.physical_contract, at)] = (execution, observed, capture)
        journal.apply(payload)
        current_day = payload["day"]
        day_ends[current_day] = at.isoformat()
        equity = journal.portfolio.equity()
        high = max(high, equity)
        drawdown = max(drawdown, high - equity)
        peak_margin = max(peak_margin, journal.portfolio.reserved_finance()[0])
        if journal.sequence in checkpoints:
            prefix_hashes[journal.sequence] = digest(journal.projection())
    for endpoint, expected in prefix_hashes.items():
        prefix = ResearchPortfolioJournal(row["identity"], row["run_id"])
        for payload in payloads[:endpoint]:
            prefix.apply(payload)
        assert digest(prefix.projection()) == expected
    assert current_day is not None
    assert journal.portfolio.last_at == journal.calendar_ends[-1]
    if capital is None:
        assert journal.sequence == row["sequence"]
        assert journal.projection() == row["state"]
    result = journal.portfolio.snapshot()
    assert Decimal(result["policy"]["initial_cash"]) == INITIAL_CASH
    cash = Decimal(result["cash"])
    model_equity = Decimal(result["equity"]) - budget_offset
    if not any(account.layers for account in journal.portfolio.accounts.values()):
        assert cash == model_equity
    positions = []
    for contract, account in result["accounts"].items():
        actions = [
            action for frame in account["decisions_with_actions"] for action in frame["actions"]
        ]
        for fill in account["fills"]:
            endpoint = datetime.fromisoformat(fill["fill_bar_end"])
            execution, _, capture = economics[(contract, endpoint)]
            action = next(action for action in actions if action["decision_id"] == fill["decision_id"])
            decided = datetime.fromisoformat(action["at"])
            _, decision_observed, _ = economics[(contract, decided)]
            assert endpoint > max(decision_observed, capture)
            price = Decimal(fill["price"])
            assert execution.bar.low <= price <= execution.bar.high
        positions.append({
            "contract": contract,
            "decisions": actions,
            "fills": account["fills"],
            "execution_events": account.get("execution_events", []),
            "closed_rounds": account["closed_rounds"],
            "terminal_lots": len(journal.portfolio.accounts[contract].layers),
            "net": account["net_pnl"],
            "fees": account["fees"],
        })
    return {
        "run": row["run_id"],
        "source_files": len(row["identity"]["code_hashes"]),
        "sequence": journal.sequence,
        "account_initial_cash": INITIAL_CASH,
        "account_end_cash": cash,
        "account_end_equity": model_equity,
        "scenario_kind": "SHARED_ADMISSION_BUDGET_SENSITIVITY" if budget_offset else "NATIVE_ACCOUNT",
        **({
            "assumed_opening_budget": capital,
            "budget_adjusted_end_equity": result["equity"],
        } if budget_offset else {}),
        "prefix_hashes": prefix_hashes,
        "state_hash": digest(journal.projection()) if capital is None else None,
        "tail_hash": row["tail_hash"] if capital is None else None,
        "observations": clock_counts,
        "delay_seconds": [min(delays), median(delays), max(delays)],
        "day_ends": day_ends,
        "daily": result["daily"] if not budget_offset else None,
        "budget_adjusted_daily": result["daily"] if budget_offset else None,
        "peak_margin": peak_margin,
        "minute_mark_drawdown": drawdown,
        "positions": positions,
        "risk_records": result["risk_records"],
        "pending_exit_contracts": result["pending_exit_contracts"],
        "valuation_unproven": result["valuation_unproven"],
    }


def probe_current(row, payloads):
    from app.subing_model.account import decode_execution
    from app.subing_portfolio_journal import source_hashes
    from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS, portfolio_policy
    from guiyi_quant.subing_one_lot.portfolio import opening_quote, required_margin

    products = EXPANDED_PORTFOLIO_PRODUCTS
    selected = select_fixed_day(payloads, products)
    context = selected[0]["contexts"]
    identity = {
        **row["identity"],
        "started_at": min(item["first_open"] for item in context.values()),
        "code_hashes": source_hashes(),
        "policy": portfolio_policy(products),
    }
    minimum = {}
    maximum = {}
    for event in selected:
        for product, raw in event["rows"].items():
            item = decode_execution(raw["execution"])
            for side in ("LONG", "SHORT"):
                entry, cost = opening_quote(item.bar.close, item.facts, side)
                # Solve the existing shared admission inequality for equity,
                # assuming cash only, no reserved risk and no other position.
                required = required_margin(entry, item.facts, side) / Decimal(".70") + cost
                key = f"{product}:{side}"
                minimum[key] = min(minimum.get(key, required), required)
                maximum[key] = max(maximum.get(key, required), required)
    scenarios = []
    for amount in (100_000, 200_000, 500_000, 1_000_000):
        research_row = {
            "run_id": f"subing-research:{FIXED_DAY}:budget-{amount}",
            "identity": identity,
        }
        scenarios.append(replay_portfolio(research_row, selected, capital=Decimal(amount)))
    return {
        "source_run": row["run_id"], "fixed_day": FIXED_DAY, "scenarios": scenarios,
        "single_lot_equity_floor_min": minimum, "single_lot_equity_floor_max": maximum,
    }


def check_market(row, payloads):
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.market_data.aggregation import expected_intraday_ends
    from app.market_data.domain import BarFrequency, ContractTradingDayQuery
    from app.market_data.research_inputs import load_execution_facts, validate_series
    from app.subing_model.account import decode_execution
    from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS
    from scripts.research.subing_portfolio_replay import verify_schedule
    from app.db.url import normalize_database_url
    from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings
    from sqlalchemy import create_engine

    products = EXPANDED_PORTFOLIO_PRODUCTS
    selected = select_fixed_day(payloads, products)
    contexts = selected[0]["contexts"]
    day = date.fromisoformat(FIXED_DAY)
    fact_directory = DATABASE_FILE.parent / "facts"
    settings, _ = load_private_readonly_settings(DATABASE_FILE.parents[1] / "project.env")
    root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(
        normalize_database_url(settings["DATABASE_URL"]), connect_args={"connect_timeout": 5},
    )
    result = []
    try:
        for product, context in contexts.items():
            source = json.loads((fact_directory / f"{product}.json").read_text())[FIXED_DAY]
            path = Path(source["path"]).resolve(strict=True)
            if not path.is_relative_to(fact_directory.resolve(strict=True)):
                raise ValueError("EXECUTION_FACTS_PATH_INVALID")
            raw = path.read_bytes()
            assert sha256(raw).hexdigest() == source["sha256"]
            facts = json.loads(raw)
            contract = context["contract"]
            prepared = [event["rows"][product] for event in selected if product in event["rows"]]
            observations = [decode_execution(item["execution"]) for item in prepared]
            rebuilt, _ = load_execution_facts(facts, product=product, bars=[x.bar for x in observations])
            assert tuple(observations) == rebuilt
            assert {item["execution_facts"]["payload_sha256"] for item in prepared} == {digest(facts)}
            previous = date.fromisoformat(context["previous"])
            counts = {}
            with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=30):
                market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
                verify_schedule(market, product, {"schedule": {FIXED_DAY: context}}, day, day)
                (owner,) = ActualDominantResearchSegmentLoader(market).owner_segments(
                    symbol=product, since=day, through=day,
                )
                assert owner.contract == contract
                windows = market.session_windows(symbol=product, trading_day=day)
                for frequency in (BarFrequency.M1, BarFrequency.M30, BarFrequency.H1):
                    ends = expected_intraday_ends(windows, frequency.value)
                    series = market.query_contract_trading_days(
                        ContractTradingDayQuery(product, contract, frequency, day, day),
                    )
                    validate_series(
                        series, product=product, contract=contract,
                        frequency=frequency, expected=[(end, day) for end in ends],
                    )
                    counts[frequency.value] = len(series.bars)
                    if frequency is BarFrequency.M1:
                        compared_fields = ("open", "high", "low", "close", "volume", "open_interest")
                        assert tuple(x.bar.bar_end for x in observations) == ends
                        different = Counter(
                            field for recorded, canonical in zip(observations, series.bars, strict=True)
                            for field in compared_fields
                            if getattr(recorded.bar, field) != getattr(canonical, field)
                        )
                daily = market.query_contract_trading_days(
                    ContractTradingDayQuery(product, contract, BarFrequency.D1, previous, day),
                )
                assert tuple(item.trading_day for item in daily.bars) == (previous, day)
                counts["1d"] = len(daily.bars)
            result.append({
                "product": product, "contract": contract, "bars": counts,
                "market_differences": dict(different), "facts_sha256": source["sha256"],
                "facts_time_semantics": facts["time_semantics"], "fee_assumption": facts["fee_assumption"],
            })
    finally:
        engine.dispose()
    return {"source_run": row["run_id"], "day": FIXED_DAY, "products": result}


def replay_old14(facts_directory):
    from guiyi_quant.subing_one_lot.portfolio import INITIAL_CASH, replay
    from scripts.research.subing_portfolio_replay import load_segments

    plan, products, segments, coverage, _, fact_hashes = load_segments(facts_directory, compare_exits=True)
    if len(products) != 14 or any(row["status"] != "VERIFIED" for row in coverage):
        raise ValueError("OLD14_REPLAY_INPUTS_INCOMPLETE")
    run = "phase1-subing-old14"
    original = json.loads((facts_directory / "shared-portfolio-journal-parity.json").read_text())
    assert fact_hashes == original["execution_facts_sha256"]
    inputs = {}
    ends = {}
    for segment in segments:
        for execution in segment.executions:
            at = execution.bar.bar_end
            check_times(segment.observations[at], segment.structures[at.isoformat()], at)
            inputs[(execution.bar.physical_contract, at)] = execution
            day = execution.bar.trading_day.isoformat()
            ends[day] = max(ends.get(day, at), at)

    prefixes = {}
    marks = {}

    def track(book):
        if book.last_at == ends[book.day.isoformat()]:
            prefixes[book.last_at] = book.snapshot()
            marks[book.day.isoformat()] = dict(book.marks)

    result = replay(segments, run, products=products, on_batch=track)
    assert result["daily"] == original["result"]["daily"]
    checkpoints = tuple(prefixes)[:-1]
    prefix_comparison = {}
    for cutoff in checkpoints:
        clipped = []
        for segment in segments:
            executions = tuple(x for x in segment.executions if x.bar.bar_end <= cutoff)
            if not executions:
                continue
            clipped.append(replace(
                segment, executions=executions,
                observations={x.bar.bar_end: segment.observations[x.bar.bar_end] for x in executions},
                structures={x.bar.bar_end.isoformat(): segment.structures[x.bar.bar_end.isoformat()] for x in executions},
                schedule={day: segment.schedule[day] for day in {x.bar.trading_day.isoformat() for x in executions}},
            ))
        clipped_result = replay(clipped, run, products=products)
        expected = prefixes[cutoff]
        differences = [
            key for key in clipped_result if key != "accounts" and clipped_result[key] != expected[key]
        ]
        for contract, account in clipped_result["accounts"].items():
            differences.extend(
                f"accounts.{contract}.{key}" for key in account if account[key] != expected["accounts"][contract][key]
            )
        prefix_comparison[cutoff.isoformat()] = differences

    fills = sorted(
        (fill for account in result["accounts"].values() for fill in account["fills"]),
        key=lambda fill: (fill["fill_bar_end"], fill["fill_id"]),
    )
    cash = INITIAL_CASH
    daily = {}
    open_positions = {}
    for day, recorded in result["daily"].items():
        for fill in (item for item in fills if item["trading_day"] == day):
            at = datetime.fromisoformat(fill["fill_bar_end"])
            assert datetime.fromisoformat(fill["decision_bar_end"]) < at
            contract = fill["contract"]
            execution = inputs[(contract, at)]
            assert execution.bar.trading_day.isoformat() == day and execution.bar.volume > 0
            price = Decimal(fill["price"])
            sign = Decimal(1) if fill["order_side"] == "BUY" else Decimal(-1)
            assert price == execution.bar.close + sign * execution.facts.tick_size
            assert execution.bar.low <= price <= execution.bar.high
            assert execution.facts.limit_down <= price <= execution.facts.limit_up
            fee = execution.facts.fees.amount(fill["fee_kinds"][0], price, execution.facts.multiplier)
            assert fee == Decimal(fill["fee"]) and fill["quantity"] == 1
            cash -= fee
            if fill["action"] == "OPEN":
                assert contract not in open_positions
                open_positions[contract] = fill
            else:
                opening = open_positions.pop(contract)
                assert opening["side"] == fill["side"] and opening["layer_ids"] == fill["layer_ids"]
                profit = (price - Decimal(opening["price"])) * execution.facts.multiplier * -sign
                assert profit == Decimal(fill["gross_realized"])
                cash += profit
        equity = cash
        margin = Decimal(0)
        for contract, opening in open_positions.items():
            execution = marks[day][contract]
            assert execution.bar.trading_day.isoformat() == day
            long = opening["side"] == "LONG"
            sign = Decimal(1) if long else Decimal(-1)
            equity += (execution.bar.close - Decimal(opening["price"])) * execution.facts.multiplier * sign
            ratio = execution.facts.long_margin_ratio if long else execution.facts.short_margin_ratio
            margin += max(execution.bar.close, execution.facts.prev_settlement) * execution.facts.multiplier * ratio
        assert equity == Decimal(recorded["equity"]) and margin == Decimal(recorded["margin"])
        daily[day] = {"cash": cash, "equity": equity, "margin": margin}
    return {
        "requested": plan["dates"], "products": products, "physical_segments": len(segments),
        "minutes": len(inputs), "plan_hash": original["plan_hash"], "facts_sha256": fact_hashes,
        "prefix_comparison": prefix_comparison, "daily": daily, "fills": fills,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "old14", "old16", "jm", "current", "market"))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output must be new")
    if args.mode != "freeze" and args.source is None:
        parser.error("--source required to replay")
    if args.mode == "freeze":
        result = read_journals()
    elif args.mode == "old14":
        result = replay_old14(args.source)
    elif args.mode == "jm":
        result = replay_jm(*verified_input(args.source, OLD_JM))
    elif args.mode == "old16":
        result = replay_portfolio(*verified_input(args.source, OLD_PORTFOLIO))
    elif args.mode == "current":
        result = probe_current(*verified_input(args.source, OLD_PORTFOLIO))
    else:
        result = check_market(*verified_input(args.source, OLD_PORTFOLIO))
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(
            result, stream, ensure_ascii=False, indent=None if args.mode == "freeze" else 2,
            default=str, allow_nan=False,
        )
        stream.write("\n")


if __name__ == "__main__":
    main()
