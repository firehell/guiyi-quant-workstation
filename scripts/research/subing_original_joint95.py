"""Separate a genuine P18 question from an earlier veto at the same close."""

from collections import Counter
from decimal import Decimal
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_admission87 as admission
from scripts.research import subing_original_ceiling79 as ceiling
from scripts.research import subing_original_opening86 as opening
from scripts.research import subing_original_scope92 as scope


GEOMETRY = ceiling.gate.GEOMETRY
INSIDE = 'INSIDE_BEFORE_FIRST_EXIT'
FIRST = 'OPENING_BOX_FIRST_LINE'
NEAR = 'NEAR'
A32_REVIEW = '30344ef15aa4852327e5d453a8b958c35d1bb4938e3cfcacc4b724792178a261'


def check(condition, reason):
    if not condition:
        raise ValueError(f'JOINT95_{reason}')


def reachability(first_reason, geometry, opening_proof):
    """Explain remaining gates. An upstream answer never grants P18 permission."""
    state, reason = opening_proof['state'], opening_proof['reason']
    if first_reason != GEOMETRY:
        return 'EARLIER_GATE'
    if geometry == 'FAR':
        return 'GEOMETRY_FAR'
    check(geometry in (NEAR, 'UNPROVEN'), 'GEOMETRY')
    if reason == opening.P17:
        return 'P17_PASSED' if geometry == NEAR else 'D3_ONLY'
    if state == FIRST:
        return 'FIRST_BOX_LINE' if geometry == NEAR else 'D3_AND_FIRST_BOX_LINE'
    if state == INSIDE and reason == 'P18_UNPROVEN':
        return 'P18_AFTER_NEAR' if geometry == NEAR else 'D3_AND_P18'
    if state == INSIDE and reason == 'P18_SCOPE_UNPROVEN':
        return 'P18_SCOPE_UNPROVEN' if geometry == NEAR else 'D3_AND_P18_SCOPE_UNPROVEN'
    if state == INSIDE and reason == 'P18_ZERO_WIDTH_UNPROVEN':
        return 'ZERO_WIDTH' if geometry == NEAR else 'D3_AND_ZERO_WIDTH'
    return 'OPENING_PREFIX_REQUIRED'


def _opened(action):
    return action in ('OPEN_LONG', 'OPEN_SHORT')


def _totals(rows):
    return dict(rows=len(rows), gates=dict(Counter(r['stage'] for r in rows)),
                first=dict(Counter(r['reason'] for r in rows)),
                live_open=sum(_opened(r['action']) for r in rows))


def market(prepared):
    """Rebuild the Original market actions and attach the matching completed range state."""
    rows = admission.build(prepared)
    tapes, crosses, windows = opening.old.market_context(prepared)
    range_tape = opening.market_panel(tapes, crosses, windows)
    ranges = {row['at']: row for row in range_tape['rows']}
    check(ranges.keys() == rows.keys(), 'MARKET_SCOPE')
    output = {}
    for at, row in rows.items():
        r = ranges[at]
        check((r['contract'], r['last_source'], r['known_at'], r['reason'], r['first_exit']) ==
              (row['contract'], row['source'], row['confirmed_at'], row['range_reason'], row['range_exit'])
              and r['last_known'] == row['confirmed_at']
              and (r['first_exit_known'] is None or r['first_exit_known'] <= r['known_at'])
              and row['intent'] is None and row['geometry'] == 'UNPROVEN', 'LIVE_CLOCK_OR_RULE')
        # The original action retains its market-time geometry status.
        output[at] = dict(row, opening=r, stage=reachability(row['reason'], row['geometry'], r))
    return output, tapes, windows


