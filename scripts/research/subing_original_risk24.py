"""Offline journal extension for opening EMA provenance, P6 sizing and P7 recovery."""
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_risk24 as account
from scripts.research import subing_original_risk23 as previous


record = previous.record


def _command(raw):
    if raw['kind'] != 'Basis':
        return previous._command(raw)
    body = raw['value']
    return account.Basis(**{**body, 'bar_end': datetime.fromisoformat(body['bar_end']),
                            'ema': Decimal(body['ema'])})


def projection(ledger):
    return previous.projection(ledger) | _wire(dict(
        execution_version=account.VERSION,
        current_bases={k: asdict(b) for k, b in ledger.bases.items()},
        opening_plans={k: [asdict(basis), asdict(plan)] for k, (basis, plan) in ledger.plans.items()}))


def restore(run_id, policy, records, *, calendar=()):
    ledger = account.Account(run_id, policy, calendar=calendar)
    for raw in records:
        ledger.apply(_command(raw))
    return ledger
