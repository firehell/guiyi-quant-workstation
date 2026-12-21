"""Hash-chain and restore a local Original account witness across processes."""
import argparse
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

from app.backtest_center.codec import digest, encode
from app.market_data.research_inputs import _wire
from app.subing_model.account import decode_execution
from guiyi_quant.subing_original.account import (
    EXECUTION_VERSION, ExecutionMinute, MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy,
    SubmitExit, SubmitOpenings, replay_account,
)
from guiyi_quant.subing_original.exits import ExitObligation


def _record(command):
    return dict(kind=type(command).__name__, value=_wire(asdict(command)))


def _code_hashes():
    modules = (
        "guiyi_quant.subing_original.account", "guiyi_quant.subing_original.exits",
        "guiyi_quant.subing_inputs", "guiyi_quant.paper", "guiyi_quant.subing_one_lot.portfolio",
        "app.subing_model.account", "app.backtest_center.codec", "app.market_data.research_inputs",
    )
    result = {name: sha256(Path(sys.modules[name].__file__).read_bytes()).hexdigest() for name in modules}
    result["journal"] = sha256(Path(__file__).read_bytes()).hexdigest()
    return result


def _command(record):
    value = record["value"]
    match record["kind"]:
        case "MinuteBatch":
            return MinuteBatch(tuple(ExecutionMinute(
                decode_execution(r["execution"]), datetime.fromisoformat(r["received_at"]),
                datetime.fromisoformat(r["facts_known_at"]), r["active_rank1"], r["minimum_order"],
                r["maximum_order"],
            ) for r in value["rows"]))
        case "SubmitOpenings":
            return SubmitOpenings(datetime.fromisoformat(value["confirmed_at"]), tuple(
                OpenRequest(**{**request, "confirmed_at": datetime.fromisoformat(request["confirmed_at"]),
                               "risk_stop": Decimal(request["risk_stop"])})
                for request in value["requests"]
            ))
        case "SubmitExit":
            obligation = value["obligation"]
            return SubmitExit(ExitObligation(**{
                **obligation, "confirmed_at": datetime.fromisoformat(obligation["confirmed_at"]),
                "reasons": tuple(obligation["reasons"]), "evidence_ids": tuple(obligation["evidence_ids"]),
            }))
        case _:
            raise ValueError("ORIGINAL_JOURNAL_UNKNOWN_COMMAND")


def projection(account):
    return _wire(dict(
        valuation=account.valuation(), cash=account.cash,
        last_command_at=account.last_command_at,
        fees=sum((fill.fee for fill in account.fills), Decimal(0)),
        positions={c: asdict(p) for c, p in account.positions.items()},
        fills=[asdict(f) for f in account.fills], order_events=[asdict(e) for e in account.order_events],
        pending_exits={c: asdict(p) for c, p in account.pending_exits.items()},
        working_exit_days=account.working_exit_days,
        pending_opens={c: asdict(p) for c, p in account.pending_opens.items()},
        valuation_days={str(day): v for day, v in account.daily.items()},
    ))