def compare_quantity(row, chart, era, quantities):
    """Score one development chart without making the owner's answer an order input."""
    product, contract, frequency, day, at, side = row['key']
    actual = row['projection']['UNPROVEN']['actual']['original']
    near = row['projection']['NEAR']['actual']['median']
    observed = row['human_geometry']
    by_geometry = row['projection'][observed]['actual']['median']
    first = actual['reason']
    check((chart['contract'], chart['day'], chart['at'], chart['side'], chart['frequency'], chart['reason'],
           chart['bar_source'], chart['archived_other_gate']) ==
          (contract, day, admission.AT(at), side, frequency, row['range_reason'], row['source'], first),
          'CHART_IDENTITY')
    stage = reachability(first, observed, chart)
    hypothetically_allow = stage == 'P18_AFTER_NEAR'
    if hypothetically_allow:
        check(near['action'] == 'WAIT_OPENING_RANGE' and near['before'] == 'OPEN_'+side
              and chart['first_exit'] is None and 0 < chart['rows_after_open'], 'P18_ONLY_REACHABILITY')
    label_rows = []
    for quantity, item in quantities.items():
        labels = set(item['answers'])
        exact_live = ceiling.explicitly_matches(actual['action'], labels)
        exact_known_geometry = ceiling.explicitly_matches(by_geometry['action'], labels)
        if by_geometry['action'] == 'WAIT_OPENING_RANGE' and labels == {'OBSERVE'}:
            difference = 'EXPLICIT_OBSERVE_VS_TECHNICAL_WAIT'
        else:
            difference = 'ACTION_MATCH' if exact_known_geometry else 'ACTION_DIFFERENCE'
        label_rows.append(dict(quantity=quantity, answers=sorted(labels), lanes=item['lanes'],
                               exact_live=exact_live, exact_with_answer_geometry=exact_known_geometry,
                               difference=difference,
                               would_match_if_only_p18_allowed=hypothetically_allow and labels == {'OPEN_'+side},
                               would_lose_no_open_if_only_p18_allowed=hypothetically_allow and
                               all(not _opened(label) for label in labels)))
    return dict(key=row['key'], name=row['names'][0], product=product, frequency=frequency, side=side,
                era=era, first=first, opening=chart, stage=stage, actual=actual['action'],
                geometry_review_only=observed, with_answer_geometry=by_geometry['action'],
                conditional_if_p18_allowed=near['before'] if hypothetically_allow else None,
                a27_scope=scope.scope(product, frequency, side), quantities=label_rows)


def _group_cases(cases):
    return dict(charts=len(cases), quantities=sum(len(c['quantities']) for c in cases),
                live_open=sum(_opened(c['actual']) for c in cases),
                live_exact=sum(q['exact_live'] for c in cases for q in c['quantities']),
                retrospective_exact=sum(q['exact_with_answer_geometry'] for c in cases for q in c['quantities']),
                p18_permission_gains=sum(q['would_match_if_only_p18_allowed'] for c in cases for q in c['quantities']),
                p18_permission_losses=sum(q['would_lose_no_open_if_only_p18_allowed']
                                          for c in cases for q in c['quantities']),
                action_differences_by_gate=dict(Counter(c['first'] if c['stage'] == 'EARLIER_GATE' else c['stage']
                    for c in cases for q in c['quantities'] if not q['exact_with_answer_geometry'])))


def _scope_cases(raw, panels):
    rows = {}
    for era in ceiling.ERAS:
        cases = []
        for row in raw:
            lanes = [dict(lane, quantity=Decimal(lane['quantity'])) for lane in row['lanes']]
            cases.append(compare_quantity(row, panels[row['names'][0]], era, ceiling.merged(lanes, era)))
        labels = {(c['product'], c['frequency'], c['side']) for c in cases}
        rows[era] = dict(cases=cases, overall=_group_cases(cases),
                         before_exit=_group_cases([c for c in cases if c['opening']['state'] == INSIDE]),
                         panels={'/'.join(key): _group_cases([c for c in cases if
                                 (c['product'], c['frequency'], c['side']) == key]) for key in sorted(labels)})
    return rows


