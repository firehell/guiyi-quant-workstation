"""Bind the existing strict A27 price hypothesis to the 71 Rank59 signal tape."""
from collections import Counter
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_quote66 as quote
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_gate71 as gate

PLAN = '0dcb44036e8ee0dac4425396fffe79dab8cce1f2b066b57f1cfec1e4e4dbef2e'
POLICY = 'subing_adaptive80_rank59_jm15_strict_prior_30m_price_v1'
ARM = 'candidate_adjacent80'
OUTPUT = chain.ROOT/'output/subing-adaptive-80/adjacent'
RANK = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
QUOTE = '88cb16b0d907d2e8fe462a0da10f10f1a21677e6d3731ae36dd47436c417d982'
VETO = quote.VETO
P17 = quote.upper.P17
ALLOWED_DELTA = frozenset(('action', 'before_range', 'reason', 'evidence'))
AT = gate.h.rank.transfer._at


def require(ok, reason):
    if not ok:
        raise ValueError('ADJACENT80_' + reason)


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-adaptive-adjacent80.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')


def project(base, proof, opening):
    """Change only the original JM15 A27 rejection; use the existing P17 decision."""
    if (base['product'], base['frequency'], base['side'], base['action'], base['reason'], base['geometry']) != (
            'jm', '15m', 'SHORT', 'DO_NOT_OPEN', VETO, 'NEAR'):
        return base
    require(all(base[k] == proof[k] for k in ('product', 'frequency', 'side', 'contract', 'at', 'source'))
            and base['confirmed_at'] == proof['known']
            and base['range_reason'] == opening.reason and base['range_exit'] == opening.first_exit_at,
            'POINT_IDENTITY')
    actions, reason = quote.decide(base['action'], base['reason'], base['geometry'], opening.reason, proof)
    if not actions:
        return base
    final = 'OPEN_SHORT' if opening.reason == P17 else 'WAIT_OPENING_RANGE'
    require(base['aligned'] and base['before_range'] == 'DO_NOT_OPEN'
            and actions == ('OPEN_SHORT', final), 'CANDIDATE_ADMISSION')
    reason = reason.replace('QUOTE66_', 'ADJACENT80_', 1)
    return dict(base, before_range=actions[0], action=actions[1], reason=reason,
                evidence=payload_hash((base['evidence'], POLICY, proof, actions)))


def scan(prepared, output=OUTPUT):
    """Rebuild and seal like chain.signals(), retaining the Rank59 scale identity."""
    check_plan()
    execution, physical, seam = prepared
    baseline, scale_hash, rank_pin = chain.signals(prepared, chain.PROBE)
    reference = chain.read(quote.OUTPUT, QUOTE)
    require(rank_pin == RANK and reference['protocol'] == quote.PLAN
            and reference['scale_hash'] == scale_hash and reference['snapshot'] == execution.sources
            and reference['archives'] == payload_hash({k: part.identity for k, part in physical.items()}),
            'FIXED_ORIGIN')
    old_rows = {r['baseline']['source']: r for r in reference['rows']}
    rows, proofs, scales = {}, {}, {}
    for contract, part in physical.items():
        tape = gate.e.Tape(part.item)
        model = gate.h.rank.RankTape(tape.rows['15m'], contract=contract, frequency='15m')
        for cross in part.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            base = baseline[at]
            facts, adjacent, opening, upper = context = gate.inputs(tape, cross)
            clipped = gate.cropped(tape, cross)
            require(context == gate.inputs(clipped, cross), 'CROPPED_GATE')
            m = facts.market
            require(at not in rows and (m.product, m.contract, m.frequency, facts.side, m.source, m.confirmed_at) ==
                    (base['product'], contract, base['frequency'], base['side'], base['source'], base['confirmed_at'])
                    and base['aligned'] == (m.slope * (1 if facts.side == 'LONG' else -1) > 0)
                    and base['range_reason'] == opening.reason and base['range_exit'] == opening.first_exit_at
                    and base['higher'] == [(f, p['end'], p['slope'], p['close_minus_average'])
                                           for f, p in upper.items()]
                    and execution.rank1_by_day[m.trading_day] == contract
                    and str(m.trading_day) <= '2026-03-31', 'BOUND_POINT')
            proof = quote.adjacent.evidence(tape, quote._target(cross))
            require(proof == quote.adjacent.evidence(clipped, quote._target(cross))
                    and (proof['prior'] is None) == (adjacent is None)
                    and (adjacent is None or (adjacent.average.bar.source_identity, adjacent.average.close_minus_average) ==
                         (proof['prior']['source'], proof['prior']['close']-proof['prior']['ema'])), 'CROPPED_A27_PROOF')
            scale = model.evaluate(cross)
            gate.verify_scale(model, cross, scale)
            require((base['geometry'], base['scale_source']) == (scale['verdict'], scale['source']), 'RANK59_PREFIX')
            alternate = project(base, proof, opening)
            old = old_rows[base['source']]
            require(_wire(base) == old['baseline'] and _wire(proof) == old['proof'], 'QUOTE66_MARKET')
            require({k: v for k, v in _wire(alternate).items() if k not in ('reason', 'evidence')} ==
                    {k: v for k, v in old['technical'].items() if k not in ('reason', 'evidence')}, 'QUOTE66_ACTION')
            delta = {k for k in base if alternate[k] != base[k]}
            if delta:
                require(delta == ALLOWED_DELTA and base['reason'] == VETO and base['geometry'] == 'NEAR'
                        and not base['action'].startswith('OPEN_')
                        and quote.apply_rules(base, cross, tape=clipped, scale=scale)['action'] == alternate['action'],
                        'ONLY_PROVEN_A27_SWITCH')
            rows[at] = alternate
            scales[contract, '15m', at] = scale
            proofs[at] = dict(at=at, confirmed_at=m.confirmed_at, trading_day=cross['trading_day'],
                              contract=contract, side=facts.side, source=m.source, evidence=proof,
                              geometry=scale['verdict'], scale_source=scale['source'],
                              scale_last_reference=scale['last_reference'], prior_upper=upper,
                              range_reason=base['range_reason'], range_exit=base['range_exit'],
                              baseline=base['action'], action=alternate['action'], reason=alternate['reason'])
    require(rows.keys() == baseline.keys() and len(rows) == len(old_rows) == 1379
            and sum(at < seam for at in rows) == 573
            and payload_hash([scales[k] for k in sorted(scales)]) == scale_hash, 'FULL_TAPE')
    ordered = {at: rows[at] for at in baseline}
    summary = dict(actions=Counter(r['action'] for r in ordered.values()),
                   transition=Counter((baseline[at]['action'] + '/' + r['action']) for at, r in ordered.items()),
                   changed_by_range=Counter(proofs[at]['range_reason'] for at in ordered if ordered[at] != baseline[at]))
    signal_id = gate.e.store(output/'signals', dict(protocol=PLAN, arm=ARM, original=chain.original.SEALED,
                            geometry=POLICY, scale=scale_hash, rows=list(ordered.values()))).stem
    market_id = gate.e.store(output/'market', dict(protocol=PLAN, policy=POLICY, original=chain.original.SEALED,
                            baseline=rank_pin, quote66=QUOTE, signals=signal_id, scale=scale_hash,
                            snapshot=execution.sources, summary=summary, rows=[proofs[t] for t in ordered])).stem
    return (ordered, scale_hash, signal_id), market_id


def signals(prepared):
    return scan(prepared)[0]


if __name__ == '__main__':
    (_, scale, signal), market = scan(gate.h.prepare(market_only=True))
    print('market', market, 'signals', signal, 'scale', scale)
