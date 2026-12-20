"""Verify session tails for 60m death crosses against independently archived 5m and the exchange clock."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D
from itertools import groupby
import json

from scripts.research import subing_original_protection21 as audit
from scripts.research import subing_original_short22 as trial
from scripts.research.subing_original_chain_check import read

DT = datetime.fromisoformat
SHA = '973c30678db5460e58666e5f7de687e1fd95bb79dabffb75850364ccbced3de6'


def coverage():
    fold = audit.five.load()
    rank, _, blocks = trial._inputs()
    market = audit._by_day(fold, trial.mds.load()[0])
    by_day = {}
    for (contract, freq), block in blocks.items():
        if freq == '60m':
            for day, bars in groupby(block['rows'], key=lambda row: row[1]):
                if (day, contract) in market:
                    by_day[day, contract] = list(bars)
    lengths = {}
    for day, contract in rank:
        key = str(day), contract
        small = market[key]['5m']
        large = by_day[key]
        audit._reconcile(small, large)
        windows = tuple(audit.five.SessionWindow(DT(a), DT(b)) for a, b in fold['sessions'][str(day)])
        if tuple(DT(b[0]) for b in large) != audit.five.expected_intraday_ends(windows, '60m'):
            raise ValueError('SESSION22_ENDPOINT')
        for window in windows:
            previous = window.start
            for end in audit.five.expected_intraday_ends((window,), '60m'):
                lengths[contract, end] = ((end - previous).seconds // 60, window.start, end == window.end)
                previous = end
    return lengths


def replay():
    pins = json.loads(read(trial.REPORT, SHA))
    lengths = coverage()
    groups = defaultdict(dict)
    for row in pins['records']:
        contract = row['contract']
        old = lengths.get((contract, DT(row['prior_end'])))
        minutes, start, tail = lengths[contract, DT(row['end'])]
        if old is None:
            facts = dict(status='PRIOR_SESSION_NOT_OWNED')
        else:
            before, other, _ = old
            ratio = D(row['volume']) / D(row['previous_volume'])
            facts = dict(status='VERIFIED', minutes=minutes, previous_minutes=before, session_close=tail,
                         new_session=other != start, raw_ratio=ratio,
                         per_minute_ratio=D(row['volume']) * before / (D(row['previous_volume']) * minutes))
        groups[row['verdict']][row['end']] = dict(**facts, contract=contract)
    return dict(endpoints=len(lengths), groups=dict(groups), order_effect=None)


if __name__ == '__main__':
    result = replay()
    trial.mds.sealed_write(trial.OUT / 'duration-negative.json', trial.mds.encode(result))
    print(result['endpoints'], result['groups']['OPEN_SHORT'])
