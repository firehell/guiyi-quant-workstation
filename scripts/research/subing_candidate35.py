"""Sensitivity to the verified warm history. Never look at the current or subsequent crossover for the median."""
from collections import Counter
from fractions import Fraction

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_candidate34 as candidate
from scripts.research import subing_original_prefix35 as warm


COLD = '45680dcbd3b687822773cfc61072c4a632f31c6f01ab50cc5abb04d2aa4838ef'
CHECK = 'dd22ba68e4f58753d54f0a51ea78b5ae01592e9f8795cdc39db10e3e74bb6561'


def signals():
    archive = warm.prior.study._checked(warm.OUTPUT / (warm.ARCHIVE + '.json'), warm.ARCHIVE)
    # Exclude even the warmed document's development section before calculating signals.
    bars = [b for b in archive['bars'] if b['trading_day'] <= candidate.center.END.isoformat()]
    market = candidate.original.risk.OpeningDisciplineReplay()
    return _signal_rows(bars, market, candidate.original.prior._inputs(market.work))


def _signal_rows(bars, market, frames):
    points = tuple(warm.entry._crosses(bars, 'JM2605', warm.ARCHIVE))
    ends = [point.market.bar_end for point in points]
    rows = []
    for facts, adjacent in frames:
        m = facts.market
        prefix = warm.prefix_for(facts, points, ends)
        evidence, finding = candidate.evaluate_background_prefix(facts, prefix, as_of=m.confirmed_at, adjacent=adjacent)
        if evidence.count != 20 or evidence.last_reference >= m.bar_end or not evidence.ratio:
            raise ValueError('CANDIDATE35_WARMUP')
        gate = market.review(m.bar_end, side=facts.side, frequency=m.frequency)
        rows.append(dict(at=m.bar_end, side=facts.side, range_reason=gate.reason,
                         base=candidate.opening.qualify_entry(finding.action, gate), base_reason=finding.reason,
                         candidate=candidate.admission(facts.side, evidence, finding, gate),
                         ratio=evidence.ratio, last_reference=evidence.last_reference.astimezone(m.bar_end.tzinfo),
                         source=m.source, crossing=m.height))
    return rows


def chart_scores():
    report = warm.prior.study._checked(warm.OUTPUT / (CHECK + '.json'), CHECK)
    counts = Counter()
    for row in report['cases'].values():
        if row['original'] is None:
            continue
        evidence = candidate.BackgroundFinding(**row['median'])
        revised = 'NEAR' if candidate.expanded(evidence) else evidence.geometry
        for label, flag in (('reference', evidence.geometry), ('candidate', revised)):
            grade = 'ABSTAIN' if flag == 'UNPROVEN' else 'MATCH' if flag == row['original'] else 'DIFFERENCE'
            counts[f"{label}:{row['side']}:{grade}"] += 1
    return counts


def replay():
    rows = signals()
    previous = warm.prior.study._checked(candidate.OUTPUT / (COLD + '.json'), COLD)
    for i, (old, now) in enumerate(zip(previous['decisions'], _wire(rows), strict=True)):
        if (any(old[key] != now[key] for key in ('source', 'at', 'side', 'range_reason', 'crossing'))
                or i >= 20 and old != now or Fraction(now['ratio']) <= 0):
            raise ValueError('CANDIDATE35_ONLY_WARMUP_MAY_CHANGE')
    accounts = candidate.replay_pair(rows, label_prefix='verified_listing_history:')
    return _wire(dict(policy=candidate.POLICY, archive=warm.ARCHIVE, cold=COLD, signal_hash=payload_hash(rows),
                      decisions=rows, accounts=accounts, chart_scores=chart_scores(), independent_score=None,
                      scope='TRAINING_ONLY_SEPARATE_DIRECTION_ACCOUNTS'))


if __name__ == '__main__':
    outcome = replay()
    print(warm.save(outcome), outcome['chart_scores'])
    for name, runs in outcome['accounts'].items():
        for side, run in runs.items():
            print(name, side, len(run['rounds']), run['summary']['final_equity_change'], run['summary']['max_drawdown'])
