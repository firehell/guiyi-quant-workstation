"""Read-only checks of the shared replay, B13 across clocks, and short quantity uncertainty."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_basis25 as evidence
from scripts.research import subing_original_holding25 as shorts
from scripts.research import subing_original_long24 as training
from scripts.research import subing_original_portfolio25 as portfolio
from scripts.research import subing_original_signals25 as signals


DT = datetime.fromisoformat


def _entries(market, actual):
    evidence_rows = signals.replay(market)
    if payload_hash(evidence_rows) != actual['signal_classifier_sha256']:
        raise ValueError('COMBINED25_CLASSIFIER_DRIFT')
    events = [row for batch in evidence_rows['batches'] for row in batch['events']]
    if (len({row['event_id'] for row in events}) != 83 or len(evidence_rows['batches']) != 29
            or Counter(row['side'] for row in events) != dict(LONG=38, SHORT=45)):
        raise ValueError('COMBINED25_CROSS_COVERAGE')
    for row in events:
        ema = row['ema21']
        at = DT(row['bar_end'])
        basis = evidence.ledger.account.Basis(row['contract'], row['side'], row['frequency'], at,
                                              D(ema['value']), ema['source_identity'])
        current = evidence.authenticated_average(market, row['product'], basis)
        if (DT(ema['bar_end']) != at or DT(ema['confirmed_at']) != at
                or D(current['close']) != D(row['close']) or D(current['volume']) != D(row['actual_volume'])
                or row['current_strict']['status'] != 'WAIT_EVIDENCE' or row['intent'] is not None):
            raise ValueError('COMBINED25_CURRENT_BAR_OR_STATUS')
    eligible, = [r for r in events if r['condition_support']['frozen_open_conditionally_supported']]
    if (eligible['frozen_basis'] != 'RECOMPUTED_AND_VERIFIED_AGAINST_SEAL'
            or eligible['event_id'] != 'jm:JM2605:15m:2026-02-03T13:15:00+00:00'):
        raise ValueError('COMBINED25_CONDITIONAL_QUALIFICATION')
    return len(events)


def _b13(market, conditional):
    # A new study, not a second sample. Require matching observations and receipts
    # without ever copying a command or a balance from the 43-day account.
    single = training.Replay(training._prepared()).drive()
    one = {m.execution.bar.bar_end: m for m in single.minutes if str(m.execution.bar.trading_day) in portfolio.shared.DAYS}
    shared = {m.execution.bar.bar_end: m for raw in market['minutes']
              for m in evidence.ledger._command(raw).rows if m.execution.bar.physical_contract == 'JM2605'}
    if len(shared) != 690 or one != shared:
        raise ValueError('COMBINED25_B13_MARKET')
    first = DT('2026-02-03T21:15:00+08:00')
    peers = _wire([asdict(f) for f in single.account.fills if f.fill_at >= first])
    fills = conditional['fills']
    if ([(f['action'], f['quantity']) for f in fills] != [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
            or len(peers) != len(fills) or any(DT(f['fill_at']) not in shared for f in fills)):
        raise ValueError('COMBINED25_B13_FILL_SCOPE')
    for old, new in zip(peers, fills, strict=True):
        if (any(old[key] == new[key] for key in ('decision_id', 'fill_id')) or
                any(new[key] != old[key] for key in old.keys() - {'decision_id', 'fill_id'})):
            raise ValueError('COMBINED25_B13_RECEIPT')
    baseline = _wire([row for row in single.management if row['at'] >= first])
    if len(baseline) != 8:
        raise ValueError('COMBINED25_B13_HOLDING_SCOPE')
    for old, new in zip(baseline, conditional['management'], strict=True):
        if (old['at'] != new['bar_end'] or old['position_quantity'] != new['quantity']
                or any(old[k] != new[k] for k in ('frequency', 'status', 'reasons', 'handover'))
                or bool(old['exit']) != bool(new['exit']) or old['exit'] and any(
                    old['exit'][k] != new['exit'][k] for k in ('action', 'quantity', 'confirmed_at', 'reasons'))):
            raise ValueError('COMBINED25_B13_MANAGEMENT')
    return dict(shared_jm_minutes=len(shared), management=len(baseline), fills=len(fills),
                costs=str(sum(D(f['fee']) for f in fills)), different_account_ids=True)


def _short_changes(report):
    if len(report['origins']) != 7 or report['autonomous_entries'] or report['independent_score'] is not None:
        raise ValueError('COMBINED25_SHORT_SCOPE')
    paths = [origin[k] for origin in report['origins'] for k in ('p6_p7', 'if_given_handover') if origin[k]]
    if len(paths) != 9 or any(r['status'] != 'FLAT_AFTER_EXECUTION' or r['quantity'] for r in paths):
        raise ValueError('COMBINED25_GIVEN_SHORT_PATH')
    changed, = [r for r in paths if r['fills_changed']]
    wait, = [r for r in changed['management'] if shorts.rule.WAIT_PRIOR_HIGH in r['reasons']]
    if (DT(wait['at']) != DT('2026-01-15T21:30:00+08:00') or wait['action'] or not wait['unresolved_s1']
            or 'unresolved_size_review' not in changed['restart_checks']
            or [f['quantity'] for f in changed['prior_b24']['fills']] != [4, 1, 1, 2]
            or [f['quantity'] for f in changed['fills']] != [4, 1, 3]):
        raise ValueError('COMBINED25_UNPROVEN_REMAINDER')
    return dict(paths=len(paths), changed=1, unresolved_at=wait['at'], final_research_clear=3)


def verify():
    market = evidence.inputs.load(expected_sha256=evidence.inputs.MARKET_SHA)
    result = portfolio.replay()
    strict, conditional = result['strict'], result['conditional']
    if (result['physical_minutes'] != 9810 or result['market_clocks'] != 1110 or len(result['products']) != 15
            or result['independent_score'] is not None or strict['commands'] != {'MinuteBatch': 1110}
            or strict['fills'] or strict['results'] != {'WAIT_EVIDENCE': 83}
            or len(conditional['restarts']) < 3 or conditional['account']['account']['positions']):
        raise ValueError('COMBINED25_SHARED_ACCOUNT')
    return dict(crosses_verified=_entries(market, result), strict_fills=0,
                b13=_b13(market, conditional), short_audit=_short_changes(shorts.replay()),
                additional_accepted_items=[])


if __name__ == '__main__':
    print(json.dumps(verify(), sort_keys=True))
