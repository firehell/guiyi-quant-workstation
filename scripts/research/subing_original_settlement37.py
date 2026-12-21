"""Read-only lineage and P7 boundary audit for opened JM2605 trading days."""

from datetime import date, datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.backtest_center.historical_plus_costs import COMBINED_COST_INDEX_SHA256, read_cost_slice
from app.backtest_center.plus_costs import DatedCosts, reviewed_cost_path
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk22 as risk
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_joint_audit36 as previous
from scripts.research import subing_original_center33 as center
from scripts.research import subing_original_holding17 as tape
from scripts.research import subing_original_holding24 as sessions

CONTRACT = "JM2605"
AUDIT = "d7ca0c23334900f21056abbc8d67c5e31e71117b80a944a0d065cfcd9709daf7"
JOINT = "8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd"
EXACT_DAYS = (date(2026, 1, 19), date(2026, 1, 20))
BOUNDARY_DAYS = frozenset((date(2025, 12, 29), date(2026, 1, 19)))
TICK = timedelta(microseconds=1)
OUT = center.ROOT / "output/subing-original-evidence-37/settlement"
PROVIDER_ARCHIVE = center.ROOT / "output/newow-full-execution-inputs-20261202"
PROVIDER_SHA = "cc9490ced10eeb76441f6899b4501dd479748b13c63bb99f17fa0264cb7c0588"
MEMBER_SHA = "3526c16da24145dde11534879142b27df4cdb48effac72bb6c264a898a10d7a7"
OWNER_SHA = "f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071"
WITNESSES_SHA = "bf39b07af272e28d7cad03fff52cd28bf59272673e71cbe534237466486906b6"
RATIO = "short_margin_ratio"


def read_hashed(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError("SETTLEMENT37_SOURCE_DIGEST")
    return data


def default_index():
    from app.api.workstation_settings import PROFILE, profile
    from app.runtime_handover import runtime_directory

    values, _ = profile(runtime_directory() / PROFILE)
    return Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).parent / "historical-terms-2023-2026-v2/index.json"


def _provider_rows():
    index = json.loads((PROVIDER_ARCHIVE / "trading-parameter-sources.json").read_bytes())
    entry, = [row for row in index["sources"] if row["file"] == "jm-00.json.gz"]
    if entry["compressed_sha256"] != PROVIDER_SHA or index["failed_requests"]:
        raise ValueError("SETTLEMENT37_PROVIDER_INDEX")
    raw = read_hashed(PROVIDER_ARCHIVE / "rqdata-trading-parameters" / entry["file"], PROVIDER_SHA)
    source = json.loads(gzip.decompress(raw))
    if (source["sha256"] != entry["sha256"] or len(source["rows"]) != entry["rows"]
            or source["source"] != "rqdatac.futures.get_trading_parameters"):
        raise ValueError("SETTLEMENT37_PROVIDER_MEMBER")
    return {date.fromisoformat(row["trading_day"]): row for row in source["rows"]
            if row["contract"] == CONTRACT and date.fromisoformat(row["trading_day"]) in EXACT_DAYS}


def completed_amount(quantity, multiplier, settlement, historical, provider_sha):
    """Revalue with the explicit short settlement column and preserve its lineage."""
    if (type(quantity) is not int or quantity < 1 or historical["contract"] != CONTRACT
            or historical["provider_sha256"] != provider_sha or historical["rank1"] is not True):
        raise ValueError("SETTLEMENT37_EXPOSURE_OR_PROVIDER")
    short = D(historical["settlement_margin"][RATIO])
    if not short.is_finite() or short <= 0:
        raise ValueError("SETTLEMENT37_INVALID_SHORT_RATIO")
    return dict(short_rate=short, model_margin=D(settlement) * D(multiplier) * quantity * short,
                independent_short_rate=None, independent_margin=None, status="VERIFIED_MODEL_REBUILD_SAME_SOURCE")


def _independent_inventory(historical, timeline):
    proof = json.loads(read_hashed(
        center.ROOT / "output/newow-history-followup-20261204/dce/settlement-time-witnesses.json", WITNESSES_SHA))
    matched = [row for row in proof if row["contract"] == CONTRACT
               and date.fromisoformat(row["trading_day"]) in EXACT_DAYS]
    if matched:
        raise ValueError("SETTLEMENT37_INDEPENDENT_WITNESS_NEEDS_REVIEW")
    freeze = json.loads((center.ROOT / "output/subing-phase2-s05-fold01-freeze.json").read_bytes())
    train_start, train_end = map(date.fromisoformat, freeze["training"]["window"])
    if train_start <= min(EXACT_DAYS) <= train_end:
        raise ValueError("SETTLEMENT37_PHASE2_SCOPE_NEEDS_REVIEW")
    return dict(reviewed_dce_transition_witnesses=len(proof), exact_jm2605_matches=0, witness_digest=WITNESSES_SHA,
                phase2_training_window=[train_start, train_end], phase2_exact_days_covered=False,
                center_preserved_field="settlement_long_margin", timeline=timeline,
                indexed_terms=historical.member_sha256, same_provider=PROVIDER_SHA,
                independent_state="INDEPENDENT_SHORT_SETTLEMENT_MARGIN_UNPROVEN")


