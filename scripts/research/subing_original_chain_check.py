"""Rebuild JM2605 decisions from archived minutes, including cutoffs before and after handover."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

from scripts.research import subing_original_training_chain as chain

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'output/subing-original-training-chain/verified'
INDEX = '2529dd35e5b7c7d2e7b5822fb7dee56759289be2211bee1fdc67064d148b59e9'


def read(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'CHAIN_ARCHIVE_DRIFT {path.name}')
    return raw


def _check_prefix(model, rows, since, source, tape, full, day, sessions=None):
    days = [p for p in full['minute_days'] if p['day'] <= day]
    if sessions:
        days[-1] = dict(days[-1], sessions=days[-1]['sessions'][:sessions])
    cutoff = datetime.fromisoformat(days[-1]['sessions'][-1]['end'])
    short_tape = tuple(m for m in tape if m.execution.bar.bar_end <= cutoff)
    limited = {k: [r for r in data if chain.end(r) <= cutoff] for k, data in rows.items()}
    _, prefix = chain.replay(model, limited, since, source, short_tape, days, through=date.fromisoformat(day),
                             partial_day=sessions is not None)
    for group, clock in (('fills', 'fill_at'), ('holding_trace', 'bar_end'), ('candidates', 'bar_end')):
        expected = [r for r in full[group] if datetime.fromisoformat(r[clock]) <= cutoff]
        if chain._wire(prefix[group]) != expected:
            raise ValueError(f'CHAIN_PREFIX_MISMATCH {day} {group}')
    if not sessions and chain._wire(prefix['final']['valuation_days'][day]) != full['final']['valuation_days'][day]:
        raise ValueError('CHAIN_VALUATION_MISMATCH')
    return dict(through=cutoff.isoformat(), minutes=len(short_tape), quantity=prefix['remaining_quantity'])


def check():
    manifest = json.loads(read(BASE / 'chains.json', INDEX))
    report = json.loads(read(BASE / 'report.json', manifest['report_sha256']))
    raw = read(BASE / 'account-tape.jsonl.gz', manifest['account_tape_sha256'])
    records = [json.loads(line) for line in gzip.decompress(raw).splitlines()]
    # Original recorded requests and exits do not feed the new decisions.
    tape = tuple(chain.blind.recorded_minute(row) for row in records if row['kind'] == 'MinuteBatch')
    model, rows, since, source = chain.load_inputs()
    account, recomputed = chain.replay(model, rows, since, source, tape, report['minute_days'])
    if ([chain.journal._record(command) for command in account.tape] != records
            or chain._wire(recomputed) != {k: v for k, v in report.items() if k != 'execution_parameter_sources'}):
        raise ValueError('CHAIN_DECISION_OR_ACCOUNT_DIFFERENCE')
    starts = {}
    for event in account.tape:
        if isinstance(event, chain.SubmitOpenings):
            for request in event.requests:
                starts[request.decision_id] = request.confirmed_at
        if isinstance(event, chain.SubmitExit):
            starts[event.obligation.intent_id] = event.obligation.confirmed_at
    if any(f.contract != 'JM2605' or f.fill_at <= starts[f.decision_id] for f in account.fills):
        raise ValueError('CHAIN_FILL_TIME_OR_CONTRACT')
    trades = chain._wire(chain.trade_chains(recomputed['fills']))
    if (trades != manifest['trades'] or any(t['status'] != 'CLOSED' for t in trades)
            or report['remaining_quantity'] or report['interruption'] or account.pending_exits or account.pending_opens
            or sum(Decimal(t['net']) for t in trades) != Decimal(report['simulated_net_equity_change'])):
        raise ValueError('CHAIN_TERMINAL_RECONCILIATION')
    prefixes = [_check_prefix(model, rows, since, source, tape, report, day)
                for day in ('2025-12-17', '2026-01-19', '2026-01-30', '2026-02-02', '2026-02-04')]
    held = [_check_prefix(model, rows, since, source, tape, report, day, sessions=1)
            for day in ('2026-02-02', '2026-02-04')]
    if [p['quantity'] for p in held] != [4, 3]:
        raise ValueError('CHAIN_HANDOVER_OR_REDUCTION_DRIFT')
    prefixes.extend(held)
    return dict(inputs=len(records), minutes=len(tape), trades=len(trades), fills=len(account.fills),
                reduced=sum(len(t['fills']) == 3 for t in trades), prefixes=prefixes,
                scope='TRAINING_ONLY_FIXED_QUANTITY', independent_human_score=None)


if __name__ == '__main__':
    print(json.dumps(check(), indent=2))
