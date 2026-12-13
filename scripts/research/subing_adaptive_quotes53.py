"""Market-feasibility audit after frozen open orders rejected by their minute range."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import OriginalAccount, _known_bounds, _quote
from scripts.research import subing_adaptive_levers52 as levers
from scripts.research import subing_adaptive_walk51 as walk

ROOT = walk.f.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-53/quotes'
MATRIX = '6cd3f2734f726caa749a1dd370974ce0b4b7c0135bebec5c0d2438dfbc13a780'
PLAN = 'b017411bac89f1a77b898634fc67f0f4aa5ebb1ffb180e28b4dbeb896f02e4d4'
PROFILES = {**walk.base.costs.PROFILES, **levers.PROFILES}
MINUTE = timedelta(minutes=1)
CLOCK = walk.f.clock
REASON = 'SLIPPAGE_OUTSIDE_BAR'


def require(ok, label):
    if not ok:
        raise ValueError('QUOTES53_' + label)


def protocol():
    raw = (ROOT / 'docs/research/subing-adaptive-quotes53.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PLAN')
    levers.protocol()


@dataclass(frozen=True)
class Rejection:
    contract: str
    side: str
    signal_at: datetime
    known_at: datetime
    rejected_at: datetime
    quantity: int
    stop: D
    source: str


def rejected(report):
    attempts = {r['request_id']: r for r in report['attempts'] if 'request_id' in r}
    signals = {(r['contract'], r['side'], r['at']): r for r in report['signal_decisions']}
    orders = {}
    for record in report['ledger_commands']:
        command = record['command']
        if command['kind'] == 'SubmitOpenings':
            for request in command['value']['requests']:
                identifier = request['decision_id']
                require(identifier not in orders and request['confirmed_at'] == command['value']['confirmed_at'],
                        'SUBMISSION_ID')
                orders[identifier] = request
    order_history = defaultdict(list)
    for event in report['order_events']:
        order_history[event['decision_id']].append(event)
    fills = {r['decision_id'] for r in report['fills']}
    for identifier, events in order_history.items():
        rejected_rows = [r for r in events if (r['status'], r['reason']) == ('REJECTED', REASON)]
        if not rejected_rows:
            continue
        event, = rejected_rows
        row, intent = attempts[identifier], orders[identifier]
        require(identifier not in fills and event == events[-1] and events[0]['status'] == 'PENDING' and
                events[0]['reason'] == 'AFTER_CONFIRMATION_ONLY' and row['status'] == 'QUEUED' and
                intent['product'] == 'jm' and intent['protective_stop'] is True and
                (row['contract'], row['side'], row['known_at'], row['planned'], D(row['stop'])) ==
                (event['contract'], intent['side'], intent['confirmed_at'], intent['quantity'], D(intent['risk_stop']))
                and intent['contract'] == event['contract'] and events[0]['at'] == row['known_at'],
                'REJECTION_IDENTITY')
        source = signals[row['contract'], row['side'], row['at']]
        require(source['action'] == 'OPEN_' + row['side'] and source['confirmed_at'] == row['known_at']
                and source['evidence'] == row['evidence'], 'SOURCE_SIGNAL')
        yield identifier, Rejection(row['contract'], row['side'], CLOCK(row['at']), CLOCK(row['known_at']),
                                    CLOCK(event['at']), row['planned'], D(row['stop']), source['source'])


def point(minute, rejection, ticks, offset, first_price=None, first_base=None):
    bar, f = minute.execution.bar, minute.execution.facts
    quote, quote_block = _quote(minute, rejection.side, True, ticks)
    base_quote, base_block = _quote(minute, rejection.side, True, 1)
    bounds_block = _known_bounds(minute, rejection.quantity)
    blocks = tuple(reason for reason in (quote_block, bounds_block,
                'INSUFFICIENT_VOLUME_FOR_OPEN' if bar.volume < rejection.quantity else None) if reason)
    direction = 1 if rejection.side == 'LONG' else -1
    return dict(at=bar.bar_end, market_source=bar.source_identity, terms_source=f.source_id,
                offset=offset, confirmed_at=bar.confirmed_at, facts_known_at=minute.facts_known_at,
                quote=quote, tick_size=f.tick_size, low=bar.low, high=bar.high, close=bar.close,
                lower_limit=f.limit_down, upper_limit=f.limit_up, volume=bar.volume,
                minimum_order=minute.minimum_order, maximum_order=minute.maximum_order,
                quantity=rejection.quantity, blockers=blocks, base_quote=base_quote,
                base_quote_block=base_block,
                distance_to_protective_stop=direction*(quote-rejection.stop),
                price_change=None if first_price is None else quote-first_price,
                adverse_vs_first_quote=None if first_price is None else direction*(quote-first_price),
                adverse_vs_first_one_tick=None if first_base is None else direction*(quote-first_base))


class FoldMinutes:
    def __init__(self, execution):
        self.active = {}
        active_clocks = defaultdict(list)
        self.sessions = {}
        for calendar_day in execution.calendar:
            for session in calendar_day.sessions:
                self.sessions[calendar_day.contract, session.trading_day, session.start] = session.end
        for minute in execution.minutes:
            if not minute.active_rank1:
                continue
            bar = minute.execution.bar
            require(bar.bar_end not in self.active and execution.rank1_by_day[bar.trading_day] == bar.physical_contract,
                    'RANK1_MINUTES')
            self.active[bar.bar_end] = minute
            active_clocks[bar.physical_contract].append(bar.bar_end)
        self.by_contract = dict(active_clocks)
        self.ends = sorted(self.active)

    def examine(self, rejection, ticks):
        at = rejection.rejected_at
        first = self.active[at]
        b = first.execution.bar
        ends = self.by_contract[rejection.contract]
        following = bisect_right(ends, rejection.known_at)
        candidate = next((clock for clock in ends[following:]
                          if OriginalAccount._eligible(self.active[clock], rejection.known_at)), None)
        require((b.physical_contract, candidate) == (rejection.contract, at), 'FIRST_CANDIDATE')
        session_end = self.sessions[b.physical_contract, b.trading_day, b.session_open_at]
        initial = point(first, rejection, ticks, 0)
        require(REASON in initial['blockers'], 'NATIVE_REJECTION')
        eligible, probes, truncated = None, [], ()
        for offset in range(1, 6):
            target = at + offset*MINUTE
            if target > session_end:
                next_trade = bisect_right(self.ends, session_end)
                after = self.active[self.ends[next_trade]] if next_trade < len(self.ends) else None
                truncated = ('SESSION_END',)
                if after is None:
                    truncated += ('FOLD_END',)
                elif after.execution.bar.physical_contract != b.physical_contract:
                    truncated += ('RANK1_ROLL',)
                break
            minute = self.active.get(target)
            if minute is None:
                truncated = ('IN_SESSION_MINUTE_UNPROVEN',)
                break
            bar = minute.execution.bar
            if bar.physical_contract != b.physical_contract:
                truncated = ('RANK1_ROLL',)
                break
            require((bar.trading_day, bar.session_open_at) == (b.trading_day, b.session_open_at)
                    and OriginalAccount._eligible(minute, rejection.known_at), 'FOLLOWUP_CLOCK')
            probe = point(minute, rejection, ticks, offset, initial['quote'], initial['base_quote'])
            probes.append(probe)
            if eligible is None and not probe['blockers']:
                eligible = probe
        return dict(signal_at=rejection.signal_at, known_at=rejection.known_at, signal_source=rejection.source,
                    trading_day=b.trading_day, contract=b.physical_contract, side=rejection.side,
                    stop=rejection.stop, session_start=b.session_open_at, session_end=session_end,
                    slippage_ticks=ticks, rejected=initial, probes=probes, earliest=eligible,
                    truncated=truncated)


def tally(cases):
    by_tick = {}
    for tick, rows in sorted(cases.items()):
        result = Counter()
        stops = Counter()
        accounts = Counter()
        for row in rows:
            delay = row['earliest']['offset'] if row['earliest'] is not None else 'NONE'
            result[delay] += 1
            accounts[delay] += len(row['receipts'])
            stops.update(row['truncated'])
        by_tick[tick] = dict(scenarios=len(rows), earliest=result, receipt_earliest=accounts, truncations=stops)
    return by_tick


def study():
    protocol()
    matrix = walk.f.matched.read(levers.OUTPUT, MATRIX)
    require((matrix['source'], matrix['protocol']) == (levers.MATRIX, levers.PLAN)
            and set(matrix['results']) == set(map(str, range(2, 10))), 'MATRIX')
    parent = walk.f.matched.read(walk.OUTPUT, levers.MATRIX)['results']
    identities, references, grouped, counts = set(), set(), {}, Counter()
    for token, arms in sorted(matrix['results'].items()):
        fold = int(token)
        data = walk.execution.read_fold(walk.TERMS[fold])
        market = FoldMinutes(data)
        require(set(arms) == set(walk.ARMS), 'ARMS')
        for arm, group in arms.items():
            require(set(group['metrics']) == set(PROFILES), 'PROFILES')
            for profile, view in group['metrics'].items():
                digest = view['account']
                output = levers.OUTPUT if profile in levers.PROFILES else walk.OUTPUT
                report = walk.f.matched.read(output/'accounts', digest)
                require(digest not in identities and
                        (report['fold'], report['arm'], report['costs'], report['protocol'], report['terms'],
                         report['fold_sha']) == (fold, arm, profile, walk.PLAN, walk.TERMS[fold], walk.FOLDS[fold])
                        and report['signals'] == walk.payload_hash(report['signal_decisions'])
                        and report['minute_count'] == len(data.minutes), 'ACCOUNT')
                if profile in levers.PROFILES:
                    require(report['ticks'] == PROFILES[profile][1] and D(report['rate']) == PROFILES[profile][0]
                            and report['cost_protocol'] == levers.PLAN and report['source_matrix'] == levers.MATRIX,
                            'SINGLE_PROFILE')
                else:
                    require(digest == parent[token]['groups'][arm][profile]['account'], 'PARENT_ACCOUNT')
                identities.add(digest)
                ticks = PROFILES[profile][1]
                for order, rejection in rejected(report):
                    reference = digest, order
                    require(reference not in references, 'DUPLICATE_EVENT')
                    references.add(reference)
                    key = (fold, rejection.contract, rejection.side, rejection.known_at,
                           ticks, rejection.quantity, rejection.rejected_at)
                    if key not in grouped:
                        grouped[key] = dict(market.examine(rejection, ticks), fold=fold, receipts=[])
                    row = grouped[key]
                    require((row['stop'], row['signal_source'], row['signal_at']) ==
                            (rejection.stop, rejection.source, rejection.signal_at), 'DEDUP_IDENTITY')
                    row['receipts'].append(dict(arm=arm, profile=profile, account=digest, order=order))
                    counts[profile] += 1
    require(len(identities) == 112 and sum(counts.values()) == len(references), 'POPULATION')
    grouped_ticks = defaultdict(list)
    for key, row in sorted(grouped.items()):
        grouped_ticks[key[4]].append(row)
    return dict(protocol=PLAN, input_matrix=MATRIX, accounts=len(identities), rejected_receipts=len(references),
                signals=len({key[:4] for key in grouped}), quote_scenarios=len(grouped),
                by_profile=counts, summary=tally(grouped_ticks), cases=[grouped[k] for k in sorted(grouped)])


if __name__ == '__main__':
    result = study()
    path = walk.base.entry.store(OUTPUT, result)
    print(path)
    print(walk.tapes._wire({k: v for k, v in result.items() if k != 'cases'}))
