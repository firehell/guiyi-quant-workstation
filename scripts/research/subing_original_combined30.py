"""Recheck the review 14 receipt boundary offline, without requesting the next bar."""
from hashlib import sha256
import json

from scripts.research import subing_original_entry30 as entry
from scripts.research import subing_original_holding30 as holding
from scripts.research import subing_original_owner30 as owner
from scripts.research import subing_original_review15 as page
from scripts.research import subing_original_risk30 as risk


def replay():
    intake = owner.report()
    prior = owner.previous.independent()
    now = owner.independent()
    if (prior['sha256'] != owner.SECOND.seal or prior['number'] != 2 or prior['conditional'] != {'MATCH': 1}
            or prior['entries'] != now['entries'] or prior['reviewed'] != now['reviewed'][:1]
            or now['number'] != 3 or now['sha256'] != page.SEAL or now['status'] != 'AWAITING_ANSWER'
            or [r['action'] for r in now['reviewed']] != ['HOLD', 'HOLD']
            or now['conditional'] != {'MATCH': 2} or now['independent'] != {'NO_MODEL_POSITION': 2}):
        raise ValueError('COMBINED30_ANSWER_CHAIN')
    if owner.page.build() != owner.page.PAGE.read_bytes() or page.build() != page.PAGE.read_bytes():
        raise ValueError('COMBINED30_PUBLIC_CHART')
    a, b, c = entry.replay(), holding.replay(), risk.replay()
    diagnostics = c['range_review']
    if ({a['source_sha256'], b['owner_sha256'], c['answers_sha256']} != {owner.RULE_SHA}
            or any(component['independent_score'] is not None for component in (a, b, c))
            or a['intent'] is not None or b['autonomous_entries'] or c['p14']['autonomous_entries']
            or c['t6']['autonomous_entries'] or diagnostics['decision'] is not None
            or set(c['unanswered']) != set(intake['pending']) or set(intake['pending']) & set(intake['answers'])):
        raise ValueError('COMBINED30_SCOPE')
    current = {}
    for code, row in a['charts'].items():
        lanes = row['evaluations']['actual']
        strict = lanes['POINT_IN_TIME']
        if strict['near_donors'] or strict['far_donors']:
            raise ValueError('COMBINED30_LATE_ANSWER')
        if code in a['answers'] or code.startswith('OLD15-') or code in ('ZERO-A', 'ZERO-B'):
            decision = lanes['CURRENT_RULE_EARLIER_MARKET_DAYS']
            current[code] = (decision['geometry'], decision['action'])
    early = a['charts']['EARLIER-POSITIVE-FAR-PROBE']['evaluations']['actual']
    if (early['POINT_IN_TIME']['geometry'] != 'UNPROVEN'
            or early['CURRENT_RULE_EARLIER_MARKET_DAYS']['geometry'] != 'UNPROVEN'
            or early['RETROSPECTIVE_OTHER_DAYS']['far_donors'] != ['A29']
            or current['OLD15-0119-1015'] != ('NEAR', 'OPEN_SHORT')
            or current['OLD15-0115-1100'][1] != 'WAIT_EVIDENCE'):
        raise ValueError('COMBINED30_CALIBRATION_CLOCK')
    chain = [(f['action'], f['quantity']) for f in b['long_b20']['fills']]
    if (chain != [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1), ('CLEAR', 2)]
            or b['long_b20']['terminal_quantity'] != 0 or b['long_b15']['terminal_quantity'] != 0
            or [b['approved_crosses'][k]['terminal_quantity'] for k in ('B17', 'B18')] != [3, 3]):
        raise ValueError('COMBINED30_QUANTITY')
    return dict(answers=list(intake['answers']), pending=intake['pending'] + ['A33', 'A34'], reviewed=now['conditional'],
                original=now['independent'], page_sha=sha256(page.PAGE.read_bytes()).hexdigest(), seal=page.SEAL,
                charts=len(a['charts']), earlier_day_diagnostics=current, b20=chain, p14=c['p14']['statuses'],
                t6={k: c['t6'][k] for k in ('transfers', 'reached_six', 'full_clears')},
                clocks={k: v['different_first_vs_1m'] for k, v in diagnostics['stats'].items()},
                observation_minutes=[x['completed_trading_minutes'] for x in diagnostics['p18_examples']],
                intent=None)


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
