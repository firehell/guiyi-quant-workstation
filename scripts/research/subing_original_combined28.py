"""Read-only replay of the returned sheets, including the first post-exit entry."""
from hashlib import sha256
import json

from scripts.research import subing_original_daily28 as daily
from scripts.research import subing_original_entry28 as entry
from scripts.research import subing_original_holding28 as holding
from scripts.research import subing_original_intraday28 as intraday
from scripts.research import subing_original_owner28 as owner
from scripts.research import subing_original_recheck28 as review
from scripts.research import subing_original_review13 as page
from scripts.research import subing_original_risk28 as risk


def joint_protection(baseline):
    """Compare identical given starts with the reviewed short management and handovers enabled."""
    data = risk.close.old.old._archive()

    def create(tape, scenario, namespace):
        return holding.Study(tape, scenario, namespace)

    hourly = risk._january22(data, create, risk.prior)
    tail = risk._short_tail(data, create, risk.prior)
    changed, cleared = [], []
    for old, row in zip(baseline['short_tail']['rows'], tail['rows'], strict=True):
        key = ('day', 'clock', 'entry_frequency')
        if any(str(old[k]) != str(row[k]) for k in key):
            raise ValueError('BATCH28_RISK_CLOCK')
        if any(old[k] != risk._wire(row[k]) for k in ('active_frequency', 'status', 'quantity', 'gross')):
            changed.append({k: row[k] for k in (*key, 'active_frequency', 'status')})
        if row['branch']:
            if row['branch']['remaining'] or row['status'] != 'LOSS':
                raise ValueError('BATCH28_RISK_CLEAR')
            cleared.append((row['day'], row['clock'], row['active_frequency'], row['gross']))
    if len(tail['rows']) != 258 or hourly['receipt']['remaining'] or tail['check_clock'] is not None:
        raise ValueError('BATCH28_RISK_SCOPE')
    return risk._wire(dict(given_starts=True, hourly=hourly['receipt']['status'],
                           summary=tail['summary'], changed=changed, cleared=cleared))


def replay():
    replies = owner.report()
    blind = owner.independent()
    if (blind['sha256'] != page.SEAL or blind['status'] != 'AWAITING_ANSWER'
            or blind['number'] != 1 or blind['reviewed'] or blind['resolved_entry'] != 'OPEN_FILLED'
            or blind['case_sha256'] != owner.OPENING.case_sha256):
        raise ValueError('BATCH28_POSITION_RECEIPT')
    image = page.build()
    if page.PAGE.read_bytes() != image:
        raise ValueError('BATCH28_PUBLIC_PAGE')
    old = blind['entries']['questions'][-1]['assessment']
    a, after = entry.replay(replies), review.replay()
    b = holding.replay(replies['answers'])
    c, d, tape = risk.replay(), daily.replay(), intraday.report()
    if (any(x['independent_score'] is not None for x in (a, after, b, c, d))
            or any(x['answer_sha256'] != replies['sources']['12'] for x in (c, d, tape))
            or b['autonomous_entries'] or d['autonomous_entries']
            or a['intent'] is not None or tape['action'] is not None):
        raise ValueError('BATCH28_CALIBRATION_SCOPE')
    actions = {name: row['evaluations']['actual']['earlier_market_days']['action']
               for name, row in a['charts'].items()}
    for n in range(1, 9):
        row = a['charts'][f'K{n}']
        if row['original_actions'] != {'actual': 'OPEN_SHORT'} or not row['provenance']['prior_high']:
            raise ValueError('BATCH28_SHORT_ANSWER')
    if (actions['U01'] != 'DO_NOT_OPEN' or actions['J3'] != 'OPEN_LONG'
            or any(x['action'] != 'OPEN_LONG' or x['intent'] is not None
                   for r in after['after_answers'].values() for x in r['scenarios'].values())
            or old['actual']['columns']['primary']['prediction'] != 'OBSERVE'):
        raise ValueError('BATCH28_ENTRY_DRIFT')
    return dict(sources=replies['sources'], original_entry=old, next_seal=page.SEAL,
                page_sha256=sha256(image).hexdigest(), recheck=after, historical_counts=a['counts'],
                short08=[actions[f'K{n}'] for n in range(1, 9)],
                b15=[r['quantity'] for r in b['long_b15']['fills']],
                s5=[r['quantity'] for r in b['shorts']['S5_without_other_box']['fills']],
                s7=b['shape_replay']['S7']['simultaneous_cross'],
                six_bar=c['january22']['receipt']['status'], third_day=d['outcomes'], cleared=d['settled'],
                tail=c['short_tail']['summary'], joint=joint_protection(c), intraday=tape['counts'], intent=None)


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
