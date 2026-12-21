"""Read-only actual-market execution witnesses for the standalone Original account."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import json

from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.research_inputs import payload_hash, validate_series, _wire
from app.private_settings import load_private_readonly_settings
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import (
    EXECUTION_VERSION, ExecutionMinute, MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy,
    SubmitExit, SubmitOpenings, replay_account,
)
from guiyi_quant.subing_original.exits import ExitObservation, ExitObligation, ExitState, evaluate_exit, record_exit_fill
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research.subing_phase2_coverage import (
    ROOT, DATA_ERRORS, CanonicalMonthlyStore, MarketCatalog, MarketDataService, diagnostic,
)
from scripts.research.subing_phase2_execution_inventory import document, known_constraints
from scripts.research.subing_original_account_journal import persist

D = Decimal
DAYS = (date(2026, 2, 4), date(2026, 2, 5))
ENTRY = datetime.fromisoformat("2026-02-03T21:15:00+08:00")
COMPETITION = datetime.fromisoformat("2026-02-04T09:05:00+08:00")
SCRIPTED_EXIT = datetime.fromisoformat("2026-02-05T14:00:00+08:00")
OWNER_FIRST = datetime.fromisoformat("2026-02-04T13:45:00+08:00")
OWNER_FIRST_SOURCE = "C01-owner-confirmed-2026-12-11-15m-1345-first"
SWITCH_CASES = (
    ((date(2026, 4, 16), date(2026, 4, 17)), "JM2605"),
    ((date(2023, 4, 13), date(2023, 4, 14)), "JM2305"),
)


def archive_days(path, products, days, *, outgoing=()):
    """Read checked archive parameters for exact days, preserving unknown order bounds."""
    hashes = {}
    scope = document(path / "scope.json", hashes, digest_key=True)
    specs = document(path / "rqdata-contract-specs.json", hashes, digest_key=True)["contracts"]
    owners = {(p, date.fromisoformat(day)): c for p, day, c in scope["rank1"]
              if p in products and date.fromisoformat(day) in days}
    wanted = {(c, day) for (_, day), c in owners.items()} | set(outgoing)
    daily = {(c, date.fromisoformat(str(day))): (D(str(lo)), D(str(hi)), D(str(prev)))
             for c, day, lo, hi, _, prev, _ in document(path / "native-daily-limits-settlement.json.gz", hashes)
             if (c, date.fromisoformat(str(day))) in wanted}
    terms = {}
    index = document(path / "trading-parameter-sources.json", hashes)
    if index["failed_requests"]:
        raise ValueError("ORIGINAL_PARTIAL_ARCHIVE")
    for part in index["sources"]:
        filename = part["file"]
        product = filename.split("-")[0]
        if product not in products:
            continue
        if Path(filename).name != filename:
            raise ValueError("ORIGINAL_ARCHIVE_PATH")
        body = document(path / "rqdata-trading-parameters" / filename, hashes, digest_key=True)
        if (part["compressed_sha256"] != hashes[filename] or part["sha256"] != body["sha256"]
                or part["rows"] != len(body["rows"])):
            raise ValueError("ORIGINAL_ARCHIVE_PARAMETER_INDEX_MISMATCH")
        for row in body["rows"]:
            contract, day = row["contract"], date.fromisoformat(row["trading_day"])
            key = (contract, day)
            if key not in daily or not known_constraints(row):
                continue
            if key in terms:
                raise ValueError("ORIGINAL_DUPLICATE_CONTRACT_DAY_FACTS")
            spec = specs[contract]
            if not (spec["catalog_identity_match"] and spec["product"] == product
                    and spec["listed"] <= str(day) < spec["expired"]):
                raise ValueError("ORIGINAL_ARCHIVE_SPEC_MISMATCH")
            lo, hi, prev = daily[key]
            source = payload_hash((hashes[filename], hashes["native-daily-limits-settlement.json.gz"], key))
            fees = [D(row[k]) for k in ("open_commission", "close_commission", "close_commission_today")]
            pairs = tuple(v for fee in fees for v in (
                (fee, D(0)) if row["commission_type"] == "by_money" else (D(0), fee)
            ))
            facts = ExecutionFacts(contract, day, D(spec["tick_size"]), D(spec["multiplier"]), prev,
                                   D(row["long_margin_ratio"]), D(row["short_margin_ratio"]),
                                   hi, lo, FeeSchedule(*pairs, source_id=source), source)
            lower, upper = row["min_order_quantity"], row["max_order_quantity"]
            terms[key] = (facts, int(D(lower)), int(D(upper)) if upper is not None else None)
    return owners, terms, hashes


def read_minutes(market, owners, terms, *, products=TRADING_PRODUCTS, days=DAYS, outgoing=()):
    groups = defaultdict(list)
    evidence = []
    for product in products:
        segments = ActualDominantResearchSegmentLoader(market).owner_segments(
            symbol=product, since=days[0], through=days[-1],
        )
        for day in days:
            contract = next(s.contract for s in segments if s.start_trading_day <= day <= s.end_trading_day)
            if contract != owners[product, day]:
                raise ValueError("ORIGINAL_RANK1_ARCHIVE_MISMATCH")
            _contract_day(market, groups, evidence, terms, product, contract, day, rank1=True)
        market.release_decoded_read_caches()
    for product, contract, day in outgoing:
        try:
            _contract_day(market, groups, evidence, terms, product, contract, day, rank1=False)
        except DATA_ERRORS as exc:
            evidence.append(dict(product=product, contract=contract, day=day, count=0,
                                 rank1=False, status="OLD_LEG_DATA_UNVERIFIED", diagnostic=diagnostic(exc)))
        market.release_decoded_read_caches()
    return groups, evidence


def _contract_day(market, groups, evidence, terms, product, contract, day, *, rank1):
    windows = market.session_windows(symbol=product, trading_day=day)
    expected = market.expected_contract_replay_endpoints(
        symbol=product, contract=contract, frequency=BarFrequency.M1, trading_day=day,
        cutoff=windows[-1].end, since=day,
    )
    result = market.query_contract_trading_days(
        ContractTradingDayQuery(product, contract, BarFrequency.M1, day, day),
    )
    validate_series(result, product=product, contract=contract, frequency=BarFrequency.M1, expected=expected)
    proof = payload_hash((result.request_identity, tuple(b.as_record() for b in result.bars)))
    key = (contract, day)
    status = "VERIFIED" if key in terms else "DAILY_EXECUTION_FACTS_MISSING"
    evidence.append(dict(product=product, contract=contract, day=day, count=len(result.bars),
                         source_sha256=proof, status=status, rank1=rank1,
                         order_bounds=None if key not in terms else terms[key][1:]))
    if key not in terms:
        return
    facts, lower, upper = terms[key]
    for candle in result.bars:
        end = candle.bar_end
        window = next(w for w in windows if w.start < end <= w.end)
        bar = StrategyBar(product, contract, "1m", end, day, candle.open, candle.high,
                          candle.low, candle.close, candle.volume, candle.open_interest,
                          f"{proof}:{end.isoformat()}", end, session_open_at=window.start,
                          session_close_at=windows[-1].end)
        # Archived terms have no receipt clock. This registered retrospective scenario
        # treats them as available before the session; no historical arrival is claimed.
        groups[end].append(ExecutionMinute(ExecutionBar(bar, facts), end, windows[0].start,
                                          rank1, lower, upper))


def case_context(market, chart):
    hashes = {}
    frozen = document(chart / "15m.json", hashes)["bars"]
    factors = document(chart / "indicator_rows.json", hashes)["15m"]
    owner = document(chart / "owner-response-01.json", hashes)
    if owner["actual_trade"] or not owner["future_bars_visible"] or "我会开多" not in owner["owner_quote_verbatim"]:
        raise ValueError("ORIGINAL_CASE_OWNER_EVIDENCE_CHANGED")
    inputs = {datetime.fromisoformat(r["bar_end"]): r for r in frozen if r["trading_day"] in set(map(str, DAYS))}
    rows = market.query_contract_trading_days(ContractTradingDayQuery("jm", "JM2605", BarFrequency.M15, *DAYS))
    if tuple(inputs) != tuple(b.bar_end for b in rows.bars) or any(
        tuple(D(inputs[b.bar_end][k]) for k in ("open", "high", "low", "close", "volume")) !=
        (b.open, b.high, b.low, b.close, b.volume) for b in rows.bars
    ):
        raise ValueError("ORIGINAL_CASE_CANONICAL_REFINEMENT")
    ema = {datetime.fromisoformat(r["bar_end"]): r["ema"] for r in factors}
    return rows.bars, ema, hashes


def detail(account, journal_directory=None):
    restored = replay_account(account.run_id, account.policy, account.tape)
    if (account.valuation(), account.fills, account.order_events, account.positions,
            account.pending_exits, account.daily) != (
                restored.valuation(), restored.fills, restored.order_events, restored.positions,
                restored.pending_exits, restored.daily):
        raise ValueError("ORIGINAL_WITNESS_RESTART_MISMATCH")
    return dict(run_id=account.run_id, policy=asdict(account.policy),
                marks=account.valuation(), daily={str(k): v for k, v in account.daily.items()},
                orders=[asdict(e) for e in account.order_events], fills=[asdict(f) for f in account.fills],
                held=[asdict(p) for p in account.positions.values()],
                pending_exits=[asdict(p) for p in account.pending_exits.values()], restart_match=True,
                input_sha256=payload_hash(tuple(asdict(command) for command in account.tape)),
                journal=persist(account, journal_directory) if journal_directory is not None else None)


def single_case(groups, bars, emas, journal_directory=None, *, confirmed_top=False):
    run = "original-C01-owner-context-witness" if confirmed_top else "original-C01-post-hoc-witness"
    account = OriginalAccount(run, ResearchPolicy(("jm",)))
    by_end = {bar.bar_end: (previous, bar) for previous, bar in zip(bars, bars[1:])}
    observations = []
    state = None
    for at, rows in sorted(groups.items()):
        jm = tuple(r for r in rows if r.execution.bar.product == "jm")
        if not jm:
            continue
        before_fills = len(account.fills)
        account.apply(MinuteBatch(jm))
        if at == ENTRY:
            # O6 four lots and a workbench stop offset are separate from the post-hoc entry.
            stop = jm[0].execution.bar.close - D(10)
            account.apply(SubmitOpenings(at, (OpenRequest("C01-chart-A", "jm", "JM2605", "LONG",
                                                         4, at, stop, "C01-owner-response-01"),)))
        p = account.positions.get("JM2605")
        if p and state is None:
            f = account.fills[-1]
            state = ExitState(p.position_id, "jm", "JM2605", "LONG", "15m", f.fill_at)
        if state is not None and state.pending is not None:
            for fill in account.fills[before_fills:]:
                state = record_exit_fill(state, fill.decision_id, fill.quantity, fill.fill_at)
        if state is not None and p is None:
            break
        if state is None or at not in by_end:
            continue
        previous, bar = by_end[at]
        if confirmed_top and at == OWNER_FIRST:
            state = replace(state, episode_evidence_id=OWNER_FIRST_SOURCE,
                            first_break_at=None, intervening_bars=0)
        observation = ExitObservation("jm", "JM2605", "15m", at, at, bar.close, previous.bar_end,
                                      previous.low, previous.high, D(str(emas[at])),
                                      case_reduce_evidence_id=OWNER_FIRST_SOURCE
                                      if confirmed_top and at == OWNER_FIRST else None)
        decision = evaluate_exit(state, observation, quantity=p.quantity)
        state = decision.state
        observations.append(dict(at=at, close=bar.close, previous_low=previous.low, ema21=observation.ema21,
                                 status=decision.status, reasons=decision.reasons))
        if decision.intent is not None:
            account.apply(SubmitExit(decision.intent))
        if decision.status == "WAIT_EVIDENCE" and not confirmed_top:
            break
    if confirmed_top:
        if [f.action for f in account.fills] != ["OPEN", "REDUCE", "CLEAR"] or account.positions:
            raise ValueError("ORIGINAL_CONFIRMED_CASE_EXIT_WITNESS_INCOMPLETE")
        return dict(result=detail(account, journal_directory), decision_observations=observations,
                    status="CONDITIONAL_OWNER_ACTIONS_SIMULATED",
                    scope="four lots carried from post-hoc entry by explicit scenario assumption; owner-confirmed "
                          "15m / 13:45 first valid trigger, prior technical candidates not assigned fills")
    return dict(result=detail(account, journal_directory), decision_observations=observations,
                status="EXIT_RULE_EVIDENCE_REQUIRED" if observations and observations[-1]["status"] == "WAIT_EVIDENCE"
                else "NO_VERIFIED_FOLLOW_UP_ACTION",
                scope="post-hoc entry witness; four lot O6 / fixed 15m initial reference, sequentially stop at first unknown")


def competition(groups, cash, fee=1, ticks=1, journal_directory=None):
    account = OriginalAccount(f"original-execution-witness-shared-{cash}-{fee}-{ticks}",
                              ResearchPolicy(TRADING_PRODUCTS, initial_cash=D(cash), fee_factor=D(fee),
                                             slippage_ticks=ticks, trade_risk_limit=D("20000")))
    for at, rows in sorted(groups.items()):
        account.apply(MinuteBatch(tuple(rows)))
        if at == COMPETITION:
            requests = []
            for row in rows:
                b, f = row.execution.bar, row.execution.facts
                requests.append(OpenRequest(f"explicit:{b.product}", b.product, b.physical_contract, "LONG",
                                            4, at, b.close - f.tick_size * 8, "EXPLICIT_EXECUTION_TEST"))
            if set(r.product for r in requests) != set(TRADING_PRODUCTS):
                raise ValueError("ORIGINAL_COMPETITION_ALL_15_NOT_OBSERVED")
            account.apply(SubmitOpenings(at, tuple(requests)))
        if at == SCRIPTED_EXIT:
            for c, p in list(account.positions.items()):
                account.apply(SubmitExit(ExitObligation(f"test-close:{c}", p.position_id, c, "CLEAR",
                    p.quantity, p.quantity, at, ("SCRIPTED_EXECUTION_TEST",), ("EXPLICIT_EXECUTION_TEST",))))
    output = detail(account, journal_directory)
    output["order_statuses"] = dict(Counter((e.reason) for e in account.order_events if e.status == "REJECTED"))
    return output


def rollover(groups, days, old_contract, *, use_outgoing, journal_directory=None):
    suffix = "authority-input" if use_outgoing else "new-leg-only"
    account = OriginalAccount(f"original-witness-roll-{days[-1]}-{suffix}", ResearchPolicy(("jm",)))
    issue_times = {
        datetime.fromisoformat(f"{days[0]}T09:{minute:02d}:00+08:00")
        for minute in (5, 10, 15)
    }
    closing = datetime.fromisoformat(f"{days[0]}T15:00:00+08:00")
    for at, unfiltered in sorted(groups.items()):
        rows = tuple(row for row in unfiltered if use_outgoing or row.active_rank1)
        if not rows:
            continue
        account.apply(MinuteBatch(rows))
        if at in issue_times and not account.positions and not account.pending_opens:
            b, f = rows[0].execution.bar, rows[0].execution.facts
            request = OpenRequest(f"roll-witness:{at.isoformat()}", b.product, b.physical_contract,
                                  "LONG", 4, at, b.close - 8 * f.tick_size, "EXPLICIT_ROLLOVER_WITNESS")
            account.apply(SubmitOpenings(at, (request,)))
        if at == closing and old_contract in account.positions:
            p = account.positions[old_contract]
            account.apply(SubmitExit(ExitObligation("roll-witness:close-old", p.position_id, old_contract,
                "CLEAR", p.quantity, p.quantity, at, ("SCRIPTED_OLD_LEG_EXIT",), ("EXPLICIT_ROLLOVER_WITNESS",))))
    if not account.fills:
        raise ValueError("ORIGINAL_ROLL_WITNESS_NO_OLD_POSITION")
    return detail(account, journal_directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--chart", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new witness output path")
    owners, facts, hashes = archive_days(args.archive, TRADING_PRODUCTS, DAYS)
    roll_cases = [(days, old_contract, *archive_days(
        args.archive, ("jm",), days, outgoing=((old_contract, days[-1]),),
    )) for days, old_contract in SWITCH_CASES]
    settings, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), connect_args={"connect_timeout": 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=600):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT / "data/universe/product_window_starts.csv",
                                                           reuse_session_windows=True)
            minutes, evidence = read_minutes(market, owners, facts)
            bars, emas, chart_hashes = case_context(market, args.chart)
            rollover_inputs = [
                (days, old_contract, roll_hashes, *read_minutes(
                    market, roll_owners, roll_terms, products=("jm",), days=days,
                    outgoing=(("jm", old_contract, days[-1]),),
                )) for days, old_contract, roll_owners, roll_terms, roll_hashes in roll_cases
            ]
    except OperationalError:
        raise SystemExit("ORIGINAL_WITNESS_CATALOG_UNREACHABLE") from None
    finally:
        engine.dispose()
    result = dict(version=EXECUTION_VERSION, trading_days=DAYS, archived_fact_hashes=hashes,
                  chart_hashes=chart_hashes, rank1_evidence=evidence,
                  case=single_case(minutes, bars, emas, args.output.parent),
                  owner_confirmed_top=single_case(minutes, bars, emas, args.output.parent, confirmed_top=True),
                  all_15_explicit_requests=[
                      competition(minutes, cash, fee, ticks, journal_directory=args.output.parent)
                      for cash, fee, ticks in (("100000", 1, 1), ("1000000", 1, 1), ("1000000", 2, 2))
                  ],
                  rollover=[
                      dict(days=days, archive_hashes=roll_hashes, market=proof,
                           runs=[rollover(rows, days, old, use_outgoing=use,
                                          journal_directory=args.output.parent)
                                 for use in ((True, False) if any(
                                     not r["rank1"] and r["status"] == "VERIFIED" for r in proof
                                 ) else (True,))])
                      for days, old, roll_hashes, rows, proof in rollover_inputs
                  ])
    with args.output.open("x") as handle:
        json.dump(_wire(result), handle, ensure_ascii=False, indent=2)
    print(args.output, "verified rows", sum(e["count"] for e in evidence))


if __name__ == "__main__":
    main()