def _settlement(audited, index_path):
    latest = center.read(center.NATIVE_SHA)
    center_view = center.read(center.REFERENCE_SHA)
    historical = read_cost_slice(index_path, CONTRACT, EXACT_DAYS)
    if (historical.index_sha256, historical.member_sha256) != (COMBINED_COST_INDEX_SHA256, MEMBER_SHA):
        raise ValueError("SETTLEMENT37_INDEX_LINEAGE")
    historical.verify_unchanged()

    path = reviewed_cost_path(CONTRACT)
    timeline = json.loads(read_hashed(path, latest["timeline"]))
    if (timeline["evidence"]["historical_cost_index_sha256"] != historical.index_sha256
            or timeline["evidence"]["historical_cost_member_sha256"] != historical.member_sha256):
        raise ValueError("SETTLEMENT37_PLUS_LINEAGE")
    plus = DatedCosts.load(path, CONTRACT, EXACT_DAYS, signal_frequency="15m")
    providers = _provider_rows()
    short_days = {date.fromisoformat(day["day"]): day for day in audited["accounts"]["candidate"]["days"]
                  if day["side"] == "SHORT"}
    if set(short_days) != set(EXACT_DAYS) or set(providers) != set(EXACT_DAYS):
        raise ValueError("SETTLEMENT37_EXACT_DATE_SCOPE")
    rows = []
    for day in EXACT_DAYS:
        at = day.isoformat()
        exposure, member_day, provider, native = short_days[day], historical.rows[day], providers[day], latest["days"][at]
        official = center_view["days"][at]
        if (exposure["settlement_margin"] is not None or official["contract"] != CONTRACT
                or D(official["settlement"]) != D(exposure["settlement"])
                or D(native["settle"]) != D(exposure["settlement"])
                or D(member_day[RATIO]) != D(provider[RATIO]) or D(native["terms"][RATIO]) != D(provider[RATIO])
                or D(plus.margin_at_settlement[day][RATIO]) != D(member_day["settlement_margin"][RATIO])
                or member_day["settlement_changes"] or day in plus.effective_at_settlement):
            raise ValueError("SETTLEMENT37_SETTLEMENT_SCOPE")
        rows.append(dict(day=day, contract=CONTRACT, quantity=exposure["quantity"], settlement=exposure["settlement"],
                         settlement_equity=exposure["settlement_equity"], close_margin=exposure["close_margin"],
                         **completed_amount(exposure["quantity"], latest["multiplier"], exposure["settlement"],
                                            member_day, PROVIDER_SHA)))
    plus.verify_unchanged()
    return dict(rows=rows, lineage=_independent_inventory(historical, latest["timeline"]))


def boundary_checks(at, confirmed, next_minute, original_session, next_session):
    """Expose the existing timing contract at an actual completed session endpoint."""
    if (at != original_session.end or confirmed != at + TICK
            or not confirmed < next_session.start < next_minute <= next_session.end):
        raise ValueError("SETTLEMENT37_BOUNDARY_CLOCK")
    cases = ((at, at, original_session), (at, confirmed, original_session),
             (confirmed, confirmed, original_session), (next_minute, next_minute, next_session))
    checks = [risk._current_completion(
        risk.Completion(CONTRACT, "15m", at, observed, proof), contract=CONTRACT,
        frequency="15m", day=original_session.trading_day, endpoint=at, at=now,
    ) for observed, now, proof in cases]
    if checks != [True, False, False, False]:
        raise ValueError("SETTLEMENT37_CURRENT_CONTRACT_DRIFT")
    return dict(endpoint_only=True, endpoint_has_confirmed_signal=False, confirmed_same_session=False,
                reusing_signal_after_reopen=False, next_physical_minute=next_minute)