def _figures(figures, market_rows):
    result = []
    for item in figures:
        row = market_rows[admission.AT(item['at'])]
        state = row['opening']
        check((row['contract'], row['side'], row['frequency'], state['rows_after_open'], state['state'])
              == (item['contract'], 'LONG', '15m', item['completed_inside'], INSIDE), 'FIGURE_MARKET_IDENTITY')
        proof = dict(case=item['figure'], hypothetical_other_gates_assumed=True, owner=item['answer'],
                     source=item['answer_source'], market_source=row['source'], at=row['at'],
                     available_at=row['confirmed_at'], height=row['height'], slope=row['slope'],
                     higher=row['upper_evidence'], inside=state['rows_after_open'],
                     observed_action=row['action'], prior=row['reason'], state=row['stage'],
                     would_reach_p18_if_only_d3_resolved=reachability(row['reason'], NEAR, state) == 'P18_AFTER_NEAR')
        result.append(proof)
    return result


def _a32(read):
    path = admission.chain.ROOT / 'output/subing-original-74/session/calibration'
    evidence = read(path, A32_REVIEW)
    rows = [row for row in evidence['rows'] if row['example'] in ('A32-1', 'A32-2')]
    check({row['example'] for row in rows} == {'A32-1', 'A32-2'} and len(rows) == 2 and all(
        row['contract'] == 'JM2505' and row['at'][:10] <= opening.LAST
        and not row['lanes']['as_of']['near'] and row['lanes']['earlier']['near'] and
        {r['action'] for r in row['lanes'].values()} == {'DO_NOT_OPEN'} for row in rows), 'A32_SCOPE')
    return rows


def study(prepared=None):
    """Return the joined historical diagnostics, no writes and no account replay."""
    if prepared is None:
        prepared = admission.chain.h.prepare(market_only=True)
    live, tapes, windows = market(prepared)
    read = admission.chain.read
    target = read(ceiling.OUTPUT, opening.CASES)
    audit = read(opening.OUTPUT, scope.OPENING86)
    check(target['protocol'] == ceiling.PLAN and audit['protocol'] == opening.PLAN
          and len(target['rows']) == 35 and all(r['key'][3] <= opening.LAST for r in target['rows']),
          'SEALED_CASES')
    panels = opening.answered_cases(tapes, windows)
    check(_wire(panels) == audit['cases'], 'RECOMPUTED_CASES')
    for row in target['rows']:
        p, c, f, day, stamp, side = row['key']
        if (p, f) != ('jm', '15m'):
            continue
        actual = live[admission.AT(stamp)]
        check((actual['contract'], actual['day'], actual['side'], actual['source'], actual['confirmed_at'],
               actual['range_reason'], actual['reason'], actual['action']) ==
              (c, day, side, row['source'], admission.AT(row['known']), row['range_reason'], row['first'],
               row['geometry_options']['UNPROVEN']), 'JM15_ACTION_OR_CLOCK')
    answer = _scope_cases(target['rows'], panels)
    check(all(x['overall']['quantities'] == 80 for x in answer.values()), 'QUANTITY_SCOPES')
    by_side = {side: [r for r in live.values() if r['side'] == side] for side in ('LONG', 'SHORT')}
    return dict(market=dict(n=len(live), hash=payload_hash(list(live.values())),
                            total=_totals(live.values()),
                            by_side={side: _totals(rows) for side, rows in by_side.items()},
                            inside_before_exit={side: _totals([r for r in rows if
                                r['opening']['state'] == INSIDE]) for side, rows in by_side.items()}),
                answered=answer, figures=_figures(audit['p18'], live), earlier_a32=_a32(read),
                evidence=dict(ceiling79=opening.CASES, opening86=scope.OPENING86, library=admission.LIBRARY,
                              a32=A32_REVIEW))


if __name__ == '__main__':
    print(json.dumps(_wire(study()), ensure_ascii=False, sort_keys=True, indent=2))