def _chain(path, commands, run_id, start, previous):
    h = sha256()
    with path.open("xb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as stream:
        for sequence, command in enumerate(commands, start):
            row = dict(run_id=run_id, sequence=sequence, previous=previous, command=_record(command))
            previous = digest(row)
            line = (encode(dict(row, hash=previous)) + "\n").encode()
            stream.write(line)
            h.update(line)
    return dict(filename=path.name, count=len(commands), stream_sha256=h.hexdigest(), tail=previous,
                file_sha256=sha256(path.read_bytes()).hexdigest())


def persist(account, directory):
    """Save prefix and continuation; prefix includes accepted unresolved work when possible."""
    tape = account.tape
    exits = [i for i, command in enumerate(tape) if isinstance(command, SubmitExit)]
    opens = [i for i, command in enumerate(tape) if isinstance(command, SubmitOpenings)]
    split = 1 + (exits[-1] if exits else opens[-1]) if exits or opens else len(tape) // 2
    if not 0 < split < len(tape):
        raise ValueError("ORIGINAL_JOURNAL_CHECKPOINT_MISSING")
    stem = directory / account.run_id
    policy = _wire(asdict(account.policy))
    identity = dict(run_id=account.run_id, execution_version=EXECUTION_VERSION,
                    policy=policy, code_hashes=_code_hashes())
    prefix = _chain(stem.with_suffix(".prefix.jsonl.gz"), tape[:split], account.run_id, 1, digest(identity))
    suffix = _chain(stem.with_suffix(".suffix.jsonl.gz"), tape[split:], account.run_id, split + 1, prefix["tail"])
    state = projection(replay_account(account.run_id, account.policy, tape[:split]))
    return dict(identity=identity, prefix=prefix, suffix=suffix, checkpoint_projection=digest(state),
                checkpoint_pending_opens=len(state["pending_opens"]),
                checkpoint_pending_exits=len(state["pending_exits"]),
                final_projection=digest(projection(account)))


def _restore_part(account, directory, part, start, previous):
    name = part["filename"]
    if Path(name).name != name:
        raise ValueError("ORIGINAL_JOURNAL_INVALID_PATH")
    path = directory / name
    if sha256(path.read_bytes()).hexdigest() != part["file_sha256"]:
        raise ValueError("ORIGINAL_JOURNAL_FILE_HASH_CONFLICT")
    h, count = sha256(), 0
    with gzip.open(path, "rb") as stream:
        for sequence, line in enumerate(stream, start):
            row = json.loads(line)
            checksum = row.pop("hash")
            if (row["run_id"] != account.run_id or row["sequence"] != sequence
                    or row["previous"] != previous or digest(row) != checksum):
                raise ValueError("ORIGINAL_JOURNAL_CHAIN_CONFLICT")
            account.apply(_command(row["command"]))
            previous = checksum
            count += 1
            h.update(line)
    if count != part["count"] or previous != part["tail"] or h.hexdigest() != part["stream_sha256"]:
        raise ValueError("ORIGINAL_JOURNAL_PART_MISMATCH")


def restore(descriptor, directory):
    identity = descriptor["identity"]
    if identity["execution_version"] != EXECUTION_VERSION:
        raise ValueError("ORIGINAL_JOURNAL_EXECUTION_VERSION_CHANGED")
    if identity["code_hashes"] != _code_hashes():
        raise ValueError("ORIGINAL_JOURNAL_SOURCE_HASH_CHANGED")
    policy = identity["policy"]
    account = OriginalAccount(identity["run_id"], ResearchPolicy(
        **{key: tuple(value) if key == "products" else int(value) if key == "slippage_ticks"
           else Decimal(value) for key, value in policy.items()},
    ))
    prefix, suffix = descriptor["prefix"], descriptor["suffix"]
    _restore_part(account, directory, prefix, 1, digest(identity))
    checkpoint = projection(account)
    if digest(checkpoint) != descriptor["checkpoint_projection"]:
        raise ValueError("ORIGINAL_JOURNAL_CHECKPOINT_MISMATCH")
    _restore_part(account, directory, suffix, prefix["count"] + 1, prefix["tail"])
    final = projection(account)
    if digest(final) != descriptor["final_projection"]:
        raise ValueError("ORIGINAL_JOURNAL_RESUME_MISMATCH")
    if account.cash != account.policy.initial_cash + sum(
        (fill.gross - fill.fee for fill in account.fills), Decimal(0),
    ):
        raise ValueError("ORIGINAL_JOURNAL_CASH_RECONCILIATION")
    return dict(run_id=account.run_id, checkpoint=descriptor["checkpoint_projection"],
                final=descriptor["final_projection"], cash=final["cash"], fees=final["fees"],
                fills=len(final["fills"]), positions=len(final["positions"]),
                pending_exits=len(final["pending_exits"]), pending_opens=len(final["pending_opens"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--witness", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = args.witness.read_bytes()
    witness = json.loads(raw)
    cases = [witness["case"]["result"], *witness["all_15_explicit_requests"]]
    if "owner_confirmed_top" in witness:
        cases.append(witness["owner_confirmed_top"]["result"])
    for rollover in witness.get("rollover", []):
        cases.extend(rollover["runs"])
    recovered = [restore(case["journal"], args.witness.parent) for case in cases]
    with args.output.open("x") as output:
        json.dump(dict(witness_sha256=sha256(raw).hexdigest(), runs=recovered), output, indent=2)
    print("restored across processes", len(recovered))


if __name__ == "__main__":
    main()
