"""Offline replay at the review 13 answer boundary. Never open a later holding bar."""
from scripts.research import subing_original_entry29 as entry
from scripts.research import subing_original_examples29 as examples
from scripts.research import subing_original_holding29 as holding
from scripts.research import subing_original_intraday29 as intraday
from scripts.research import subing_original_owner29 as owner
from scripts.research import subing_original_review14 as page
from scripts.research import subing_original_risk29 as risk


def replay():
    replies = owner.report()
    original = owner.previous.independent()
    current = owner.independent()
    if (original['sha256'] != owner.FIRST.seal or original['reviewed']
            or current['status'] != 'AWAITING_ANSWER' or current['number'] != 2 or current['sha256'] != page.SEAL
            or current['conditional'] != {'MATCH': 1} or current['independent'] != {'NO_MODEL_POSITION': 1}
            or current['entries'] != original['entries'] or current['reviewed'][0]['action'] != 'HOLD'):
        raise ValueError('COMBINED29_HOLDING_ANSWER')
    if page.build() != page.PAGE.read_bytes() or owner.page.build() != owner.page.PAGE.read_bytes():
        raise ValueError('COMBINED29_PUBLIC_CHART')
    a, shorts = entry.replay(), examples.short_examples()
    b, c, v = holding.replay(), risk.replay(), intraday.report()
    if ({a['source_sha256'], b['owner_sha256'], c['answer_sha256'], v['answer_sha256']} != {owner.RULE_SHA}
            or any(row['independent_score'] is not None for row in (a, shorts, b, c))
            or b['autonomous_entries'] or c['p14']['autonomous_entries'] or c['t6']['autonomous_entries']
            or v['action'] is not None or a['intent'] is not None):
        raise ValueError('COMBINED29_SCOPE')
    cases = a['periods']['real_completed_crosses']
    if (len(cases) != 5 or any(row['raw']['openings'] or row['raw_duplicate']['openings']
                               or row['given_qualification']['openings'] != 1
                               or row['given_qualification']['managing_frequency'] != '30m' for row in cases)):
        raise ValueError('COMBINED29_PERIODS')
    changes = [item['case'] for item in a['differences'] if item['lane'] == 'actual'
               and item['mode'] == 'earlier_market_days' and item['previous'] == 'OPEN_SHORT']
    return dict(answers=list(replies['answers']), reviewed=current['conditional'], original=current['independent'],
                page_sha=page.sha256(page.PAGE.read_bytes()).hexdigest(), seal=page.SEAL,
                changed_open_shorts=changes, geometry_replay={k: v['verdict']['action'] for k, v in shorts['rows'].items()},
                periods=len(cases), b16_left=b['long_b16']['terminal_quantity'],
                short_left=[b['shorts'][key]['reviewed_reduction']['remaining'] for key in ('S8', 'S9')],
                p14=c['p14']['statuses'], t6={k: c['t6'][k] for k in ('transfers', 'reached_six', 'full_clears')},
                intraday=v['counts'], intent=None)


if __name__ == '__main__':
    import json
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
