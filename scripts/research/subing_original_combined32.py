"""Paired offline replay of two distance references and two opening checks on identical signals."""
from collections import Counter
from dataclasses import asdict
from fractions import Fraction
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_entry31 as long_history
from guiyi_quant import subing_original_entry32 as local_history
from guiyi_quant import subing_original_risk31 as range_only
from guiyi_quant import subing_original_risk32 as pressure
from scripts.research import subing_original_combined31 as prior
from scripts.research import subing_original_entry32 as entry
from scripts.research import subing_original_owner32 as owner
from scripts.research import subing_original_risk32 as risk


def _all_closes(market):
    """At every 15m close, measure only the long-side restriction. No signal is assumed."""
    states, transitions = Counter(), Counter()
    rows = {}
    comparison = []
    for day, opening in market.work.openings.items():
        previous = None
        first_exit = None
        clock = market.data[1][day]['15m'].management_ends
        if tuple(clock[1:]) != opening.expected_15m:
            raise ValueError('COMBINED32_15M_SESSION')
        for at in clock:
            item = market.review(at, side='LONG', frequency='15m')
            price = market.work.index[at].execution.bar.close
            if at != clock[0] and not opening.lower <= price <= opening.upper and first_exit is None:
                first_exit = at
            if (item.first_exit_at != first_exit or any(t > at for t in item.checked)
                    or (item.reason == 'P17_RANGE_EXIT_CONFIRMED') != (first_exit is not None)):
                raise ValueError('COMBINED32_P17_CLOCK')
            if item.price_delta is not None:
                # Check whether a simpler price-only explanation also fits the two elicited charts.
                comparison.append(dict(at=at, price_only=item.price_delta > 0,
                                       with_vwap=item.reason == 'VWAP_STRENGTH_RECHECK',
                                       reviewed=at in risk.risk30.P18_CLOCKS))
            if item.reason == 'VWAP_STRENGTH_RECHECK':
                if len(item.checked) != 2 or item.checked[-1] != at or min(item.price_delta, item.vwap_delta) <= 0:
                    raise ValueError('COMBINED32_STRENGTH_CLOCK')
                state = 'RECHECK'
            else:
                state = 'OUTSIDE_CONFIRMED' if first_exit else 'WAIT'
            if previous is not None and state != previous:
                transitions[f'{previous}->{state}'] += 1
            states[state] += 1
            rows[at] = item
            previous = state
    if set(rows) != set(market.data[3]['15m']):
        raise ValueError('COMBINED32_COMPLETE_MARKS')
    distinct = [r['at'] for r in comparison if r['price_only'] != r['with_vwap']]
    return rows, dict(counts=states, transitions=transitions, comparable=len(comparison),
                      p18=[r for r in comparison if r['reviewed']], different=len(distinct), examples=distinct[:2],
                      digest=payload_hash([asdict(x) for x in rows.values()]))


def _pair(base, old, new):
    """A restriction can postpone an eligible entry, never reverse a direction or open a rejected signal."""
    earlier, later = range_only.qualify_entry(base, old), pressure.qualify_entry(base, new)
    if any(action != base and (base not in range_only.OPEN_ACTIONS or action != 'WAIT_OPENING_RANGE')
           for action in (earlier, later)):
        raise ValueError('COMBINED32_CREATED_SIGNAL')
    return dict(base=base, opening31=earlier, opening32=later)


def joined_signals():
    market = risk.OpeningDisciplineReplay()
    work = market.work
    closes, study = _all_closes(market)
    signals = tuple(prior._inputs(work))
    prefixes = entry.training_prefixes(work, signals)
    history = prior.entry.market_cross_history()
    rows = []
    for facts, adjacent in signals:
        bar = facts.market
        at = bar.bar_end
        prior_range = work.review(at, side=facts.side, frequency='15m')
        updated = market.review(at, side=facts.side, frequency='15m')
        if prior_range.witnesses or (facts.side == 'LONG' and closes[at] != updated):
            raise ValueError('COMBINED32_RANGE_PROVENANCE')
        earlier, first = long_history.evaluate_prefix(facts, history, as_of=bar.confirmed_at, adjacent=adjacent)
        prefix = prefixes[at]
        local, second = local_history.evaluate_relative_prefix(facts, prefix, as_of=bar.confirmed_at, adjacent=adjacent)
        if (earlier.through is not None and earlier.through >= at or any(
                not r.market.confirmed_at < at or r.market.contract != bar.contract for r in local.references)
                or any(x.intent is not None or x.counterfactual for x in (first, second))
                or first.reason in ('LOCAL_AVERAGE_NOT_WITH_TRADE', 'A16_OPPOSITE_30M_AND_60M_AVERAGES')
                and second.action != first.action):
            raise ValueError('COMBINED32_INVALID_EVIDENCE')
        rows.append(dict(at=at, side=facts.side, actual_volume=bar.volume,
                         geometry31=earlier.geometry, geometry32=local.geometry,
                         references=[c.market.bar_end for c in local.references],
                         reason31=first.reason, reason32=second.reason,
                         discipline=asdict(updated), range31=prior_range.reason,
                         entry31=_pair(first.action, prior_range, updated),
                         entry32=_pair(second.action, prior_range, updated)))

    if len(rows) != 71 or len(prefixes) != len(rows) or len(closes) != 981:
        raise ValueError('COMBINED32_COVERAGE')
    panels = {rule: {check: Counter(r[rule][check] for r in rows)
                     for check in ('base', 'opening31', 'opening32')} for rule in ('entry31', 'entry32')}
    changes = Counter(f"{r['entry31']['opening31']}->{r['entry32']['opening32']}" for r in rows
                      if r['entry31']['opening31'] != r['entry32']['opening32'])
    return _wire(dict(days=len(work.openings), closes=study, crosses=len(rows), panels=panels, changes=changes,
                      signals=rows, market_sha256=payload_hash(work.data[-1]),
                      history_sha256=entry.cmp.digest(entry.cmp.encoded(tuple(map(asdict, history)))),
                      turnover_sha256=risk.intraday.prior.IDENTITY,
                      policies=[long_history.PREFIX_POLICY, local_history.POLICY, range_only.POLICY, pressure.POLICY],
                      study_only=True, independent_score=None, intent=None))