def _p7(joint, audited):
    owner_file = center.ROOT / "output/subing-original-owner-review" / (OWNER_SHA + ".txt")
    owner = read_hashed(owner_file, OWNER_SHA).decode()
    if "连续损失3笔这个品种暂停，跨交易日行情继续出现机会就可以恢复" not in owner:
        raise ValueError("SETTLEMENT37_P7_OWNER")
    minutes, clock, _, frames, market_hashes = tape._archive()
    primary = {minute.execution.bar.bar_end: minute for minute in minutes if minute.execution.bar.trading_day in BOUNDARY_DAYS}
    calendar = {d.sessions[0].trading_day: d.sessions for d in sessions._calendar(clock)
                if d.sessions[0].trading_day in BOUNDARY_DAYS}
    frame = frames["15m"]
    ends = tuple(frame)
    accounts, physical = {}, {}
    for label, run in joint["accounts"].items():
        verified = audited["accounts"][label]
        by_at = {datetime.fromisoformat(row["at"]): row for row in verified["withheld_entries"]}
        rows = []
        if run["market_sha256"] != market_hashes or verified["input_sha256"] != payload_hash(run):
            raise ValueError("SETTLEMENT37_P7_MARKET_IDENTITY")
        for case in run["candidates"]:
            if case["result"] != "P7_RECOVERY_SESSION_END_UNPROVEN":
                continue
            at, confirmed = map(datetime.fromisoformat, (case["at"], case["confirmed_at"]))
            day = date.fromisoformat(case["trading_day"])
            minute = primary[at]
            mark = minute.execution.bar
            prior_close = frame[ends[ends.index(at) - 1]]
            now_close = frame[at]
            point = cross_point((prior_close["dif"], prior_close["dea"]), now_close["dif"], now_close["dea"])
            first, following = [(a, b) for a, b in zip(calendar[day], calendar[day][1:])
                                if a.start < at == a.end][0]
            next_minute = next(t for t in clock[day]["15m"].minute_ends if t > at)
            next_complete = next(t for t in clock[day]["15m"].management_ends if t > at)
            prior_pause = by_at[at]["paused_on"]
            if (point.cross != "DEATH" or case["action"] != "OPEN_SHORT" or mark.close != D(now_close["close"])
                    or mark.physical_contract != CONTRACT or mark.trading_day != day or not minute.active_rank1
                    or date.fromisoformat(prior_pause) >= day or not case.get("p17_first_exit_at")
                    or datetime.fromisoformat(case["p17_first_exit_at"]) > at
                    or any(case.get(k) for k in ("held_side", "pending_side", "pending_exit_id", "request_id", "submission_events"))
                    or minute.received_at != at):
                raise ValueError("SETTLEMENT37_P7_FROZEN_STATE")
            next_review = next((row for row in run["recoveries"]
                                if row["allowed"] and datetime.fromisoformat(row["at"]) > at), None)
            physical[at] = dict(day=day, endpoint=at, signal_confirmed_at=confirmed,
                                source=mark.source_identity, session=as_clock(first),
                                next_session=as_clock(following), next_completed_15m=next_complete,
                                checks=boundary_checks(at, confirmed, next_minute, first, following))
            rows.append(dict(at=at, side=case["side"], paused_on=prior_pause, outcome=case["result"],
                             request_submitted=False, later_recovery=None if next_review is None else next_review["at"],
                             later_recovery_side=None if next_review is None else next_review["side"]))
        accounts[label] = dict(decisions=rows, terminal_halted_products=run["account"]["halted_products"])
    if sum(len(a["decisions"]) for a in accounts.values()) != 5 or len(physical) != 2:
        raise ValueError("SETTLEMENT37_P7_COVERAGE")
    return dict(owner_sha256=OWNER_SHA, accounts=accounts, physical=[physical[at] for at in sorted(physical)],
                exact_source_does_not_define_session_edge=True, existing_contract_status="FAIL_CLOSED",
                causal_recovery_change_proven=False)


def as_clock(proof):
    return dict(start=proof.start, end=proof.end, known_at=proof.known_at, source=proof.source_identity)


def replay(index_path=None):
    audited = json.loads(read_hashed(previous.OUTPUT / (AUDIT + ".json"), AUDIT))
    joint = json.loads(read_hashed(previous.OUTPUT.parent / "joint" / (JOINT + ".json"), JOINT))
    if audited["input_sha256"] != JOINT:
        raise ValueError("SETTLEMENT37_JOINT_IDENTITY")
    return _wire(dict(scope="OPENED_JM2605_EXACT_TRADING_DAYS_ONLY", joint=JOINT, audit=AUDIT,
                      settlement=_settlement(audited, index_path or default_index()), p7=_p7(joint, audited),
                      independent_score=None))


if __name__ == "__main__":
    document = replay()
    raw = json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    path = OUT / (sha256(raw).hexdigest() + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError("SETTLEMENT37_PUBLICATION_DRIFT")
    print(path)
