"""Offline checks after reviews 09–11. Keep human responses and post-answer runs separate."""
from hashlib import sha256
import json

from scripts.research import subing_original_daily27 as daily
from scripts.research import subing_original_entry27 as entry
from scripts.research import subing_original_follow as follow
from scripts.research import subing_original_holding27 as holding
from scripts.research import subing_original_intraday27 as intraday
from scripts.research import subing_original_owner27 as answers
from scripts.research import subing_original_review12 as review
from scripts.research import subing_original_risk27 as risk
from scripts.research import subing_original_slope27 as slope


def verify():
    original = answers.report()
    first = follow.report()['completed'][0]
    if (first['sha256'] != review.PARENT or not first['complete_chain'] or first['independent_chain']
            or first['conditional'] != {'MATCH': 4, 'DIFFERENCE': 1}
            or first['independent'] != {'NO_MODEL_POSITION': 5}):
        raise ValueError('ORIGINAL27_GIVEN_POSITION')
    page = review.build()
    if page != review.PAGE.read_bytes():
        raise ValueError('ORIGINAL27_UNBOUND_FORM')
    a, b, c = entry.replay(), holding.replay(), risk.replay()
    if (a['original_independent_u'] != original['independent'] or a['intent'] is not None
            or original['sources']['11'] != b['owner_sha256'] or c['answers_sha256'] != b['owner_sha256']
            or any(r['independent_score'] is not None for r in (a, b, c))):
        raise ValueError('ORIGINAL27_RECEIPT_OR_SCOPE')
    charts = a['shorts']['charts']
    if (len(charts) != 23 or any(not item['facts']['duration_pair'] for item in charts.values())
            or any(charts[k]['strict']['action'] != 'DO_NOT_OPEN' for k in ('U03', 'U05', 'U06'))):
        raise ValueError('ORIGINAL27_CHART_SCOPE')
    paths = [case['p9_s3_s4_t5_a20'] for case in b['cases']]
    transfers = [move for path in paths for move in path['transfers']]
    if (b['autonomous_entries'] or len(paths) != 8 or len(transfers) != 5
            or any(path['status'] != 'FLAT_AFTER_EXECUTION' or not path['restart_checks'] for path in paths)
            or any(t['expected']['end'] != t['observed'] for t in transfers)):
        raise ValueError('ORIGINAL27_SHORT_HANDOVER')
    long = c['p9']
    base, updated = long['p9_only'], long['p9_a20']
    cuts = [row for row in updated['reverse_reviews'] if row['status'] == 'REDUCE_ONE']
    if (long['baseline_fills'] != base['fills'] or len(base['fills']) != 19 or len(updated['fills']) != 20
            or len(cuts) != 1 or not cuts[0]['order'].startswith('jm2605-conditional-long27-p9-a20:')
            or base['complete_closes'] != 32 or base['protection_triggers']
            or [p['at'] for p in base['pauses']] != [p['at'] for p in updated['pauses']]):
        raise ValueError('ORIGINAL27_ACTIVE_REVERSE')
    review_day = daily.replay()
    clocks = intraday.report()
    eligible = [row for row in review_day['cases'] if row['status'] == 'THREE_DAYS_AUDITABLE']
    exits = [row['conditional_receipt'] for row in eligible if row['conditional_receipt']]
    if (len(eligible) != 16 or len(exits) != 10 or any(item['status'] != 'SETTLED' for item in exits)
            or any(len(row['marks']) != 3 for row in eligible)
            or review_day['summary']['qualified']['gross_remaining:every:true'] != 5):
        raise ValueError('ORIGINAL27_DAILY_DURATION')
    split = c['p8']['conditional_current_mark_exit']
    if (not split['requires_precedence_review'] or split['existing_technical']['remaining'] != 3
            or split['if_current_loss_clear_takes_precedence']['remaining'] != 0):
        raise ValueError('ORIGINAL27_SIXTH_BAR')
    if (review_day['verified_daily'] != clocks['days'] or review_day['verified_physical_minutes'] != clocks['counts']['minutes']
            or review_day['autonomous_entries'] or review_day['answer_sha256'] != b['owner_sha256']
            or c['p10']['statuses'] != {'INSIDE_SO_FAR': 8, 'LEFT_OPENING_RANGE': 163}):
        raise ValueError('ORIGINAL27_CLOCK_SCOPE')
    study = slope.replay()
    return dict(returned=original['sources'], short_sealed=original['independent']['metrics'],
                given_long=first['conditional'], short_research=a['shorts']['counts'],
                slope_volume=study['separate_scenarios']['counts'], also_shape=study['also_match_shape']['counts'],
                given_shorts=len(paths), handovers=len(transfers), long_reductions_from_reverse=len(cuts),
                duration=review_day['summary'], turnover=clocks, review12_sha256=sha256(page).hexdigest(),
                additional_accepted_items=[])


if __name__ == '__main__':
    print(json.dumps(verify(), sort_keys=True, ensure_ascii=False))