def _local_inversions(cases):
    """Diagnose the limits of a monotone rule on two crossing ratios. Never infer a trade."""
    by_chart = {}
    for name, sample in cases.items():
        labels = sample['human_geometry']
        facts = sample['facts']
        refs = sample['evaluations']['actual']['relative_geometry']['references']
        if labels not in ('NEAR', 'FAR') or len(refs) != 2:
            continue
        market = facts['market']
        height, price = Fraction(market['height']), Fraction(market['close'])
        if not height or any(not Fraction(r['market']['height']) for r in refs):
            continue
        group = (market['contract'], market['frequency'], facts['side'], height > 0, tuple(r['side'] for r in refs))
        ratios = []
        for prior_cross in refs:
            prior_bar = prior_cross['market']
            multiple = abs(height / Fraction(prior_bar['height']))
            ratios.extend((multiple, multiple * Fraction(prior_bar['close']) / price))
        by_chart[name] = group, labels, ratios
    return sorted((near, far) for near, (g, a, x) in by_chart.items() if a == 'NEAR'
                  for far, (h, b, y) in by_chart.items() if b == 'FAR' and g == h
                  and all(i > j for i, j in zip(x, y, strict=True)))


def _distance_pairs(cases):
    """Compare the two hypotheses without falling back to a lone vote or voting on human labels."""
    counts, grades, changes = Counter(), Counter(), {}
    for key, sample in cases.items():
        if sample['facts']['side'] != 'LONG' or sample['human_geometry'] not in ('NEAR', 'FAR'):
            continue
        actual = sample['evaluations']['actual']
        earlier = actual['prior_market_only']['geometry']['geometry']
        recent = actual['relative_geometry']['geometry']
        counts[f'{earlier}->{recent}'] += 1
        verdict = earlier if earlier == recent else 'UNPROVEN'
        grade = 'ABSTAIN' if verdict == 'UNPROVEN' else 'MATCH' if verdict == sample['human_geometry'] else 'DIFFERENCE'
        grades[grade] += 1
        changes[key] = [earlier, recent, sample['human_geometry']]
        for lane, cell in sample['evaluations'].items():
            result = cell['result']
            if (result['intent'] is not None or result['counterfactual'] != (lane != 'actual')
                    or result['action'] != actual['result']['action']
                    or cell['relative_geometry'] != actual['relative_geometry']):
                raise ValueError('COMBINED32_VOLUME_CHANGED_DECISION')
    if sum(grades.values()) != 25:
        raise ValueError('COMBINED32_LONG_CHARTS')
    return dict(pairs=counts, agreement_only=grades, charts=changes)


def replay():
    from scripts.research import subing_original_discipline32 as discipline

    blind = owner.reviewed_path()
    a = entry.replay()
    b = discipline.replay()
    c = risk.replay()
    joined = joined_signals()
    if (any(report['independent_score'] is not None for report in (a, b, c, joined))
            or a['intent'] is not None or b['autonomous_entries'] or c['intents'] or joined['intent'] is not None
            or c['p18_label_used_in_rule'] or c['answer_sha256'] != owner.previous.RULE_SHA
            or a['training_crosses'] != joined['crosses'] or a['policy'] != local_history.POLICY
            or c['policy'] != pressure.POLICY or joined['days'] != c['audited_days']
            or joined['market_sha256'] != payload_hash(c['sources']) or b['market_sha256'] != c['sources']):
        raise ValueError('COMBINED32_AUTHORITY')
    observations = {row['at']: row for row in c['observations'] if row['frequency'] == '15m'}
    comparison = {row['at']: (row['discipline'], row['side']) for row in joined['signals']}
    if (len(observations) != joined['crosses']
            or len(c['observed_invalidations']) != joined['closes']['transitions']['RECHECK->WAIT']
            or comparison != {at: (rec['discipline'], rec['side']) for at, rec in observations.items()}):
        raise ValueError('COMBINED32_CLOCK')
    book = b['conditional_long']
    return dict(scope='OPENED_HISTORY_ONLY', blind=blind, relative=a['counts'],
                inversions=_local_inversions(a['cases']), distances=_distance_pairs(a['cases']),
                holding=dict(fills=book['fills'], rounds=book['completed_rounds'], b19=len(book['b19_fills']),
                             paused=len(book['stop_events']), reviewed=len(book['recovery_reviews'])),
                opening=c['counts'], examples=c['p18_examples'],
                joint={k: v for k, v in joined.items() if k != 'signals'})


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
